import re
from datetime import date, datetime
from urllib.parse import urlencode
from uuid import uuid4
from asgiref.sync import sync_to_async
from django.db import DatabaseError
from django.http import Http404
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.http import require_http_methods
from psycopg import Error as PsycopgError
from apps.core.db import InvalidInput, RateLimited, StateConflict, query, rpc
from apps.core.validation import GROUP_TITLE_MAX, LEVEL_MAX, REASON_MAX, InputError, clean_date, clean_text
from apps.accounts.roles import role_required
from apps.core.staff_ui import kpi, pct, sort_rows
from apps.learning.views import RATE_LIMITED_MESSAGE, RATE_LIMITED_NOTICE, _bounded_int, _display_name
from apps.dictionary.views import _own_imports_summary, _vocabulary_stats, level_language
from apps.core.admin_helpers import TASHKENT, UUID_RE, _sqlstate, _date_label, _datetime_label


ISO_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


GROUPS_MESSAGES = {
    "saved": "Группа сохранена.",
    "transferred": "Ученик переведён в другую группу.",
    "transfer_invalid": "Выберите активного ученика и другую группу с активными преподавателем и менеджером.",
    "transfer_conflict": "Состав групп уже изменился. Проверьте, в какой группе ученик сейчас.",
    "transfer_error": "Перевод не выполнен. Состав групп не изменился.",
    "invalid": "Проверьте дату, название, уровень и роли выбранных участников.",
    "duplicate": "Эта форма уже была отправлена. Проверьте список групп.",
    "error": "Сохранение не удалось. Откройте группу и попробуйте снова.",
}


WEEKDAY_LABELS = ("Понедельник", "Вторник", "Среда", "Четверг", "Пятница")


CALENDAR_STATUSES = {
    "before_start": "До старта",
    "review_only": "Без новых слов",
    "pause": "Пауза",
}


def _pg_array(values) -> str:
    # psycopg sends str as "unknown"; PostgreSQL coerces the array literal to uuid[] / smallint[].
    return "{" + ",".join(str(v) for v in values) + "}"


def _iso(value) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    return value.isoformat()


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


WEEKDAY_SHORT = ("Пн", "Вт", "Ср", "Чт", "Пт")


async def _load_groups_data(request):
    raw_groups = await query(
        request,
        "select id, name, level, starts_on, manager_id, words_per_day, teaching_days, prompt_language, prompt_language_enabled "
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
            "language": level_language(group["level"]),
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
    items.sort(key=lambda g: g["language"])  # stable: the chosen order stays inside each language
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
        "group by 1, 2 order by 1, 4, 2",  # units in teaching order: "Unit 10" after "Unit 2"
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
        if request.POST.get("action") == "transfer":
            return await _groups_transfer(request)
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
        "prompt_language": edit_group["prompt_language"] if edit_group else "ru",
        "prompt_language_pending": bool(
            edit_group and edit_group["prompt_language"] != "ru" and not edit_group["prompt_language_enabled"]
        ),
    }

    context = _groups_context(request, user, data, form, {}, status, rate_limited)
    if edit_group is not None:
        context["prompt_fallback_count"] = await rpc(
            request, "group_prompt_fallback_count", target=(str(edit_group["id"]), "uuid"),
        )
        teachers = {row["id"] for row in data["teachers"]}
        managers = {row["id"] for row in data["managers"]}
        context["transfer_students"] = [item for item in context["students"] if item["checked"]]
        context["transfer_groups"] = [
            group for group in data["raw_groups"]
            if group["id"] != edit_group["id"] and group["manager_id"] in managers
            and data["teacher_by_group"].get(group["id"]) in teachers
        ]
    return await sync_to_async(render)(request, "admin/groups.html", context)


async def _groups_transfer(request):
    source = request.POST.get("id", "").strip()
    destination = request.POST.get("destination", "").strip()
    pupil = request.POST.get("student", "").strip()
    edit = source if UUID_RE.fullmatch(source) else ""
    if not edit or not UUID_RE.fullmatch(destination) or not UUID_RE.fullmatch(pupil):
        status = "transfer_invalid"
    else:
        try:
            await rpc(request, "transfer_student", source_group=(source, "uuid"),
                      destination_group=(destination, "uuid"), pupil=(pupil, "uuid"))
        except InvalidInput:
            status = "transfer_invalid"
        except StateConflict:
            status = "transfer_conflict"
        except (DatabaseError, PsycopgError):
            status = "transfer_error"
        else:
            status = "transferred"
    params = {"status": status}
    if edit:
        params["edit"] = edit
    return redirect(f"{reverse('admin_groups')}?{urlencode(params)}")


async def _groups_post(request, user):
    target = request.POST.get("id", "").strip()
    creating = request.POST.get("mode") == "create"
    teacher = request.POST.get("teacher", "").strip()
    manager = request.POST.get("manager", "").strip()
    students = [s for s in request.POST.getlist("students") if s.strip()]
    start_date = request.POST.get("start", "").strip()
    raw_name = request.POST.get("name", "")
    raw_level = request.POST.get("level", "")
    language = request.POST.get("prompt_language") or None
    group_name = _text_or_none(raw_name, GROUP_TITLE_MAX)
    group_level = _text_or_none(raw_level, LEVEL_MAX)

    errors = {}
    if language is not None and language not in ("ru", "uz", "kaa"):
        errors["prompt_language"] = "Выберите один из языков подсказок."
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
            "prompt_language": language if "prompt_language" not in errors else "ru",
        }, errors)

    try:
        await rpc(
            request,
            "save_group_with_prompt_language",
            target=(target, "uuid"),
            creating=creating,
            group_name=group_name,
            group_level=group_level,
            start_date=(start_date, "date"),
            teacher=(teacher, "uuid"),
            manager=(manager, "uuid"),
            students=_pg_array(students),
            language=language,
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
