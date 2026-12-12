from django.urls import path

from apps.api import views as api

urlpatterns = [
    path("sessions/events", api.focus_events, name="focus_events"),
    path("sessions/pronunciation", api.pronunciation_attempt, name="pronunciation_attempt"),
]
