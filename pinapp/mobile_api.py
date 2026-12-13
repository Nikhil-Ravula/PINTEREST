import base64
import io
import json
from functools import wraps

from django.conf import settings
from django.contrib.auth import authenticate
from django.contrib.auth.models import User
from django.core import signing
from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods

from pinapp.models import UserProfile, PublishedPin, PendingPin, SentProduct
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

    from pinapp.management.commands.automate_pins import Command as AutomateCommand
    from pinapp.management.commands.create_pin import Command as CreatePinCommand

    try:
        automate = AutomateCommand()
        automate.stdout = io.StringIO()
        products = automate.find_new_products(topic=topic, count=1)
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
            except Exception:
                pass

    res = publish_pin_to_pinterest(
        title=title,
        description=description,
        link=link,
        image_url=image_url,
        alt_text=alt_text,
        board_name=board_name,
    )

    if asin:
        SentProduct.objects.get_or_create(
            user=request.mobile_user,
            asin=asin,
            defaults={"title": title[:500], "url": link, "topic": topic[:200]},
        )

    PublishedPin.objects.create(
        user=request.mobile_user,
        asin=asin,
        title=title[:500],
        description=description,
        alt_text=alt_text,
        board_name=board_name[:200],
        affiliate_link=link if pin_type == "amazon" else "",
        image_url=image_url,
        pin_url=res.get("pin_url", ""),
        topic=topic[:200],
        pin_type=pin_type if pin_type in ("amazon", "ai") else "amazon",
    )

    return JsonResponse({
        "success": bool(res.get("success")),
        "pin_url": res.get("pin_url", ""),
        "error": res.get("error", ""),
    })
