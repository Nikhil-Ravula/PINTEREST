import base64
from datetime import timezone as dt_timezone
import io
import json
from functools import wraps

from django.conf import settings
from django.contrib.auth import authenticate
from django.contrib.auth.models import User
from django.core import signing
from django.http import JsonResponse
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods

from pinapp.models import (
    UserProfile, PublishedPin, PendingPin, SentProduct,
    ScheduledPin, AppNotification,
)
from pinapp.pinterest import get_configured_boards, publish_pin_to_pinterest

_SIGNER = signing.TimestampSigner(salt="pinorbit-mobile-v1")
_TOKEN_MAX_AGE = 60 * 60 * 24 * 30  # 30 days


def make_token(user: User) -> str:
    return _SIGNER.sign(str(user.id))


def get_user_from_request(request):
    auth = request.headers.get("Authorization", "")
    if not auth.startswith("Bearer "):
        return None
    token = auth[7:].strip()
    try:
        user_id = _SIGNER.unsign(token, max_age=_TOKEN_MAX_AGE)
        return User.objects.get(id=int(user_id))
    except Exception:
        return None


def mobile_auth_required(view_func):
    @wraps(view_func)
    def _wrapped(request, *args, **kwargs):
        user = get_user_from_request(request)
        if not user:
            return JsonResponse({"error": "Unauthorized"}, status=401)
        request.mobile_user = user
        return view_func(request, *args, **kwargs)
    return _wrapped


def _parse_json(request):
    try:
        return json.loads(request.body or "{}")
    except (json.JSONDecodeError, ValueError):
        return {}


@csrf_exempt
@require_http_methods(["POST"])
def mobile_login(request):
    data = _parse_json(request)
    username = (data.get("username") or "").strip()
    password = data.get("password") or ""
    user = authenticate(request, username=username, password=password)
    if not user:
        return JsonResponse({"error": "Invalid username or password"}, status=400)
    UserProfile.objects.get_or_create(user=user)
    return JsonResponse({
        "token": make_token(user),
        "user": {"id": user.id, "username": user.username, "email": user.email},
    })


@csrf_exempt
@require_http_methods(["POST"])
def mobile_register(request):
    data = _parse_json(request)
    username = (data.get("username") or "").strip()
    email = (data.get("email") or "").strip()
    password = data.get("password") or ""
    if not username or not password:
        return JsonResponse({"error": "Username and password are required"}, status=400)
    if User.objects.filter(username=username).exists():
        return JsonResponse({"error": "Username already taken"}, status=400)
    user = User.objects.create_user(username=username, email=email, password=password)
    UserProfile.objects.get_or_create(user=user)
    return JsonResponse({
        "token": make_token(user),
        "user": {"id": user.id, "username": user.username, "email": user.email},
    })


@csrf_exempt
@mobile_auth_required
@require_http_methods(["GET"])
def mobile_dashboard(request):
    user = request.mobile_user
    profile, _ = UserProfile.objects.get_or_create(user=user)
    pins_qs = PublishedPin.objects.filter(user=user)
    boards_used = list(pins_qs.values_list("board_name", flat=True).distinct())
    recent = [
        {
            "id": p.id,
            "title": p.title,
            "board_name": p.board_name,
            "pin_url": p.pin_url,
            "pin_type": p.pin_type,
            "published_at": p.published_at.strftime("%d %b, %H:%M"),
        }
        for p in pins_qs.order_by("-published_at")[:10]
    ]
    return JsonResponse({
        "user": {"id": user.id, "username": user.username},
        "total_pins": pins_qs.count(),
        "boards_count": len(boards_used),
        "scheduled_count": ScheduledPin.objects.filter(user=user, status="scheduled").count(),
        "unread_notifications": AppNotification.objects.filter(user=user, is_read=False).count(),
        "boards_used": boards_used,
        "recent_pins": recent,
        "status": {
            "gemini": profile.has_gemini,
            "pinterest": profile.has_pinterest,
            "hf": bool(profile.hf_api_key),
            "setup_complete": profile.setup_complete,
        },
    })


@csrf_exempt
@mobile_auth_required
@require_http_methods(["GET", "POST"])
def mobile_settings(request):
    user = request.mobile_user
    profile, _ = UserProfile.objects.get_or_create(user=user)
    if request.method == "POST":
        data = _parse_json(request)
        for field in (
            "gemini_api_key", "gemini_model", "hf_api_key",
            "pinterest_app_id", "pinterest_app_secret", "pinterest_access_token",
            "scraper_api_key", "amazon_region", "telegram_chat_id",
        ):
            if field in data:
                setattr(profile, field, str(data[field]).strip())
        if profile.gemini_api_key and profile.pinterest_access_token:
            profile.setup_complete = True
        profile.save()
        return JsonResponse({"ok": True})

    return JsonResponse({
        "gemini_api_key": profile.gemini_api_key,
        "gemini_model": profile.gemini_model,
        "hf_api_key": profile.hf_api_key,
        "pinterest_app_id": profile.pinterest_app_id,
        "pinterest_app_secret": profile.pinterest_app_secret,
        "pinterest_access_token": profile.pinterest_access_token,
        "scraper_api_key": profile.scraper_api_key,
        "amazon_region": profile.amazon_region,
        "telegram_chat_id": profile.telegram_chat_id,
    })


@csrf_exempt
@mobile_auth_required
@require_http_methods(["GET"])
def mobile_boards(request):
    return JsonResponse({"boards": get_configured_boards()})


@csrf_exempt
@mobile_auth_required
@require_http_methods(["POST"])
def mobile_search_product(request):
    data = _parse_json(request)
    topic = (data.get("topic") or "").strip()
    if not topic:
        return JsonResponse({"error": "Topic is required"}, status=400)

    from pinapp.management.commands.run_bot import find_new_products
    from pinapp.management.commands.create_pin import Command as CreatePinCommand

    try:
        profile, _ = UserProfile.objects.get_or_create(user=request.mobile_user)
        user_region = (profile.amazon_region or getattr(settings, "AMAZON_REGION", "IN") or "IN").upper()
        products = find_new_products(count=1, free_topic=topic, region=user_region)
        if not products:
            return JsonResponse({"error": f"No products found for '{topic}'. Try another topic."}, status=404)

        product = products[0]

        create_pin = CreatePinCommand()
        create_pin.stdout = io.StringIO()
        copy = create_pin.generate_copy(product)
        asin = CreatePinCommand.extract_asin(product.get("url", "")) or ""

        return JsonResponse({
            "asin": asin,
            "title": product.get("title", ""),
            "original_url": product.get("url", ""),
            "image_url": product.get("image_url", ""),
            "pin_title": copy.get("title", ""),
            "pin_description": copy.get("description", ""),
            "pin_alt_text": copy.get("alt_text", ""),
            "suggested_board": copy.get("board_name", get_configured_boards()[0]),
        })
    except Exception as exc:
        return JsonResponse({"error": f"Search failed: {str(exc)[:180]}"}, status=500)


@csrf_exempt
@mobile_auth_required
@require_http_methods(["POST"])
def mobile_generate_ai_pin(request):
    data = _parse_json(request)
    topic = (data.get("topic") or "").strip()
    description = (data.get("description") or "").strip()
    if not topic or not description:
        return JsonResponse({"error": "Topic and description are required"}, status=400)

    from pinapp.management.commands.run_bot import generate_copy_no_link, generate_image_with_gemini

    try:
        copy = generate_copy_no_link(topic, description)
        profile, _ = UserProfile.objects.get_or_create(user=request.mobile_user)
        img_bytes = generate_image_with_gemini(topic, description, profile.telegram_chat_id or "")
        img_b64 = base64.b64encode(img_bytes).decode() if img_bytes else ""

        return JsonResponse({
            "pin_title": copy.get("title", ""),
            "pin_description": copy.get("description", ""),
            "pin_alt_text": copy.get("alt_text", ""),
            "suggested_board": copy.get("board_name", get_configured_boards()[0]),
            "image_b64": img_b64,
        })
    except Exception as exc:
        return JsonResponse({"error": f"AI generation failed: {str(exc)[:180]}"}, status=500)


def _publish_pin_record(
    user,
    title,
    description,
    alt_text,
    board_name,
    link,
    image_url,
    image_b64,
    asin,
    topic,
    pin_type,
):
    """Shared publish helper used by both Post Now and Scheduled Pin worker."""
    resolved_image_url = (image_url or "").strip()
    if not resolved_image_url and image_b64:
        imgbb_key = getattr(settings, "IMGBB_API_KEY", "")
        if imgbb_key:
            try:
                import requests as _req
                resp = _req.post(
                    "https://api.imgbb.com/1/upload",
                    data={"key": imgbb_key, "image": image_b64},
                    timeout=20,
                )
                if resp.status_code == 200:
                    resolved_image_url = resp.json()["data"]["url"]
            except Exception:
                pass

    resolved_link = (link or "").strip() or "https://pinterest.com"
    resolved_type = pin_type if pin_type in ("amazon", "ai") else "amazon"

    profile, _ = UserProfile.objects.get_or_create(user=user)
    user_token = (profile.pinterest_access_token or "").strip() or None

    res = publish_pin_to_pinterest(
        title=title,
        description=description,
        link=resolved_link,
        image_url=resolved_image_url,
        alt_text=alt_text,
        board_name=board_name,
        access_token=user_token,
    )

    if res.get("success"):
        if asin:
            SentProduct.objects.get_or_create(
                user=user,
                asin=asin,
                defaults={"title": title[:500], "url": resolved_link, "topic": topic[:200]},
            )
        PublishedPin.objects.create(
            user=user,
            asin=asin,
            title=title[:500],
            description=description,
            alt_text=alt_text,
            board_name=board_name[:200],
            affiliate_link=resolved_link if resolved_type == "amazon" else "",
            image_url=resolved_image_url,
            pin_url=res.get("pin_url", ""),
            topic=topic[:200],
            pin_type=resolved_type,
        )

    return res, resolved_image_url


def _serialize_scheduled_pin(pin: ScheduledPin) -> dict:
    return {
        "id": pin.id,
        "asin": pin.asin,
        "title": pin.title,
        "description": pin.description,
        "board_name": pin.board_name,
        "affiliate_link": pin.affiliate_link,
        "image_url": pin.image_url,
        "topic": pin.topic,
        "pin_type": pin.pin_type,
        "scheduled_at": pin.scheduled_at.isoformat(),
        "status": pin.status,
        "pin_url": pin.pin_url,
        "error_message": pin.error_message,
        "posted_at": pin.posted_at.isoformat() if pin.posted_at else None,
        "created_at": pin.created_at.isoformat(),
    }


@csrf_exempt
@mobile_auth_required
@require_http_methods(["POST"])
def mobile_publish_pin(request):
    data = _parse_json(request)
    title = (data.get("title") or "").strip()
    description = (data.get("description") or "").strip()
    alt_text = (data.get("alt_text") or "").strip()
    board_name = (data.get("board_name") or "").strip()
    link = (data.get("link") or "").strip() or "https://pinterest.com"
    image_url = (data.get("image_url") or "").strip()
    image_b64 = (data.get("image_b64") or "").strip()
    asin = (data.get("asin") or "").strip()
    topic = (data.get("topic") or "").strip()
    pin_type = (data.get("pin_type") or "amazon").strip()

    if not title or not board_name:
        return JsonResponse({"error": "Title and board_name are required"}, status=400)

    try:
        res, _ = _publish_pin_record(
            user=request.mobile_user,
            title=title,
            description=description,
            alt_text=alt_text,
            board_name=board_name,
            link=link,
            image_url=image_url,
            image_b64=image_b64,
            asin=asin,
            topic=topic,
            pin_type=pin_type,
        )
        return JsonResponse({
            "success": bool(res.get("success")),
            "pin_url": res.get("pin_url", ""),
            "error": res.get("error", ""),
        })
    except Exception as exc:
        return JsonResponse({"error": f"Publish failed: {str(exc)[:180]}"}, status=500)


@csrf_exempt
@mobile_auth_required
@require_http_methods(["POST"])
def mobile_schedule_pin(request):
    data = _parse_json(request)
    title = (data.get("title") or "").strip()
    description = (data.get("description") or "").strip()
    alt_text = (data.get("alt_text") or "").strip()
    board_name = (data.get("board_name") or "").strip()
    link = (data.get("link") or "").strip()
    image_url = (data.get("image_url") or "").strip()
    image_b64 = (data.get("image_b64") or "").strip()
    asin = (data.get("asin") or "").strip()
    topic = (data.get("topic") or "").strip()
    pin_type = (data.get("pin_type") or "amazon").strip()
    scheduled_at_raw = (data.get("scheduled_at") or "").strip()

    if not title or not board_name:
        return JsonResponse({"error": "Title and board_name are required"}, status=400)
    if pin_type == "amazon" and not link:
        return JsonResponse({"error": "Affiliate link is required before scheduling"}, status=400)
    if not scheduled_at_raw:
        return JsonResponse({"error": "scheduled_at time is required"}, status=400)

    dt = parse_datetime(scheduled_at_raw)
    if dt is None:
        return JsonResponse({"error": "Invalid scheduled_at datetime format"}, status=400)
    if timezone.is_naive(dt):
        dt = timezone.make_aware(dt, dt_timezone.utc)
    if dt <= timezone.now():
        return JsonResponse({"error": "Please pick a future date and time"}, status=400)

    # Optionally upload base64 image immediately so DB stays small
    if not image_url and image_b64:
        imgbb_key = getattr(settings, "IMGBB_API_KEY", "")
        if imgbb_key:
            try:
                import requests as _req
                resp = _req.post(
                    "https://api.imgbb.com/1/upload",
                    data={"key": imgbb_key, "image": image_b64},
                    timeout=20,
                )
                if resp.status_code == 200:
                    image_url = resp.json()["data"]["url"]
                    image_b64 = ""
            except Exception:
                pass

    pin = ScheduledPin.objects.create(
        user=request.mobile_user,
        asin=asin,
        title=title[:500],
        description=description,
        alt_text=alt_text,
        board_name=board_name[:200],
        affiliate_link=link if pin_type == "amazon" else "",
        image_url=image_url,
        image_b64=image_b64,
        topic=topic[:200],
        pin_type=pin_type if pin_type in ("amazon", "ai") else "amazon",
        scheduled_at=dt,
        status="scheduled",
    )

    return JsonResponse({"ok": True, "pin": _serialize_scheduled_pin(pin)})


@csrf_exempt
@mobile_auth_required
@require_http_methods(["GET"])
def mobile_scheduled_pins(request):
    pins = ScheduledPin.objects.filter(user=request.mobile_user).order_by("-created_at")[:100]
    return JsonResponse({"pins": [_serialize_scheduled_pin(p) for p in pins]})


@csrf_exempt
@mobile_auth_required
@require_http_methods(["POST"])
def mobile_cancel_scheduled_pin(request, pin_id):
    pin = ScheduledPin.objects.filter(id=pin_id, user=request.mobile_user).first()
    if not pin:
        return JsonResponse({"error": "Scheduled pin not found"}, status=404)
    if pin.status != "scheduled":
        return JsonResponse({"error": f"Cannot cancel a pin that is already '{pin.status}'"}, status=400)
    pin.status = "cancelled"
    pin.image_b64 = ""
    pin.save(update_fields=["status", "image_b64"])
    return JsonResponse({"ok": True, "pin": _serialize_scheduled_pin(pin)})


@csrf_exempt
@mobile_auth_required
@require_http_methods(["POST"])
def mobile_update_scheduled_pin(request, pin_id):
    pin = ScheduledPin.objects.filter(id=pin_id, user=request.mobile_user).first()
    if not pin:
        return JsonResponse({"error": "Scheduled pin not found"}, status=404)
    if pin.status != "scheduled":
        return JsonResponse({"error": f"Cannot edit a pin that is already '{pin.status}'"}, status=400)

    data = _parse_json(request)
    if "title" in data:
        t = str(data["title"]).strip()
        if not t:
            return JsonResponse({"error": "Title cannot be empty"}, status=400)
        pin.title = t[:500]
    if "description" in data:
        pin.description = str(data["description"]).strip()
    if "board_name" in data:
        b = str(data["board_name"]).strip()
        if not b:
            return JsonResponse({"error": "Board cannot be empty"}, status=400)
        pin.board_name = b[:200]
    if "affiliate_link" in data:
        link = str(data["affiliate_link"]).strip()
        if pin.pin_type == "amazon" and not link:
            return JsonResponse({"error": "Affiliate link cannot be empty for Amazon pins"}, status=400)
        pin.affiliate_link = link
    if "scheduled_at" in data and data["scheduled_at"]:
        dt = parse_datetime(str(data["scheduled_at"]).strip())
        if dt is None:
            return JsonResponse({"error": "Invalid scheduled_at datetime format"}, status=400)
        if timezone.is_naive(dt):
            dt = timezone.make_aware(dt, dt_timezone.utc)
        if dt <= timezone.now():
            return JsonResponse({"error": "Please pick a future date and time"}, status=400)
        pin.scheduled_at = dt

    pin.save()
    return JsonResponse({"ok": True, "pin": _serialize_scheduled_pin(pin)})


@csrf_exempt
@mobile_auth_required
@require_http_methods(["GET"])
def mobile_notifications(request):
    show_all = request.GET.get("all") == "1"
    qs = AppNotification.objects.filter(user=request.mobile_user)
    if not show_all:
        qs = qs.filter(is_read=False)
    items = [
        {
            "id": n.id,
            "title": n.title,
            "body": n.body,
            "pin_url": n.pin_url,
            "notif_type": n.notif_type,
            "is_read": n.is_read,
            "created_at": n.created_at.isoformat(),
        }
        for n in qs.order_by("-created_at")[:50]
    ]
    return JsonResponse({"notifications": items})


@csrf_exempt
@mobile_auth_required
@require_http_methods(["POST"])
def mobile_mark_notifications_read(request):
    data = _parse_json(request)
    ids = data.get("ids")
    qs = AppNotification.objects.filter(user=request.mobile_user, is_read=False)
    if isinstance(ids, list) and ids:
        qs = qs.filter(id__in=ids)
    updated = qs.update(is_read=True)
    return JsonResponse({"ok": True, "updated": updated})
