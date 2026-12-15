from collections import defaultdict
from datetime import date, datetime, timedelta
import re
from urllib.parse import urlencode
from uuid import UUID
from zoneinfo import ZoneInfo

from asgiref.sync import sync_to_async
from django.http import Http404
from django.db import DatabaseError
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_POST

from apps.core.db import InvalidInput, RateLimited, StateConflict, rpc
from apps.core.validation import (
    InputError, clean_date, clean_person_name, clean_phone,
)
from apps.accounts.roles import role_required
from apps.core.staff_ui import kpi, paginate, pct, sort_rows, staff_list
from apps.learning.views import RATE_LIMITED_MESSAGE, _display_name


TASHKENT = ZoneInfo("Asia/Tashkent")
MONTHS = (
    "янв.", "февр.", "мар.", "апр.", "мая", "июн.",
    "июл.", "авг.", "сент.", "окт.", "нояб.", "дек.",
)
ISO_DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
FORM_UUID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", re.IGNORECASE)
GUARDIAN_FLASH = "manager_guardian_link_result"
ASSIGNMENT_STATUSES = {
    "overdue": ("Просрочено", "tone-bad"),
    "pending": ("В сроке", "meta"),
    "late": ("Закрыто с опозданием", "tone-near"),
    "completed": ("Закрыто в срок", "tone-ok"),
}
NOTIFICATION_STATUSES = {
    "pending": ("В очереди", "meta"),
    "sent": ("Доставлено", "tone-ok"),
    "failed_retryable": ("Повторная попытка", "tone-near"),
    "failed_permanent": ("Ошибка доставки", "tone-bad"),
    "dry_run": ("Тестовый режим", "meta"),
}


def _date_label(value):
    day = date.fromisoformat(value) if isinstance(value, str) else value
    return f"{day.day} {MONTHS[day.month - 1]} {day.year} г."


def _local_time(value):
    return datetime.fromisoformat(value).astimezone(TASHKENT)


def _time_label(value):
    local = _local_time(value)
    return f"{_date_label(local.date())}, {local:%H:%M}"


def _deadline_label(value):
    local = _local_time(value)
    if (local.hour, local.minute) == (0, 0):
        # Midnight is exclusive: name the last day the work is still accepted.
        return f"до конца дня {_date_label(local.date() - timedelta(days=1))}"
    return _time_label(value)


def _period(params):
    parsed = []
    for key in ("from", "to"):
        values = params.getlist(key)
        if not values or values == [""]:
            parsed.append(None)
            continue
        if len(values) != 1:
            return None, None, True
        try:
            parsed.append(clean_date(values[0]))
        except InputError:
            return None, None, True
    start, end = parsed
    return start, end, bool(start and end and start > end)


def _pg_error(exc):
    return exc.__cause__ or exc


async def _load_report(request, start, end, invalid_period):
    if invalid_period or (start is None and end is None):
        return await rpc(request, "manager_dashboard"), invalid_period
    try:
        report = await rpc(
            request,
            "manager_dashboard",
            closed_from=(start, "date"),
            closed_to=(end, "date"),
        )
    except DatabaseError as exc:
        if getattr(_pg_error(exc), "sqlstate", None) != "22023":
            raise
        return await rpc(request, "manager_dashboard"), True
    return report, False


def _decorate_assignment(task):
    label, tone = ASSIGNMENT_STATUSES[task["status"]]
    completed_at = task["completed_at"]
    correct, total = task["correct"], task["total"]
    # As in Next.js: the raw count, and nothing at all while the check is unscored.
    score = f"{correct} из {total}" if correct is not None else ""
    return {
        **task,
        "status_label": label,
        "tone": tone,
        "date_label": _date_label(task["date"]),
        "deadline_label": _deadline_label(task["deadline_at"]),
        "completed_label": _time_label(completed_at) if completed_at else None,
        "score": score,
    }


def _decorate_guardian(guardian, now):
    expires = guardian["code_expires_at"]
    if guardian["linked"] and guardian["telegram"]:
        state, label, tone = "linked", "Telegram подключён", "tone-ok"
    elif expires and _local_time(expires) > now:
        state, label, tone = "pending", f"Ожидает привязки до {_time_label(expires)}", "tone-near"
    else:
        state, label, tone = "unlinked", "Код истёк", "tone-bad"
    return {**guardian, "state": state, "status_label": label, "tone": tone}


def _decorate_notification(item):
    label, tone = NOTIFICATION_STATUSES[item["status"]]
    return {
        **item,
        "status_label": label,
        "tone": tone,
        "date_label": _date_label(item["report_date"]),
        "sent_label": _time_label(item["sent_at"]) if item["sent_at"] else None,
    }


def _dashboard_url(params, fragment="", route="manager"):
    return f"{reverse(route)}?{urlencode(params)}{fragment}"


def _dashboard_context(report, detail_id, selected_id):
    now = timezone.now()
    guardians = [_decorate_guardian(g, now) for g in report.get("guardians", [])]
    guardians_by_student = defaultdict(list)
    linked_guardians = {}
    for guardian in guardians:
        guardians_by_student[guardian["student_id"]].append(guardian)
        if guardian["linked"]:
            linked_guardians[guardian["guardian_id"]] = guardian

    open_by_student = defaultdict(list)
    closed_by_student = defaultdict(list)
    for task in report["assignments"]:
        bucket = closed_by_student if task["completed_at"] is not None else open_by_student
        bucket[task["student_id"]].append(_decorate_assignment(task))

    unlinked_ids = {student["id"] for student in report["unlinked_students"]}
    filters = {"from": report["closed_from"], "to": report["closed_to"]}
    students = []
    for student in report["students"]:
        student_id = student["id"]
        contacts = guardians_by_student[student_id]
        linked = next((g for g in contacts if g["state"] == "linked"), None)
        pending = next((g for g in contacts if g["state"] == "pending"), None)
        primary = linked or pending or (contacts[0] if contacts else None)
        telegram_linked = student_id not in unlinked_ids
        # linked: Telegram is connected; pending: a live code waits for the parent; none: nobody yet
        # (no parent, or only an expired code), the manager has to create a code.
        parent_state = "linked" if telegram_linked else ("pending" if pending else "none")
        label, tone = "Нет Telegram", "meta"
        if telegram_linked:
            label, tone = "Telegram подключён", "tone-ok"
        elif pending:
            label = f"Код до {_time_label(pending['code_expires_at'])}"
            tone = "tone-near"
        student_open = open_by_student[student_id]
        student_closed = closed_by_student[student_id]
        group_names = sorted({task["group_name"] for task in student_open + student_closed})
        students.append({
            **student,
            "has_debt": student["overdue"] > 0 or student["review_overdue"] > 0,
            "telegram_linked": telegram_linked,
            "telegram_label": label,
            "telegram_tone": tone,
            "guardian": primary,
            "guardians": contacts,
            "parent_state": parent_state,
            "parent_names": " ".join(g["name"] for g in contacts),
            "open_tasks": student_open,
            "closed_tasks": student_closed,
            "total_tasks": len(student_open) + len(student_closed),
            "pending": student.get("pending", 0),
            "late": student.get("late", 0),
            "debt_total": student["overdue"] + student["review_overdue"],
            "groups_label": ", ".join(group_names),
            "assignment_sections": (
                ("Открытые задания", student_open, "Открытых заданий нет."),
                ("Закрытые за период", student_closed, "Закрытых заданий за период нет."),
            ),
            "is_detailed": student_id == detail_id,
            "detail_url": _dashboard_url({**filters, "details": student_id}, "#assignments"),
            "link_url": _dashboard_url({"student": student_id}, "#guardian-link", route="manager_parents"),
        })

    students.sort(key=lambda s: (
        -s["overdue"],
        -s["review_overdue"],
        s["name"].casefold().replace("ё", "е"),
        s["name"].casefold(),
        s["id"],
    ))
    debt_count = sum(student["has_debt"] for student in students)
    unlinked_count = len(unlinked_ids)
    parent_students = sorted(
        students,
        key=lambda s: (s["telegram_linked"], s["name"].casefold().replace("ё", "е"), s["id"]),
    )

    selected = next((student for student in students if student["id"] == selected_id), None)
    detailed = next((student for student in students if student["id"] == detail_id), None)
    open_tasks = detailed["open_tasks"] if detailed else []
    closed_tasks = detailed["closed_tasks"] if detailed else []

    return {
        "report": report,
        "today_label": _date_label(report["today"]),
        "students": students,
        "parent_students": parent_students,
        "debt_count": debt_count,
        "total_overdue": sum(student["overdue"] for student in students),
        "total_review_overdue": sum(student["review_overdue"] for student in students),
        "total_pending": sum(student.get("pending", 0) for student in students),
        "total_late": sum(student.get("late", 0) for student in students),
        "filters": filters,
        "unlinked_count": unlinked_count,
        "detailed_student": detailed,
        "close_details_url": _dashboard_url(filters, "#students"),
        "assignment_sections": (
            ("Открытые задания", open_tasks, "Открытых заданий нет."),
            ("Закрытые за период", closed_tasks, "Закрытых заданий за период нет."),
        ),
        "selected_student_id": selected["id"] if selected else "",
        "guardians": guardians,
        "linked_guardians": linked_guardians.values(),
        "notifications": [_decorate_notification(item) for item in report["notifications"]],
    }


MANAGER_SORT_KEYS = {
    "name": lambda s: s["name"],
    "group": lambda s: s["groups_label"] or None,
    "overdue": lambda s: s["overdue"],
    "pending": lambda s: s["pending"],
    "late": lambda s: s["late"],
    "review": lambda s: s["review_overdue"],
    "tasks": lambda s: s["total_tasks"],
    "telegram": lambda s: 1 if s["telegram_linked"] else 0,
}


DEBTOR_TABS = (
    ("all", "Все", None),
    ("debts", "С долгами", lambda s: s["has_debt"]),
    ("overdue", "Просрочено", lambda s: s["overdue"] > 0),
    ("no_parent", "Без привязанного родителя", lambda s: not s["telegram_linked"]),
)
PARENT_TABS = (
    ("all", "Все", None),
    ("linked", "Привязаны", lambda s: s["parent_state"] == "linked"),
    ("pending", "Ждут привязки", lambda s: s["parent_state"] == "pending"),
    ("none", "Без родителя", lambda s: s["parent_state"] == "none"),
)
OVERVIEW_LIST_LIMIT = 10


def _recent_days(today_iso, count):
    today = date.fromisoformat(today_iso)
    return [today - timedelta(days=offset) for offset in range(count - 1, -1, -1)]


def _notification_stats(context, today_iso):
    notifications = context["notifications"]
    week = {day.isoformat() for day in _recent_days(today_iso, 7)}
    in_week = [item for item in notifications if str(item["report_date"]) in week]
    by_status = defaultdict(int)
    for item in notifications:
        by_status[item["status"]] += 1
    per_day = []
    for day in _recent_days(today_iso, 7):
        iso = day.isoformat()
        rows = [item for item in notifications if str(item["report_date"]) == iso]
        sent = sum(1 for item in rows if item["status"] == "sent")
        per_day.append({
            "label": f"{day.day:02d}.{day.month:02d}",
            "value": sent,
            "value2": len(rows) - sent,
            "tone": "ok",
        })
    return {
        "week_count": len(in_week),
        "week_sent": sum(1 for item in in_week if item["status"] == "sent"),
        "week_failed": sum(1 for item in in_week if item["status"].startswith("failed")),
        "capped": len(notifications) >= 30,
        "by_status": [
            {"status": key, "label": NOTIFICATION_STATUSES[key][0], "tone": NOTIFICATION_STATUSES[key][1],
             "count": by_status[key], "share": pct(by_status[key], len(notifications)) or 0}
            for key in NOTIFICATION_STATUSES if by_status.get(key)
        ],
        "per_day": per_day,
    }


def _page_extras(page, request, context):
    """KPI rows, sorting and pagination for each manager screen (DESIGN.md §8)."""
    students = context["students"]
    total = len(students)
    linked = total - context["unlinked_count"]
    stats = _notification_stats(context, context["report"]["today"])
    context["notification_stats"] = stats
    telegram_share = pct(linked, total)

    if page == "debtors":
        rows, sort_key, sort_dir = sort_rows(students, request, MANAGER_SORT_KEYS)
        page_rows, list_ui, pager = staff_list(rows, request, text=lambda s: s["name"], tabs=DEBTOR_TABS)
        context.update({
            "visible_students": page_rows, "list_ui": list_ui, "pager": pager,
            "sort_key": sort_key, "sort_dir": sort_dir,
        })
        context["kpis"] = [
            kpi("Учеников с долгами", context["debt_count"], f"из {total} закреплённых",
                "bad" if context["debt_count"] else "", bar=pct(context["debt_count"], total) or 0, bar_tone="bad"),
            kpi("Просрочено заданий", context["total_overdue"], "не закрыты после дедлайна",
                "bad" if context["total_overdue"] else ""),
            kpi("Долги по повторению", context["total_review_overdue"], "слов ждут повторения",
                "bad" if context["total_review_overdue"] else ""),
            kpi("В сроке", context["total_pending"], "открытые, дедлайн впереди"),
            kpi("Закрыто с опозданием", context["total_late"], "за выбранный период"),
            kpi("Без Telegram", context["unlinked_count"], f"привязано: {linked} из {total}",
                "near" if context["unlinked_count"] else ""),
        ]
    elif page == "parents":
        pending = sum(1 for g in context["guardians"] if g["state"] == "pending")
        guardian_ids = {g["guardian_id"] for g in context["guardians"]}
        chunk, notif_pager = paginate(context["notifications"], request, param="npage", per_page=10, fragment="#notifications")
        page_rows, list_ui, pager = staff_list(
            context["parent_students"], request, text=lambda s: f"{s['name']} {s['parent_names']}",
            tabs=PARENT_TABS, search_label="Поиск по ученику или родителю", fragment="#students",
        )
        context.update({
            "notifications_page": chunk, "notif_pager": notif_pager,
            "parent_rows": page_rows, "list_ui": list_ui, "pager": pager,
        })
        context["kpis"] = [
            kpi("Учеников", total, "закреплено за вами"),
            kpi("Telegram привязан", linked, f"{telegram_share if telegram_share is not None else 0}% учеников",
                "ok" if total and linked == total else "", bar=telegram_share or 0, bar_tone="ok"),
            kpi("Без привязки", context["unlinked_count"], "нужен код привязки",
                "bad" if context["unlinked_count"] else ""),
            kpi("Ждут привязки", pending, "код создан, родитель ещё не ответил", "near" if pending else ""),
            kpi("Родителей", len(guardian_ids), "в карточках учеников"),
            kpi("Доставлено", stats["by_status"] and next(
                (s["count"] for s in stats["by_status"] if s["status"] == "sent"), 0) or 0,
                f"из {len(context['notifications'])} последних уведомлений"),
        ]
    return context


async def _manager_page(request, template, *, with_flash=False, page="debtors"):
    user = await request.auser()
    start, end, invalid_period = _period(request.GET)
    context = {
        "student": user,
        "display_name": _display_name(user),
        "invalid_period": invalid_period,
    }
    try:
        report, context["invalid_period"] = await _load_report(request, start, end, invalid_period)
        context.update(_dashboard_context(
            report, request.GET.get("details"), request.GET.get("student"),
        ))
        _page_extras(page, request, context)
    except RateLimited:
        context["report_error"] = RATE_LIMITED_MESSAGE
    except StateConflict:
        context["report_error"] = "Не удалось загрузить отчёт. Попробуйте ещё раз."

    if with_flash:
        flash = await request.session.apop(GUARDIAN_FLASH, None)
        if flash:
            context["guardian_error"] = flash.get("error")
            if flash.get("code"):
                context["guardian_code"] = flash["code"]
                context["guardian_expires_at"] = flash["expires_at"]
                context["guardian_expires_label"] = _time_label(flash["expires_at"])
    return await sync_to_async(render)(request, template, context)


@never_cache
@require_GET
@role_required("manager")
async def overview(request):
    """Обзор: KPI across all students of the manager, top debtors and parent notifications."""
    user = await request.auser()
    context = {"student": user, "display_name": _display_name(user), "invalid_period": False}
    try:
        report = await rpc(request, "manager_dashboard")
        context.update(_dashboard_context(report, None, None))
    except RateLimited:
        context["report_error"] = RATE_LIMITED_MESSAGE
        return await sync_to_async(render)(request, "manager/overview.html", context)
    except StateConflict:
        context["report_error"] = "Не удалось загрузить отчёт. Попробуйте ещё раз."
        return await sync_to_async(render)(request, "manager/overview.html", context)

    students = context["students"]
    total = len(students)
    linked = total - context["unlinked_count"]
    stats = _notification_stats(context, report["today"])
    debtors = sorted(
        (s for s in students if s["has_debt"]),
        key=lambda s: (-s["debt_total"], s["name"].casefold()),
    )
    open_tasks = sum(len(s["open_tasks"]) for s in students)
    need_code = [s for s in students if s["parent_state"] == "none"]
    context.update({
        "notification_stats": stats,
        "top_debtors": debtors[:OVERVIEW_LIST_LIMIT],
        "debtors_total": len(debtors),
        "debtors_url": f"{reverse('manager')}?show=debts",
        "unlinked_students": need_code[:OVERVIEW_LIST_LIMIT],
        "unlinked_total": len(need_code),
        "unlinked_url": f"{reverse('manager_parents')}?show=none",
        "telegram_share": pct(linked, total) or 0,
        "linked_count": linked,
        "open_tasks": open_tasks,
        "kpis": [
            kpi("Ученики", total, f"заданий открыто: {open_tasks}", href=reverse("manager_parents")),
            kpi("Должники", context["debt_count"], f"{pct(context['debt_count'], total) or 0}% учеников",
                "bad" if context["debt_count"] else "", href=reverse("manager"),
                bar=pct(context["debt_count"], total) or 0, bar_tone="bad"),
            kpi("Просрочено", context["total_overdue"] + context["total_review_overdue"],
                f"заданий: {context['total_overdue']} · повторений: {context['total_review_overdue']}",
                "bad" if context["total_overdue"] or context["total_review_overdue"] else ""),
            kpi("Родители в Telegram", linked, f"без привязки: {context['unlinked_count']}",
                bar=pct(linked, total) or 0, bar_tone="ok"),
            kpi("Уведомлений за 7 дней", stats["week_count"],
                f"доставлено: {stats['week_sent']} · ошибок: {stats['week_failed']}"
                + (" · по последним 30" if stats["capped"] else "")),
        ],
    })
    return await sync_to_async(render)(request, "manager/overview.html", context)


@never_cache
@require_GET
@role_required("manager")
async def dashboard(request):
    """Должники: every student with search, tabs (all / debts / overdue / no parent) and pagination."""
    return await _manager_page(request, "manager/dashboard.html", page="debtors")


@never_cache
@require_GET
@role_required("manager")
async def parents(request):
    """Родители: Telegram linking (unlinked first) and the notification history."""
    return await _manager_page(request, "manager/parents.html", with_flash=True, page="parents")


async def _create_guardian_code(request):
    student_id = request.POST.get("student_id", "")
    existing = request.POST.get("existing_guardian", "").strip()
    name = request.POST.get("guardian_name", "")
    phone = request.POST.get("guardian_phone", "").strip() or None
    if not FORM_UUID.fullmatch(student_id):
        return {"error": "Выберите ученика."}
    if existing and not FORM_UUID.fullmatch(existing):
        return {"error": "Выберите корректного родителя."}
    if not existing:
        try:
            name = clean_person_name(name, label="Имя родителя")
            phone = clean_phone(phone, label="Телефон родителя") if phone else None
        except InputError as exc:
            return {"error": str(exc)}

    try:
        result = await rpc(
            request,
            "create_guardian_link_code",
            target_student=(UUID(student_id), "uuid"),
            guardian_name="" if existing else name,
            guardian_phone=None if existing else phone,
            existing_guardian=(UUID(existing) if existing else None, "uuid"),
        )
    except RateLimited:
        return {"error": RATE_LIMITED_MESSAGE}
    except StateConflict:
        return {"error": "Не удалось создать код привязки. Попробуйте ещё раз."}
    except Http404:
        # SQLSTATE 42501: the student is not this manager's, or the guardian is someone else's.
        return {"error": "Нет прав для привязки этого ученика."}
    except DatabaseError as exc:
        error = _pg_error(exc)
        if isinstance(exc, InvalidInput):
            return {"error": "Проверьте данные родителя и ученика."}
        if getattr(error, "sqlstate", None) != "22023":
            raise
        if getattr(error.diag, "message_primary", None) == "guardian_already_linked":
            return {"error": "Этот родитель уже привязан к ученику."}
        return {"error": "Проверьте данные родителя и ученика."}

    if not result or not result.get("link_code") or not result.get("expires_at"):
        return {"error": "Не удалось создать код привязки."}
    return {"code": result["link_code"], "expires_at": result["expires_at"]}


@require_POST
@role_required("manager")
async def guardian_link(request):
    flash = await _create_guardian_code(request)
    await request.session.aset(GUARDIAN_FLASH, flash)
    return redirect(f"{reverse('manager_parents')}#guardian-link")
