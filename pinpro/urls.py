from django.contrib import admin
from django.urls import path
from pinapp.views import (
    # Auth
    register_view, login_view, logout_view,
    # Setup
    setup_wizard, test_apis, test_single_key,
    # Dashboard
    dashboard, pin_history, settings_view,
    # Pinterest
    pinterest_connect, pinterest_callback,
    # API
    api_sent_products, api_reset,
    # Webhook
    telegram_webhook_view, trigger_reminder_view,
    # Public
    privacy,
)
from pinapp.mobile_api import (
    mobile_login, mobile_register, mobile_dashboard, mobile_settings,
    mobile_boards, mobile_search_product, mobile_generate_ai_pin, mobile_publish_pin,
    mobile_schedule_pin, mobile_scheduled_pins, mobile_cancel_scheduled_pin,
    mobile_update_scheduled_pin,
    mobile_notifications, mobile_mark_notifications_read,
)

urlpatterns = [
    path("admin/", admin.site.urls),

    # ── Auth ───────────────────────────────────────────────────────
    path("register/", register_view, name="register"),
    path("login/", login_view, name="login"),
    path("logout/", logout_view, name="logout"),

    # ── Setup ──────────────────────────────────────────────────────
    path("setup/", setup_wizard, name="setup_wizard"),
    path("setup/test/", test_apis, name="test_apis"),
    path("setup/test-key/", test_single_key, name="test_single_key"),

    # ── Dashboard ──────────────────────────────────────────────────
    path("", dashboard, name="dashboard"),
    path("history/", pin_history, name="pin_history"),
    path("settings/", settings_view, name="settings"),

    # ── Pinterest OAuth ────────────────────────────────────────────
    path("pinterest/connect/", pinterest_connect, name="pinterest_connect"),
    path("pinterest/callback/", pinterest_callback, name="pinterest_callback"),

    # ── API ────────────────────────────────────────────────────────
    path("api/sent-products/", api_sent_products, name="api_sent_products"),
    path("api/reset/", api_reset, name="api_reset"),

    # ── Mobile App API ─────────────────────────────────────────────
    path("api/mobile/login/", mobile_login, name="mobile_login"),
    path("api/mobile/register/", mobile_register, name="mobile_register"),
    path("api/mobile/dashboard/", mobile_dashboard, name="mobile_dashboard"),
    path("api/mobile/settings/", mobile_settings, name="mobile_settings"),
    path("api/mobile/boards/", mobile_boards, name="mobile_boards"),
    path("api/mobile/search-product/", mobile_search_product, name="mobile_search_product"),
    path("api/mobile/generate-ai-pin/", mobile_generate_ai_pin, name="mobile_generate_ai_pin"),
    path("api/mobile/publish-pin/", mobile_publish_pin, name="mobile_publish_pin"),
    path("api/mobile/schedule-pin/", mobile_schedule_pin, name="mobile_schedule_pin"),
    path("api/mobile/scheduled-pins/", mobile_scheduled_pins, name="mobile_scheduled_pins"),
    path("api/mobile/scheduled-pins/<int:pin_id>/cancel/", mobile_cancel_scheduled_pin, name="mobile_cancel_scheduled_pin"),
    path("api/mobile/scheduled-pins/<int:pin_id>/update/", mobile_update_scheduled_pin, name="mobile_update_scheduled_pin"),
    path("api/mobile/notifications/", mobile_notifications, name="mobile_notifications"),
    path("api/mobile/notifications/mark-read/", mobile_mark_notifications_read, name="mobile_mark_notifications_read"),

    # ── Telegram ───────────────────────────────────────────────────
    path("telegram/webhook/", telegram_webhook_view, name="telegram_webhook"),
    path("telegram/trigger-reminder/", trigger_reminder_view, name="trigger_reminder"),

    # ── Public ─────────────────────────────────────────────────────
    path("privacy/", privacy, name="privacy"),
]
