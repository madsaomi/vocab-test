"""Role checks for staff pages. Roles live in public.user_roles (Account.roles())."""
from functools import wraps

from asgiref.sync import sync_to_async
from django.contrib.auth.views import redirect_to_login
from django.http import Http404

ROLE_LABELS = {"student": "Ученик", "teacher": "Преподаватель", "manager": "Менеджер", "admin": "Администратор"}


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


def staff_nav(request):
    """Context processor: section links for staff (DESIGN.md «Страницы сотрудников»)."""
    user = getattr(request, "user", None)
    if user is None or not user.is_authenticated or not hasattr(user, "roles"):
        return {}
    held = user.roles()
    items = []
    if held & {"teacher", "manager", "admin"}:
        items.append(("today", "Кабинет"))
        if "teacher" in held:
            items.append(("teacher_groups", "Группы"))
        if "manager" in held:
            items.append(("manager", "Задолженность"))
        if "admin" in held:
            items.append(("admin_groups", "Админ."))
    path = request.path
    from django.urls import reverse
    nav = []
    for name, label in items:
        url = reverse(name)
        if name == "today":
            active = path == url
        elif name == "admin_groups":
            active = path.startswith("/admin/")
        else:
            active = path.startswith(url)
        nav.append({"url": url, "label": label, "active": active})
    return {"staff_nav": nav, "role_summary": " · ".join(ROLE_LABELS[r] for r in ROLE_LABELS if r in held)}
