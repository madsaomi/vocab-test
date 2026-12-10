from django.contrib.auth import views as auth_views
from django.contrib.staticfiles.urls import staticfiles_urlpatterns
from django.urls import include, path

from . import account_views, views

urlpatterns = [
    path("login/", auth_views.LoginView.as_view(), name="login"),
    path("logout/", auth_views.LogoutView.as_view(), name="logout"),
    path("password/", account_views.password, name="password"),
    path("api/", include("student_port.api_urls")),
    path("", views.today, name="today"),
    path("assignments/<uuid:assignment_id>/", views.assignment_redirect, name="assignment"),
    path("assignments/<uuid:assignment_id>/study/", views.study, name="study"),
    path("assignments/<uuid:assignment_id>/check/", views.check, name="check"),
    path("assignments/<uuid:assignment_id>/followup/", views.followup, name="followup"),
    path("review/", views.review_start, name="review"),
    path("review/<uuid:session_id>/", views.review_session, name="review_session"),
]

# DEBUG only (returns nothing otherwise); production static serving is stage 7.
urlpatterns += staticfiles_urlpatterns()
