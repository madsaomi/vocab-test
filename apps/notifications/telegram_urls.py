from django.urls import path

from apps.notifications import telegram

urlpatterns = [
    path("telegram/webhook", telegram.webhook, name="telegram_webhook"),
    path("internal/telegram-digest", telegram.internal_digest, name="telegram_digest"),
]
