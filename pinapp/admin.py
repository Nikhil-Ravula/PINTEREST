from django.contrib import admin
from pinapp.models import UserProfile, SentProduct, PendingPin, PublishedPin


@admin.register(UserProfile)
class UserProfileAdmin(admin.ModelAdmin):
    list_display = ["user", "has_gemini", "has_pinterest", "has_telegram", "setup_complete", "created_at"]
    list_filter = ["setup_complete"]
    search_fields = ["user__username", "telegram_chat_id"]
    readonly_fields = ["created_at", "updated_at"]


@admin.register(SentProduct)
class SentProductAdmin(admin.ModelAdmin):
    list_display = ["asin", "title", "user", "topic", "sent_at"]
    list_filter = ["user"]
    search_fields = ["asin", "title"]
    readonly_fields = ["sent_at"]


@admin.register(PendingPin)
class PendingPinAdmin(admin.ModelAdmin):
    list_display = ["chat_id", "user", "title", "board_name", "created_at"]
    readonly_fields = ["created_at"]


@admin.register(PublishedPin)
class PublishedPinAdmin(admin.ModelAdmin):
    list_display = ["title", "user", "board_name", "pin_type", "published_at"]
    list_filter = ["user", "pin_type", "board_name"]
    search_fields = ["title", "asin"]
    readonly_fields = ["published_at"]
