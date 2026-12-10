from django.urls import path

from . import api

urlpatterns = [
    path("sessions/events", api.focus_events, name="focus_events"),
]
