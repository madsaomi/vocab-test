import secrets
from uuid import UUID, uuid4

from asgiref.sync import sync_to_async
from django.contrib.auth.hashers import make_password
from django.core.paginator import Paginator
from django.db import IntegrityError, connection, transaction
from django.http import Http404
from django.shortcuts import redirect, render
from django.views.decorators.http import require_http_methods

from apps.core.admin_helpers import new_password
from apps.accounts.backends import STAFF_SUFFIX
from apps.accounts.roles import role_required
from apps.core.validation import clean_text
from apps.students.views import clean_login, readable_login


STAFF = """
    select a.id,a.display_name,replace(a.username,'@staff.invalid',''),r.role,(p.active and a.is_active)
    from public.student_port_account a
    join public.profiles p on p.id=a.id
    join public.user_roles r on r.user_id=a.id
    where not a.is_staff and not a.is_superuser and a.student_login is null
      and r.role in ('teacher','manager','admin')
      and not exists(select 1 from public.user_roles other where other.user_id=a.id and other.role<>r.role)
"""


def save(request, actor, sid):
    action = request.POST.get("action")
    role = name = login = None
    if action == "create":
        role = request.POST.get("role")
        if role not in ("teacher", "manager", "admin"):
            raise ValueError("Выберите роль сотрудника.")
        name = clean_text(request.POST.get("name"), max_len=120, label="Имя")
        login = clean_login(request.POST.get("login") or readable_login(name, ()), "Сотрудник")
        target = uuid4()
    elif action in ("reset", "disable", "enable"):
        try:
            target = UUID(request.POST.get("id", ""))
        except ValueError:
            raise Http404 from None
        if target == actor:
            raise Http404  # locking yourself out could leave no administrator
        with connection.cursor() as cursor:
            cursor.execute(STAFF + " and a.id=%s", [target])
            row = cursor.fetchone()
        if row is None:
            raise Http404
        _, name, login, _, _ = row
    else:
        raise Http404

    password = new_password() if action in ("create", "reset") else None
    encoded = make_password(password) if password else None
    with transaction.atomic(), connection.cursor() as cursor:
        cursor.execute(
            "select private.manage_staff(%s,%s,%s,%s,%s,%s,%s,%s)",
            [actor, sid, target, action, role, login + STAFF_SUFFIX, name, encoded],
        )
    return (name, login, password) if password else None


@role_required("admin")
@require_http_methods(["GET", "POST"])
async def staff(request):
    actor = await request.auser()
    sid = await request.session.aget("auth_session_id")
    return await sync_to_async(page_view)(request, actor.pk, sid)


def page_view(request, actor, sid):
    error = ""
    forms = request.session.get("staff_forms", [])
    if request.method == "POST":
        nonce = request.POST.get("submission")
        if not nonce or nonce not in forms:
            return redirect("admin_staff")
        try:
            credentials = save(request, actor, sid)
        except IntegrityError:
            error = "Логин уже занят или данные конфликтуют. Изменения не сохранены."
        except ValueError as exc:
            error = str(exc)
        else:
            request.session["staff_forms"] = [value for value in forms if value != nonce]
            if credentials:
                return render(request, "admin/staff.html", {"credentials": credentials})
            return redirect("admin_staff")

    nonce = secrets.token_hex(16)
    request.session["staff_forms"] = forms[-9:] + [nonce]
    with transaction.atomic(), connection.cursor() as cursor:
        cursor.execute(STAFF + " order by a.display_name, a.id")
        rows = cursor.fetchall()
    show_disabled = "disabled" in request.GET
    page = Paginator([row for row in rows if row[4] != show_disabled], 30).get_page(request.GET.get("page"))
    return render(request, "admin/staff.html", {
        "staff": page, "error": error, "submission": nonce, "show_disabled": show_disabled,
        "disabled_count": sum(not row[4] for row in rows),
    })
