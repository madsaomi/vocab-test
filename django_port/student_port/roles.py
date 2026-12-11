"""Role checks for staff pages. Roles live in public.user_roles (Account.roles())."""
from functools import wraps

from asgiref.sync import sync_to_async
from django.contrib.auth.views import redirect_to_login
from django.http import Http404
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


# Staff sections in display order: admin, manager, teacher (DESIGN.md §2). Students have no navigation.
STAFF_SECTIONS = (
    ("admin", (
        ("admin_groups", "Группы"),
        ("admin_vocabulary", "Словарь"),
        ("admin_review", "Повторение"),
    )),
    ("manager", (
        ("manager", "Должники"),
        ("manager_parents", "Родители"),
    )),
    ("teacher", (
        ("teacher_groups", "Группы"),
        ("teacher_oral_list", "Устные проверки"),
    )),
)
STAFF_ROLE_ORDER = tuple(role for role, _ in STAFF_SECTIONS)


def first_staff_role(held):
    """The role whose workspace `/` opens: first by admin -> manager -> teacher."""
    return next((role for role in STAFF_ROLE_ORDER if role in held), None)


def _is_oral_path(path):
    return path.rstrip("/").endswith("/oral")


def _is_active(name, path):
    if name == "teacher_groups":
        return path.startswith("/teacher/") and not _is_oral_path(path) and path != reverse("teacher_oral_list")
    if name == "teacher_oral_list":
        return _is_oral_path(path) or path == reverse("teacher_oral_list")
    if name == "manager":
        return path.startswith(reverse("manager")) and not path.startswith(reverse("manager_parents")) \
            and not path.startswith(reverse("manager_guardian_link"))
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
    for role, sections in STAFF_SECTIONS:
        if role not in held:
            continue
        for name, label in sections:
            nav.append({"url": reverse(name), "label": label, "active": _is_active(name, path)})
    return {"staff_nav": nav}
