import asyncio
import base64
import json
import logging
import os
import threading
import time
import urllib.parse

import requests
from django.conf import settings
from django.contrib import messages
from django.contrib.auth import authenticate, login, logout
from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import User
from django.db import close_old_connections
from django.http import HttpResponse, HttpResponseBadRequest, HttpResponseForbidden, JsonResponse
from django.shortcuts import render, redirect, get_object_or_404
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods

from telegram import Update

from pinapp.bot.runner import build_bot_application
from pinapp.models import UserProfile, SentProduct, PendingPin, PublishedPin

logger = logging.getLogger(__name__)


# ── Helpers ────────────────────────────────────────────────────────────────────

def get_or_create_profile(user):
    profile, _ = UserProfile.objects.get_or_create(user=user)
    return profile


# ── Auth ───────────────────────────────────────────────────────────────────────

def register_view(request):
    if request.user.is_authenticated:
        return redirect("dashboard")
    if request.method == "POST":
        username = request.POST.get("username", "").strip()
        email = request.POST.get("email", "").strip()
        password = request.POST.get("password", "")
        password2 = request.POST.get("password2", "")
        if not username or not password:
            messages.error(request, "Username and password are required.")
        elif password != password2:
            messages.error(request, "Passwords do not match.")
        elif User.objects.filter(username=username).exists():
            messages.error(request, "Username already taken.")
        else:
            user = User.objects.create_user(username=username, email=email, password=password)
            get_or_create_profile(user)
            login(request, user)
            messages.success(request, f"Welcome, {username}! Let's set up your account.")
            return redirect("setup_wizard")
    return render(request, "pinapp/auth/register.html")


def login_view(request):
    if request.user.is_authenticated:
        return redirect("dashboard")
    if request.method == "POST":
        username = request.POST.get("username", "").strip()
        password = request.POST.get("password", "")
        user = authenticate(request, username=username, password=password)
        if user:
            login(request, user)
            return redirect(request.GET.get("next", "dashboard"))
        messages.error(request, "Invalid username or password.")
    return render(request, "pinapp/auth/login.html")


def logout_view(request):
    logout(request)
    return redirect("login")


# ── Setup Wizard ───────────────────────────────────────────────────────────────

@login_required
def setup_wizard(request):
    """Multi-step setup: enter API keys → test them → done."""
    profile = get_or_create_profile(request.user)
    if request.method == "POST":
        profile.telegram_chat_id = request.POST.get("telegram_chat_id", "").strip()
        profile.gemini_api_key = request.POST.get("gemini_api_key", "").strip()
        profile.gemini_model = request.POST.get("gemini_model", "gemini-2.5-flash").strip()
        profile.hf_api_key = request.POST.get("hf_api_key", "").strip()
        profile.hf_api_key = request.POST.get("hf_api_key", "").strip()
        profile.scraper_api_key = request.POST.get("scraper_api_key", "").strip()
        profile.pinterest_app_id = request.POST.get("pinterest_app_id", "").strip()
        profile.pinterest_app_secret = request.POST.get("pinterest_app_secret", "").strip()
        profile.pinterest_access_token = request.POST.get("pinterest_access_token", "").strip()
        profile.amazon_region = request.POST.get("amazon_region", "IN").strip()
        profile.reminder_interval_minutes = int(request.POST.get("reminder_interval_minutes", 30))
        profile.save()
        messages.success(request, "Settings saved! Now test your API connections.")
        return redirect("test_apis")
    return render(request, "pinapp/setup/wizard.html", {"profile": profile})


@login_required
@require_http_methods(["POST"])
def test_single_key(request):
    """
    AJAX endpoint — test one API key on the fly.
    POST body (JSON): { "api_type": "gemini"|"pinterest"|"telegram"|"scraper", "value": "..." }
    Returns: { "status": "ok"|"error"|"missing", "message": "..." }
    """
    try:
        data = json.loads(request.body)
    except (json.JSONDecodeError, ValueError):
        return JsonResponse({"status": "error", "message": "Invalid JSON"}, status=400)

    api_type = data.get("api_type", "")
    value = (data.get("value") or "").strip()

    if not value:
        return JsonResponse({"status": "missing", "message": "⚠️ No value provided"})

    # ── Gemini ─────────────────────────────────────────────────────────────────
    if api_type == "gemini":
        model = (data.get("model") or "gemini-2.5-flash").strip()
        try:
            from google import genai as _genai
            client = _genai.Client(api_key=value)
            try:
                client.models.generate_content(model=model, contents="Say OK")
                return JsonResponse({"status": "ok", "message": f"✅ Gemini key valid! Model '{model}' works."})
            except Exception as model_err:
                err_str = str(model_err)
                if "API_KEY_INVALID" in err_str or "invalid" in err_str.lower() and "model" not in err_str.lower():
                    return JsonResponse({"status": "error", "message": "❌ Invalid API key — check you copied it correctly from AI Studio"})
                if "quota" in err_str.lower():
                    return JsonResponse({"status": "error", "message": "⚠️ Key is valid but quota exceeded"})

                # Model not found/supported — list available models for this key
                available = []
                try:
                    for m in client.models.list():
                        name = getattr(m, "name", "") or ""
                        short = name.replace("models/", "")
                        methods = getattr(m, "supported_generation_methods", None) or []
                        if "gemini" in short.lower() and (not methods or "generateContent" in methods):
                            available.append(short)
                except Exception:
                    pass

                # Pick best working model
                preferred = ["gemini-2.5-flash", "gemini-2.0-flash", "gemini-2.0-flash-lite", "gemini-1.5-flash", "gemini-1.5-pro"]
                best = next((p for p in preferred if p in available), available[0] if available else "")
                if best:
                    preview = ", ".join(available[:5])
                    return JsonResponse({
                        "status": "ok",
                        "suggested_model": best,
                        "message": f"✅ Key valid! Switched to '{best}' (available: {preview})",
                    })
                return JsonResponse({"status": "error", "message": f"⚠️ Key valid, but '{model}' failed: {err_str[:120]}"})
        except Exception as e:
            return JsonResponse({"status": "error", "message": f"❌ Gemini error: {str(e)[:160]}"})

    # ── Hugging Face ────────────────────────────────────────────────────────────
    elif api_type == "hf":
        try:
            resp = requests.get(
                "https://huggingface.co/api/whoami-v2",
                headers={"Authorization": f"Bearer {value}"},
                timeout=10,
            )
            if resp.status_code == 200:
                name = resp.json().get("name", "user")
                return JsonResponse({"status": "ok", "message": f"✅ Hugging Face connected as @{name}"})
            return JsonResponse({"status": "error", "message": "❌ Invalid Hugging Face token"})
        except Exception:
            return JsonResponse({"status": "error", "message": "❌ Could not reach Hugging Face right now. Please try again."})

    # ── Pinterest Access Token ──────────────────────────────────────────────────
    elif api_type == "pinterest_token":
        try:
            resp = requests.get(
                "https://api.pinterest.com/v5/user_account",
                headers={"Authorization": f"Bearer {value}"},
                timeout=10,
            )
            if resp.status_code == 200:
                username = resp.json().get("username", "unknown")
                return JsonResponse({"status": "ok", "message": f"✅ Connected as @{username}"})
            elif resp.status_code == 401:
                return JsonResponse({"status": "error", "message": "❌ Token expired or invalid — click 'Connect Pinterest' to get a fresh one"})
            else:
                return JsonResponse({"status": "error", "message": f"❌ Pinterest error: HTTP {resp.status_code}"})
        except Exception:
            return JsonResponse({"status": "error", "message": "❌ Could not connect to Pinterest right now. Please try again."})

    # ── Scraper API ─────────────────────────────────────────────────────────────
    elif api_type == "scraper":
        try:
            resp = requests.get(
                f"http://api.scraperapi.com/account?api_key={value}",
                timeout=10,
            )
            if resp.status_code == 200:
                d = resp.json()
                used = d.get("requestCount", "?")
                limit = d.get("requestLimit", "?")
                plan = d.get("plan", "")
                return JsonResponse({"status": "ok", "message": f"✅ Scraper API valid! Plan: {plan or 'Free'} · {used}/{limit} requests used"})
            else:
                return JsonResponse({"status": "error", "message": "❌ Invalid Scraper API key"})
        except Exception:
            return JsonResponse({"status": "error", "message": "❌ Could not connect to Pinterest right now. Please try again."})

    # ── Telegram Chat ID ────────────────────────────────────────────────────────
    elif api_type == "telegram_chat":
        bot_token = getattr(settings, "TELEGRAM_BOT_TOKEN", "").strip()
        if not bot_token:
            return JsonResponse({"status": "missing", "message": "⚠️ Bot token not configured on the server"})
        try:
            # Send a test message to that chat_id
            resp = requests.post(
                f"https://api.telegram.org/bot{bot_token}/sendMessage",
                json={"chat_id": value, "text": "✅ PinOrbit connected! Your Telegram Chat ID is confirmed."},
                timeout=10,
            )
            if resp.status_code == 200:
                return JsonResponse({"status": "ok", "message": f"✅ Chat ID valid! A test message was sent to your Telegram."})
            elif resp.status_code == 400:
                return JsonResponse({"status": "error", "message": "❌ Chat ID not found — make sure you've started the bot first (/start)"})
            elif resp.status_code == 403:
                return JsonResponse({"status": "error", "message": "❌ Bot is blocked by this user — unblock the bot in Telegram"})
            else:
                return JsonResponse({"status": "error", "message": f"❌ Telegram error: HTTP {resp.status_code}"})
        except Exception:
            return JsonResponse({"status": "error", "message": "❌ Could not connect to Pinterest right now. Please try again."})

    return JsonResponse({"status": "error", "message": f"Unknown api_type: {api_type}"}, status=400)


@login_required
def test_apis(request):
    """Test all configured APIs and show results."""
    profile = get_or_create_profile(request.user)
    results = {}

    # ── Test Gemini ────────────────────────────────────────────────────
    if profile.gemini_api_key:
        model = profile.gemini_model or "gemini-2.5-flash"
        try:
            from google import genai as _genai
            client = _genai.Client(api_key=profile.gemini_api_key)
            try:
                client.models.generate_content(model=model, contents="Say OK")
                results["gemini"] = {"status": "ok", "message": f"✅ Gemini connected ({model})"}
            except Exception as model_err:
                err_str = str(model_err)
                if "API_KEY_INVALID" in err_str or ("invalid" in err_str.lower() and "model" not in err_str.lower()):
                    results["gemini"] = {"status": "error", "message": "❌ Invalid Gemini API key — please check and re-enter it."}
                elif "quota" in err_str.lower():
                    results["gemini"] = {"status": "error", "message": "⚠️ Gemini API quota exceeded — try again later or check billing."}
                else:
                    # Model unavailable (e.g. 404) — auto-detect a working model and save it
                    available = []
                    try:
                        for m in client.models.list():
                            short = (getattr(m, "name", "") or "").replace("models/", "")
                            methods = getattr(m, "supported_generation_methods", None) or []
                            if "gemini" in short.lower() and (not methods or "generateContent" in methods):
                                available.append(short)
                    except Exception:
                        pass
                    preferred = ["gemini-2.5-flash", "gemini-2.0-flash", "gemini-2.0-flash-lite", "gemini-1.5-flash", "gemini-1.5-pro"]
                    best = next((p for p in preferred if p in available), available[0] if available else "")
                    if best:
                        profile.gemini_model = best
                        profile.save()
                        results["gemini"] = {"status": "ok", "message": f"✅ Gemini connected (auto-switched to {best})"}
                    else:
                        results["gemini"] = {"status": "error", "message": "⚠️ Could not find a supported Gemini model for this API key."}
        except Exception:
            results["gemini"] = {"status": "error", "message": "❌ Could not connect to Gemini AI. Please check your API key."}
    else:
        results["gemini"] = {"status": "missing", "message": "⚠️ No Gemini API key set"}

    # ── Test Pinterest ─────────────────────────────────────────────────
    if profile.pinterest_access_token:
        try:
            resp = requests.get(
                "https://api.pinterest.com/v5/user_account",
                headers={"Authorization": f"Bearer {profile.pinterest_access_token}"},
                timeout=10,
            )
            if resp.status_code == 200:
                data = resp.json()
                username = data.get("username", "unknown")
                results["pinterest"] = {"status": "ok", "message": f"✅ Pinterest connected as @{username}"}
            else:
                results["pinterest"] = {"status": "error", "message": f"❌ Pinterest error: HTTP {resp.status_code}"}
        except Exception:
            results["pinterest"] = {"status": "error", "message": "❌ Could not connect to Pinterest. Please check your token or reconnect."}
    else:
        results["pinterest"] = {"status": "missing", "message": "⚠️ No Pinterest access token set"}

    # ── Test Telegram Bot ──────────────────────────────────────────────
    bot_token = getattr(settings, "TELEGRAM_BOT_TOKEN", "")
    if bot_token and profile.telegram_chat_id:
        try:
            resp = requests.get(
                f"https://api.telegram.org/bot{bot_token}/getMe",
                timeout=10,
            )
            if resp.status_code == 200:
                bot_name = resp.json().get("result", {}).get("username", "bot")
                results["telegram"] = {"status": "ok", "message": f"✅ Telegram bot @{bot_name} is live"}
            else:
                results["telegram"] = {"status": "error", "message": f"❌ Telegram error (HTTP {resp.status_code})"}
        except Exception:
            results["telegram"] = {"status": "error", "message": "❌ Could not reach Telegram API right now. Please try again."}
    else:
        results["telegram"] = {"status": "missing", "message": "⚠️ Telegram Chat ID not set"}

    # ── Test Scraper API ───────────────────────────────────────────────
    if profile.scraper_api_key:
        try:
            resp = requests.get(
                f"http://api.scraperapi.com/account?api_key={profile.scraper_api_key}",
                timeout=10,
            )
            if resp.status_code == 200:
                data = resp.json()
                remaining = data.get("requestCount", "?")
                results["scraper"] = {"status": "ok", "message": f"✅ Scraper API active ({remaining} requests used)"}
            else:
                results["scraper"] = {"status": "error", "message": f"❌ Invalid Scraper API key (HTTP {resp.status_code})"}
        except Exception:
            results["scraper"] = {"status": "error", "message": "❌ Could not reach Scraper API right now. Please try again."}
    else:
        results["scraper"] = {"status": "missing", "message": "⚠️ No Scraper API key (optional — bot will use direct Amazon requests)"}

    # Mark setup complete if at least Gemini + Pinterest are working
    if results.get("gemini", {}).get("status") == "ok" and results.get("pinterest", {}).get("status") == "ok":
        profile.setup_complete = True
        profile.save()

    all_ok = all(r["status"] in ("ok", "missing") for r in results.values())
    return render(request, "pinapp/setup/test_apis.html", {
        "results": results,
        "profile": profile,
        "all_ok": all_ok,
    })


# ── Dashboard ──────────────────────────────────────────────────────────────────

@login_required
def dashboard(request):
    profile = get_or_create_profile(request.user)
    if not profile.setup_complete:
        return redirect("setup_wizard")

    total_pins = PublishedPin.objects.filter(user=request.user).count()
    this_week = PublishedPin.objects.filter(user=request.user).order_by("-published_at")[:7]
    boards_used = PublishedPin.objects.filter(user=request.user).values_list("board_name", flat=True).distinct()
    pending = PendingPin.objects.filter(user=request.user).first()
    recent_pins = PublishedPin.objects.filter(user=request.user).order_by("-published_at")[:5]

    return render(request, "pinapp/dashboard/index.html", {
        "profile": profile,
        "total_pins": total_pins,
        "this_week": list(this_week),
        "boards_used": list(boards_used),
        "pending": pending,
        "recent_pins": recent_pins,
    })


# ── Pin History ────────────────────────────────────────────────────────────────

@login_required
def pin_history(request):
    profile = get_or_create_profile(request.user)
    pins = PublishedPin.objects.filter(user=request.user).order_by("-published_at")
    return render(request, "pinapp/dashboard/history.html", {
        "profile": profile,
        "pins": pins,
        "total": pins.count(),
    })


# ── Settings ───────────────────────────────────────────────────────────────────

@login_required
def settings_view(request):
    profile = get_or_create_profile(request.user)
    if request.method == "POST":
        profile.telegram_chat_id = request.POST.get("telegram_chat_id", "").strip()
        profile.gemini_api_key = request.POST.get("gemini_api_key", "").strip()
        profile.gemini_model = request.POST.get("gemini_model", "gemini-2.5-flash").strip()
        profile.hf_api_key = request.POST.get("hf_api_key", "").strip()
        profile.hf_api_key = request.POST.get("hf_api_key", "").strip()
        profile.scraper_api_key = request.POST.get("scraper_api_key", "").strip()
        profile.pinterest_app_id = request.POST.get("pinterest_app_id", "").strip()
        profile.pinterest_app_secret = request.POST.get("pinterest_app_secret", "").strip()
        profile.amazon_region = request.POST.get("amazon_region", "IN").strip()
        profile.reminder_interval_minutes = int(request.POST.get("reminder_interval_minutes", 30))
        profile.save()
        messages.success(request, "Settings updated successfully!")
        return redirect("settings")
    return render(request, "pinapp/dashboard/settings.html", {"profile": profile})


# ── Pinterest Connect ──────────────────────────────────────────────────────────

@login_required
def pinterest_connect(request):
    profile = get_or_create_profile(request.user)
    client_id = profile.pinterest_app_id or getattr(settings, "PINTEREST_APP_ID", "")
    redirect_uri = getattr(settings, "PINTEREST_REDIRECT_URI",
                           "https://6049.pythonanywhere.com/pinterest/callback/")
    scopes = "boards:read,boards:write,pins:read,pins:write,user_accounts:read"
    params = {
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": scopes,
        "state": f"pinorbit_{request.user.id}",
    }
    url = f"https://www.pinterest.com/oauth/?{urllib.parse.urlencode(params)}"
    return redirect(url)


@login_required
def pinterest_callback(request):
    error = request.GET.get("error")
    if error:
        messages.error(request, f"Pinterest authorization denied: {request.GET.get('error_description', error)}")
        return redirect("settings")

    code = request.GET.get("code")
    state = request.GET.get("state", "")
    if not code:
        messages.error(request, "Missing authorization code from Pinterest.")
        return redirect("settings")

    # Resolve user from state
    try:
        user_id = int(state.replace("pinorbit_", ""))
        user = User.objects.get(id=user_id)
    except (ValueError, User.DoesNotExist):
        user = request.user

    profile = get_or_create_profile(user)
    client_id = profile.pinterest_app_id or getattr(settings, "PINTEREST_APP_ID", "")
    client_secret = profile.pinterest_app_secret or getattr(settings, "PINTEREST_APP_SECRET", "")
    redirect_uri = getattr(settings, "PINTEREST_REDIRECT_URI",
                           "https://6049.pythonanywhere.com/pinterest/callback/")

    if not client_secret:
        messages.error(request, "Pinterest App Secret not set. Go to Settings and add it.")
        return redirect("settings")

    auth_str = f"{client_id}:{client_secret}"
    b64_auth = base64.b64encode(auth_str.encode()).decode()
    try:
        resp = requests.post(
            "https://api.pinterest.com/v5/oauth/token",
            headers={
                "Authorization": f"Basic {b64_auth}",
                "Content-Type": "application/x-www-form-urlencoded",
            },
            data={"grant_type": "authorization_code", "code": code, "redirect_uri": redirect_uri},
            timeout=30,
        )
        if resp.status_code in (200, 201):
            token_data = resp.json()
            profile.pinterest_access_token = token_data.get("access_token", "")
            profile.pinterest_refresh_token = token_data.get("refresh_token", "")
            profile.save()
            messages.success(request, "✅ Pinterest connected successfully!")
            return redirect("settings")
        else:
            messages.error(request, f"Token exchange failed: {resp.text[:200]}")
    except Exception as e:
        messages.error(request, f"Connection error: {e}")
    return redirect("settings")


# ── API Endpoints ──────────────────────────────────────────────────────────────

@login_required
def api_sent_products(request):
    products = SentProduct.objects.filter(user=request.user).order_by("-sent_at")[:50]
    return JsonResponse({
        "total": SentProduct.objects.filter(user=request.user).count(),
        "products": [{
            "asin": p.asin,
            "title": p.title,
            "url": f"https://www.amazon.in/dp/{p.asin}" if p.asin else "",
            "sent_at": p.sent_at.strftime("%d %b %Y, %H:%M") if p.sent_at else "",
        } for p in products],
    })


@csrf_exempt
@login_required
def api_reset(request):
    if request.method == "POST":
        n = SentProduct.objects.filter(user=request.user).count()
        SentProduct.objects.filter(user=request.user).delete()
        return JsonResponse({"cleared": n})
    return JsonResponse({"error": "POST required"}, status=405)


# ── Telegram Webhook ───────────────────────────────────────────────────────────

from collections import deque

_PROCESSED_UPDATES = deque(maxlen=200)


@csrf_exempt
@require_http_methods(["POST"])
def telegram_webhook_view(request):
    secret = getattr(settings, "TELEGRAM_WEBHOOK_SECRET", "")
    if secret:
        incoming = request.headers.get("X-Telegram-Bot-Api-Secret-Token", "")
        if incoming != secret:
            return HttpResponseForbidden("Invalid secret token.")

    try:
        data = json.loads(request.body)
    except (json.JSONDecodeError, ValueError):
        return HttpResponseBadRequest("Invalid JSON.")

    update_id = data.get("update_id")
    if update_id is not None:
        if update_id in _PROCESSED_UPDATES:
            return HttpResponse("OK")
        _PROCESSED_UPDATES.append(update_id)

    close_old_connections()

    async def _async_process():
        from telegram.error import NetworkError
        for attempt in range(3):
            app = None
            try:
                app = build_bot_application()
                await app.initialize()
                update = Update.de_json(data, app.bot)
                await app.process_update(update)
                break
            except NetworkError as exc:
                logger.warning("Telegram NetworkError (attempt %d/3): %s", attempt + 1, exc)
                if attempt < 2:
                    await asyncio.sleep(0.8 * (attempt + 1))
                else:
                    logger.error("Error processing Telegram update after 3 attempts: %s", exc, exc_info=True)
            except Exception as exc:
                logger.error("Error processing Telegram update: %s", exc, exc_info=True)
                break
            finally:
                if app:
                    try:
                        await app.shutdown()
                    except Exception:
                        pass
        close_old_connections()

    asyncio.run(_async_process())
    return HttpResponse("OK")


@login_required
def trigger_reminder_view(request):
    if request.method != "POST":
        return redirect("dashboard")
    profile = get_or_create_profile(request.user)
    token = getattr(settings, "TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = profile.telegram_chat_id or getattr(settings, "TELEGRAM_CHAT_ID", "").strip()
    if not token or not chat_id:
        messages.error(request, "Telegram Bot Token or Chat ID not set. Check your Settings.")
        return redirect("dashboard")

    url = f"https://api.telegram.org/bot{token}/sendMessage"
    payload = {
        "chat_id": chat_id,
        "text": (
            "⏰ <b>Ready for a new Pinterest post?</b>\n\n"
            "Would you like to discover a fresh trending product and create a Pin right now?"
        ),
        "parse_mode": "HTML",
        "reply_markup": {
            "inline_keyboard": [[
                {"text": "✅ Yes, let's post!", "callback_data": "reminder_yes"},
                {"text": "❌ No, not now", "callback_data": "reminder_no"},
            ]]
        },
    }
    last_error = None
    for attempt in range(4):
        try:
            resp = requests.post(url, json=payload, timeout=20)
            if resp.status_code == 200:
                messages.success(request, "⚡ Reminder sent to your Telegram! Open the bot to respond.")
                return redirect("dashboard")
            last_error = f"HTTP {resp.status_code}: {resp.text}"
        except requests.RequestException as exc:
            last_error = str(exc)
            if attempt < 3:
                time.sleep(1.5 * (attempt + 1))

    messages.error(request, f"Failed to send Telegram message: {last_error}")
    return redirect("dashboard")


# ── Legacy public views ────────────────────────────────────────────────────────

def privacy(request):
    return render(request, "pinapp/privacy.html")
