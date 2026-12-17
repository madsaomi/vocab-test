"""Teacher pages: groups list, group report, student report, and oral checks.

Mirrors src/app/teacher/** (Next.js) using the existing public.* SQL functions.
"""
from datetime import date, datetime, timedelta
import re
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

from asgiref.sync import sync_to_async
from django.db import DatabaseError
from django.http import Http404, QueryDict
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.http import require_GET, require_http_methods
from psycopg import Error as PsycopgError

from apps.core.db import InvalidInput, RateLimited, StateConflict, rpc
from apps.core.validation import NOTE_MAX, UNIT_MAX, InputError, clean_date, clean_text
from apps.accounts.roles import role_required
from apps.core.staff_ui import kpi, paginate, pct, pct_label, plural, search_rows, sort_rows, list_search, staff_list
from apps.learning.views import RATE_LIMITED_MESSAGE, RATE_LIMITED_NOTICE
from apps.pronunciation.service import provider_configured

TASHKENT_TZ = ZoneInfo("Asia/Tashkent")

_UUID_RE = re.compile(r"^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$", re.IGNORECASE)
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

ASSIGNMENT_STATUSES = {
    "open": "Открыто",
    "overdue": "Просрочено",
    "completed": "Выполнено",
}

ASSIGNMENT_STATUS_TONES = {
    "open": "muted",
    "overdue": "bad",
    "completed": "ok",
}

SOURCE_LABELS = {
    "initial": "Первая проверка",
    "retake": "Повторная проверка",
    "review": "Интервальное повторение",
}

VERDICT_LABELS = {
    "correct": "Верно",
    "spelling": "Засчитано с опечаткой",
    "incorrect": "Неверно",
}

VERDICT_TONES = {
    "correct": "ok",
    "spelling": "near",
    "incorrect": "bad",
}

PRONUNCIATION_REPORT_LABELS = {
    "unavailable": "Без оценки произношения",
    "issue": "Замечание к произношению",
    "correct": "Произношение принято",
}

FOCUS_SIGNAL_LABELS = {
    "visibility_hidden": "Вкладка скрыта",
    "window_blur": "Потеря фокуса окна",
    "pagehide": "Уход со страницы",
    "paste_attempt": "Попытка вставки",
}

SESSION_KIND_LABELS = {
    "check": "Первая проверка",
    "followup": "Разбор и повторная проверка",
    "review": "Интервальное повторение",
}

ORAL_RESULT_LABELS = {
    "correct": "Верно",
    "incorrect": "Не засчитано",
    "skipped": "Пропущено",
}

ORAL_RESULT_TONES = {
    "correct": "ok",
    "incorrect": "bad",
    "skipped": "muted",
}

ORAL_PRONUNCIATION_LABELS = {
    "not_checked": "Не оценивалось",
    "clear": "Разборчиво",
    "issue": "Требуется коррекция",
}

ORAL_SPELLING_LABELS = {
    "not_checked": "Не проверялась",
    "correct": "Верно",
    "incorrect": "Есть ошибка",
}


def _display_name(user) -> str:
    return (getattr(user, "display_name", "") or user.get_username() or "").strip()


def _sqlstate(exc: BaseException) -> str | None:
    error = exc if isinstance(exc, PsycopgError) else exc.__cause__
    if isinstance(error, PsycopgError) and error.diag is not None:
        return error.diag.sqlstate
    return None


def _plural_ru(count: int, one: str, few: str, many: str) -> str:
    mod10 = abs(count) % 10
    mod100 = abs(count) % 100
    if mod10 == 1 and mod100 != 11:
        form = one
    elif 2 <= mod10 <= 4 and not (12 <= mod100 <= 14):
        form = few
    else:
        form = many
    return f"{count} {form}"


def _is_date(value: object) -> bool:
    try:
        clean_date(value)
    except InputError:
        return False
    return True


def _default_start(end_iso: str) -> str:
    try:
        start = date.fromisoformat(end_iso) - timedelta(days=29)
    except (ValueError, OverflowError):
        return end_iso
    start_iso = start.isoformat()
    return start_iso if _is_date(start_iso) else end_iso


def _single_param(query, key: str) -> tuple[bool, str | None]:
    if key not in query:
        return False, None
    values = query.getlist(key)
    if len(values) != 1:
        return True, None
    return True, values[0]


def _report_filters(query) -> dict:
    today = datetime.now(TASHKENT_TZ).date().isoformat()
    from_present, raw_from = _single_param(query, "from")
    to_present, raw_to = _single_param(query, "to")

    to_day = raw_to if _is_date(raw_to) else today
    from_day = raw_from if _is_date(raw_from) else _default_start(to_day)
    invalid_period = (
        (from_present and not _is_date(raw_from))
        or (to_present and not _is_date(raw_to))
        or from_day > to_day
    )
    if invalid_period:
        to_day = today
        from_day = _default_start(today)

    _, raw_learner = _single_param(query, "learner")
    learner = raw_learner.lower() if raw_learner and _UUID_RE.fullmatch(raw_learner) else None

    _, raw_unit = _single_param(query, "unit")
    try:
        unit = clean_text(raw_unit, max_len=UNIT_MAX) if isinstance(raw_unit, str) else None
    except InputError:
        unit = None

    _, raw_status = _single_param(query, "status")
    status = raw_status if raw_status in ASSIGNMENT_STATUSES else None

    return {
        "from": from_day,
        "to": to_day,
        "learner": learner,
        "unit": unit,
        "status": status,
        "invalid_period": invalid_period,
    }


def _report_search(filters: dict) -> str:
    params: list[tuple[str, str]] = [
        ("from", filters["from"]),
        ("to", filters["to"]),
    ]
    if filters["unit"]:
        params.append(("unit", filters["unit"]))
    if filters["status"]:
        params.append(("status", filters["status"]))
    return urlencode(params)


def _date_label(iso_date: str | None) -> str:
    if not iso_date:
        return ""
    parts = str(iso_date).split("-")
    if len(parts) == 3:
        return ".".join(reversed(parts))
    return str(iso_date)


def _time_label(iso_ts: str | datetime | None) -> str:
    if not iso_ts:
        return ""
    try:
        if isinstance(iso_ts, datetime):
            dt = iso_ts
        else:
            normalized = iso_ts[:-1] + "+00:00" if iso_ts.endswith("Z") else iso_ts
            dt = datetime.fromisoformat(normalized)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=TASHKENT_TZ)
        else:
            dt = dt.astimezone(TASHKENT_TZ)
    except (TypeError, ValueError):
        return str(iso_ts)
    return dt.strftime("%d.%m.%Y, %H:%M")


def _deadline_label(iso_ts: str | datetime | None) -> str:
    label = _time_label(iso_ts)
    if not label.endswith(", 00:00"):
        return label
    # Midnight is exclusive: name the last day the work is still accepted.
    last_day = datetime.strptime(label, "%d.%m.%Y, %H:%M") - timedelta(days=1)
    return f"до конца дня {last_day:%d.%m.%Y}"


def _ratio_parts(correct, total) -> tuple[str, int | None]:
    if total is None or correct is None:
        return "Нет данных", None
    total_int = int(total)
    if total_int <= 0:
        return "Нет данных", None
    correct_int = int(correct)
    pct = (correct_int * 200 + total_int) // (2 * total_int)
    return f"{pct}% ({correct_int} из {total_int})", pct


def _accuracy_tone(pct: int | None) -> str:
    if pct is None:
        return "muted"
    if pct >= 80:
        return "ok"
    if pct >= 50:
        return "near"
    return "bad"


def _duration_label(seconds: int | None) -> str:
    if not seconds or seconds <= 0:
        return "Нет данных"
    total_sec = int(seconds)
    if total_sec < 60:
        return f"{total_sec} с"
    mins, rem = divmod(total_sec, 60)
    return f"{mins} мин {rem} с" if rem > 0 else f"{mins} мин"


KPI_TONES = {"ok": "ok", "near": "near", "bad": "bad", "muted": ""}

ROW_SORT_KEYS = {
    "name": lambda r: r["name"],
    "completed": lambda r: pct(r["completed"], r["assigned"]),
    "overdue": lambda r: r["overdue"],
    "first": lambda r: r["first_pct"],
    "final": lambda r: r["final_pct"],
    "review": lambda r: r["review_pct"],
    "active": lambda r: r["active_seconds"],
    "interruptions": lambda r: r["interruptions"],
    "paste": lambda r: r["paste_attempts"],
    "notes": lambda r: r["flag_count"],
    "pron": lambda r: r["pron_pct"],
    "group": lambda r: r.get("group_name", ""),
}


def _aggregate(rows):
    """Sums and shares over student rows (one group, or every group of a teacher)."""
    def total(key):
        return sum(row[key] for row in rows)

    def distinct(flag):
        # A student in two groups of the teacher has a row per group but is one person.
        return len({row["id"] for row in rows if flag(row)})

    assigned, completed = total("assigned"), total("completed")
    return {
        "students": distinct(lambda row: True),
        "assigned": assigned,
        "completed": completed,
        "completed_pct": pct(completed, assigned),
        "overdue": total("overdue"),
        "first_pct": pct(total("first_correct"), total("first_total")),
        "first_ratio": _ratio_parts(total("first_correct"), total("first_total"))[0],
        "final_pct": pct(total("final_correct"), total("final_total")),
        "review_pct": pct(total("review_correct"), total("review_total")),
        "attention": distinct(lambda row: row["needs_attention"]),
        "oral": distinct(lambda row: row["suggest_oral_check"]),
        "interruptions": total("interruptions"),
        "paste": total("paste_attempts"),
        "active_seconds": total("active_seconds"),
        "away_seconds": total("away_seconds"),
        "spelling": total("spelling_errors"),
        "pronunciation": total("pronunciation_issues"),
        "pron_students": distinct(lambda row: row["pronunciation_issues"]),
    }


def _agg_kpis(agg, *, lead=None):
    """KPI cards for an aggregate; `lead` replaces the first card (e.g. «Группы» on the overview)."""
    first_tone = _accuracy_tone(agg["first_pct"])
    cards = [
        lead or kpi("Ученики", agg["students"], f"требуют внимания: {agg['attention']}",
                    "near" if agg["attention"] else ""),
        kpi("Выполнено", f"{agg['completed']} из {agg['assigned']}",
            f"{pct_label(agg['completed_pct'])} назначенных заданий",
            bar=agg["completed_pct"] or 0, bar_tone="ok"),
        kpi("Долги", agg["overdue"], "просроченных заданий", "bad" if agg["overdue"] else ""),
        kpi("Точность, 1-я попытка", pct_label(agg["first_pct"]), agg["first_ratio"],
            KPI_TONES[first_tone], bar=agg["first_pct"] or 0, bar_tone=first_tone),
        kpi("Точность, итог", pct_label(agg["final_pct"]), "после разбора ошибок",
            KPI_TONES[_accuracy_tone(agg["final_pct"])], bar=agg["final_pct"] or 0,
            bar_tone=_accuracy_tone(agg["final_pct"])),
        kpi("Повторение", pct_label(agg["review_pct"]), "верных ответов в интервальных повторениях",
            KPI_TONES[_accuracy_tone(agg["review_pct"])], bar=agg["review_pct"] or 0,
            bar_tone=_accuracy_tone(agg["review_pct"])),
        kpi("Активное время", _duration_label(agg["active_seconds"]).replace("Нет данных", "—"), "за период"),
        kpi("Прерывания", agg["interruptions"],
            f"вне окна: {_duration_label(agg['away_seconds']).replace('Нет данных', '—')}",
            "near" if agg["interruptions"] else ""),
        kpi("Вставки", agg["paste"], "попытки вставить текст", "bad" if agg["paste"] else ""),
    ]
    return cards


async def _load_all_groups(request, filters, row_link_query):
    """Reports of every group the teacher has (the RPCs enforce group membership)."""
    raw_groups = (await rpc(request, "list_teacher_groups")) or []
    loaded = []
    for entry in raw_groups:
        try:
            report = await rpc(
                request,
                "teacher_group_report",
                target=(str(entry["id"]), "uuid"),
                from_day=(filters["from"], "date"),
                to_day=(filters["to"], "date"),
                learner=(None, "uuid"),
                unit_name=None,
                assignment_status=None,
            )
        except (DatabaseError, PsycopgError) as exc:
            # The group disappeared between the two calls: skip it, do not fail the page.
            if _sqlstate(exc) == "P0002":
                continue
            raise
        rows = [
            _student_row(item, entry["id"], row_link_query)
            for item in ((report.get("students") or []) if isinstance(report, dict) else [])
        ]
        for row in rows:
            row["group_name"] = entry.get("name", "")
            row["group_id"] = entry["id"]
            row["oral_url"] = reverse("teacher_oral", args=[entry["id"], row["id"]])
        rows.sort(key=_attention_key)
        loaded.append({
            "id": entry["id"],
            "name": entry.get("name", ""),
            "level": entry.get("level", ""),
            "starts_on": entry.get("starts_on", ""),
            "starts_on_label": _date_label(entry.get("starts_on")),
            "url": f"{reverse('teacher_group', args=[entry['id']])}?{row_link_query}",
            "rows": rows,
            "agg": _aggregate(rows),
        })
    return loaded


ATTENTION_PREVIEW = 10


def _students_url(request, show=None):
    """Link to the «Ученики» list, keeping an explicitly chosen report period."""
    params = [("show", show)] if show else []
    params += [(key, request.GET[key]) for key in ("from", "to") if key in request.GET]
    return reverse("teacher_students") + (f"?{urlencode(params)}" if params else "")


GROUP_SORT_KEYS = {
    "name": lambda g: g["name"],
    "level": lambda g: g["level"],
    "start": lambda g: str(g["starts_on"]),
    "students": lambda g: g["agg"]["students"],
    "completed": lambda g: g["agg"]["completed_pct"],
    "overdue": lambda g: g["agg"]["overdue"],
    "first": lambda g: g["agg"]["first_pct"],
    "final": lambda g: g["agg"]["final_pct"],
    "review": lambda g: g["agg"]["review_pct"],
    "attention": lambda g: g["agg"]["attention"],
}


async def _groups_page(request, template, *, page_kind):
    user = await request.auser()
    filters = _report_filters(request.GET)
    rate_limited = request.GET.get("notice") == RATE_LIMITED_NOTICE
    loaded = []
    try:
        loaded = await _load_all_groups(request, filters, _report_search(filters))
    except RateLimited:
        rate_limited = True

    all_rows = [row for group_data in loaded for row in group_data["rows"]]
    agg = _aggregate(all_rows)
    groups_sorted, sort_key, sort_dir = sort_rows(loaded, request, GROUP_SORT_KEYS)
    lead = kpi("Группы", len(loaded), f"учеников: {agg['students']}",
               href=reverse("teacher_groups") if page_kind == "overview" else None)
    attention_rows = sorted((row for row in all_rows if row["needs_attention"]), key=_attention_key)
    context = {
        "student": user,
        "display_name": _display_name(user),
        "groups": groups_sorted,
        "groups_count_label": _plural_ru(len(loaded), "группа", "группы", "групп"),
        "kpis": _agg_kpis(agg, lead=lead) if loaded else [],
        "agg": agg,
        "attention_rows": attention_rows[:ATTENTION_PREVIEW],
        "attention_all_url": _students_url(request, "attention"),
        "attention_total": len(attention_rows),
        "sort_key": sort_key,
        "sort_dir": sort_dir,
        "filters": filters,
        "period_label": f"{_date_label(filters['from'])} — {_date_label(filters['to'])}",
        "period_presets": _period_presets(filters),
        "invalid_period": filters["invalid_period"],
        "rate_limited": rate_limited,
        "rate_limited_message": RATE_LIMITED_MESSAGE,
    }
    return await sync_to_async(render)(request, template, context)


@role_required("teacher")
@require_GET
async def overview(request):
    """Обзор: KPI across all groups of the teacher, the groups side by side, who needs attention."""
    return await _groups_page(request, "teacher/overview.html", page_kind="overview")


@role_required("teacher")
@require_GET
async def groups(request):
    return await _groups_page(request, "teacher/groups.html", page_kind="groups")


STUDENT_TABS = (
    ("all", "Все", None),
    ("attention", "Требуют внимания", lambda row: row["needs_attention"]),
    ("debts", "Долги", lambda row: row["overdue"] > 0),
    ("pron", "Произношение", lambda row: row["pronunciation_issues"] > 0),
)


@role_required("teacher")
@require_GET
async def students(request):
    """«Ученики»: every student of every group of the teacher, with search, tabs and pagination."""
    user = await request.auser()
    filters = _report_filters(request.GET)
    rate_limited = request.GET.get("notice") == RATE_LIMITED_NOTICE
    loaded = []
    try:
        loaded = await _load_all_groups(request, filters, _report_search(filters))
    except RateLimited:
        rate_limited = True

    rows = [row for group_data in loaded for row in group_data["rows"]]
    rows.sort(key=lambda row: (_attention_key(row), row["group_name"].casefold()))
    agg = _aggregate(rows)
    rows, sort_key, sort_dir = sort_rows(rows, request, ROW_SORT_KEYS)
    page_rows, list_ui, pager = staff_list(rows, request, text=lambda row: row["name"], tabs=STUDENT_TABS)
    context = {
        "student": user,
        "display_name": _display_name(user),
        "rows": page_rows,
        "list_ui": list_ui,
        "pager": pager,
        "has_groups": bool(loaded),
        "kpis": [
            kpi("Ученики", agg["students"], f"в группах: {len(loaded)}"),
            kpi("Требуют внимания", agg["attention"], "долги, низкая точность, вставки, прерывания",
                "near" if agg["attention"] else ""),
            kpi("Долги", agg["overdue"], "просроченных заданий", "bad" if agg["overdue"] else ""),
            kpi("Произношение", agg["pron_students"], "учеников с замечаниями", "near" if agg["pron_students"] else ""),
        ] if rows else [],
        "sort_key": sort_key,
        "sort_dir": sort_dir,
        "filters": filters,
        "period_label": f"{_date_label(filters['from'])} — {_date_label(filters['to'])}",
        "period_presets": _period_presets(filters),
        "invalid_period": filters["invalid_period"],
        "rate_limited": rate_limited,
        "rate_limited_message": RATE_LIMITED_MESSAGE,
    }
    return await sync_to_async(render)(request, "teacher/students.html", context)


def _pct_label(pct):
    return f"{pct}%" if pct is not None else "—"


def _pronunciation_numbers(entry):
    """Pronunciation numbers of one student from what `teacher_group_report` returns (exact counts).

    All three counts are final verdicts per word attempt (never the recognition confidence):
    attempts with an assessment = accepted + issues; «без оценки» is counted separately."""
    issues = int(entry.get("pronunciation_issues") or 0)
    unavailable = int(entry.get("pronunciation_unavailable") or 0)
    correct = int(entry.get("pronunciation_correct") or 0)
    graded = correct + issues
    accepted_pct = pct(correct, graded)
    return {
        "pron_graded": graded,
        "pron_correct": correct,
        "pron_issues": issues,
        "pron_unavailable": unavailable,
        "pron_pct": accepted_pct,
        "pron_pct_label": pct_label(accepted_pct),
        "pron_tone": _accuracy_tone(accepted_pct),
    }


def _student_row(entry, group_id, link_query):
    """One student of a group report with attention flags (DESIGN.md: problems first)."""
    assigned = int(entry.get("assigned") or 0)
    completed = int(entry.get("completed") or 0)
    overdue = int(entry.get("overdue") or 0)
    first_correct = int(entry.get("first_correct") or 0)
    first_total = int(entry.get("first_total") or 0)
    final_correct = int(entry.get("final_correct") or 0)
    final_total = int(entry.get("final_total") or 0)
    review_correct = int(entry.get("review_correct") or 0)
    review_total = int(entry.get("review_total") or 0)
    active_seconds = int(entry.get("active_seconds") or 0)
    away_seconds = int(entry.get("away_seconds") or 0)
    interruptions = int(entry.get("interruptions") or 0)
    paste_attempts = int(entry.get("paste_attempts") or 0)
    suggest_oral = bool(entry.get("suggest_oral_check"))

    first_ratio, first_pct = _ratio_parts(first_correct, first_total)
    final_ratio, final_pct = _ratio_parts(final_correct, final_total)
    review_ratio, review_pct = _ratio_parts(review_correct, review_total)

    flags = []
    if overdue:
        flags.append({"text": _plural_ru(overdue, "долг", "долга", "долгов"), "tone": "bad"})
    if first_pct is not None and first_pct < 50:
        flags.append({"text": "низкая точность", "tone": "bad"})
    if paste_attempts:
        flags.append({"text": f"вставки: {paste_attempts}", "tone": "bad"})
    if interruptions:
        away = f" ({_duration_label(away_seconds)})" if away_seconds > 0 else ""
        flags.append({"text": f"прерывания: {interruptions}{away}", "tone": "near"})
    if suggest_oral:
        flags.append({"text": "нужна устная проверка", "tone": "near"})

    return {
        "id": entry["id"],
        "name": entry.get("name", ""),
        "url": f"{reverse('teacher_student', args=[group_id, entry['id']])}?{link_query}",
        "assigned": assigned,
        "completed": completed,
        "overdue": overdue,
        "active_label": _duration_label(active_seconds),
        "away_label": _duration_label(away_seconds) if away_seconds > 0 else None,
        "first_ratio": first_ratio,
        "first_counts": f"{first_correct} из {first_total}",
        "first_pct": first_pct,
        "first_pct_label": _pct_label(first_pct),
        "first_tone": _accuracy_tone(first_pct),
        "final_ratio": final_ratio,
        "final_pct_label": _pct_label(final_pct),
        "final_tone": _accuracy_tone(final_pct),
        "review_ratio": review_ratio,
        "review_pct_label": _pct_label(review_pct),
        "review_tone": _accuracy_tone(review_pct),
        "interruptions": interruptions,
        "paste_attempts": paste_attempts,
        "suggest_oral_check": suggest_oral,
        "has_notes": bool(flags),
        "flags": flags,
        "needs_attention": bool(flags),
        "first_correct": first_correct,
        "first_total": first_total,
        "final_correct": final_correct,
        "final_total": final_total,
        "review_correct": review_correct,
        "review_total": review_total,
        "review_pct": review_pct,
        "final_pct": final_pct,
        "active_seconds": active_seconds,
        "away_seconds": away_seconds,
        "late": int(entry.get("late") or 0),
        "spelling_errors": int(entry.get("spelling_errors") or 0),
        "pronunciation_issues": int(entry.get("pronunciation_issues") or 0),
        **_pronunciation_numbers(entry),
        "flag_count": len(flags),
        "completed_share": pct(completed, assigned) or 0,
    }


def _attention_key(row):
    return (
        0 if row["needs_attention"] else 1,
        -row["overdue"],
        row["first_pct"] if row["first_pct"] is not None else 101,
        row["name"].casefold().replace("ё", "е"),
    )


def _period_presets(filters):
    today = datetime.now(TASHKENT_TZ).date()
    extra = [(key, filters[key]) for key in ("learner", "unit", "status") if filters.get(key)]
    presets = []
    for days, label in ((7, "7 дней"), (30, "30 дней"), (90, "90 дней")):
        start = (today - timedelta(days=days - 1)).isoformat()
        query = urlencode([("from", start), ("to", today.isoformat()), *extra])
        presets.append({
            "label": label,
            "query": query,
            "active": filters["from"] == start and filters["to"] == today.isoformat(),
        })
    return presets


@role_required("teacher")
@require_GET
async def group(request, group_id):
    user = await request.auser()
    filters = _report_filters(request.GET)
    rate_limited = request.GET.get("notice") == RATE_LIMITED_NOTICE
    report = None

    try:
        report = await rpc(
            request,
            "teacher_group_report",
            target=(str(group_id), "uuid"),
            from_day=(filters["from"], "date"),
            to_day=(filters["to"], "date"),
            learner=(filters["learner"], "uuid"),
            unit_name=filters["unit"],
            assignment_status=filters["status"],
        )
    except RateLimited:
        rate_limited = True
    except (DatabaseError, PsycopgError) as exc:
        if _sqlstate(exc) == "P0002":
            raise Http404 from exc
        raise

    if not rate_limited and not report:
        raise Http404("Group report not found")

    units = list(report.get("units") or []) if isinstance(report, dict) else []
    if filters["unit"] and filters["unit"] not in units:
        units.append(filters["unit"])

    roster = list(report.get("roster") or []) if isinstance(report, dict) else []
    link_query = _report_search(filters)

    students = [
        _student_row(entry, group_id, link_query)
        for entry in ((report.get("students") or []) if isinstance(report, dict) else [])
    ]
    students.sort(key=_attention_key)
    attention_count = sum(1 for row in students if row["needs_attention"])
    agg = _aggregate(students)
    students, sort_key, sort_dir = sort_rows(students, request, ROW_SORT_KEYS)
    page_rows, list_ui, pager = staff_list(students, request, text=lambda row: row["name"], tabs=STUDENT_TABS)

    sum_assigned = sum(row["assigned"] for row in students)
    sum_completed = sum(row["completed"] for row in students)
    sum_overdue = sum(row["overdue"] for row in students)
    sum_first_correct = sum(int(e.get("first_correct") or 0) for e in (report.get("students") or [])) if isinstance(report, dict) else 0
    sum_first_total = sum(int(e.get("first_total") or 0) for e in (report.get("students") or [])) if isinstance(report, dict) else 0

    summary = None
    if students:
        group_first_ratio, group_first_pct = _ratio_parts(sum_first_correct, sum_first_total)
        summary = {
            "students_count": len(students),
            "completed_label": f"{sum_completed} из {sum_assigned}" if sum_assigned > 0 else "Нет данных",
            "overdue_count": sum_overdue,
            "overdue_tone": "bad" if sum_overdue > 0 else "muted",
            "first_ratio": group_first_ratio,
            "first_pct_label": _pct_label(group_first_pct),
            "first_tone": _accuracy_tone(group_first_pct),
        }

    period_label = (
        f"{_date_label(report.get('from_day'))} — {_date_label(report.get('to_day'))}"
        if isinstance(report, dict)
        else f"{_date_label(filters['from'])} — {_date_label(filters['to'])}"
    )

    context = {
        "student": user,
        "display_name": _display_name(user),
        "group_id": group_id,
        "report": report,
        "roster": roster,
        "units": units,
        "students": students,
        "rows": page_rows,
        "list_ui": list_ui,
        "pager": pager,
        "attention_count": attention_count,
        "agg": agg,
        "kpis": _agg_kpis(agg) if students else [],
        "sort_key": sort_key,
        "sort_dir": sort_dir,
        "summary": summary,
        "status_choices": list(ASSIGNMENT_STATUSES.items()),
        "filters": filters,
        "period_presets": _period_presets(filters),
        "invalid_period": filters["invalid_period"],
        "has_extra_filters": bool(filters["learner"] or filters["unit"] or filters["status"]),
        "period_label": period_label,
        "rate_limited": rate_limited,
        "rate_limited_message": RATE_LIMITED_MESSAGE,
    }
    return await sync_to_async(render)(request, "teacher/group.html", context)


@role_required("teacher")
@require_GET
async def oral_list(request):
    """Section «Устные проверки»: students recommended for an oral check first, then everyone."""
    user = await request.auser()
    rate_limited = request.GET.get("notice") == RATE_LIMITED_NOTICE
    filters = _report_filters(QueryDict())
    groups_data = []
    try:
        raw_groups = (await rpc(request, "list_teacher_groups")) or []
        for entry in raw_groups:
            report = await rpc(
                request,
                "teacher_group_report",
                target=(str(entry["id"]), "uuid"),
                from_day=(filters["from"], "date"),
                to_day=(filters["to"], "date"),
                learner=(None, "uuid"),
                unit_name=None,
                assignment_status=None,
            )
            rows = [
                _student_row(item, entry["id"], "")
                for item in ((report.get("students") or []) if isinstance(report, dict) else [])
            ]
            for row in rows:
                row["oral_url"] = reverse("teacher_oral", args=[entry["id"], row["id"]])
                row["group_name"] = entry.get("name", "")
            groups_data.append({"name": entry.get("name", ""), "rows": rows})
    except RateLimited:
        rate_limited = True

    all_rows = [row for group_data in groups_data for row in group_data["rows"]]
    recommended = sorted((row for row in all_rows if row["suggest_oral_check"]), key=_attention_key)
    _agg_oral = _aggregate(all_rows)
    others = sorted(
        (row for row in all_rows if not row["suggest_oral_check"]),
        key=lambda row: (row["group_name"].casefold(), row["name"].casefold()),
    )
    recommended_page, rec_ui, rec_pager = staff_list(recommended, request, text=lambda row: row["name"], page_param="rpage")
    others_page, oth_ui, oth_pager = staff_list(others, request, text=lambda row: row["name"])
    list_ui = {**oth_ui, "empty": not recommended_page and not others_page, "total": len(all_rows),
               "matched": rec_ui["matched"] + oth_ui["matched"]}
    context = {
        "student": user,
        "display_name": _display_name(user),
        "recommended": recommended_page,
        "kpis": [
            kpi("Рекомендованы", len(recommended), "по числу прерываний за 30 дней", "near" if recommended else ""),
            kpi("Всего учеников", len(all_rows), f"в группах: {len(groups_data)}"),
            kpi("Прерывания", _agg_oral["interruptions"], "уходы со страницы и потеря фокуса"),
            kpi("Вставки", _agg_oral["paste"], "попытки вставить текст", "bad" if _agg_oral["paste"] else ""),
            kpi("Активное время", _duration_label(_agg_oral["active_seconds"]).replace("Нет данных", "—"), "за 30 дней"),
        ],
        "others": others_page,
        "recommended_total": rec_ui["matched"],
        "others_total": oth_ui["matched"],
        "recommended_pager": rec_pager,
        "others_pager": oth_pager,
        "list_ui": list_ui,
        "has_groups": bool(groups_data),
        "rate_limited": rate_limited,
        "rate_limited_message": RATE_LIMITED_MESSAGE,
    }
    return await sync_to_async(render)(request, "teacher/oral_list.html", context)


@role_required("teacher")
@require_GET
async def student(request, group_id, student_id):
    user = await request.auser()
    filters = _report_filters(request.GET)
    rate_limited = request.GET.get("notice") == RATE_LIMITED_NOTICE
    report = None

    try:
        report = await rpc(
            request,
            "teacher_student_report",
            target=(str(group_id), "uuid"),
            learner=(str(student_id), "uuid"),
            from_day=(filters["from"], "date"),
            to_day=(filters["to"], "date"),
            unit_name=filters["unit"],
            assignment_status=filters["status"],
        )
    except RateLimited:
        rate_limited = True
    except (DatabaseError, PsycopgError) as exc:
        if _sqlstate(exc) == "P0002":
            raise Http404 from exc
        raise

    if not rate_limited and not report:
        raise Http404("Student report not found")

    stats_row = None
    if isinstance(report, dict) and not rate_limited:
        try:
            group_report = await rpc(
                request,
                "teacher_group_report",
                target=(str(group_id), "uuid"),
                from_day=(filters["from"], "date"),
                to_day=(filters["to"], "date"),
                learner=(str(student_id), "uuid"),
                unit_name=filters["unit"],
                assignment_status=filters["status"],
            )
            entries = (group_report.get("students") or []) if isinstance(group_report, dict) else []
            if entries:
                stats_row = _student_row(entries[0], group_id, "")
        except (RateLimited, StateConflict):
            stats_row = None

    assignments = []
    problem_words = []
    future_reviews = []
    focus_summary = None
    focus_events = []
    attempts = []

    if isinstance(report, dict):
        for item in report.get("assignments") or []:
            status_key = item.get("status", "open")
            first_ratio, first_pct = _ratio_parts(item.get("first_correct"), item.get("first_total"))
            final_ratio, final_pct = _ratio_parts(item.get("final_correct"), item.get("final_total"))
            assignments.append({
                "id": item.get("id"),
                "date": item.get("date", ""),
                "date_label": _date_label(item.get("date")),
                "study_day": item.get("study_day"),
                "deadline_at": item.get("deadline_at", ""),
                "deadline_label": _deadline_label(item.get("deadline_at")),
                "completed_at": item.get("completed_at"),
                "completed_label": _time_label(item.get("completed_at")) if item.get("completed_at") else None,
                "status": status_key,
                "status_label": ASSIGNMENT_STATUSES.get(status_key, status_key),
                "status_tone": ASSIGNMENT_STATUS_TONES.get(status_key, "muted"),
                "cal_class": "cal-" + ASSIGNMENT_STATUS_TONES.get(status_key, "muted"),
                "first_ratio": first_ratio,
                "first_share": first_pct or 0,
                "first_known": first_pct is not None,
                "final_share": final_pct or 0,
                "final_known": final_pct is not None,
                "first_tone": _accuracy_tone(first_pct),
                "final_ratio": final_ratio,
                "final_tone": _accuracy_tone(final_pct),
                "attempts": int(item.get("attempts") or 0),
            })

        for word in report.get("problem_words") or []:
            problem_words.append({
                "sense_id": word.get("sense_id"),
                "word": word.get("word", ""),
                "translation": word.get("translation", ""),
                "incorrect": int(word.get("incorrect") or 0),
                "spelling": int(word.get("spelling") or 0),
                "pronunciation_issues": int(word.get("pronunciation_issues") or 0),
            })

        for review in report.get("future_reviews") or []:
            future_reviews.append({
                "word": review.get("word", ""),
                "translation": review.get("translation", ""),
                "due_at": review.get("due_at", ""),
                "due_label": _time_label(review.get("due_at")),
            })

        raw_focus = report.get("focus_summary") or {}
        active_seconds = int(raw_focus.get("active_seconds") or 0)
        away_seconds = int(raw_focus.get("away_seconds") or 0)
        interruptions = int(raw_focus.get("interruptions") or 0)
        paste_attempts = int(raw_focus.get("paste_attempts") or 0)
        focus_summary = {
            "active_label": _duration_label(active_seconds),
            "interruptions": interruptions,
            "away_label": (
                "Меньше секунды"
                if interruptions > 0 and away_seconds == 0
                else _duration_label(away_seconds)
            ),
            "paste_attempts": paste_attempts,
            "suggest_oral_check": bool(raw_focus.get("suggest_oral_check")),
        }

        for event in report.get("focus_events") or []:
            duration_ms = int(event.get("duration_ms") or 0)
            if duration_ms <= 0:
                duration_str = None
            elif duration_ms < 1000:
                duration_str = "меньше секунды"
            else:
                duration_str = _duration_label((duration_ms + 500) // 1000)

            kind = event.get("session_kind", "")
            signal = event.get("signal", "")
            focus_events.append({
                "id": event.get("id"),
                "started_at": event.get("started_at", ""),
                "started_label": _time_label(event.get("started_at")),
                "session_kind_label": SESSION_KIND_LABELS.get(kind, kind),
                "signal_label": FOCUS_SIGNAL_LABELS.get(signal, signal),
                "question": event.get("question"),
                "duration_label": duration_str,
            })

        for attempt in report.get("attempts") or []:
            source = attempt.get("source", "")
            verdict = attempt.get("verdict")
            pron = attempt.get("pronunciation_status")
            attempts.append({
                "id": attempt.get("id"),
                "date": attempt.get("date", ""),
                "date_label": _time_label(attempt.get("date")),
                "source_label": SOURCE_LABELS.get(source, source),
                "word": attempt.get("word", ""),
                "translation": attempt.get("translation", ""),
                "answer": attempt.get("answer") or "—",
                "incorrect": verdict == "incorrect",
                "verdict_label": VERDICT_LABELS.get(verdict, "Нет результата") if verdict else "Нет результата",
                "verdict_tone": VERDICT_TONES.get(verdict, "muted") if verdict else "muted",
                "pronunciation_label": PRONUNCIATION_REPORT_LABELS.get(pron) if pron else None,
                "pronunciation_status": pron or None,
                "pronunciation_tone": {"correct": "ok", "issue": "bad"}.get(pron, "muted"),
            })

    # DESIGN.md §8: everything expanded; long logs are paginated through GET parameters.
    def _local_day(iso_ts):
        if not iso_ts:
            return None
        try:
            normalized = iso_ts[:-1] + "+00:00" if iso_ts.endswith("Z") else iso_ts
            moment = datetime.fromisoformat(normalized)
        except (TypeError, ValueError):
            return None
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=TASHKENT_TZ)
        return moment.astimezone(TASHKENT_TZ).date()

    attempts_by_day = {}
    for attempt in report.get("attempts") or [] if isinstance(report, dict) else []:
        day = _local_day(attempt.get("date"))
        if day is None:
            continue
        slot = attempts_by_day.setdefault(day, [0, 0])
        slot[0 if attempt.get("verdict") in ("correct", "spelling") else 1] += 1
    attempt_bars = [
        {"label": f"{day.day:02d}.{day.month:02d}", "value": counts[0], "value2": counts[1], "tone": "ok"}
        for day, counts in sorted(attempts_by_day.items())
    ][-14:]

    reviews_by_day = {}
    for review in future_reviews:
        day = _local_day(review["due_at"])
        if day is not None:
            reviews_by_day[day] = reviews_by_day.get(day, 0) + 1
    review_bars = [
        {"label": f"{day.day:02d}.{day.month:02d}", "value": count}
        for day, count in sorted(reviews_by_day.items())
    ][:14]

    accuracy_bars = [
        {"label": item["date_label"][:5], "value": item["first_share"], "tone": _accuracy_tone(item["first_share"])}
        for item in reversed(assignments) if item["first_known"]
    ][-14:]

    done = sum(1 for item in assignments if item["status"] == "completed")
    overdue_assignments = sum(1 for item in assignments if item["status"] == "overdue")
    kpis = []
    if stats_row:
        kpis = [
            kpi("Выполнено", f"{stats_row['completed']} из {stats_row['assigned']}",
                f"{pct_label(pct(stats_row['completed'], stats_row['assigned']))} заданий",
                bar=pct(stats_row["completed"], stats_row["assigned"]) or 0, bar_tone="ok"),
            kpi("Долги", stats_row["overdue"], "просроченных заданий", "bad" if stats_row["overdue"] else ""),
            kpi("Точность, 1-я попытка", stats_row["first_pct_label"], stats_row["first_ratio"],
                KPI_TONES[stats_row["first_tone"]], bar=stats_row["first_pct"] or 0, bar_tone=stats_row["first_tone"]),
            kpi("Точность, итог", stats_row["final_pct_label"], stats_row["final_ratio"],
                KPI_TONES[stats_row["final_tone"]], bar=stats_row["final_pct"] or 0, bar_tone=stats_row["final_tone"]),
            kpi("Повторение", stats_row["review_pct_label"], stats_row["review_ratio"],
                KPI_TONES[stats_row["review_tone"]], bar=stats_row["review_pct"] or 0, bar_tone=stats_row["review_tone"]),
        ]
    if focus_summary:
        kpis += [
            kpi("Активное время", focus_summary["active_label"].replace("Нет данных", "—"), "за период"),
            kpi("Прерывания", focus_summary["interruptions"], f"вне окна: {focus_summary['away_label']}".replace("Нет данных", "—"),
                "near" if focus_summary["interruptions"] else ""),
            kpi("Вставки", focus_summary["paste_attempts"], "попытки вставить текст",
                "bad" if focus_summary["paste_attempts"] else ""),
        ]

    # DESIGN.md §9: «Произношение» is expanded on the card. Only the final verdict is shown, never the
    # recognition confidence. Numbers come from the group report row of this student (see
    # `_pronunciation_numbers`); the last result per word comes from the attempts the report returns.
    pron_kpis = []
    summary = report.get("pronunciation_summary") if isinstance(report, dict) else None
    if stats_row and isinstance(summary, dict):
        # The student report returns the same exact counts for the same period; they win over the group row.
        stats_row = {**stats_row, **_pronunciation_numbers({
            "pronunciation_correct": summary.get("correct"),
            "pronunciation_issues": summary.get("issues"),
            "pronunciation_unavailable": summary.get("unavailable"),
        })}
    if stats_row:
        accepted_sub = f"{pct_label(stats_row['pron_pct'])} от попыток с оценкой" if stats_row["pron_graded"] else "оценок пока нет"
        pron_kpis = [
            kpi("Попыток с оценкой", stats_row["pron_graded"], "принято или с замечанием"),
            kpi("Принято", stats_row["pron_correct"], accepted_sub, "ok" if stats_row["pron_correct"] else "",
                bar=stats_row["pron_pct"] or 0, bar_tone=stats_row["pron_tone"]),
            kpi("Замечаний", stats_row["pron_issues"], "попыток с замечанием",
                "near" if stats_row["pron_issues"] else ""),
            kpi("Без оценки", stats_row["pron_unavailable"], "оценка произношения недоступна"),
        ]
    last_pron = {}
    for attempt in attempts:
        if attempt["pronunciation_status"] and attempt["word"].casefold() not in last_pron:
            last_pron[attempt["word"].casefold()] = attempt
    pron_words = []
    for word in sorted((w for w in problem_words if w["pronunciation_issues"] > 0),
                       key=lambda w: (-w["pronunciation_issues"], w["word"].casefold())):
        last = last_pron.get(word["word"].casefold())
        pron_words.append({
            "word": word["word"],
            "translation": word["translation"],
            "issues": word["pronunciation_issues"],
            "last_label": last["pronunciation_label"] if last else None,
            "last_tone": last["pronunciation_tone"] if last else "muted",
            "last_date": last["date_label"] if last else None,
            "last_iso": last["date"] if last else None,
        })
    errors_only = request.GET.get("answers") == "incorrect"
    shown_attempts = [a for a in attempts if a["incorrect"]] if errors_only else attempts
    attempts_page, attempts_pager = paginate(shown_attempts, request, param="page", per_page=15, fragment="#attempts")
    events_page, events_pager = paginate(focus_events, request, param="epage", per_page=10, fragment="#events")

    group_url = f"{reverse('teacher_group', args=[group_id])}?{_report_search(filters)}"
    oral_url = reverse("teacher_oral", args=[group_id, student_id])

    context = {
        "student": user,
        "display_name": _display_name(user),
        "group_id": group_id,
        "student_id": student_id,
        "report": report,
        "stats_row": stats_row,
        "filters": filters,
        "invalid_period": filters["invalid_period"],
        "period_label": f"{_date_label(filters['from'])} — {_date_label(filters['to'])}",
        "status_filter_label": ASSIGNMENT_STATUSES.get(filters["status"]) if filters["status"] else None,
        "group_url": group_url,
        "oral_url": oral_url,
        "assignments": assignments,
        "problem_words": problem_words,
        "future_reviews": future_reviews,
        "focus_summary": focus_summary,
        "focus_events": focus_events,
        "attempts": attempts,
        "voice_on": provider_configured(),
        "pron_kpis": pron_kpis,
        "pron_words": pron_words,
        "kpis": kpis,
        "attempt_bars": attempt_bars,
        "review_bars": review_bars,
        "accuracy_bars": accuracy_bars,
        "errors_only": errors_only,
        "attempts_page": attempts_page,
        "attempts_pager": attempts_pager,
        "events_page": events_page,
        "events_pager": events_pager,
        "assignments_done": done,
        "assignments_overdue": overdue_assignments,
        "rate_limited": rate_limited,
        "rate_limited_message": RATE_LIMITED_MESSAGE,
    }
    return await sync_to_async(render)(request, "teacher/student.html", context)


@role_required("teacher")
@require_http_methods(["GET", "POST"])
async def oral(request, group_id, student_id):
    user = await request.auser()
    oral_url = reverse("teacher_oral", args=[group_id, student_id])
    student_url = reverse("teacher_student", args=[group_id, student_id])

    if request.method == "POST":
        action = request.POST.get("action", "")
        if action == "start":
            try:
                created_id = await rpc(
                    request,
                    "start_oral_check",
                    target_group=(str(group_id), "uuid"),
                    target_student=(str(student_id), "uuid"),
                )
            except RateLimited:
                return redirect(f"{oral_url}?notice={RATE_LIMITED_NOTICE}")
            except StateConflict:
                return redirect(oral_url)
            except (DatabaseError, PsycopgError) as exc:
                if _sqlstate(exc) == "P0002":
                    raise Http404 from exc
                raise

            if created_id:
                return redirect(f"{oral_url}?check={created_id}")
            return redirect(f"{oral_url}?status=empty")

        if action == "finish":
            check_id = (
                request.POST.get("check_id")
                or request.POST.get("check")
                or request.GET.get("check")
                or ""
            ).strip()
            if not _UUID_RE.fullmatch(check_id):
                raise Http404

            try:
                check_data = await rpc(request, "read_oral_check", target=(check_id, "uuid"))
            except RateLimited:
                return redirect(f"{oral_url}?check={check_id}&notice={RATE_LIMITED_NOTICE}")
            except (DatabaseError, PsycopgError) as exc:
                if _sqlstate(exc) == "P0002":
                    raise Http404 from exc
                raise

            if (
                not isinstance(check_data, dict)
                or str(check_data.get("group_id", "")).lower() != str(group_id).lower()
                or str(check_data.get("student_id", "")).lower() != str(student_id).lower()
            ):
                raise Http404

            results = []
            for item in check_data.get("items") or []:
                position = item["position"]
                try:
                    note = clean_text(
                        request.POST.get(f"note-{position}", ""),
                        max_len=NOTE_MAX, min_len=0, allow_newlines=True, label="Заметка",
                    )
                except InputError:
                    return redirect(f"{oral_url}?check={check_id}&status=invalid")
                results.append({
                    "position": int(position),
                    "result": request.POST.get(f"result-{position}", ""),
                    "pronunciation": request.POST.get(f"pronunciation-{position}", "not_checked"),
                    "spelling": request.POST.get(f"spelling-{position}", "not_checked"),
                    "note": note,
                })

            try:
                await rpc(
                    request,
                    "finish_oral_check",
                    target=(check_id, "uuid"),
                    results=results,
                )
            except RateLimited:
                return redirect(f"{oral_url}?check={check_id}&notice={RATE_LIMITED_NOTICE}")
            except StateConflict:
                return redirect(f"{oral_url}?check={check_id}")
            except (DatabaseError, PsycopgError) as exc:
                code = _sqlstate(exc)
                if code == "22023" or isinstance(exc, InvalidInput):
                    return redirect(f"{oral_url}?check={check_id}&status=invalid")
                if code == "P0002":
                    raise Http404 from exc
                raise

            return redirect(f"{oral_url}?check={check_id}&status=saved")

        return redirect(oral_url)

    check_present, raw_check = _single_param(request.GET, "check")
    if check_present and (not raw_check or not _UUID_RE.fullmatch(raw_check)):
        raise Http404
    selected_check_id = raw_check if check_present else None

    status_notice = request.GET.get("status")
    rate_limited = request.GET.get("notice") == RATE_LIMITED_NOTICE
    info = None
    check = None

    try:
        info = await rpc(
            request,
            "read_oral_checks",
            target_group=(str(group_id), "uuid"),
            target_student=(str(student_id), "uuid"),
        )
    except RateLimited:
        rate_limited = True
    except (DatabaseError, PsycopgError) as exc:
        if _sqlstate(exc) == "P0002":
            raise Http404 from exc
        raise

    if not rate_limited and not info:
        raise Http404("Oral check history not found")

    if info and selected_check_id and not rate_limited:
        try:
            check = await rpc(request, "read_oral_check", target=(selected_check_id, "uuid"))
        except RateLimited:
            rate_limited = True
        except (DatabaseError, PsycopgError) as exc:
            if _sqlstate(exc) == "P0002":
                raise Http404 from exc
            raise

        if check is not None:
            if (
                not isinstance(check, dict)
                or str(check.get("group_id", "")).lower() != str(group_id).lower()
                or str(check.get("student_id", "")).lower() != str(student_id).lower()
            ):
                raise Http404

    checks = []
    draft = None
    for entry in (info.get("checks") or []) if isinstance(info, dict) else []:
        entry_id = str(entry["id"])
        finished = bool(entry.get("finished_at"))
        total = int(entry.get("total") or 0)
        correct = entry.get("correct")
        timestamp_iso = entry.get("finished_at") or entry.get("started_at") or ""
        decorated = {
            "id": entry_id,
            "url": f"{oral_url}?check={entry_id}",
            "is_current": bool(selected_check_id and entry_id.lower() == selected_check_id.lower()),
            "finished": finished,
            "timestamp_iso": timestamp_iso,
            "timestamp_label": _time_label(timestamp_iso),
            "total": total,
            "correct": correct,
            "status_text": (
                f"{correct} из {total} верно"
                if finished
                else f"В процессе · {_plural_ru(total, 'слово', 'слова', 'слов')}"
            ),
        }
        checks.append(decorated)
        if not finished and draft is None:
            draft = decorated

    check_items = []
    check_finished = False
    check_correct = 0
    check_total = 0
    if isinstance(check, dict):
        check_finished = bool(check.get("finished_at"))
        for item in check.get("items") or []:
            res = item.get("result")
            pron = item.get("pronunciation")
            spell = item.get("spelling")
            if res == "correct":
                check_correct += 1
            check_items.append({
                "position": item.get("position"),
                "prompt": item.get("prompt", ""),
                "expected": item.get("expected", ""),
                "result": res,
                "result_label": ORAL_RESULT_LABELS.get(res, "") if res else "",
                "result_tone": ORAL_RESULT_TONES.get(res, "muted") if res else "muted",
                "pronunciation": pron,
                "pronunciation_label": (
                    ORAL_PRONUNCIATION_LABELS.get(pron)
                    if pron and pron != "not_checked"
                    else None
                ),
                "spelling": spell,
                "spelling_label": (
                    ORAL_SPELLING_LABELS.get(spell)
                    if spell and spell != "not_checked"
                    else None
                ),
                "note": item.get("note") or "",
            })
        check_total = len(check_items)

    finished_checks = [c for c in checks if c["finished"]]
    right = sum(int(c["correct"] or 0) for c in finished_checks)
    asked = sum(c["total"] for c in finished_checks)
    oral_kpis = [
        kpi("Проверок", len(checks), f"в процессе: {len(checks) - len(finished_checks)}"),
        kpi("Завершено", len(finished_checks), "сохранены результаты"),
        kpi("Верных ответов", f"{right} из {asked}" if asked else "—", "по завершённым проверкам",
            bar=pct(right, asked) or 0, bar_tone="ok"),
        kpi("Последняя проверка", checks[0]["timestamp_label"] if checks else "—",
            checks[0]["status_text"].replace(" верно", " правильных") if checks else "проверок ещё не было"),
    ]

    show_continue_draft = bool(
        draft and (not isinstance(check, dict) or draft["id"].lower() != str(check.get("id", "")).lower())
    )

    context = {
        "student": user,
        "display_name": _display_name(user),
        "group_id": group_id,
        "student_id": student_id,
        "info": info,
        "checks": checks,
        "draft": draft,
        "show_continue_draft": show_continue_draft,
        "kpis": oral_kpis,
        "check": check,
        "check_items": check_items,
        "check_finished": check_finished,
        "check_correct": check_correct,
        "check_total": check_total,
        "check_short_set": isinstance(check, dict) and not check_finished and check_total < 10,
        "status_notice": status_notice,
        "result_choices": list(ORAL_RESULT_LABELS.items()),
        "pronunciation_choices": list(ORAL_PRONUNCIATION_LABELS.items()),
        "spelling_choices": list(ORAL_SPELLING_LABELS.items()),
        "student_url": student_url,
        "oral_url": oral_url,
        "rate_limited": rate_limited,
        "rate_limited_message": RATE_LIMITED_MESSAGE,
    }
    return await sync_to_async(render)(request, "teacher/oral.html", context)
