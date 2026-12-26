"""
Publish any due ScheduledPin records to Pinterest, create AppNotification
records for the Flutter app, and optionally send a Telegram alert.

Usage (one-shot, e.g. from cron every minute):
    python manage.py process_scheduled_pins

Usage (continuous loop, e.g. under systemd on AWS EC2):
    python manage.py process_scheduled_pins --loop --interval 30
"""

import logging
import time

import requests
from django.conf import settings
from django.core.management.base import BaseCommand
from django.db import close_old_connections
from django.utils import timezone

from pinapp.mobile_api import _publish_pin_record
from pinapp.models import AppNotification, ScheduledPin, UserProfile

logger = logging.getLogger(__name__)


def _send_telegram_alert(user, text: str):
    token = getattr(settings, "TELEGRAM_BOT_TOKEN", "").strip()
    if not token:
        return
    profile = UserProfile.objects.filter(user=user).first()
    chat_id = (profile.telegram_chat_id if profile else "") or getattr(settings, "TELEGRAM_CHAT_ID", "").strip()
    if not chat_id:
        return
    try:
        requests.post(
            f"https://api.telegram.org/bot{token}/sendMessage",
            json={"chat_id": chat_id, "text": text, "disable_web_page_preview": False},
            timeout=15,
        )
    except Exception as exc:
        logger.warning("Failed to send Telegram scheduled-pin alert: %s", exc)


class Command(BaseCommand):
    help = "Publish due ScheduledPin items to Pinterest and send app + Telegram notifications."

    def add_arguments(self, parser):
        parser.add_argument("--loop", action="store_true", help="Keep running in a continuous loop.")
        parser.add_argument("--interval", type=int, default=30, help="Seconds between checks in --loop mode.")

    def _process_once(self) -> int:
        close_old_connections()
        now = timezone.now()
        due_ids = list(
            ScheduledPin.objects.filter(status="scheduled", scheduled_at__lte=now)
            .order_by("scheduled_at")
            .values_list("id", flat=True)[:20]
        )
        processed = 0
        for pin_id in due_ids:
            # Atomically claim the row so duplicate workers don't double-post
            claimed = ScheduledPin.objects.filter(id=pin_id, status="scheduled").update(status="posting")
            if not claimed:
                continue

            pin = ScheduledPin.objects.select_related("user").get(id=pin_id)
            processed += 1
            short_title = (pin.title[:80] + "...") if len(pin.title) > 80 else pin.title

            try:
                res, resolved_img_url = _publish_pin_record(
                    user=pin.user,
                    title=pin.title,
                    description=pin.description,
                    alt_text=pin.alt_text,
                    board_name=pin.board_name,
                    link=pin.affiliate_link,
                    image_url=pin.image_url,
                    image_b64=pin.image_b64,
                    asin=pin.asin,
                    topic=pin.topic,
                    pin_type=pin.pin_type,
                )
                if res.get("success"):
                    pin.status = "posted"
                    pin.pin_url = res.get("pin_url", "")
                    pin.image_url = resolved_img_url or pin.image_url
                    pin.image_b64 = ""
                    pin.error_message = ""
                    pin.posted_at = timezone.now()
                    pin.save()

                    notif_title = f"{short_title} is posted"
                    notif_body = f"Board: {pin.board_name}"
                    AppNotification.objects.create(
                        user=pin.user,
                        title=notif_title,
                        body=notif_body,
                        pin_url=pin.pin_url,
                        notif_type="pin_posted",
                    )
                    tg_msg = f"📌 {notif_title}\nBoard: {pin.board_name}"
                    if pin.pin_url:
                        tg_msg += f"\n{pin.pin_url}"
                    _send_telegram_alert(pin.user, tg_msg)
                    self.stdout.write(self.style.SUCCESS(f"Posted scheduled pin #{pin.id}: {short_title}"))
                else:
                    err = res.get("error", "Unknown publish error")
                    pin.status = "failed"
                    pin.error_message = err
                    pin.image_b64 = ""
                    pin.save()

                    AppNotification.objects.create(
                        user=pin.user,
                        title=f"Failed to post: {short_title}",
                        body=err[:300],
                        notif_type="pin_failed",
                    )
                    _send_telegram_alert(pin.user, f"❌ Failed to post scheduled pin:\n{short_title}\n{err[:200]}")
                    self.stdout.write(self.style.ERROR(f"Failed scheduled pin #{pin.id}: {err}"))
            except Exception as exc:
                err = str(exc)[:300]
                pin.status = "failed"
                pin.error_message = err
                pin.image_b64 = ""
                pin.save()
                AppNotification.objects.create(
                    user=pin.user,
                    title=f"Failed to post: {short_title}",
                    body=err,
                    notif_type="pin_failed",
                )
                logger.error("Error posting scheduled pin #%s: %s", pin.id, exc, exc_info=True)
        return processed

    def handle(self, *args, **options):
        loop = options["loop"]
        interval = max(10, int(options["interval"]))
        if not loop:
            count = self._process_once()
            self.stdout.write(f"Processed {count} scheduled pin(s).")
            return

        self.stdout.write(self.style.SUCCESS(f"Scheduled pin worker running (interval={interval}s)..."))
        while True:
            try:
                self._process_once()
            except Exception as exc:
                logger.error("Scheduled pin worker loop error: %s", exc, exc_info=True)
            time.sleep(interval)
