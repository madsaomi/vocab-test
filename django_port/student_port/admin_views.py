"""Admin pages: groups, group calendar, vocabulary import, review settings.

Mirrors src/app/admin/** (Next.js) using the existing public.* SQL functions,
plus :func:`legacy.query` for the direct table reads that PostgREST used to serve.
"""
import hashlib
import json
import re
from datetime import date, datetime
from urllib.parse import urlencode
from uuid import uuid4
from zoneinfo import ZoneInfo

from asgiref.sync import sync_to_async
from django.db import DatabaseError
from django.http import Http404, HttpResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.http import require_http_methods
from psycopg import Error as PsycopgError

from .dictionary_exchange import export_dictionary, prepare_import
from .legacy import InvalidInput, RateLimited, query, rpc
from .validation import (
    GROUP_TITLE_MAX, LEVEL_MAX, REASON_MAX, InputError, clean_date, clean_text,
)
from .roles import role_required
from .staff_ui import kpi, paginate, pct, plural, sort_rows
from .views import RATE_LIMITED_MESSAGE, RATE_LIMITED_NOTICE, _bounded_int, _display_name
from .vocabulary_xlsx import TEMPLATE, VocabularyValidationError, read_vocabulary, vocabulary_error_message

TASHKENT = ZoneInfo("Asia/Tashkent")
UUID_RE = re.compile(r"^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$", re.IGNORECASE)
ISO_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

GROUPS_MESSAGES = {
    "saved": "Группа сохранена.",
    "invalid": "Проверьте дату, название, уровень и роли выбранных участников.",
    "duplicate": "Эта форма уже была отправлена. Проверьте список групп.",
    "error": "Сохранение не удалось. Откройте группу и попробуйте снова.",
}

REVIEW_MESSAGES = {
    "saved": "Настройки повторения сохранены.",
    "invalid": "Введите целые числа в допустимых пределах. Каждый интервал в днях должен быть больше предыдущего.",
    "error": "Сохранить настройки не удалось. Попробуйте ещё раз.",
    "mapping_saved": "Соответствие уровней сохранено.",
    "mapping_invalid": "Укажите уровень длиной до 60 символов и CEFR от A1 до C2. Каждый уровень можно указать только один раз.",
}

WEEKDAY_LABELS = ("Понедельник", "Вторник", "Среда", "Четверг", "Пятница")
CALENDAR_STATUSES = {
    "before_start": "До старта",
    "review_only": "Без новых слов",
    "pause": "Пауза",
}

REVIEW_FIELDS = (
    {"name": "session_limit", "label": "Максимум слов за сессию", "min": 1, "max": 100},
    {"name": "short_minutes", "label": "Первая ступень, минуты", "min": 1, "max": 1439},
    {"name": "day_two", "label": "Вторая ступень, дни", "min": 1, "max": 365},
    {"name": "day_week", "label": "Третья ступень, дни", "min": 1, "max": 365},
    {"name": "day_month", "label": "Четвёртая ступень, дни", "min": 1, "max": 365},
    {"name": "day_extended", "label": "Длительное повторение, дни", "min": 1, "max": 365},
)
CEFR_LEVELS = ("A1", "A2", "B1", "B2", "C1", "C2")
LEVEL_MAX_LENGTH = 60
BLANK_MAPPING_ROWS = 3


def _pg_error(exc):
    return exc.__cause__ or exc


def _sqlstate(exc):
    error = exc if isinstance(exc, PsycopgError) else exc.__cause__
    if isinstance(error, PsycopgError) and error.diag is not None:
        return error.diag.sqlstate
    return None


def _pg_message(exc):
    error = _pg_error(exc)
    diag = getattr(error, "diag", None)
    return getattr(diag, "message_primary", None)


def _pg_array(values) -> str:
    # psycopg sends str as "unknown"; PostgreSQL coerces the array literal to uuid[] / smallint[].
    return "{" + ",".join(str(v) for v in values) + "}"


def _date_label(value) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        parts = value.split("-")
    elif isinstance(value, (date, datetime)):
        parts = [str(value.year), str(value.month).zfill(2), str(value.day).zfill(2)]
    else:
        return str(value)
    return ".".join(reversed(parts)) if len(parts) == 3 else str(value)


def _iso(value) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    return value.isoformat()


def _datetime_label(value) -> str:
    if value is None:
        return ""
    local = value.astimezone(TASHKENT) if isinstance(value, datetime) and value.tzinfo else value
    if isinstance(local, datetime):
        return local.strftime("%d.%m.%Y, %H:%M")
    return _date_label(local)


def _valid_date(value) -> bool:
    # ASCII YYYY-MM-DD inside the allowed window (2020-01-01 .. 2100-12-31).
    try:
        clean_date(value)
    except InputError:
        return False
    return True


def _valid_calendar_date(value) -> bool:
    return _valid_date(value)


def _text_or_none(raw, max_len):
    try:
        return clean_text(raw, max_len=max_len)
    except InputError:
        return None


def _text_error(raw, legacy):
    """Legacy message for empty/too long text, a clearer one for hidden control characters."""
    if isinstance(raw, str) and any(ord(c) < 32 or ord(c) in (0x7F, 0x85) for c in raw.strip()):
        return legacy.rstrip(".") + ", без управляющих символов."
    return legacy


def _date_error(raw, legacy):
    try:
        clean_date(raw)
    except InputError as exc:
        if isinstance(raw, str) and ISO_DATE.fullmatch(raw) and _calendar_valid(raw):
            return str(exc)
    return legacy


def _calendar_valid(raw):
    try:
        date.fromisoformat(raw)
    except ValueError:
        return False
    return True


def _tashkent_today() -> date:
    return datetime.now(TASHKENT).date()


# --------------------------------------------------------------------------- groups


WEEKDAY_SHORT = ("Пн", "Вт", "Ср", "Чт", "Пт")


async def _load_groups_data(request):
    raw_groups = await query(
        request,
        "select id, name, level, starts_on, manager_id, words_per_day, teaching_days "
        "from public.groups order by starts_on, name",
    )
    enrolled_rows = await query(
        request,
        "select group_id, count(*)::int as n from public.enrollments "
        "where withdrawn_at is null group by group_id",
    )
    pause_rows = await query(
        request,
        "select group_id, count(*)::int as n from public.group_pauses where last_day >= %s group by group_id",
        [_tashkent_today().isoformat()],
    )
    raw_profiles = await query(
        request,
        "select id, display_name from public.profiles where active order by display_name",
    )
    raw_roles = await query(request, "select user_id, role::text as role from public.user_roles")
    raw_teacher_groups = await query(request, "select group_id, teacher_id from public.teacher_groups")

    roles_by_user = {}
    for entry in raw_roles:
        roles_by_user.setdefault(entry["user_id"], set()).add(entry["role"])

    def with_role(role):
        return [p for p in raw_profiles if role in roles_by_user.get(p["id"], set())]

    return {
        "raw_groups": raw_groups,
        "teachers": with_role("teacher"),
        "managers": with_role("manager"),
        "students": with_role("student"),
        "teacher_by_group": {e["group_id"]: e["teacher_id"] for e in raw_teacher_groups},
        "name_by_id": {p["id"]: p["display_name"] for p in raw_profiles},
        "enrolled_by_group": {e["group_id"]: e["n"] for e in enrolled_rows},
        "pauses_by_group": {e["group_id"]: e["n"] for e in pause_rows},
    }


def _decorate_groups(data, edit_id):
    items = []
    total_enrolled = sum(data["enrolled_by_group"].values()) or 0
    today_iso = _tashkent_today().isoformat()
    for group in data["raw_groups"]:
        group_id = group["id"]
        teacher_id = data["teacher_by_group"].get(group_id)
        manager_id = group["manager_id"]
        students_count = data["enrolled_by_group"].get(group_id, 0)
        days = sorted(int(d) for d in (group.get("teaching_days") or []))
        items.append({
            "id": group_id,
            "name": group["name"],
            "level": group["level"],
            "starts_on": group["starts_on"],
            "starts_on_label": _date_label(group["starts_on"]),
            "started": _iso(group["starts_on"]) <= today_iso,
            "teacher_label": data["name_by_id"].get(teacher_id),
            "manager_label": data["name_by_id"].get(manager_id) if manager_id else None,
            "students_count": students_count,
            "students_share": pct(students_count, total_enrolled) or 0,
            "words_per_day": group.get("words_per_day"),
            "weekdays_label": " ".join(WEEKDAY_SHORT[d - 1] for d in days if 1 <= d <= 5) or "—",
            "pauses_count": data["pauses_by_group"].get(group_id, 0),
            "calendar_url": reverse("admin_group_calendar", args=[group_id]),
            "edit_url": f"{reverse('admin_groups')}?edit={group_id}",
            "is_current": bool(edit_id) and str(group_id).lower() == edit_id.lower(),
        })
    return items


def _groups_status_url(target, creating, status):
    page = reverse("admin_groups") if creating else f"{reverse('admin_groups')}?edit={target}"
    sep = "&" if "?" in page else "?"
    return f"{page}{sep}status={status}"


def _profile_choices(profiles):
    return [{"id": str(p["id"]), "name": p["display_name"]} for p in profiles]


def _students_choices(students, student_ids):
    return [
        {"id": str(s["id"]), "name": s["display_name"], "checked": str(s["id"]) in student_ids}
        for s in students
    ]


GROUP_SORT_KEYS = {
    "name": lambda g: g["name"],
    "level": lambda g: g["level"],
    "start": lambda g: g["starts_on"],
    "teacher": lambda g: g["teacher_label"],
    "manager": lambda g: g["manager_label"],
    "students": lambda g: g["students_count"],
    "words": lambda g: g["words_per_day"],
    "pauses": lambda g: g["pauses_count"],
}


def _groups_kpis(items, data):
    started = sum(1 for g in items if g["started"])
    enrolled = sum(g["students_count"] for g in items)
    no_teacher = sum(1 for g in items if not g["teacher_label"])
    no_manager = sum(1 for g in items if not g["manager_label"])
    pauses = sum(g["pauses_count"] for g in items)
    words = [g["words_per_day"] for g in items if g["words_per_day"]]
    return [
        kpi("Группы", len(items), f"идут: {started} · до старта: {len(items) - started}"),
        kpi("Учеников в группах", enrolled, f"активных учеников всего: {len(data['students'])}"),
        kpi("Без преподавателя", no_teacher, "нужно назначить" if no_teacher else "у всех назначен",
            "bad" if no_teacher else ""),
        kpi("Без менеджера", no_manager, "нужно назначить" if no_manager else "у всех назначен",
            "bad" if no_manager else ""),
        kpi("Паузы впереди", pauses, "праздники и каникулы в группах"),
        kpi("Слов в день", round(sum(words) / len(words), 1) if words else "—", "в среднем по группам"),
    ]


def _groups_context(request, user, data, form, errors, status="", rate_limited=False):
    edit_id = form["id"] if form.get("mode") == "update" else ""
    items, sort_key, sort_dir = sort_rows(_decorate_groups(data, edit_id), request, GROUP_SORT_KEYS)
    return {
        "student": user,
        "display_name": _display_name(user),
        "status": status if status in GROUPS_MESSAGES else "",
        "status_message": GROUPS_MESSAGES.get(status, ""),
        "rate_limited": rate_limited,
        "rate_limited_message": RATE_LIMITED_MESSAGE,
        "notice_enabled": bool(data["teachers"]) and bool(data["managers"]),
        "groups": items,
        "kpis": _groups_kpis(items, data),
        "sort_key": sort_key,
        "sort_dir": sort_dir,
        "teachers": _profile_choices(data["teachers"]),
        "managers": _profile_choices(data["managers"]),
        "students": _students_choices(data["students"], form.get("student_ids", set())),
        "form": form,
        "editing": form.get("mode") == "update",
        "errors": errors,
    }


# --------------------------------------------------------------------------- overview


async def _own_imports_summary(request):
    """Committed imports visible to this admin. vocabulary_imports RLS shows each admin only
    their own rows, so the KPI is labelled «Ваши импорты» rather than claiming a global count."""
    return await query(
        request,
        "select count(*)::int as n, max(committed_at) as last_at from public.vocabulary_imports "
        "where committed_at is not null",
    )


async def _overview_data(request):
    today_iso = _tashkent_today().isoformat()
    groups_data = await _load_groups_data(request)
    teacher_ids = {tid for tid in groups_data["teacher_by_group"].values()}
    role_rows = await query(
        request,
        "select ur.role::text as role, count(*)::int as n from public.user_roles ur "
        "join public.profiles p on p.id = ur.user_id where p.active group by ur.role",
    )
    enrolled_distinct = await query(
        request,
        "select count(distinct student_id)::int as n from public.enrollments where withdrawn_at is null",
    )
    words = await query(
        request,
        "select content->>'level' as level, content->>'unit' as unit, count(*)::int as words, "
        "min((content->>'day')::int) as first_day, max((content->>'day')::int) as last_day "
        "from (select distinct on (sense_id) content from public.word_versions order by sense_id, version desc) v "
        "group by 1, 2 order by 1, 2",
    )
    imports = await _own_imports_summary(request)
    return {
        "today_iso": today_iso,
        "groups_data": groups_data,
        "teacher_ids": teacher_ids,
        "role_counts": {row["role"]: row["n"] for row in role_rows},
        "enrolled_students": enrolled_distinct[0]["n"] if enrolled_distinct else 0,
        "words": words,
        "imports": imports[0] if imports else {"n": 0, "last_at": None},
    }


def _vocabulary_stats(words):
    """Per-level and per-unit tables of the latest word versions."""
    total = sum(row["words"] for row in words)
    by_level = {}
    for row in words:
        level = by_level.setdefault(row["level"], {"level": row["level"], "words": 0, "units": 0})
        level["words"] += row["words"]
        level["units"] += 1
    levels = [
        {**level, "share": pct(level["words"], total) or 0}
        for level in by_level.values()
    ]
    units = [
        {
            "level": row["level"], "unit": row["unit"], "words": row["words"],
            "days": (f"{row['first_day']}–{row['last_day']}" if row["first_day"] != row["last_day"] else str(row["first_day"])),
            "share": pct(row["words"], total) or 0,
        }
        for row in words
    ]
    return {"total": total, "levels": levels, "units": units}


@role_required("admin")
@require_http_methods(["GET"])
async def overview(request):
    user = await request.auser()
    context = {
        "student": user,
        "display_name": _display_name(user),
        "rate_limited": request.GET.get("notice") == RATE_LIMITED_NOTICE,
        "rate_limited_message": RATE_LIMITED_MESSAGE,
    }
    try:
        data = await _overview_data(request)
    except RateLimited:
        context["rate_limited"] = True
        context["kpis"] = []
        return await sync_to_async(render)(request, "admin/overview.html", context)

    groups_data = data["groups_data"]
    items = _decorate_groups(groups_data, "")
    items, sort_key, sort_dir = sort_rows(items, request, GROUP_SORT_KEYS)
    stats = _vocabulary_stats(data["words"])
    roles = data["role_counts"]
    teachers_total = roles.get("teacher", 0)
    idle_teachers = len([t for t in groups_data["teachers"] if t["id"] not in data["teacher_ids"]])
    started = sum(1 for g in items if g["started"])
    pauses = sum(g["pauses_count"] for g in items)
    attention = []
    for group in items:
        missing = []
        if not group["teacher_label"]:
            missing.append("преподавателя")
        if not group["manager_label"]:
            missing.append("менеджера")
        if not group["students_count"]:
            missing.append("учеников")
        if missing:
            attention.append({"group": group, "text": "Нет " + ", ".join(missing)})
    last_import = data["imports"]["last_at"]
    context.update({
        "kpis": [
            kpi("Группы", len(items), f"идут: {started} · до старта: {len(items) - started}",
                href=reverse("admin_groups")),
            kpi("Ученики", roles.get("student", 0), f"в группах: {data['enrolled_students']}"),
            kpi("Преподаватели", teachers_total, f"без группы: {idle_teachers}"),
            kpi("Менеджеры", roles.get("manager", 0), "активные профили"),
            kpi("Слов в словаре", stats["total"],
                f"уровней: {len(stats['levels'])} · юнитов: {len(stats['units'])}",
                href=reverse("admin_vocabulary")),
            kpi("Паузы впереди", pauses, "в расписаниях групп"),
        ],
        "groups": items,
        "sort_key": sort_key,
        "sort_dir": sort_dir,
        "attention": attention,
        "vocabulary": stats,
        "last_import_label": _datetime_label(last_import),
        "imports_count": data["imports"]["n"],
        "today_label": _date_label(data["today_iso"]),
    })
    return await sync_to_async(render)(request, "admin/overview.html", context)


@role_required("admin")
@require_http_methods(["GET", "POST"])
async def groups(request):
    user = await request.auser()
    if request.method == "POST":
        return await _groups_post(request, user)
    return await _groups_get(request, user)


async def _groups_get(request, user):
    edit_id = request.GET.get("edit", "").strip()
    status = request.GET.get("status", "")
    rate_limited = request.GET.get("notice") == RATE_LIMITED_NOTICE

    data = await _load_groups_data(request)
    edit_group = next(
        (g for g in data["raw_groups"] if str(g["id"]).lower() == edit_id.lower()), None
    ) if edit_id else None

    enrolled = set()
    if edit_group is not None:
        roster = await query(
            request,
            "select student_id from public.enrollments where group_id = %s and withdrawn_at is null",
            [str(edit_group["id"])],
        )
        enrolled = {row["student_id"] for row in roster}

    teacher_id = data["teacher_by_group"].get(edit_group["id"]) if edit_group else None
    form = {
        "id": str(edit_group["id"]) if edit_group else str(uuid4()),
        "mode": "update" if edit_group else "create",
        "name": edit_group["name"] if edit_group else "",
        "level": edit_group["level"] if edit_group else "Beginner",
        "start": _iso(edit_group["starts_on"]) if edit_group else "",
        "teacher": str(teacher_id) if teacher_id else "",
        "manager": str(edit_group["manager_id"]) if edit_group and edit_group["manager_id"] else "",
        "student_ids": {str(s) for s in enrolled},
    }

    context = _groups_context(request, user, data, form, {}, status, rate_limited)
    return await sync_to_async(render)(request, "admin/groups.html", context)


async def _groups_post(request, user):
    target = request.POST.get("id", "").strip()
    creating = request.POST.get("mode") == "create"
    teacher = request.POST.get("teacher", "").strip()
    manager = request.POST.get("manager", "").strip()
    students = [s for s in request.POST.getlist("students") if s.strip()]
    start_date = request.POST.get("start", "").strip()
    raw_name = request.POST.get("name", "")
    raw_level = request.POST.get("level", "")
    group_name = _text_or_none(raw_name, GROUP_TITLE_MAX)
    group_level = _text_or_none(raw_level, LEVEL_MAX)

    errors = {}
    if not UUID_RE.fullmatch(target):
        errors["id"] = "Некорректный идентификатор группы."
    if group_name is None:
        errors["name"] = _text_error(raw_name, "Укажите название длиной до 120 символов.")
        group_name = ""
    if group_level is None:
        errors["level"] = _text_error(raw_level, "Укажите уровень длиной до 60 символов.")
        group_level = ""
    if not _valid_date(start_date):
        errors["start"] = _date_error(start_date, "Укажите корректную дату старта.")
    if not UUID_RE.fullmatch(teacher):
        errors["teacher"] = "Выберите преподавателя."
    if not UUID_RE.fullmatch(manager):
        errors["manager"] = "Выберите менеджера."
    if not all(UUID_RE.fullmatch(s) for s in students):
        errors["students"] = "Выберите корректных учеников."

    # save_group in SQL does not check roles (Next.js only filtered the dropdowns), so a crafted
    # form could make a student the teacher or enrol staff. Check roles here (skeptic finding).
    if not errors:
        role_rows = await query(
            request,
            "select user_id::text as user_id, role::text as role from public.user_roles "
            "where user_id = any(%s::uuid[])",
            [[teacher, manager, *students]],
        )
        held = {}
        for row in role_rows:
            held.setdefault(row["user_id"], set()).add(row["role"])
        if "teacher" not in held.get(teacher.lower(), set()):
            errors["teacher"] = "Выберите преподавателя."
        if "manager" not in held.get(manager.lower(), set()):
            errors["manager"] = "Выберите менеджера."
        if any("student" not in held.get(s.lower(), set()) for s in students):
            errors["students"] = "Выберите корректных учеников."

    if errors:
        return await _groups_render_with_errors(request, user, {
            "id": target, "mode": "update" if not creating else "create",
            "name": group_name, "level": group_level, "start": start_date,
            "teacher": teacher, "manager": manager, "student_ids": set(students),
        }, errors)

    try:
        await rpc(
            request,
            "save_group",
            target=(target, "uuid"),
            creating=creating,
            group_name=group_name,
            group_level=group_level,
            start_date=(start_date, "date"),
            teacher=(teacher, "uuid"),
            manager=(manager, "uuid"),
            students=_pg_array(students),
        )
    except RateLimited:
        return redirect(f"{reverse('admin_groups')}?notice={RATE_LIMITED_NOTICE}")
    except (DatabaseError, PsycopgError) as exc:
        code = _sqlstate(exc)
        if code == "23505" and creating:
            return redirect(_groups_status_url(target, creating, "duplicate"))
        if code in ("22023", "22008") or isinstance(exc, InvalidInput):
            return redirect(_groups_status_url(target, creating, "invalid"))
        return redirect(_groups_status_url(target, creating, "error"))

    return redirect(f"{reverse('admin_groups')}?status=saved")


async def _groups_render_with_errors(request, user, form, errors):
    data = await _load_groups_data(request)
    context = _groups_context(request, user, data, form, errors)
    return await sync_to_async(render)(request, "admin/groups.html", context)


# --------------------------------------------------------------------------- calendar


async def _calendar_context(request, user, group_id, *, checked_weekdays=None, words_value=None,
                            pause_form=None):
    from_day = request.GET.get("from", "")
    status = request.GET.get("status", "")
    rate_limited = request.GET.get("notice") == RATE_LIMITED_NOTICE

    group_rows = await query(
        request,
        "select name, starts_on, words_per_day, teaching_days from public.groups where id = %s",
        [str(group_id)],
    )
    if not group_rows:
        raise Http404("Group not found")
    group = group_rows[0]

    today = _tashkent_today()
    resolved_from = from_day if _valid_calendar_date(from_day) else _iso(group["starts_on"])

    preview = []
    pauses = []
    if not rate_limited:
        preview = await query(
            request,
            "select calendar_date, study_day, new_words, status "
            "from public.preview_group_calendar(%s, %s, %s)",
            [str(group_id), resolved_from, 14],
        )
        pauses = await query(
            request,
            "select id, first_day, last_day, reason from public.group_pauses "
            "where group_id = %s and last_day >= %s order by first_day",
            [str(group_id), today.isoformat()],
        )

    preview_days = []
    for day in preview:
        preview_days.append({
            "calendar_date": day["calendar_date"],
            "date_label": _date_label(day["calendar_date"]),
            "study_day": day["study_day"],
            "new_words": day["new_words"],
            "status": day["status"],
            "status_label": CALENDAR_STATUSES.get(day["status"], day["status"]),
        })

    checked = checked_weekdays if checked_weekdays is not None else set(int(d) for d in group["teaching_days"])
    weekdays = [
        {"value": index, "label": label, "checked": index in checked}
        for index, label in enumerate(WEEKDAY_LABELS, start=1)
    ]

    pauses_list = []
    for pause in pauses:
        first_day = _iso(pause["first_day"])
        pauses_list.append({
            "id": pause["id"],
            "first_day": first_day,
            "last_day": _iso(pause["last_day"]),
            "first_label": _date_label(first_day),
            "last_label": _date_label(pause["last_day"]),
            "reason": pause["reason"],
            "cancelable": first_day > today.isoformat(),
        })

    study_days = [d for d in preview_days if d["study_day"]]
    new_words_total = sum(int(d["new_words"] or 0) for d in study_days)
    pause_days = sum(1 for d in preview_days if d["status"] == "pause")
    selected_days = [w for w in weekdays if w["checked"]]
    kpis = [
        kpi("Слов в учебный день", group["words_per_day"], "по настройкам группы"),
        kpi("Учебных дней в неделю", len(selected_days), " ".join(
            WEEKDAY_SHORT[w["value"] - 1] for w in weekdays if w["checked"]) or "не выбраны"),
        kpi("Учебных дней в окне", len(study_days), f"из {len(preview_days)} показанных"),
        kpi("Новых слов в окне", new_words_total, "по ближайшим 14 дням"),
        kpi("Паузы впереди", len(pauses_list), f"дней паузы в окне: {pause_days}",
            "near" if pauses_list else ""),
    ]
    bars = [
        {"label": str(d["date_label"])[:5], "value": int(d["new_words"] or 0) if d["study_day"] else 0,
         "tone": "" if d["study_day"] else "muted"}
        for d in preview_days
    ]

    return {
        "student": user,
        "display_name": _display_name(user),
        "group_id": group_id,
        "group": {"name": group["name"], "starts_on": _iso(group["starts_on"])},
        "starts_on_label": _date_label(group["starts_on"]),
        "words_value": words_value if words_value is not None else str(group["words_per_day"]),
        "weekdays": weekdays,
        "from_day": resolved_from,
        "preview_days": preview_days,
        "kpis": kpis,
        "bars": bars,
        "today_label": _date_label(today),
        "pauses": pauses_list,
        "status": status,
        "rate_limited": rate_limited,
        "rate_limited_message": RATE_LIMITED_MESSAGE,
        "form": pause_form or {},
        "errors": {},
    }


@role_required("admin")
@require_http_methods(["GET", "POST"])
async def calendar(request, group_id):
    user = await request.auser()
    if request.method == "POST":
        return await _calendar_post(request, user, group_id)
    context = await _calendar_context(request, user, group_id)
    return await sync_to_async(render)(request, "admin/calendar.html", context)


def _calendar_url(group_id, from_day, status=None):
    params = {"from": from_day}
    if status:
        params["status"] = status
    return f"{reverse('admin_group_calendar', args=[group_id])}?{urlencode(params)}"


async def _calendar_post(request, user, group_id):
    mode = request.POST.get("mode", "")
    from_day = request.POST.get("from", "").strip()
    if not _valid_calendar_date(from_day):
        from_day = ""

    if mode == "settings":
        words_raw = request.POST.get("words", "").strip()
        weekday_values = [w for w in request.POST.getlist("weekdays") if w.strip()]
        errors = {}
        words = _bounded_int(words_raw, 1, 100)
        if words is None:
            errors["words"] = "Введите число от 1 до 100."

        weekdays = set()
        for raw in weekday_values:
            weekday = _bounded_int(raw, 1, 5)
            if weekday is not None:
                weekdays.add(weekday)
        if not weekdays or len(weekdays) != len(set(weekday_values)):
            errors["weekdays"] = "Отметьте от 1 до 5 учебных дней."

        if errors:
            context = await _calendar_context(
                request, user, group_id, checked_weekdays=weekdays, words_value=words_raw,
            )
            context["errors"] = errors
            return await sync_to_async(render)(request, "admin/calendar.html", context)

        try:
            await rpc(
                request,
                "configure_group_calendar",
                target=(str(group_id), "uuid"),
                word_count=str(words),
                weekdays=_pg_array(sorted(weekdays)),
            )
        except RateLimited:
            return redirect(f"{_calendar_url(group_id, from_day)}&notice={RATE_LIMITED_NOTICE}")
        except (DatabaseError, PsycopgError):
            return redirect(_calendar_url(group_id, from_day, "error"))
        return redirect(_calendar_url(group_id, from_day, "saved"))

    if mode == "pause":
        first = request.POST.get("first", "").strip()
        last = request.POST.get("last", "").strip()
        raw_reason = request.POST.get("reason", "")
        reason = _text_or_none(raw_reason, REASON_MAX)
        errors = {}
        if not _valid_date(first):
            errors["first"] = _date_error(first, "Укажите корректную дату.")
        if not _valid_date(last):
            errors["last"] = _date_error(last, "Укажите корректную дату.")
        if _valid_date(first) and _valid_date(last):
            if first > last:
                errors["last"] = "Последний день не может быть раньше первого."
            elif (date.fromisoformat(last) - date.fromisoformat(first)).days >= 366:
                errors["last"] = "Пауза не может быть длиннее 366 дней."
        if reason is None:
            errors["reason"] = _text_error(raw_reason, "Укажите причину длиной до 120 символов.")
            reason = ""

        if errors:
            context = await _calendar_context(
                request, user, group_id, pause_form={"first": first, "last": last, "reason": reason},
            )
            context["errors"] = errors
            return await sync_to_async(render)(request, "admin/calendar.html", context)

        try:
            await rpc(
                request,
                "schedule_group_pause",
                target=(str(group_id), "uuid"),
                first_day=(first, "date"),
                last_day=(last, "date"),
                reason=reason,
            )
        except RateLimited:
            return redirect(f"{_calendar_url(group_id, from_day)}&notice={RATE_LIMITED_NOTICE}")
        except (DatabaseError, PsycopgError):
            return redirect(_calendar_url(group_id, from_day, "error"))
        return redirect(_calendar_url(group_id, from_day, "saved"))

    if mode == "cancel":
        pause_id = request.POST.get("pause", "").strip()
        if not UUID_RE.fullmatch(pause_id):
            raise Http404
        try:
            await rpc(
                request,
                "cancel_group_pause",
                target=(str(group_id), "uuid"),
                pause_id=(pause_id, "uuid"),
            )
        except RateLimited:
            return redirect(f"{_calendar_url(group_id, from_day)}&notice={RATE_LIMITED_NOTICE}")
        except (DatabaseError, PsycopgError):
            return redirect(_calendar_url(group_id, from_day, "error"))
        return redirect(_calendar_url(group_id, from_day, "saved"))

    return redirect(_calendar_url(group_id, from_day))


# --------------------------------------------------------------------------- vocabulary


@role_required("admin")
@require_http_methods(["GET"])
async def vocabulary_export(request):
    try:
        snapshot = await rpc(request, "dictionary_snapshot")
    except RateLimited:
        return HttpResponse(RATE_LIMITED_MESSAGE, status=429)
    data, ext = await sync_to_async(export_dictionary, thread_sensitive=False)(snapshot)
    return HttpResponse(
        data, content_type="application/zip" if ext == "zip" else
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="Stanford_Export_v2.0.{ext}"',
                 "Cache-Control": "private, no-store"},
    )


@role_required("admin")
@require_http_methods(["GET"])
async def vocabulary_template(request):
    return HttpResponse(
        await sync_to_async(TEMPLATE.read_bytes, thread_sensitive=False)(),
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{TEMPLATE.name}"'},
    )


@role_required("admin")
@require_http_methods(["GET", "POST"])
async def vocabulary(request):
    user = await request.auser()
    context = {
        "student": user,
        "display_name": _display_name(user),
        "errors": [],
        "rows": [],
        "show_cefr": False,
        "import_id": None,
        "already_published": False,
        "committed": None,
        "rate_limited": False,
        "rate_limited_message": RATE_LIMITED_MESSAGE,
    }

    if request.method == "POST":
        action = request.POST.get("action", "")
        if action == "publish":
            await _publish_vocabulary(request, context)
        else:
            await _preview_vocabulary(request, context)
    try:
        words = await query(
            request,
            "select content->>'level' as level, content->>'unit' as unit, count(*)::int as words, "
            "min((content->>'day')::int) as first_day, max((content->>'day')::int) as last_day "
            "from (select distinct on (sense_id) content from public.word_versions order by sense_id, version desc) v "
            "group by 1, 2 order by 1, 2",
        )
        imports = await _own_imports_summary(request)
    except RateLimited:
        words, imports = [], []
    stats = _vocabulary_stats(words)
    last_at = imports[0]["last_at"] if imports else None
    context["vocabulary"] = stats
    context["kpis"] = [
        kpi("Слов в словаре", stats["total"], "последние версии значений"),
        kpi("Уровней", len(stats["levels"]), "в словаре"),
        kpi("Юнитов", len(stats["units"]), "во всех уровнях"),
        kpi("Ваши импорты", imports[0]["n"] if imports else 0, f"последний: {_datetime_label(last_at) or '—'}"),
    ]
    if context["rows"]:
        context["kpis"].append(kpi("В предпросмотре", len(context["rows"]),
                                   "строк без ошибок" if not context["errors"] else "есть ошибки"))
    if context["errors"]:
        context["kpis"].append(kpi("Ошибок в файле", len(context["errors"]), "исправьте и загрузите снова", "bad"))

    return await sync_to_async(render)(request, "admin/vocabulary.html", context)


async def _preview_vocabulary(request, context):
    upload = request.FILES.get("file")
    if upload is None or not upload.name.lower().endswith(".xlsx"):
        context["errors"] = ["Выберите файл .xlsx."]
        return

    data = upload.read()
    try:
        parsed = await sync_to_async(read_vocabulary, thread_sensitive=False)(data)
    except VocabularyValidationError as exc:
        context["errors"] = [vocabulary_error_message(exc)]
        return

    context["rows"] = parsed["rows"]
    context["is_v2"] = parsed.get("version") == 2
    context["show_cefr"] = any(row.get("cefr") for row in parsed["rows"])
    if parsed["errors"]:
        context["errors"] = parsed["errors"]
        return

    file_hash = hashlib.sha256(data).hexdigest()
    payload = parsed["rows"]
    try:
        if context["is_v2"]:
            snapshot = await rpc(request, "dictionary_snapshot")
            preview, payload, errors = prepare_import(parsed, snapshot, file_hash)
            context.update(rows=preview, errors=errors, compared=True, change_count=len(payload))
            if errors or not payload:
                return
            # A preview may include inherited fields and only a subset of the source rows.
            canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
            file_hash = hashlib.sha256(canonical.encode()).hexdigest()
        staged_id = await rpc(request, "stage_vocabulary", file_hash=file_hash, payload=payload)
    except RateLimited:
        context["errors"] = [RATE_LIMITED_MESSAGE]
        return
    except (DatabaseError, PsycopgError):
        context["errors"] = ["Предпросмотр не сохранён. Проверьте объём строк и повторите загрузку."]
        return

    try:
        status_rows = await query(
            request,
            "select changed_count, committed_at from public.vocabulary_imports where id = %s",
            [str(staged_id)],
        )
    except RateLimited:
        context["errors"] = [RATE_LIMITED_MESSAGE]
        return

    if status_rows and status_rows[0].get("committed_at"):
        context["already_published"] = True
        context["committed"] = status_rows[0].get("changed_count")
    else:
        context["import_id"] = str(staged_id)


async def _publish_vocabulary(request, context):
    raw_id = request.POST.get("id", "").strip()
    if not UUID_RE.fullmatch(raw_id):
        context["errors"] = ["Загрузите файл снова."]
        return
    try:
        changed = await rpc(request, "commit_vocabulary", target=(raw_id, "uuid"))
    except RateLimited:
        context["errors"] = [RATE_LIMITED_MESSAGE]
        return
    except (DatabaseError, PsycopgError) as exc:
        if _sqlstate(exc) == "22023":
            context["errors"] = [_pg_message(exc) or "Импорт не подтверждён. Проверьте права и повторите загрузку."]
        else:
            context["errors"] = ["Импорт не подтверждён. Проверьте права и повторите загрузку."]
        return
    context["committed"] = changed


# --------------------------------------------------------------------------- review


def _ladder(settings):
    steps = (
        ("short_minutes", "мин", "после изучения"),
        ("day_two", "дн.", "закрепление"),
        ("day_week", "дн.", "проверка памяти"),
        ("day_month", "дн.", "A1–B1 → выучено"),
        ("day_extended", "дн.", "B2–C2 → повтор"),
    )
    return [
        {"step": f"Шаг {index}", "value": f"{settings[key]} {unit}", "hint": hint}
        for index, (key, unit, hint) in enumerate(steps, 1)
    ]


def _review_fields(settings, errors=None):
    errors = errors or {}
    return [
        {**field, "value": settings.get(field["name"], ""), "error": errors.get(field["name"], "")}
        for field in REVIEW_FIELDS
    ]


@role_required("admin")
@require_http_methods(["GET", "POST"])
async def review(request):
    user = await request.auser()
    if request.method == "POST":
        action = request.POST.get("action", "")
        if action == "mapping":
            return await _review_mapping_post(request, user)
        return await _review_settings_post(request, user)
    return await _review_get(request, user)


async def _review_load(request):
    try:
        settings = await rpc(request, "get_review_settings")
        mapping = await rpc(request, "get_review_level_mapping")
    except RateLimited:
        raise
    return settings, list(mapping) if isinstance(mapping, list) else []


def _review_render_context(user, settings, mapping_rows, *, errors=None, mapping_error=None,
                           status="", rate_limited=False):
    context = {
        "student": user,
        "display_name": _display_name(user),
        "status": status if status in REVIEW_MESSAGES else "",
        "status_message": REVIEW_MESSAGES.get(status, ""),
        "rate_limited": rate_limited,
        "rate_limited_message": RATE_LIMITED_MESSAGE,
        "errors": errors or {},
        "mapping_error": mapping_error,
        "cefr_levels": CEFR_LEVELS,
    }
    if not rate_limited and settings:
        saved_mapping = [row for row in mapping_rows if row.get("level") and row.get("cefr")]
        by_cefr = {}
        for row in saved_mapping:
            by_cefr.setdefault(row["cefr"], []).append(row["level"])
        try:
            ladder = _ladder(settings)
        except (KeyError, TypeError, ValueError):
            ladder = ()
        context.update({
            "settings": settings,
            "ladder": ladder,
            "kpis": [
                kpi("Лимит сессии", settings.get("session_limit", "—"), "слов за один подход"),
                kpi("Первая ступень", f"{settings.get('short_minutes', '—')} мин", "после изучения слов"),
                kpi("Длительное повторение", f"{settings.get('day_extended', '—')} дн.", "самая длинная ступень"),
                kpi("Уровней сопоставлено", len(saved_mapping), f"CEFR-уровней: {len(by_cefr)} из {len(CEFR_LEVELS)}"),
            ],
            "cefr_summary": [
                {"cefr": cefr, "levels": ", ".join(by_cefr.get(cefr, [])) or "—", "count": len(by_cefr.get(cefr, []))}
                for cefr in CEFR_LEVELS
            ],
            "review_fields": _review_fields(settings, errors),
            "mapping_rows": mapping_rows,
        })
    else:
        context.update({
            "kpis": [],
            "cefr_summary": [],
            "settings": {},
            "ladder": [],
            "review_fields": _review_fields({}, errors),
            "mapping_rows": [{"level": "", "cefr": ""} for _ in range(BLANK_MAPPING_ROWS)],
        })
    return context


async def _review_get(request, user):
    status = request.GET.get("status", "")
    try:
        settings, mapping = await _review_load(request)
    except RateLimited:
        return await sync_to_async(render)(
            request, "admin/review.html", _review_render_context(user, {}, [], rate_limited=True),
        )
    mapping_rows = list(mapping) + [{"level": "", "cefr": ""} for _ in range(BLANK_MAPPING_ROWS)]
    context = _review_render_context(user, settings, mapping_rows, status=status)
    return await sync_to_async(render)(request, "admin/review.html", context)


async def _review_settings_post(request, user):
    values = {}
    errors = {}
    for field in REVIEW_FIELDS:
        raw = request.POST.get(field["name"], "").strip()
        value = _bounded_int(raw, field["min"], field["max"])
        if value is None:
            errors[field["name"]] = f"Введите целое число от {field['min']} до {field['max']}."
            continue
        values[field["name"]] = value

    if not errors and not (
        values["day_two"] < values["day_week"] < values["day_month"] < values["day_extended"]
    ):
        errors["day_two"] = "Каждый интервал в днях должен быть больше предыдущего."

    if errors:
        try:
            settings, mapping = await _review_load(request)
        except RateLimited:
            settings, mapping = {}, []
        settings = dict(settings) if settings else {}
        for field in REVIEW_FIELDS:
            settings[field["name"]] = request.POST.get(field["name"], settings.get(field["name"], ""))
        mapping_rows = list(mapping) + [{"level": "", "cefr": ""} for _ in range(BLANK_MAPPING_ROWS)]
        context = _review_render_context(user, settings, mapping_rows, errors=errors)
        return await sync_to_async(render)(request, "admin/review.html", context)

    try:
        await rpc(request, "update_review_settings", **values)
    except RateLimited:
        return redirect(f"{reverse('admin_review')}?notice={RATE_LIMITED_NOTICE}")
    except (DatabaseError, PsycopgError) as exc:
        if isinstance(exc, InvalidInput) or _sqlstate(exc) in ("22023", "23514"):
            return redirect(f"{reverse('admin_review')}?status=invalid")
        return redirect(f"{reverse('admin_review')}?status=error")
    return redirect(f"{reverse('admin_review')}?status=saved")


async def _review_mapping_post(request, user):
    levels = request.POST.getlist("level")
    cefrs = request.POST.getlist("cefr")
    mapping = []
    seen = set()
    invalid = len(levels) != len(cefrs)
    submitted_rows = []

    if not invalid:
        for index, raw_level in enumerate(levels):
            raw_cefr = cefrs[index]
            try:
                level = clean_text(raw_level, max_len=LEVEL_MAX_LENGTH, min_len=0)
            except InputError:
                level = raw_level.strip().replace("\x00", "")
                invalid = True
            if not level and not raw_cefr:
                continue
            if not level or len(level) > LEVEL_MAX_LENGTH:
                invalid = True
            elif not raw_cefr:
                pass  # empty CEFR removes the row
            elif raw_cefr not in CEFR_LEVELS:
                invalid = True
            else:
                key = level.lower()
                if key in seen:
                    invalid = True
                else:
                    seen.add(key)
                    mapping.append({"level": level, "cefr": raw_cefr})
            submitted_rows.append({"level": level, "cefr": raw_cefr})

    if invalid:
        try:
            settings, saved_mapping = await _review_load(request)
        except RateLimited:
            settings, saved_mapping = {}, []
        rows = submitted_rows + [{"level": "", "cefr": ""} for _ in range(BLANK_MAPPING_ROWS)]
        context = _review_render_context(
            user, settings, rows, mapping_error=REVIEW_MESSAGES["mapping_invalid"],
        )
        return await sync_to_async(render)(request, "admin/review.html", context)

    try:
        await rpc(request, "update_review_level_mapping", mapping=mapping)
    except RateLimited:
        return redirect(f"{reverse('admin_review')}?notice={RATE_LIMITED_NOTICE}")
    except (DatabaseError, PsycopgError) as exc:
        if isinstance(exc, InvalidInput) or _sqlstate(exc) in ("22023", "23514"):
            return redirect(f"{reverse('admin_review')}?status=mapping_invalid")
        return redirect(f"{reverse('admin_review')}?status=error")
    return redirect(f"{reverse('admin_review')}?status=mapping_saved")
