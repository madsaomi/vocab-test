from django.contrib.auth import views as auth_views
from django.contrib.staticfiles.urls import staticfiles_urlpatterns
from django.urls import include, path

from apps.accounts import views as account_views
from apps.accounts import staff_admin
from apps.students import views as admin_students
from apps.groups import views as group_views
from apps.dictionary import views as dictionary_views
from apps.reviews import views as review_views
from apps.managers import views as manager_views
from apps.accounts import roles
from apps.teachers import views as teacher_views
from apps.learning import views
from apps.core.csp import HEALTHCHECK_ROUTE, healthcheck
from apps.accounts.login_view import RateLimitedLoginView

urlpatterns = [
    path(HEALTHCHECK_ROUTE, healthcheck, name="healthz"),
    path("login/", RateLimitedLoginView.as_view(), name="login"),
    path("logout/", auth_views.LogoutView.as_view(), name="logout"),
    path("password/", account_views.password, name="password"),
    path("sw.js", views.service_worker, name="service_worker"),
    path("manifest.webmanifest", views.web_manifest, name="web_manifest"),
    path("api/", include("apps.api.urls")),
    path("api/", include("apps.notifications.telegram_urls")),
    path("api/", include("apps.api.v1_urls")),
    path("teacher/", teacher_views.overview, name="teacher_overview"),
    path("teacher/groups/", teacher_views.groups, name="teacher_groups"),
    path("teacher/students/", teacher_views.students, name="teacher_students"),
    path("teacher/oral/", teacher_views.oral_list, name="teacher_oral_list"),
    path("teacher/groups/<uuid:group_id>/", teacher_views.group, name="teacher_group"),
    path("teacher/groups/<uuid:group_id>/students/<uuid:student_id>/", teacher_views.student, name="teacher_student"),
    path("teacher/groups/<uuid:group_id>/students/<uuid:student_id>/oral/", teacher_views.oral, name="teacher_oral"),
    path("manager/", manager_views.overview, name="manager_overview"),
    path("manager/debtors/", manager_views.dashboard, name="manager"),
    path("manager/parents/", manager_views.parents, name="manager_parents"),
    path("manager/guardian-link/", manager_views.guardian_link, name="manager_guardian_link"),
    path("admin/", group_views.overview, name="admin_overview"),
    path("admin/students/", admin_students.students, name="admin_students"),
    path("admin/staff/", staff_admin.staff, name="admin_staff"),
    path("admin/groups/", group_views.groups, name="admin_groups"),
    path("admin/groups/<uuid:group_id>/calendar/", group_views.calendar, name="admin_group_calendar"),
    path("admin/vocabulary/", dictionary_views.vocabulary, name="admin_vocabulary"),
    path("admin/vocabulary/template/", dictionary_views.vocabulary_template, name="admin_vocabulary_template"),
    path("admin/vocabulary/export/", dictionary_views.vocabulary_export, name="admin_vocabulary_export"),
    path("admin/review/", review_views.review, name="admin_review"),
    path("", roles.root, name="today"),
    path("assignments/<uuid:assignment_id>/", views.assignment_redirect, name="assignment"),
    path("assignments/<uuid:assignment_id>/study/", views.study, name="study"),
    path("assignments/<uuid:assignment_id>/check/", views.check, name="check"),
    path("assignments/<uuid:assignment_id>/followup/", views.followup, name="followup"),
    path("review/", views.review_start, name="review"),
    path("review/<uuid:session_id>/", views.review_session, name="review_session"),
]

# Local development fallback. WhiteNoise serves collected files on Railway.
urlpatterns += staticfiles_urlpatterns()

handler400 = "apps.core.errors.bad_request"
handler403 = "apps.core.errors.forbidden"
handler404 = "apps.core.errors.not_found"
handler500 = "apps.core.errors.server_error"
