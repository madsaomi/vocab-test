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

from .legacy import InvalidInput, RateLimited, StateConflict, rpc
from .validation import NOTE_MAX, UNIT_MAX, InputError, clean_date, clean_text
from .roles import role_required
from .views import RATE_LIMITED_MESSAGE, RATE_LIMITED_NOTICE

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


@role_required("teacher")
@require_GET
async def groups(request):
    user = await request.auser()
    rate_limited = request.GET.get("notice") == RATE_LIMITED_NOTICE
    raw_groups = []

    try:
        raw_groups = (await rpc(request, "list_teacher_groups")) or []
    except RateLimited:
        rate_limited = True

    items = [
        {
            "id": entry["id"],
            "name": entry.get("name", ""),
            "level": entry.get("level", ""),
            "starts_on": entry.get("starts_on", ""),
            "starts_on_label": _date_label(entry.get("starts_on")),
            "url": reverse("teacher_group", args=[entry["id"]]),
        }
        for entry in raw_groups
    ]

    context = {
        "student": user,
        "display_name": _display_name(user),
        "groups": items,
        "groups_count_label": _plural_ru(len(items), "группа", "группы", "групп"),
        "rate_limited": rate_limited,
        "rate_limited_message": RATE_LIMITED_MESSAGE,
    }
    return await sync_to_async(render)(request, "teacher/groups.html", context)


def _pct_label(pct):
    return f"{pct}%" if pct is not None else "—"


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
        "attention_count": attention_count,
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
    others = sorted(
        (row for row in all_rows if not row["suggest_oral_check"]),
        key=lambda row: (row["group_name"].casefold(), row["name"].casefold()),
    )
    context = {
        "student": user,
        "display_name": _display_name(user),
        "recommended": recommended,
        "others": others,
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
                "deadline_label": _time_label(item.get("deadline_at")),
                "completed_at": item.get("completed_at"),
                "completed_label": _time_label(item.get("completed_at")) if item.get("completed_at") else None,
                "status": status_key,
                "status_label": ASSIGNMENT_STATUSES.get(status_key, status_key),
                "status_tone": ASSIGNMENT_STATUS_TONES.get(status_key, "muted"),
                "first_ratio": first_ratio,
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
                "verdict_label": VERDICT_LABELS.get(verdict, "Нет результата") if verdict else "Нет результата",
                "verdict_tone": VERDICT_TONES.get(verdict, "muted") if verdict else "muted",
                "pronunciation_label": PRONUNCIATION_REPORT_LABELS.get(pron) if pron else None,
            })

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
