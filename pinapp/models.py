from django.db import models
from django.contrib.auth.models import User


class UserProfile(models.Model):
    """
    Per-user API credentials and settings.
    Each registered user stores their own keys here.
    """
    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name="profile")

    # Telegram
    telegram_chat_id = models.CharField(max_length=64, blank=True, default="",
        help_text="Your Telegram Chat ID (send /start to the bot to get this)")

    # Pinterest
    pinterest_app_id = models.CharField(max_length=100, blank=True, default="")
    pinterest_app_secret = models.CharField(max_length=200, blank=True, default="")
    pinterest_access_token = models.TextField(blank=True, default="")
    pinterest_refresh_token = models.TextField(blank=True, default="")

    # Gemini
    gemini_api_key = models.CharField(max_length=200, blank=True, default="")
    gemini_model = models.CharField(max_length=100, blank=True, default="gemini-2.5-flash")

    # Hugging Face (optional — for AI image generation)
    hf_api_key = models.CharField(max_length=200, blank=True, default="")

    # Scraper (optional — for bypassing Amazon blocks)
    scraper_api_key = models.CharField(max_length=200, blank=True, default="")

    # Bot settings
    reminder_interval_minutes = models.IntegerField(default=30)
    amazon_region = models.CharField(max_length=5, default="IN")

    # Setup status
    setup_complete = models.BooleanField(default=False)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"Profile({self.user.username})"

    @property
    def has_pinterest(self):
        return bool(self.pinterest_access_token)

    @property
    def has_gemini(self):
        return bool(self.gemini_api_key)

    @property
    def has_telegram(self):
        return bool(self.telegram_chat_id)


class SentProduct(models.Model):
    """Tracks products that have already been sent via the bot to avoid duplicates."""
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="sent_products",
                             null=True, blank=True)
    asin = models.CharField(max_length=20, db_index=True,
        help_text="Amazon Standard Identification Number (10-char product ID).")
    title = models.CharField(max_length=500)
    url = models.URLField(max_length=500, blank=True, default="")
    topic = models.CharField(max_length=200, blank=True, default="",
        help_text="The trend topic that led to this product.")
    sent_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-sent_at"]
        # Allow same ASIN for different users
        unique_together = [("user", "asin")]

    def __str__(self):
        return f"{self.asin}: {self.title[:60]}"


class PendingPin(models.Model):
    """Stores a product and generated AI copy while waiting for the user to reply with their affiliate link."""
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="pending_pins",
                             null=True, blank=True)
    chat_id = models.CharField(max_length=64, db_index=True)
    asin = models.CharField(max_length=20, blank=True, default="")
    title = models.CharField(max_length=500)
    original_url = models.URLField(max_length=1000, blank=True, default="")
    image_url = models.URLField(max_length=1000, blank=True, default="")
    topic = models.CharField(max_length=200, blank=True, default="")
    # AI generated copy
    pin_title = models.CharField(max_length=200)
    pin_description = models.TextField()
    pin_alt_text = models.TextField()
    board_name = models.CharField(max_length=200)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"Pending for {self.chat_id}: {self.asin}"


class PublishedPin(models.Model):
    """Full record of every pin published to Pinterest."""
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="published_pins",
                             null=True, blank=True)
    asin = models.CharField(max_length=20, blank=True, default="")
    title = models.CharField(max_length=500)
    description = models.TextField(blank=True, default="")
    alt_text = models.TextField(blank=True, default="")
    board_name = models.CharField(max_length=200, blank=True, default="")
    affiliate_link = models.URLField(max_length=1000, blank=True, default="")
    image_url = models.URLField(max_length=1000, blank=True, default="")
    pin_url = models.URLField(max_length=1000, blank=True, default="",
        help_text="Live Pinterest pin URL")
    topic = models.CharField(max_length=200, blank=True, default="")
    pin_type = models.CharField(max_length=20, default="amazon",
        choices=[("amazon", "Amazon Product"), ("ai", "AI Generated")])
    published_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-published_at"]

    def __str__(self):
        return f"Pin: {self.title[:60]} → {self.board_name}"


class BotFlowState(models.Model):
    """Stores per-chat Telegram bot conversation state in the DB so all WSGI workers share it."""
    chat_id = models.CharField(max_length=64, unique=True, db_index=True)
    state = models.JSONField(default=dict, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"Flow({self.chat_id}): {self.state.get('step', 'idle')}"


class ScheduledPin(models.Model):
    """Stores a pin scheduled to be published to Pinterest at a future date/time."""
    STATUS_CHOICES = [
        ("scheduled", "Scheduled"),
        ("posting", "Posting"),
        ("posted", "Posted"),
        ("failed", "Failed"),
        ("cancelled", "Cancelled"),
    ]

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="scheduled_pins")
    asin = models.CharField(max_length=20, blank=True, default="")
    title = models.CharField(max_length=500)
    description = models.TextField(blank=True, default="")
    alt_text = models.TextField(blank=True, default="")
    board_name = models.CharField(max_length=200)
    affiliate_link = models.URLField(max_length=1000, blank=True, default="")
    image_url = models.URLField(max_length=1000, blank=True, default="")
    image_b64 = models.TextField(blank=True, default="")
    topic = models.CharField(max_length=200, blank=True, default="")
    pin_type = models.CharField(
        max_length=20,
        default="amazon",
        choices=[("amazon", "Amazon Product"), ("ai", "AI Generated")],
    )
    scheduled_at = models.DateTimeField(db_index=True)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="scheduled", db_index=True)
    pin_url = models.URLField(max_length=1000, blank=True, default="")
    error_message = models.TextField(blank=True, default="")
    posted_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["scheduled_at"]

    def __str__(self):
        return f"[{self.status}] {self.title[:50]} @ {self.scheduled_at}"


class AppNotification(models.Model):
    """Notifications delivered to the Flutter app via polling (e.g., when a scheduled pin posts)."""
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="app_notifications")
    title = models.CharField(max_length=250)
    body = models.TextField(blank=True, default="")
    pin_url = models.URLField(max_length=1000, blank=True, default="")
    notif_type = models.CharField(max_length=30, default="pin_posted")
    is_read = models.BooleanField(default=False, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{'Read' if self.is_read else 'Unread'}: {self.title[:50]}"
