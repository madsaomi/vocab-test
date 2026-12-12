from django.urls import path

from apps.api import v1 as api_v1


urlpatterns = [
    path("me", api_v1.me, name="api_v1_me"),
    path("me/today", api_v1.today, name="api_v1_today"),
    path("groups/<str:id>", api_v1.group, name="api_v1_group"),
    path("profiles/<str:id>", api_v1.profile, name="api_v1_profile"),
    path("sessions/<str:id>/answers", api_v1.answers, name="api_v1_answers"),
    path("sessions/<str:id>/finish", api_v1.finish, name="api_v1_finish"),
    path("teacher/groups/<str:id>/report", api_v1.teacher_report, name="api_v1_teacher_report"),
    path("v1/openapi.json", api_v1.openapi, name="api_v1_openapi"),
]
