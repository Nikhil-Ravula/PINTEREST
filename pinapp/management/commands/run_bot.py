"""
Telegram bot for Pinterest affiliate pin creation.

Usage:
    python manage.py run_bot

Bot commands (send these in Telegram):
    /start   - Show welcome message and available commands
    /new     - Start a new pin creation flow (ask for topic)
    /cancel  - Cancel the current pending product / flow
    /stats   - Show how many products have been sent
    /reset   - Clear sent product history (allows re-sending)
    /remind  - Trigger the interactive posting check-in
    /help    - Show all commands

New flow:
    1. /new  → bot asks: "What topic do you want to pin?"
    2. User types a topic (e.g. "smartwatch", "laptop stand", "home decor")
    3. Bot asks: "With link or Without link?"
       - WITH LINK  → Searches Amazon for a product → shows photo → board selection
                    → user pastes affiliate link → publishes pin
       - WITHOUT LINK → Bot asks: "Describe what this [topic] should have"
                       → User describes features/style
                       → Gemini AI generates an image + SEO copy
                       → Bot shows the image → board selection → publishes pin
"""

import asyncio
import base64
import io
import logging
import re
import time

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.constants import ParseMode
from telegram.ext import (
    Application, CommandHandler, MessageHandler,
    CallbackQueryHandler, ContextTypes, filters
)

from pinapp.models import SentProduct, PendingPin, PublishedPin, BotFlowState
from pinapp.pinterest import publish_pin_to_pinterest, get_configured_boards
from .automate_pins import Command as AutomateCommand, AMAZON_DOMAINS
from .create_pin import Command as CreatePinCommand

logger = logging.getLogger(__name__)


# ======================================================================
# Custom search topics organized by category
# ======================================================================

CATEGORIES = {
    "phones": {
        "label": "Phones",
        "topics": [
            "best smartphones under 20000",
            "latest 5G smartphones",
            "best camera phone",
            "samsung galaxy phone",
            "oneplus latest phone",
            "redmi note latest",
            "realme narzo phone",
            "best gaming phone",
            "foldable smartphone",
            "phone with best battery life",
            "slim lightweight smartphone",
            "iphone latest model",
        ],
    },
    "laptops": {
        "label": "Laptops",
        "topics": [
            "best laptop under 50000",
            "gaming laptop",
            "ultrabook thin laptop",
            "macbook air laptop",
            "hp pavilion laptop",
            "lenovo ideapad laptop",
            "asus vivobook laptop",
            "2 in 1 convertible laptop",
            "best laptop for students",
            "laptop for video editing",
        ],
    },
    "phoneacc": {
        "label": "Phone Accessories",
        "topics": [
            "phone case aesthetic",
            "wireless earbuds bluetooth",
            "fast charging cable usb c",
            "phone holder car mount",
            "tempered glass screen protector",
            "portable power bank 20000mah",
            "phone ring grip holder",
            "wireless charging pad",
            "phone camera lens kit",
            "phone stand desk adjustable",
            "magsafe accessories",
            "airpods pro case cover",
        ],
    },
    "laptopacc": {
        "label": "Laptop Accessories",
        "topics": [
            "laptop stand adjustable",
            "laptop bag backpack",
            "wireless mouse ergonomic",
            "mechanical keyboard compact",
            "laptop cooling pad",
            "usb c hub multiport adapter",
            "monitor riser desk organizer",
            "laptop sleeve protective",
            "external hard drive portable",
            "webcam 1080p hd",
            "laptop desk for bed",
            "bluetooth keyboard and mouse combo",
        ],
    },
    "homedecor": {
        "label": "Home Decor",
        "topics": [
            "aesthetic room decor",
            "wall art canvas painting",
            "led strip lights room",
            "table lamp bedside modern",
            "photo frame wall collage",
            "indoor plants artificial",
            "wall mirror decorative",
            "throw pillow covers aesthetic",
            "fairy lights for room",
            "floating shelves wall mounted",
            "scented candle gift set",
            "desk organizer aesthetic",
            "wall clock modern design",
            "curtains for living room",
            "rug carpet living room",
            "vase flower decorative",
            "wall stickers for bedroom",
            "neon sign room decor",
            "bookshelf organizer modern",
            "cozy throw blanket",
        ],
    },
}

# Short aliases so users can type less
CATEGORY_ALIASES = {
    "phone": "phones",
    "laptop": "laptops",
    "phoneaccessories": "phoneacc",
    "phone accessories": "phoneacc",
    "phone acc": "phoneacc",
    "laptopaccessories": "laptopacc",
    "laptop accessories": "laptopacc",
    "laptop acc": "laptopacc",
    "home decor": "homedecor",
    "home": "homedecor",
    "decor": "homedecor",
    "electronics": "phones",
}


def _resolve_category(name):
    """Resolve a category name or alias. Returns key or None."""
    key = name.lower().strip()
    if key in CATEGORIES:
        return key
    return CATEGORY_ALIASES.get(key)


# ======================================================================
# Per-chat conversation state  (key = chat_id string)
# Each entry is a dict with keys: step, topic, pin_type
#   step values: "awaiting_topic" | "awaiting_pin_type" | "awaiting_description"
#                "awaiting_board" | "awaiting_link"
# ======================================================================
class _DBFlowDict:
    """DB-backed dict for USER_FLOW so all WSGI workers share the same conversation state."""

    @staticmethod
    def _run_sync(fn):
        try:
            asyncio.get_running_loop()
            import concurrent.futures
            with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
                return pool.submit(fn).result()
        except RuntimeError:
            return fn()

    def get(self, chat_id, default=None):
        def _op():
            obj = BotFlowState.objects.filter(chat_id=str(chat_id)).first()
            return obj.state if obj else (default if default is not None else {})
        return self._run_sync(_op)

    def __getitem__(self, chat_id):
        return self.get(chat_id, {})

    def __setitem__(self, chat_id, value):
        def _op():
            BotFlowState.objects.update_or_create(
                chat_id=str(chat_id),
                defaults={"state": value},
            )
        self._run_sync(_op)

    def pop(self, chat_id, default=None):
        def _op():
            obj = BotFlowState.objects.filter(chat_id=str(chat_id)).first()
            if not obj:
                return default
            state = obj.state
            obj.delete()
            return state
        return self._run_sync(_op)


USER_FLOW = _DBFlowDict()


def find_new_products(count, category=None, free_topic=None, region=None):
    """
    Search Amazon using curated topics (or a free-text topic) and return
    products whose ASINs have never been sent before.
    """
    import random

    automate = AutomateCommand()
    automate.stdout = io.StringIO()

    sent_asins = set(SentProduct.objects.values_list("asin", flat=True))
    resolved_region = (region or getattr(settings, "AMAZON_REGION", "IN") or "IN").upper()
    domain = AMAZON_DOMAINS.get(resolved_region, "www.amazon.in")

    # If a free topic is given, use it directly as the search query
    if free_topic:
        topics = [free_topic, f"best {free_topic}", f"{free_topic} amazon"]
    elif category and category in CATEGORIES:
        topics = list(CATEGORIES[category]["topics"])
    else:
        chosen_cat = random.choice(list(CATEGORIES.keys()))
        topics = list(CATEGORIES[chosen_cat]["topics"])

    random.shuffle(topics)
    topics = topics[:3]

    new_products = []
    seen_asins = set(sent_asins)  # Also track within this batch

    # Fetch enough to have room after filtering out duplicates
    per_topic_limit = min(count + len(sent_asins) + 5, 20)

    for topic in topics:
        if len(new_products) >= count:
            break

        try:
            products = automate.search_amazon(topic, per_topic_limit, domain)
        except CommandError:
            continue

        for product in products:
            if len(new_products) >= count:
                break

            asin = CreatePinCommand.extract_asin(product["url"])

            # Skip if already sent or already picked in this batch
            if asin and asin in seen_asins:
                continue

            if asin:
                seen_asins.add(asin)

            product["topic"] = topic
            new_products.append(product)

    return new_products


# ======================================================================
# Bot command handlers
# ======================================================================

async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle /start — show welcome message."""
    total_sent = await asyncio.to_thread(SentProduct.objects.count)

    await update.message.reply_text(
        f"🪐 <b>Pin Orbit | Pinterest AI Pin Bot</b>\n\n"
        f"<b>How it works:</b>\n"
        f"1️⃣ Send <code>/new</code> — bot asks: <i>What topic do you want to pin?</i>\n"
        f"2️⃣ Type your topic (e.g. <code>smartwatch</code>, <code>home decor</code>)\n"
        f"3️⃣ Choose: 🔗 <b>With Link</b> or ✨ <b>Without Link (AI Image)</b>\n\n"
        f"<b>🔗 With Link flow:</b>\n"
        f"  → Bot searches Amazon India for your topic\n"
        f"  → Shows product photo + board selection\n"
        f"  → You paste your affiliate link → Pin published! ✅\n\n"
        f"<b>✨ Without Link flow:</b>\n"
        f"  → Bot asks: <i>Describe what this [topic] should have</i>\n"
        f"  → Gemini AI generates a custom image + SEO copy\n"
        f"  → Choose board → Pin published! ✅\n\n"
        f"<b>Commands:</b>\n"
        f"/new — Start a new pin\n"
        f"/cancel — Cancel current pin / flow\n"
        f"/stats — Products posted so far\n"
        f"/reset — Clear posting history\n"
        f"/remind — Posting reminder check-in\n\n"
        f"Total unique products posted: <b>{total_sent}</b>",
        parse_mode=ParseMode.HTML,
    )


async def cmd_stats(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle /stats — show sent product statistics."""
    total = await asyncio.to_thread(SentProduct.objects.count)

    def _get_recent():
        return list(
            SentProduct.objects.order_by("-sent_at")[:5]
            .values_list("title", flat=True)
        )

    recent = await asyncio.to_thread(_get_recent)

    text = f"<b>Stats</b>\nTotal products sent: <b>{total}</b>\n"
    if recent:
        text += "\nRecent products:\n"
        for title in recent:
            short = title[:60] + ("..." if len(title) > 60 else "")
            text += f"- {short}\n"

    await update.message.reply_text(text, parse_mode=ParseMode.HTML)


async def cmd_reset(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle /reset — clear sent product history."""
    def _do_reset():
        n = SentProduct.objects.count()
        SentProduct.objects.all().delete()
        return n

    count = await asyncio.to_thread(_do_reset)
    await update.message.reply_text(
        f"Cleared <b>{count}</b> sent product records.\n"
        f"All products can now be sent again.",
        parse_mode=ParseMode.HTML,
    )


ACTIVE_SEARCHES = {}

# Stores AI-generated image bytes keyed by chat_id
GENERATED_IMAGES: dict[str, bytes | None] = {}


async def execute_product_search(chat_id, reply_text, reply_photo, category=None, cat_label="random", free_topic=None):
    """
    Execute product search, generate SEO copy, and present board selection.
    If free_topic is set, it is used as the Amazon search query directly.
    """
    now = time.time()
    last_search = ACTIVE_SEARCHES.get(chat_id)
    if last_search and (now - last_search) < 45:
        await reply_text(
            "⏳ <b>A product search is already running!</b>\n"
            "Please wait a few seconds for your product to arrive before requesting another.",
            parse_mode=ParseMode.HTML,
        )
        return

    # Build the display label for the status message
    search_label = free_topic if free_topic else cat_label
    ACTIVE_SEARCHES[chat_id] = now
    status_msg = await reply_text(
        f"🔍 Searching Amazon India for: <b>{CreatePinCommand._escape_html(search_label)}</b>...\nThis may take 10–20 seconds.",
        parse_mode=ParseMode.HTML,
    )

    try:
        try:
            products = await asyncio.wait_for(
                asyncio.to_thread(find_new_products, 1, category, free_topic),
                timeout=35.0,
            )
        except asyncio.TimeoutError:
            logger.warning(f"Amazon product search timed out after 35s for chat {chat_id}")
            await status_msg.edit_text(
                f"⚠️ Search for <b>{CreatePinCommand._escape_html(search_label)}</b> took too long.\n\n"
                f"Amazon India may be busy. Please try again or use /new to pick a different topic!",
                parse_mode=ParseMode.HTML,
            )
            return
        except Exception as exc:
            logger.error(f"Error finding products: {exc}", exc_info=True)
            await status_msg.edit_text(f"Error finding products: {exc}")
            return

        if not products:
            await status_msg.edit_text(
                f"Couldn't find any fresh {cat_label} products right now.\n"
                "Amazon may be rate-limiting. Try selecting a specific category like <b>Home Decor</b> or send /new again."
            )
            return

        product = products[0]
        try:
            await status_msg.edit_text("✨ Product found! Preparing Pinterest SEO copy...")
        except Exception:
            pass

        create_pin = CreatePinCommand()
        create_pin.stdout = io.StringIO()

        try:
            copy = await asyncio.to_thread(create_pin.generate_copy, product)
        except Exception as exc:
            logger.error(f"Copy generation failed: {exc}", exc_info=True)
            await status_msg.edit_text(f"Failed to generate copy: {exc}")
            return

        asin = CreatePinCommand.extract_asin(product["url"]) or ""

        # Save to PendingPin (replace any previous pending pin for this chat)
        def _save_pending():
            PendingPin.objects.filter(chat_id=chat_id).delete()
            return PendingPin.objects.create(
                chat_id=chat_id,
                asin=asin,
                title=product["title"][:500],
                original_url=product["url"],
                image_url=product["image_url"],
                topic=product.get("topic", "")[:200],
                pin_title=copy["title"],
                pin_description=copy["description"],
                pin_alt_text=copy["alt_text"],
                board_name=copy["board_name"],
            )

        await asyncio.to_thread(_save_pending)

        boards = get_configured_boards()
        board_menu_text, markup = build_board_menu(boards, copy["board_name"])

        display_title = CreatePinCommand.clean_title(product["title"], max_chars=90)
        escaped_title = CreatePinCommand._escape_html(display_title)
        escaped_url = CreatePinCommand._escape_html(product["url"])

        # 1. Send the product photo first
        photo_caption = f"🎯 <b>Product Found for Pin!</b>\n\n📦 <b>{escaped_title}</b>"
        try:
            await reply_photo(
                photo=product["image_url"],
                caption=photo_caption,
                parse_mode=ParseMode.HTML,
            )
        except Exception as exc:
            logger.warning(f"Could not send photo directly ({exc})")

        # 2. Send Amazon Link & Board Selection Menu as a new message directly below the photo
        menu_text = (
            f"🔗 <b>Amazon Link:</b>\n"
            f"{escaped_url}\n\n"
            f"{board_menu_text}\n\n"
            f"👉 <b>Tap a button below or reply with a number (1–{len(boards)} or 0)</b>,\n"
            f"or directly paste your <b>Affiliate Link</b> (e.g. <code>https://amzn.to/...</code>)!\n\n"
            f"<i>(Send /cancel to skip this product)</i>"
        )

        try:
            await reply_text(
                menu_text,
                parse_mode=ParseMode.HTML,
                reply_markup=markup,
                disable_web_page_preview=True,
            )
        except Exception as exc:
            logger.error(f"Error sending board menu: {exc}", exc_info=True)
            await reply_text(
                f"🔗 Amazon Link:\n{product['url']}\n\n{board_menu_text}\n\n👉 Reply with board number or your affiliate link!",
                reply_markup=markup,
            )

        # 3. Clean up the initial search status message
        try:
            await status_msg.delete()
        except Exception:
            pass

    finally:
        ACTIVE_SEARCHES.pop(chat_id, None)


async def cmd_new(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle /new — start the new pin creation flow by asking the user for a topic."""
    chat_id = str(update.effective_chat.id)

    # Clear any stale state
    USER_FLOW.pop(chat_id, None)
    ACTIVE_SEARCHES.pop(chat_id, None)

    # Cancel any existing pending pin silently
    def _clear_pending():
        PendingPin.objects.filter(chat_id=chat_id).delete()
    await asyncio.to_thread(_clear_pending)

    USER_FLOW[chat_id] = {"step": "awaiting_topic"}

    await update.message.reply_text(
        "🪐 <b>Pin Orbit — New Pin</b>\n\n"
        "🔎 <b>What topic do you want to create a pin for?</b>\n\n"
        "Just type freely — examples:\n"
        "  • <code>smartwatch</code>\n"
        "  • <code>laptop stand</code>\n"
        "  • <code>home decor</code>\n"
        "  • <code>wireless earbuds</code>\n"
        "  • <code>phone case aesthetic</code>\n\n"
        "<i>(Send /cancel at any time to stop)</i>",
        parse_mode=ParseMode.HTML,
    )


def build_reminder_menu():
    """Build the 'Ready for post?' interactive check-in with Yes/No buttons."""
    text = (
        "⏰ <b>Ready for a new Pinterest post?</b>\n\n"
        "Would you like to discover a fresh trending product and create a Pin right now?"
    )
    keyboard = [
        [
            InlineKeyboardButton("✅ Yes, let's post!", callback_data="reminder_yes"),
            InlineKeyboardButton("❌ No, not now", callback_data="reminder_no"),
        ]
    ]
    return text, InlineKeyboardMarkup(keyboard)


def build_pin_type_menu(topic: str):
    """Ask user: 'With link' (Amazon search) or 'Without link' (AI image generation)."""
    escaped = CreatePinCommand._escape_html(topic)
    text = (
        f"🎯 <b>Topic:</b> {escaped}\n\n"
        "How do you want to create this pin?\n\n"
        "🔗 <b>With Link</b> — I'll search Amazon India for a real product, "
        "you paste your affiliate link, and we publish the pin.\n\n"
        "✨ <b>Without Link</b> — Describe what you want, Gemini AI will "
        "<b>generate a custom image</b> + write all the copy, and we publish the pin."
    )
    keyboard = [[
        InlineKeyboardButton("🔗 With Link (Amazon)", callback_data="pin_type_link"),
        InlineKeyboardButton("✨ Without Link (AI Image)", callback_data="pin_type_nolink"),
    ]]
    return text, InlineKeyboardMarkup(keyboard)


async def cmd_remind(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle /remind — trigger the interactive 'Ready to post?' check-in."""
    text, markup = build_reminder_menu()
    await update.message.reply_text(
        text,
        parse_mode=ParseMode.HTML,
        reply_markup=markup,
    )


# ======================================================================
# Gemini AI image generation (Imagen) for "Without Link" flow
# ======================================================================

def generate_image_prompt_with_gemini(topic: str, description: str) -> str:
    """
    Use Gemini text model to convert a topic + user description/question
    into a clean, vivid visual prompt for image generation models.
    Falls back to a template prompt if Gemini fails.
    """
    fallback = (
        f"A beautiful, high-quality Pinterest product photo of {topic}. "
        f"Key features and style: {description}. "
        "Professional studio lighting, clean minimal background, sharp focus, "
        "lifestyle product photography, no text overlays."
    )
    try:
        from google import genai as _genai
        api_key = getattr(settings, "GEMINI_API_KEY", "")
        if not api_key:
            return fallback

        model = getattr(settings, "GEMINI_MODEL", "gemini-2.5-flash") or "gemini-2.5-flash"
        client = _genai.Client(api_key=api_key)
        system_prompt = (
            f"Convert the following Pinterest pin topic and user notes into a single, "
            f"vivid, visual image-generation prompt (max 60 words). "
            f"Describe only what should be visible in a high-end product photograph "
            f"(materials, colors, lighting, angle, background). "
            f"Do NOT include questions, instructions, hashtags, or text overlays.\n\n"
            f"Topic: {topic}\n"
            f"User notes: {description}\n\n"
            f"Return ONLY the image prompt."
        )
        resp = client.models.generate_content(model=model, contents=system_prompt)
        prompt_text = (getattr(resp, "text", "") or "").strip().strip('"')
        if prompt_text:
            logger.info("Gemini generated image prompt: %s", prompt_text)
            return prompt_text
    except Exception as exc:
        logger.warning("Gemini image prompt generation failed, using fallback: %s", exc)
    return fallback


def generate_image_with_huggingface(prompt: str, hf_key: str) -> bytes | None:
    """Generate an image via Hugging Face Inference API."""
    if not hf_key:
        return None
    import requests as _req
    models = [
        "stabilityai/stable-diffusion-xl-base-1.0",
        "black-forest-labs/FLUX.1-dev",
        "ByteDance/SDXL-Lightning",
    ]
    for model in models:
        try:
            resp = _req.post(
                f"https://router.huggingface.co/hf-inference/models/{model}",
                headers={"Authorization": f"Bearer {hf_key}"},
                json={"inputs": prompt},
                timeout=60,
            )
            if resp.status_code == 200 and resp.headers.get("content-type", "").startswith("image/"):
                return resp.content
            logger.warning("Hugging Face (%s) HTTP %s: %s", model, resp.status_code, resp.text[:150])
        except Exception as exc:
            logger.warning("Hugging Face (%s) failed: %s", model, exc)
    return None


def generate_image_with_pollinations(prompt: str) -> bytes | None:
    """Generate an image via Pollinations.ai (free, no API key required)."""
    try:
        import urllib.parse
        import requests as _req
        encoded = urllib.parse.quote(prompt, safe="")
        url = f"https://image.pollinations.ai/prompt/{encoded}?width=1024&height=1024&nologo=true"
        resp = _req.get(url, timeout=60)
        if resp.status_code == 200 and resp.headers.get("content-type", "").startswith("image/"):
            return resp.content
        logger.warning("Pollinations image error HTTP %s", resp.status_code)
    except Exception as exc:
        logger.warning("Pollinations image generation failed: %s", exc)
    return None


def generate_image_with_gemini(topic: str, description: str, chat_id: str = "") -> bytes | None:
    """
    Generate a Pinterest-worthy product image using Gemini visual prompt +
    Hugging Face FLUX.1-schnell (if user configured hf_api_key) or Gemini Imagen fallback.
    Returns raw image bytes, or None if generation fails.
    """
    image_prompt = generate_image_prompt_with_gemini(topic, description)

    # 1. Try Hugging Face FLUX.1-schnell using user's own hf_api_key (or .env fallback)
    hf_key = ""
    if chat_id:
        try:
            from pinapp.models import UserProfile
            profile = UserProfile.objects.filter(telegram_chat_id=str(chat_id)).first()
            if profile and profile.hf_api_key:
                hf_key = profile.hf_api_key.strip()
        except Exception:
            pass
    if not hf_key:
        hf_key = getattr(settings, "HF_API_KEY", "").strip()

    if hf_key:
        hf_bytes = generate_image_with_huggingface(image_prompt, hf_key)
        if hf_bytes:
            return hf_bytes

    # 2. Try Pollinations.ai (free, no API key required)
    pol_bytes = generate_image_with_pollinations(image_prompt)
    if pol_bytes:
        return pol_bytes

    # 3. Fallback to Google Gemini native image generation (generate_content)
    try:
        from google import genai as _genai
        from google.genai import types as _types
        api_key = getattr(settings, "GEMINI_API_KEY", "")
        if not api_key:
            logger.error("GEMINI_API_KEY not set — cannot generate image.")
            return None

        client = _genai.Client(api_key=api_key)

        for model in ["gemini-2.5-flash-image", "gemini-2.0-flash-exp-image-generation"]:
            try:
                response = client.models.generate_content(
                    model=model,
                    contents=image_prompt,
                    config=_types.GenerateContentConfig(
                        response_modalities=["IMAGE", "TEXT"]
                    ),
                )
                for part in response.candidates[0].content.parts:
                    if part.inline_data and part.inline_data.data:
                        logger.info(f"Image generated with model: {model}")
                        return part.inline_data.data
            except Exception as e:
                logger.warning(f"Imagen model {model} failed: {e}")
                continue

        logger.error("All Imagen models failed.")
        return None
    except Exception as exc:
        logger.error(f"generate_image_with_gemini error: {exc}", exc_info=True)
        return None


def generate_copy_no_link(topic: str, description: str) -> dict:
    """
    Generate Pinterest SEO copy (title, description, alt_text, board_name)
    for a pin that has NO Amazon product — purely AI-imagined.
    """
    try:
        from google import genai as _genai
        from google.genai import types as _types
        from pinapp.management.commands.create_pin import GEMINI_SYSTEM_PROMPT, PinCopy

        api_key = getattr(settings, "GEMINI_API_KEY", "")
        model_name = getattr(settings, "GEMINI_MODEL", "gemini-2.5-flash")
        if not api_key:
            raise ValueError("GEMINI_API_KEY not set")

        client = _genai.Client(api_key=api_key)

        user_prompt = (
            f"Topic: {topic}\n"
            f"Product concept / features: {description}\n\n"
            "This is a Pinterest pin for an AI-generated concept image (no Amazon product). "
            "Write compelling Pinterest SEO copy as if showcasing the ideal version of this product. "
            "Make it inspirational, aspirational, and high-converting for Pinterest. "
            "Do NOT mention prices, ratings, or specific brands unless given. "
            "Follow all rules in the system prompt exactly."
        )

        for model in [model_name, "gemini-2.5-flash", "gemini-2.0-flash", "gemini-1.5-flash"]:
            try:
                response = client.models.generate_content(
                    model=model,
                    contents=user_prompt,
                    config=_types.GenerateContentConfig(
                        system_instruction=GEMINI_SYSTEM_PROMPT,
                        response_mime_type="application/json",
                        response_schema=PinCopy,
                        temperature=0.8,
                        max_output_tokens=600,
                    ),
                )
                raw = response.text or ""
                raw = raw.strip()
                if raw.startswith("```"):
                    raw = re.sub(r"^```[a-z]*\n?", "", raw).rstrip("`").strip()
                import json as _json
                data = _json.loads(raw)
                return {
                    "title": data.get("title", f"Best {topic.title()} Ideas")[:100],
                    "description": data.get("description", "")[:800],
                    "alt_text": data.get("alt_text", f"{topic} product image")[:500],
                    "board_name": data.get("board_name", "Trending Products"),
                }
            except Exception as e:
                logger.warning(f"Copy gen with {model} failed: {e}")
                continue

        # Fallback copy
        return {
            "title": f"Best {topic.title()} — Must-Have Pick",
            "description": (
                f"Discover the perfect {topic} with all the features you love: {description[:200]}. "
                "A must-have for anyone who values quality and style. Shop now!\n\n"
                f"#{''.join(w.capitalize() for w in topic.split())} #AmazonFinds #TrendingNow "
                "#MustHave #OnlineShopping #BestDeals #ProductReview #DailyFinds #ad"
            ),
            "alt_text": f"AI-generated product concept image for {topic}: {description[:150]}",
            "board_name": "Trending Products & Finds",
        }
    except Exception as exc:
        logger.error(f"generate_copy_no_link error: {exc}", exc_info=True)
        return {
            "title": f"{topic.title()} — Best Picks",
            "description": f"Explore amazing {topic} options. {description[:100]} #AmazonFinds #MustHave #ad",
            "alt_text": f"Product concept image for {topic}",
            "board_name": "Trending Products & Finds",
        }


async def execute_no_link_pin(chat_id, topic, description, reply_text, reply_photo):
    """
    Full 'without link' flow:
    1. Generate image with Gemini Imagen
    2. Generate SEO copy with Gemini text
    3. Show image to user with board selection
    4. Store in PendingPin (image_url = None, using bytes)
    """
    ACTIVE_SEARCHES[chat_id] = time.time()
    status_msg = await reply_text(
        f"✨ <b>Creating your AI pin for:</b> {CreatePinCommand._escape_html(topic)}\n\n"
        "🎨 Generating image...\n"
        "⏳ This takes 15–30 seconds.",
        parse_mode=ParseMode.HTML,
    )

    try:
        # Run image generation and copy generation in parallel
        try:
            image_bytes, copy = await asyncio.wait_for(
                asyncio.gather(
                    asyncio.to_thread(generate_image_with_gemini, topic, description, chat_id),
                    asyncio.to_thread(generate_copy_no_link, topic, description),
                ),
                timeout=60.0,
            )
        except asyncio.TimeoutError:
            await status_msg.edit_text(
                "⚠️ AI generation timed out. Please try again with a simpler description.",
                parse_mode=ParseMode.HTML,
            )
            return

        try:
            await status_msg.edit_text("🖼️ Image ready! Preparing board selection...")
        except Exception:
            pass

        # Save PendingPin — store generated image as file bytes, not URL
        def _save_pending_nolink():
            PendingPin.objects.filter(chat_id=chat_id).delete()
            return PendingPin.objects.create(
                chat_id=chat_id,
                asin="",
                title=topic[:500],
                original_url="",
                image_url="__AI_GENERATED__",  # sentinel value
                topic=topic[:200],
                pin_title=copy["title"],
                pin_description=copy["description"],
                pin_alt_text=copy["alt_text"],
                board_name=copy["board_name"],
            )

        pending = await asyncio.to_thread(_save_pending_nolink)

        # Store image bytes in context (use chat_id key in a module-level dict)
        GENERATED_IMAGES[chat_id] = image_bytes

        boards = get_configured_boards()
        board_menu_text, markup = build_board_menu(boards, copy["board_name"])

        # Send the generated image
        caption = (
            f"🎨 <b>AI-Generated Pin Image</b>\n\n"
            f"📌 <b>{CreatePinCommand._escape_html(copy['title'])}</b>"
        )

        if image_bytes:
            try:
                await reply_photo(
                    photo=io.BytesIO(image_bytes),
                    caption=caption,
                    parse_mode=ParseMode.HTML,
                )
            except Exception as exc:
                logger.warning(f"Could not send generated photo: {exc}")
                await reply_text("⚠️ Could not display generated image, but copy is ready.")
        else:
            await reply_text(
                "⚠️ Image generation failed (Imagen API may not be available on your key).\n"
                "Continuing with text copy only.",
                parse_mode=ParseMode.HTML,
            )

        # Send board selection
        menu_text = (
            f"{board_menu_text}\n\n"
            f"👉 <b>Tap a button below or reply with a number (1–{len(boards)} or 0)</b>\n\n"
            f"<i>(Send /cancel to discard this pin)</i>"
        )
        await reply_text(
            menu_text,
            parse_mode=ParseMode.HTML,
            reply_markup=markup,
            disable_web_page_preview=True,
        )

        try:
            await status_msg.delete()
        except Exception:
            pass

        USER_FLOW[chat_id] = {
            "step": "awaiting_board",
            "topic": topic,
            "pin_type": "nolink",
        }

    finally:
        ACTIVE_SEARCHES.pop(chat_id, None)


def build_board_menu(boards, ai_board):
    """Build formatted board list text and inline keyboard buttons."""
    lines = ["📋 <b>Choose Pinterest Board:</b>"]
    for i, b in enumerate(boards, 1):
        lines.append(f"  <b>{i}</b>. {CreatePinCommand._escape_html(b)}")
    lines.append(f"  <b>0</b>. ✨ AI Suggested: <i>{CreatePinCommand._escape_html(ai_board)}</i>")

    keyboard = []
    row = []
    for i, b in enumerate(boards, 1):
        label = f"{i}. {b[:18]}..." if len(b) > 20 else f"{i}. {b}"
        row.append(InlineKeyboardButton(label, callback_data=f"set_board_{i}"))
        if len(row) == 2:
            keyboard.append(row)
            row = []
    if row:
        keyboard.append(row)

    keyboard.append([
        InlineKeyboardButton(f"✨ 0. AI Default: {ai_board[:22]}", callback_data="set_board_0")
    ])
    return "\n".join(lines), InlineKeyboardMarkup(keyboard)


async def handle_board_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle all button callbacks: reminder yes/no, pin_type selection, board selection."""
    query = update.callback_query
    await query.answer()

    data = query.data or ""
    chat_id = str(query.message.chat.id)

    # ── 1. Reminder: No ────────────────────────────────────────────────
    if data == "reminder_no":
        USER_FLOW.pop(chat_id, None)
        await query.edit_message_text(
            "❌ <b>Post skipped.</b> I'll check back in later! (Send /new whenever you're ready).",
            parse_mode=ParseMode.HTML,
        )
        return

    # ── 2. Reminder: Yes → ask for topic (new flow) ────────────────────
    if data == "reminder_yes":
        USER_FLOW[chat_id] = {"step": "awaiting_topic"}
        await query.edit_message_text(
            "🪐 <b>Let's create a new Pin!</b>\n\n"
            "🔎 <b>What topic do you want to pin?</b>\n\n"
            "Type freely — examples:\n"
            "  • <code>smartwatch</code>\n"
            "  • <code>laptop stand</code>\n"
            "  • <code>home decor vase</code>\n"
            "  • <code>wireless earbuds</code>\n\n"
            "<i>(Send /cancel to stop)</i>",
            parse_mode=ParseMode.HTML,
        )
        return

    # ── 3. Pin type: With Link (Amazon search) ─────────────────────────
    if data == "pin_type_link":
        flow = USER_FLOW.get(chat_id, {})
        topic = flow.get("topic", "")
        if not topic:
            await query.message.reply_text("⚠️ Topic lost. Send /new to start again.")
            return
        USER_FLOW[chat_id] = {"step": "searching", "topic": topic, "pin_type": "link"}
        await query.edit_message_text(
            f"🔗 <b>With Link selected.</b>\n"
            f"🔍 Searching Amazon India for: <b>{CreatePinCommand._escape_html(topic)}</b>...",
            parse_mode=ParseMode.HTML,
        )
        await execute_product_search(
            chat_id=chat_id,
            reply_text=query.message.reply_text,
            reply_photo=query.message.reply_photo,
            free_topic=topic,
        )
        USER_FLOW.pop(chat_id, None)
        return

    # ── 4. Pin type: Without Link (AI image) ───────────────────────────
    if data == "pin_type_nolink":
        flow = USER_FLOW.get(chat_id, {})
        topic = flow.get("topic", "")
        if not topic:
            await query.message.reply_text("⚠️ Topic lost. Send /new to start again.")
            return
        USER_FLOW[chat_id] = {"step": "awaiting_description", "topic": topic, "pin_type": "nolink"}
        await query.edit_message_text(
            f"✨ <b>AI Image Pin — Topic:</b> {CreatePinCommand._escape_html(topic)}\n\n"
            f"📝 <b>Describe what this {CreatePinCommand._escape_html(topic)} should have or look like:</b>\n\n"
            f"Examples:\n"
            f"  • <i>AMOLED display, round dial, leather strap, premium look</i>\n"
            f"  • <i>minimalist white design, adjustable height, holds two monitors</i>\n"
            f"  • <i>pink aesthetic, gold accents, modern boho style</i>\n\n"
            f"<i>(Send /cancel to stop)</i>",
            parse_mode=ParseMode.HTML,
        )
        return

    # ── 5. Board selection (set_board_X) ───────────────────────────────
    if data.startswith("set_board_"):
        idx_str = data.replace("set_board_", "")
        boards = get_configured_boards()
        flow = USER_FLOW.get(chat_id, {})
        pin_type = flow.get("pin_type", "link")

        def _update_board():
            pending = PendingPin.objects.filter(chat_id=chat_id).first()
            if not pending:
                return None, None
            if idx_str == "0":
                chosen = pending.board_name
            else:
                try:
                    idx = int(idx_str) - 1
                    chosen = boards[idx]
                    pending.board_name = chosen
                    pending.save()
                except (ValueError, IndexError):
                    chosen = pending.board_name
            return pending, chosen

        pending, chosen_board = await asyncio.to_thread(_update_board)
        if not pending:
            await query.message.reply_text("No active pending pin. Send /new to pick a product.")
            return

        USER_FLOW[chat_id] = {**flow, "step": "awaiting_link", "board": chosen_board}

        if pin_type == "nolink":
            # No-link flow: post directly (no affiliate link needed)
            await query.message.reply_text(
                f"✅ <b>Board selected:</b> {CreatePinCommand._escape_html(chosen_board)}\n\n"
                f"⏳ Publishing your AI pin to Pinterest...",
                parse_mode=ParseMode.HTML,
            )
            await _publish_no_link_pin(chat_id, pending, query.message.reply_text)
        else:
            # With-link flow: ask for affiliate link
            await query.message.reply_text(
                f"✅ <b>Board selected:</b> {CreatePinCommand._escape_html(chosen_board)}\n\n"
                f"👉 <b>Now reply with your Affiliate Link</b> (e.g. <code>https://amzn.to/...</code>) to publish!\n\n"
                f"<i>(Send /cancel to skip this product)</i>",
                parse_mode=ParseMode.HTML,
            )
        return


async def _publish_no_link_pin(chat_id, pending, reply_text):
    """Publish a no-link AI-generated pin to Pinterest."""
    image_bytes = GENERATED_IMAGES.pop(chat_id, None)

    # Upload image to imgbb or use a data URL — for now, upload as bytes
    # We'll use Telegram's file API workaround: encode as data URL isn't supported by Pinterest.
    # Instead we upload to a free image host (imgbb) if key is set, otherwise skip image.
    image_url = None
    imgbb_key = getattr(settings, "IMGBB_API_KEY", "")
    if image_bytes and imgbb_key:
        try:
            import requests as _req
            b64 = base64.b64encode(image_bytes).decode()
            resp = _req.post(
                "https://api.imgbb.com/1/upload",
                data={"key": imgbb_key, "image": b64},
                timeout=20,
            )
            if resp.status_code == 200:
                image_url = resp.json()["data"]["url"]
        except Exception as e:
            logger.warning(f"imgbb upload failed: {e}")

    pin_res = await asyncio.to_thread(
        publish_pin_to_pinterest,
        title=pending.pin_title,
        description=pending.pin_description,
        link="https://pinterest.com",   # no affiliate link for AI pins
        image_url=image_url or "",
        alt_text=pending.pin_alt_text,
        board_name=pending.board_name,
    )

    def _finalize():
        # Save to published history
        try:
            from pinapp.models import UserProfile
            profile = UserProfile.objects.filter(telegram_chat_id=chat_id).first()
            PublishedPin.objects.create(
                user=profile.user if profile else None,
                asin="",
                title=pending.pin_title,
                description=pending.pin_description,
                alt_text=pending.pin_alt_text,
                board_name=pending.board_name,
                affiliate_link="",
                image_url=image_url or "",
                pin_url=pin_res.get("pin_url", ""),
                topic=pending.topic or "",
                pin_type="ai",
            )
        except Exception as _e:
            logger.error("Failed to save PublishedPin (AI): %s", _e)
        pending.delete()
    await asyncio.to_thread(_finalize)
    USER_FLOW.pop(chat_id, None)

    if pin_res.get("success"):
        header = "🎉 <b>AI PIN PUBLISHED TO PINTEREST!</b>"
        live_pin = f"📌 <b>LIVE PIN URL:</b>\n{pin_res['pin_url']}\n\n"
    else:
        header = "📝 <b>AI PIN DATA COMPLETED</b>"
        err = pin_res.get("error", "")
        live_pin = f"ℹ️ <i>Pinterest status: {err}</i>\n\n" if err else ""

    await reply_text(
        f"{header}\n\n"
        f"{live_pin}"
        f"📌 <b>TITLE</b>\n<code>{CreatePinCommand._escape_html(pending.pin_title)}</code>\n\n"
        f"📝 <b>DESCRIPTION</b>\n<code>{CreatePinCommand._escape_html(pending.pin_description)}</code>\n\n"
        f"🖼️ <b>ALT TEXT</b>\n<code>{CreatePinCommand._escape_html(pending.pin_alt_text)}</code>\n\n"
        f"📋 <b>BOARD</b>\n<code>{CreatePinCommand._escape_html(pending.board_name)}</code>",
        parse_mode=ParseMode.HTML,
        disable_web_page_preview=True,
    )

handle_callback_query = handle_board_callback


async def handle_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    Unified text message handler — routes based on USER_FLOW state:

    State: awaiting_topic      → save topic, ask pin type (with/without link)
    State: awaiting_description → save description, trigger AI image + copy generation
    State: (no flow / pending)  → handle board number or affiliate link
    """
    if not update.message or not update.message.text:
        return

    text = update.message.text.strip()
    chat_id = str(update.effective_chat.id)
    flow = USER_FLOW.get(chat_id, {})
    step = flow.get("step", "")

    # ── Step 1: User typed their topic ─────────────────────────────────
    if step == "awaiting_topic":
        if len(text) < 2:
            await update.message.reply_text("⚠️ Topic too short. Please type a valid topic.")
            return

        topic = text[:100]
        USER_FLOW[chat_id] = {"step": "awaiting_pin_type", "topic": topic}

        pin_type_text, markup = build_pin_type_menu(topic)
        await update.message.reply_text(
            pin_type_text,
            parse_mode=ParseMode.HTML,
            reply_markup=markup,
        )
        return

    # ── Step 2: User typed their description (no-link flow) ────────────
    if step == "awaiting_description":
        topic = flow.get("topic", "")
        if len(text) < 5:
            await update.message.reply_text(
                "⚠️ Description too short. Please describe the features or style you want."
            )
            return

        description = text[:500]
        USER_FLOW[chat_id] = {**flow, "step": "generating", "description": description}

        await execute_no_link_pin(
            chat_id=chat_id,
            topic=topic,
            description=description,
            reply_text=update.message.reply_text,
            reply_photo=update.message.reply_photo,
        )
        return

    # ── Step 3: Board number or affiliate link (pending pin exists) ─────
    def _get_pending():
        return PendingPin.objects.filter(chat_id=chat_id).first()

    pending = await asyncio.to_thread(_get_pending)
    if not pending:
        # No pending pin and no active flow — ignore or give a hint
        if step not in ("searching", "generating"):
            await update.message.reply_text(
                "👋 Send /new to create a fresh Pinterest pin!",
                parse_mode=ParseMode.HTML,
            )
        return

    pin_type = flow.get("pin_type", "link")
    boards = get_configured_boards()

    # Board number selection
    if text.isdigit():
        val = int(text)
        if val == 0:
            if pin_type == "nolink":
                await update.message.reply_text(
                    f"✅ <b>Board confirmed:</b> {CreatePinCommand._escape_html(pending.board_name)} (AI Suggested)\n\n"
                    f"⏳ Publishing your AI pin to Pinterest...",
                    parse_mode=ParseMode.HTML,
                )
                await _publish_no_link_pin(chat_id, pending, update.message.reply_text)
            else:
                await update.message.reply_text(
                    f"✅ <b>Board confirmed:</b> {CreatePinCommand._escape_html(pending.board_name)} (AI Suggested)\n\n"
                    f"👉 <b>Now reply with your Affiliate Link</b> (e.g. <code>https://amzn.to/...</code>) to publish!\n\n"
                    f"<i>(Send /cancel to skip)</i>",
                    parse_mode=ParseMode.HTML,
                )
            return
        elif 1 <= val <= len(boards):
            chosen_board = boards[val - 1]
            def _save_board():
                pending.board_name = chosen_board
                pending.save()
            await asyncio.to_thread(_save_board)

            if pin_type == "nolink":
                await update.message.reply_text(
                    f"✅ <b>Board selected:</b> {CreatePinCommand._escape_html(chosen_board)}\n\n"
                    f"⏳ Publishing your AI pin to Pinterest...",
                    parse_mode=ParseMode.HTML,
                )
                await _publish_no_link_pin(chat_id, pending, update.message.reply_text)
            else:
                await update.message.reply_text(
                    f"✅ <b>Board selected:</b> {CreatePinCommand._escape_html(chosen_board)}\n\n"
                    f"👉 <b>Now reply with your Affiliate Link</b> (e.g. <code>https://amzn.to/...</code>) to publish!\n\n"
                    f"<i>(Send /cancel to skip)</i>",
                    parse_mode=ParseMode.HTML,
                )
            return
        else:
            await update.message.reply_text(
                f"⚠️ Invalid number. Please pick 1–{len(boards)} (or 0 for AI default).",
                parse_mode=ParseMode.HTML,
            )
            return

    # Affiliate link submission (with-link flow only)
    match = re.search(r"https?://[^\s]+", text)
    if not match:
        if pin_type == "nolink":
            # Shouldn't happen but be safe
            await update.message.reply_text(
                f"⚠️ Please tap a board button or type a board number (1–{len(boards)} or 0).\n\n"
                f"<i>(Send /cancel to discard)</i>",
                parse_mode=ParseMode.HTML,
            )
        else:
            await update.message.reply_text(
                f"⚠️ Please type a board number (1–{len(boards)} or 0) or paste your affiliate link.\n\n"
                f"<i>(Send /cancel to discard)</i>",
                parse_mode=ParseMode.HTML,
            )
        return

    affiliate_link = match.group(0).strip()
    status_msg = await update.message.reply_text(
        f"⏳ Publishing pin to board <b>{CreatePinCommand._escape_html(pending.board_name)}</b>...",
        parse_mode=ParseMode.HTML,
    )

    pin_res = await asyncio.to_thread(
        publish_pin_to_pinterest,
        title=pending.pin_title,
        description=pending.pin_description,
        link=affiliate_link,
        image_url=pending.image_url,
        alt_text=pending.pin_alt_text,
        board_name=pending.board_name,
    )

    def _finalize():
        if pending.asin:
            SentProduct.objects.get_or_create(
                asin=pending.asin,
                defaults={
                    "title": pending.title[:500],
                    "url": pending.original_url,
                    "topic": pending.topic[:200],
                },
            )
        # Save to published history
        try:
            from pinapp.models import UserProfile
            profile = UserProfile.objects.filter(telegram_chat_id=chat_id).first()
            PublishedPin.objects.create(
                user=profile.user if profile else None,
                asin=pending.asin or "",
                title=pending.pin_title,
                description=pending.pin_description,
                alt_text=pending.pin_alt_text,
                board_name=pending.board_name,
                affiliate_link=affiliate_link,
                image_url=pending.image_url or "",
                pin_url=pin_res.get("pin_url", ""),
                topic=pending.topic or "",
                pin_type="amazon",
            )
        except Exception as _e:
            logger.error("Failed to save PublishedPin: %s", _e)
        pending.delete()

    await asyncio.to_thread(_finalize)
    USER_FLOW.pop(chat_id, None)

    if pin_res.get("success"):
        header = "🎉 <b>PIN PUBLISHED TO PINTEREST!</b>"
        live_pin = f"📌 <b>LIVE PIN URL:</b>\n{pin_res['pin_url']}\n\n"
    else:
        header = "📝 <b>PIN DATA COMPLETED</b>"
        err = pin_res.get("error", "")
        live_pin = f"ℹ️ <i>Pinterest status: {err}</i>\n\n" if err else ""

    await status_msg.edit_text(
        f"{header}\n\n"
        f"{live_pin}"
        f"📌 <b>TITLE</b>\n<code>{CreatePinCommand._escape_html(pending.pin_title)}</code>\n\n"
        f"📝 <b>DESCRIPTION</b>\n<code>{CreatePinCommand._escape_html(pending.pin_description)}</code>\n\n"
        f"🖼️ <b>ALT TEXT</b>\n<code>{CreatePinCommand._escape_html(pending.pin_alt_text)}</code>\n\n"
        f"📋 <b>BOARD NAME</b>\n<code>{CreatePinCommand._escape_html(pending.board_name)}</code>\n\n"
        f"🔗 <b>AFFILIATE LINK</b>\n{affiliate_link}",
        parse_mode=ParseMode.HTML,
        disable_web_page_preview=True,
    )


async def cmd_cancel(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle /cancel — discard active pending pin and clear flow state."""
    chat_id = str(update.effective_chat.id)
    ACTIVE_SEARCHES.pop(chat_id, None)
    USER_FLOW.pop(chat_id, None)
    GENERATED_IMAGES.pop(chat_id, None)

    def _do_cancel():
        n = PendingPin.objects.filter(chat_id=chat_id).delete()
        return n[0] if n else 0

    count = await asyncio.to_thread(_do_cancel)
    if count > 0:
        await update.message.reply_text(
            "❌ Cancelled. Send /new to start a fresh pin.",
            parse_mode=ParseMode.HTML,
        )
    else:
        await update.message.reply_text(
            "No active pin to cancel. Send /new to start one!",
            parse_mode=ParseMode.HTML,
        )


async def error_handler(update: object, context: ContextTypes.DEFAULT_TYPE):
    """Log errors cleanly instead of spamming tracebacks."""
    logger.error("Bot error: %s", context.error)


class Command(BaseCommand):
    help = "Run the Telegram bot. Send /new to get fresh Pinterest product pins."

    def handle(self, *args, **options):
        bot_token = getattr(settings, "TELEGRAM_BOT_TOKEN", "")
        if not bot_token or bot_token == "YOUR BOT TOKEN":
            raise CommandError("Set TELEGRAM_BOT_TOKEN in .env before running the bot.")

        self.stdout.write("Starting Pinterest Product Bot...")
        self.stdout.write("Press Ctrl+C to stop.\n")

        app = Application.builder().token(bot_token).build()
        app.add_handler(CommandHandler("start", cmd_start))
        app.add_handler(CommandHandler("help", cmd_start))
        app.add_handler(CommandHandler("new", cmd_new))
        app.add_handler(CommandHandler("cancel", cmd_cancel))
        app.add_handler(CommandHandler("stats", cmd_stats))
        app.add_handler(CommandHandler("reset", cmd_reset))
        app.add_handler(CommandHandler("remind", cmd_remind))
        app.add_handler(CallbackQueryHandler(handle_board_callback))
        app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_message))
        app.add_error_handler(error_handler)

        self.stdout.write(self.style.SUCCESS(
            "Bot is running! Send /start or /new in Telegram."
        ))
        app.run_polling(
            allowed_updates=Update.ALL_TYPES,
            drop_pending_updates=True,
        )
