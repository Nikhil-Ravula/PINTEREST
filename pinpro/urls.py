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

    # ── Telegram ───────────────────────────────────────────────────
    path("telegram/webhook/", telegram_webhook_view, name="telegram_webhook"),
    path("telegram/trigger-reminder/", trigger_reminder_view, name="trigger_reminder"),

    # ── Public ─────────────────────────────────────────────────────
    path("privacy/", privacy, name="privacy"),
]
