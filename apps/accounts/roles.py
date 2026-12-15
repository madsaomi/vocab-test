"""Role checks for staff pages. Roles live in public.user_roles (Account.roles())."""
from functools import wraps

from asgiref.sync import sync_to_async
from django.contrib.auth.views import redirect_to_login
from django.http import Http404
from django.shortcuts import redirect
from django.urls import reverse


def role_required(*roles):
    """Async view decorator: anonymous -> login, signed in without one of `roles` -> 404.

    SQL functions check roles again; this only keeps pages from rendering for the wrong role."""
    def decorator(view):
        @wraps(view)
        async def wrapper(request, *args, **kwargs):
            user = await request.auser()
            if not user.is_authenticated:
                return redirect_to_login(request.get_full_path())
            held = await sync_to_async(user.roles)()
            if not held.intersection(roles):
                raise Http404
            return await view(request, *args, **kwargs)
        return wrapper
    return decorator


# Staff sections in display order: admin, manager, teacher (DESIGN.md §2, §8). Students have no navigation.
# (role, caption, ((url name, label, icon), ...))
STAFF_SECTIONS = (
    ("admin", "Администратор", (
        ("admin_overview", "Обзор", "overview"),
        ("admin_students", "Ученики", "student"),
        ("admin_groups", "Группы", "groups"),
        ("admin_staff", "Сотрудники", "groups"),
        ("admin_vocabulary", "Словарь", "book"),
        ("admin_review", "Повторение", "repeat"),
    )),
    ("manager", "Менеджер", (
        ("manager_overview", "Обзор", "overview"),
        ("manager", "Должники", "debt"),
        ("manager_parents", "Родители", "parents"),
    )),
    ("teacher", "Учитель", (
        ("teacher_overview", "Обзор", "overview"),
        ("teacher_groups", "Группы", "groups"),
        ("teacher_students", "Ученики", "student"),
        ("teacher_oral_list", "Устные проверки", "mic"),
    )),
)
STAFF_ROLE_ORDER = tuple(role for role, _, _ in STAFF_SECTIONS)
# Where `/` opens for each role: the «Обзор» of its first section.
STAFF_HOME = {"admin": "admin_overview", "manager": "manager_overview", "teacher": "teacher_overview"}
# Pages drawn inside the staff sidebar shell (plus the shared password page).
STAFF_SHELL_PAGES = frozenset(
    name for _, _, sections in STAFF_SECTIONS for name, _, _ in sections
) | {"teacher_group", "teacher_student", "teacher_oral", "manager_guardian_link", "admin_group_calendar", "password"}


def first_staff_role(held):
    """The role whose workspace `/` opens: first by admin -> manager -> teacher."""
    return next((role for role in STAFF_ROLE_ORDER if role in held), None)


async def root(request):
    """`/`: staff go to the «Обзор» of their first role, everybody else gets the student page."""
    from apps.learning import views

    user = await request.auser()
    if user.is_authenticated:
        held = await sync_to_async(user.roles)()
        role = first_staff_role(held)
        if role and "student" not in held:
            return redirect(STAFF_HOME[role])
        # Django resolves request.user separately from auser(). Share the account
        # and its request-local roles with synchronous template processors.
        request.user = user
    return await views.today(request)


def _is_oral_path(path):
    return path.rstrip("/").endswith("/oral")


def _is_active(name, path):
    if name in ("admin_overview", "manager_overview", "teacher_overview"):
        return path == reverse(name)
    if name == "teacher_groups":
        return path.startswith(reverse("teacher_groups")) and not _is_oral_path(path)
    if name == "teacher_oral_list":
        return _is_oral_path(path) or path == reverse("teacher_oral_list")
    if name == "manager_parents":
        return path.startswith(reverse("manager_parents")) or path.startswith(reverse("manager_guardian_link"))
    return path.startswith(reverse(name))


def staff_nav(request):
    """Context processor: section links for staff, only for the roles the user holds."""
    user = getattr(request, "user", None)
    if user is None or not user.is_authenticated or not hasattr(user, "roles"):
        return {}
    held = user.roles()
    path = request.path
    nav = []
    blocks = []
    for role, caption, sections in STAFF_SECTIONS:
        if role not in held:
            continue
        items = [
            {"url": reverse(name), "label": label, "icon": icon, "active": _is_active(name, path), "role": role}
            for name, label, icon in sections
        ]
        nav.extend(items)
        blocks.append({"role": role, "caption": caption, "items": items})
    match = getattr(request, "resolver_match", None)
    shell = bool(nav) and match is not None and match.url_name in STAFF_SHELL_PAGES
    return {"staff_nav": nav, "staff_blocks": blocks, "staff_multi": len(blocks) > 1, "staff_shell": shell}
