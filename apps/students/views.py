import re
import secrets
from io import BytesIO
from uuid import UUID, uuid4

from asgiref.sync import sync_to_async
from django.contrib.auth.hashers import make_password
from django.core.paginator import Paginator
from django.db import connection, transaction, IntegrityError
from django.http import Http404, HttpResponse
from django.shortcuts import render, redirect
from django.views.decorators.http import require_http_methods
from openpyxl import Workbook, load_workbook

from apps.accounts.roles import role_required
from apps.core.validation import clean_text
from apps.dictionary.vocabulary_xlsx import _inspect_archive


def read_sheet(upload):
    if not upload or upload.size > 1024 * 1024:
        raise ValueError("Выберите файл XLSX до 1 МБ.")
    try:
        data = upload.read()
        _inspect_archive(data)
        book = load_workbook(BytesIO(data), read_only=True, keep_links=False)
        try:
            if len(book.worksheets) != 1:
                raise ValueError
            sheet = book.worksheets[0]
            sheet.reset_dimensions()
            rows = list(sheet.iter_rows(max_row=52, max_col=3, values_only=True))
        finally:
            book.close()
    except Exception:
        raise ValueError("Не удалось прочитать файл. Нужен XLSX с одним листом.") from None
    if not rows or rows[0] != ("Имя", "Логин", None):
        raise ValueError("В первой строке нужны заголовки «Имя» и «Логин».")
    if len(rows) > 51 or any(extra is not None for _, _, extra in rows):
        raise ValueError("Допустимы две колонки и до 50 учеников.")
    return [(name, login) for name, login, _ in rows[1:] if name is not None or login is not None]


def prepare(rows):
    if not rows:
        raise ValueError("Нет учеников для добавления.")
    result = []
    used = set()
    for index, (name, login) in enumerate(rows, 1):
        name = clean_text(name, max_len=120, label=f"Ученик {index}")
        if login is None or login == "":
            login = "s" + secrets.token_hex(4)
        login = clean_text(login, max_len=24, label="Логин").lower()
        if not re.fullmatch("[a-z][a-z0-9-]{3,23}", login):
            raise ValueError(f"Ученик {index}. Логин должен начинаться с латинской буквы и содержать 4–24 латинских буквы, цифры или дефисы.")
        if login in used:
            raise ValueError(f"Логин {login} повторяется в файле.")
        used.add(login)
        result.append((uuid4(), name, login, secrets.token_urlsafe(12)))
    return result


def save(request, actor, sid):
    action = request.POST.get("action")
    if action in ("create", "import"):
        rows = read_sheet(request.FILES.get("file")) if action == "import" else [
            (request.POST.get("name"), request.POST.get("login"))
        ]
        changes = prepare(rows)
    elif action in ("reset", "disable", "enable"):
        target = UUID(request.POST.get("id", ""))
        with connection.cursor() as cursor:
            cursor.execute(STUDENTS + " and a.id=%s", [target])
            row = cursor.fetchone()
        if not row:
            raise Http404
        changes = [(target, row[1], row[2], secrets.token_urlsafe(12) if action == "reset" else None)]
    else:
        raise Http404
    hashed = [make_password(password) if password else None for _, _, _, password in changes]
    with transaction.atomic(), connection.cursor() as cursor:
        for (target, name, login, _), encoded in zip(changes, hashed):
            cursor.execute(
                "select private.manage_student(%s,%s,%s,%s,%s,%s,%s)",
                [actor, sid, target, "create" if action == "import" else action, login, name, encoded],
            )
    return [(name, login, password) for _, name, login, password in changes if password]


STUDENTS = """
    select a.id,a.display_name,coalesce(a.student_login,a.username),p.active
    from public.student_port_account a join public.profiles p on p.id=a.id
    where not a.is_staff and not a.is_superuser
    and exists(select 1 from public.user_roles where user_id=a.id and role='student')
    and not exists(select 1 from public.user_roles where user_id=a.id and role<>'student')
"""


@role_required("admin")
@require_http_methods(["GET", "POST"])
async def students(request):
    actor = await request.auser()
    sid = await request.session.aget("auth_session_id")
    return await sync_to_async(page_view)(request, actor.pk, sid)


def page_view(request, actor, sid):
    if request.method == "GET" and request.GET.get("template") == "xlsx":
        book = Workbook()
        sheet = book.active
        sheet.title = "Ученики"
        sheet.append(["Имя", "Логин"])
        sheet.column_dimensions["A"].width = 40
        sheet.column_dimensions["B"].width = 26
        sheet.freeze_panes = "A2"
        output = BytesIO()
        book.save(output)
        return HttpResponse(
            output.getvalue(),
            content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": 'attachment; filename="students.xlsx"'},
        )
    error = ""
    credentials = []
    if request.method == "POST":
        nonce = request.POST.get("submission")
        if not nonce or nonce not in request.session.get("student_forms", []):
            return redirect("admin_students")
        try:
            credentials = save(request, actor, sid)
            request.session["student_forms"] = [v for v in request.session["student_forms"] if v != nonce]
            if not credentials:
                return redirect("admin_students")
        except IntegrityError:
            error = "Логин уже занят или данные конфликтуют. Изменения не сохранены."
        except ValueError as exc:
            error = str(exc) if request.POST.get("action") in ("create", "import") else "Проверьте выбор ученика."
    nonce = secrets.token_hex(16)
    if not credentials:
        request.session["student_forms"] = request.session.get("student_forms", [])[-9:] + [nonce]
    q = request.GET.get("q", "").strip()[:120].replace(chr(0), "")
    with connection.cursor() as cursor:
        cursor.execute(STUDENTS + """
            and (strpos(lower(a.display_name), lower(%s)) > 0
                 or strpos(lower(coalesce(a.student_login,a.username)), lower(%s)) > 0)
            order by a.display_name,a.id""", [q, q])
        page = Paginator(cursor.fetchall(), 30).get_page(request.GET.get("page"))
    return render(request, "admin/students.html", {
        "students": page, "q": q, "error": error, "credentials": credentials, "submission": nonce,
    })
