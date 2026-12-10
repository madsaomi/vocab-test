from datetime import date, datetime
import math
from zoneinfo import ZoneInfo

from asgiref.sync import sync_to_async
from django.contrib.auth.decorators import login_required
from django.http import Http404
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_GET, require_http_methods

from .legacy import RateLimited, StateConflict, rpc

TASHKENT_TZ = ZoneInfo("Asia/Tashkent")

RATE_LIMITED_NOTICE = "rate_limited"
RATE_LIMITED_MESSAGE = "Слишком много запросов подряд. Подождите немного и попробуйте снова."

ALLOWED_CHECK_STEPS = frozenset({"start", "write", "skip", "unavailable", "next"})

FOLLOWUP_STATUS_LABELS = {
    "correction": "Идёт разбор ошибок",
    "retake": "Повторная проверка",
    "pause": "Перерыв после двух попыток",
    "result": "Порог пока не набран",
}

FOLLOWUP_CTA_LABELS = {
    "correction": "Продолжить разбор ошибок",
    "retake": "Продолжить повторную проверку",
    "pause": "Вернуться после перерыва",
    "result": "Посмотреть результат повторной проверки",
}

INTERVAL_LABELS = {
    "2h": "Первая ступень",
    "2d": "Вторая ступень",
    "7d": "Третья ступень",
    "30d": "Четвёртая ступень",
    "60d": "Длительное повторение",
}

VERDICT_LABELS = {
    "correct": "Верно",
    "spelling": "Засчитано с опечаткой",
    "incorrect": "Ответ не засчитан",
}

WEEKDAYS_RU = (
    "понедельник",
    "вторник",
    "среда",
    "четверг",
    "пятница",
    "суббота",
    "воскресенье",
)

MONTHS_GEN_RU = (
    "",
    "января",
    "февраля",
    "марта",
    "апреля",
    "мая",
    "июня",
    "июля",
    "августа",
    "сентября",
    "октября",
    "ноября",
    "декабря",
)

MONTHS_SHORT_RU = (
    "",
    "янв.",
    "февр.",
    "мар.",
    "апр.",
    "мая",
    "июн.",
    "июл.",
    "авг.",
    "сент.",
    "окт.",
    "нояб.",
    "дек.",
)


def _display_name(user) -> str:
    return (getattr(user, "display_name", "") or user.get_username() or "").strip()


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


def _word_count(count: int) -> str:
    return _plural_ru(count, "слово", "слова", "слов")


def _assignment_count(count: int) -> str:
    return _plural_ru(count, "задание", "задания", "заданий")


def _format_long_date(iso_date: str) -> str:
    try:
        parsed = date.fromisoformat(iso_date)
    except (TypeError, ValueError):
        return iso_date or ""
    return f"{WEEKDAYS_RU[parsed.weekday()]}, {parsed.day} {MONTHS_GEN_RU[parsed.month]}"


def _format_short_date(iso_date: str) -> str:
    try:
        parsed = date.fromisoformat(iso_date)
    except (TypeError, ValueError):
        return iso_date or ""
    return parsed.strftime("%d.%m.%Y")


def _format_tashkent_dt(iso_ts: str | None) -> str | None:
    if not iso_ts:
        return None
    try:
        normalized = iso_ts[:-1] + "+00:00" if iso_ts.endswith("Z") else iso_ts
        dt = datetime.fromisoformat(normalized)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=TASHKENT_TZ)
        else:
            dt = dt.astimezone(TASHKENT_TZ)
    except (TypeError, ValueError):
        return iso_ts
    return f"{dt.day} {MONTHS_SHORT_RU[dt.month]} {dt.year} г., {dt:%H:%M}"


def _format_duration(minutes: int | None) -> str | None:
    if not minutes or minutes <= 0:
        return None
    if minutes % 1440 == 0:
        return f"{minutes // 1440} дн."
    if minutes % 60 == 0:
        return f"{minutes // 60} ч"
    return f"{minutes} мин"


def _safe_https_url(value: object) -> str | None:
    if isinstance(value, str) and value.startswith("https://"):
        return value
    return None


def _decorate_assignment(item: dict) -> dict:
    assignment_id = item["id"]
    started = bool(item.get("assessment_started"))
    finished = bool(item.get("assessment_finished"))
    followup_state = item.get("followup_state")
    word_total = int(item.get("word_count") or 0)

    if finished:
        status_label = FOLLOWUP_STATUS_LABELS.get(
            followup_state,
            "Порог не набран, нужен разбор ошибок",
        )
        status_tone = "warning"
        primary = {
            "href": reverse("followup", args=[assignment_id]),
            "label": FOLLOWUP_CTA_LABELS.get(followup_state, "Разобрать ошибки"),
        }
        secondary = None
    elif started:
        status_label = "Проверка начата"
        status_tone = "neutral"
        primary = {
            "href": reverse("check", args=[assignment_id]),
            "label": "Продолжить проверку",
        }
        secondary = None
    else:
        status_label = "Не начато"
        status_tone = "neutral"
        primary = {
            "href": reverse("study", args=[assignment_id]),
            "label": "Изучить слова",
        }
        secondary = {
            "href": reverse("check", args=[assignment_id]),
            "label": "Начать проверку",
        }

    return {
        "id": assignment_id,
        "date": item.get("date", ""),
        "short_date": _format_short_date(item.get("date", "")),
        "day": item.get("day"),
        "group": item.get("group", ""),
        "word_count": word_total,
        "word_count_label": _word_count(word_total),
        "assessment_started": started,
        "assessment_finished": finished,
        "followup_state": followup_state,
        "status_label": status_label,
        "status_tone": status_tone,
        "primary": primary,
        "secondary": secondary,
    }


def _decorate_review(data: dict | None) -> dict | None:
    if not isinstance(data, dict):
        return None
    due_count = int(data.get("due_count") or 0)
    mastered_count = int(data.get("mastered_count") or 0)
    active_session_id = data.get("active_session_id")
    next_due_at = data.get("next_due_at")
    circumference = 2 * math.pi * 26
    circumference_str = f"{circumference:.2f}"

    intervals = []
    for idx, entry in enumerate(data.get("intervals") or [], start=1):
        key = entry.get("interval", "")
        correct = int(entry.get("correct") or 0)
        total = int(entry.get("total") or 0)
        percent = round(correct * 100 / total) if total > 0 else None
        dash_str = f"{(circumference * percent / 100):.2f}" if percent else "0"
        if percent is None:
            ring_tone = "ring-primary"
        elif percent >= 80:
            ring_tone = "ring-success"
        elif percent >= 50:
            ring_tone = "ring-primary"
        else:
            ring_tone = "ring-warning"
        intervals.append({
            "index": idx,
            "interval": key,
            "label": INTERVAL_LABELS.get(key, key),
            "duration_label": _format_duration(entry.get("minutes")),
            "correct": correct,
            "total": total,
            "percent": percent,
            "ring_dash": dash_str,
            "ring_circumference": circumference_str,
            "ring_tone": ring_tone,
        })

    return {
        "due_count": due_count,
        "due_count_label": _word_count(due_count),
        "due_active": bool(active_session_id) or due_count > 0,
        "active_session_id": active_session_id,
        "next_due_at": next_due_at,
        "next_due_label": _format_tashkent_dt(next_due_at),
        "mastered_count": mastered_count,
        "intervals": intervals,
        "has_any_results": any(item["total"] > 0 for item in intervals),
    }


def _build_progress(question: int, total: int) -> dict:
    done = max(0, question - 1)
    segments = None
    if 0 < total <= 40:
        segments = [
            "is-done" if idx < done else "is-current" if idx == done else ""
            for idx in range(total)
        ]
    return {
        "question": question,
        "total": total,
        "done": done,
        "segments": segments,
    }


def _build_result_ring(correct: int, total: int, required: int | None, passed: bool) -> dict:
    radius = 70
    circumference = 2 * math.pi * radius
    share = (correct / total) if total > 0 else 0.0
    dash = circumference * share
    mark_deg = f"{((required / total) * 360):.2f}" if required and total > 0 else None
    return {
        "circumference": f"{circumference:.2f}",
        "dash": f"{dash:.2f}",
        "has_progress": share > 0,
        "tone": "ring-success" if passed else "ring-warning",
        "mark_deg": mark_deg,
    }


@login_required
@require_GET
async def today(request):
    user = await request.auser()
    rate_limited = request.GET.get("notice") == RATE_LIMITED_NOTICE
    daily_raw = None
    review_raw = None
    not_student = False

    try:
        daily_raw = await rpc(request, "my_daily_work")
    except RateLimited:
        rate_limited = True
    except Http404:
        not_student = True

    if not not_student and not rate_limited:
        try:
            review_raw = await rpc(request, "review_overview")
        except RateLimited:
            rate_limited = True
        except Http404:
            review_raw = None

    today_iso = (
        daily_raw.get("today")
        if isinstance(daily_raw, dict) and daily_raw.get("today")
        else timezone.localdate().isoformat()
    )
    raw_assignments = daily_raw.get("assignments") if isinstance(daily_raw, dict) else None
    assignments = [_decorate_assignment(item) for item in (raw_assignments or [])]
    todays = [item for item in assignments if item["date"] == today_iso]
    overdue = [item for item in assignments if item["date"] < today_iso]
    review_data = _decorate_review(review_raw)

    if todays:
        hero_mode = "today"
    elif review_data and review_data["due_active"]:
        hero_mode = "review"
    elif overdue:
        hero_mode = "overdue"
    else:
        hero_mode = "done"

    today_words_total = sum(item["word_count"] for item in todays)

    context = {
        "student": user,
        "display_name": _display_name(user),
        "rate_limited": rate_limited,
        "rate_limited_message": RATE_LIMITED_MESSAGE,
        "not_student": not_student,
        "has_dashboard": isinstance(daily_raw, dict),
        "today_iso": today_iso,
        "today_long_date": _format_long_date(today_iso),
        "todays": todays,
        "today_words_label": _word_count(today_words_total),
        "overdue": overdue,
        "overdue_count_label": _assignment_count(len(overdue)),
        "review": review_data,
        "hero_mode": hero_mode,
    }
    return await sync_to_async(render)(request, "today.html", context)


@login_required
@require_GET
async def assignment_redirect(request, assignment_id):
    return redirect("check", assignment_id=assignment_id)


@login_required
@require_GET
async def study(request, assignment_id):
    user = await request.auser()
    assessed_elsewhere = False
    rate_limited = request.GET.get("notice") == RATE_LIMITED_NOTICE
    assignment_data = None

    try:
        assignment_data = await rpc(request, "my_assignment_study", target=str(assignment_id))
    except StateConflict as exc:
        if "Words are being assessed elsewhere" in str(exc):
            assessed_elsewhere = True
        else:
            return redirect("check", assignment_id=assignment_id)
    except RateLimited:
        rate_limited = True

    if not assessed_elsewhere and not rate_limited and not assignment_data:
        raise Http404("Assignment not found")

    words = []
    if isinstance(assignment_data, dict):
        for item in assignment_data.get("words") or []:
            words.append({
                "position": item.get("position"),
                "word": item.get("word", ""),
                "translation": item.get("translation", ""),
                "part_of_speech": item.get("part_of_speech"),
                "definition": item.get("definition"),
                "example_1": item.get("example_1"),
                "example_2": item.get("example_2"),
                "image": _safe_https_url(item.get("image")),
                "audio": _safe_https_url(item.get("audio")),
            })

    context = {
        "student": user,
        "display_name": _display_name(user),
        "assignment_id": assignment_id,
        "assignment": assignment_data,
        "words": words,
        "word_count_label": _word_count(len(words)),
        "assessed_elsewhere": assessed_elsewhere,
        "rate_limited": rate_limited,
        "rate_limited_message": RATE_LIMITED_MESSAGE,
    }
    return await sync_to_async(render)(request, "study.html", context)


@login_required
@require_http_methods(["GET", "POST"])
async def check(request, assignment_id):
    user = await request.auser()

    if request.method == "POST":
        step = request.POST.get("step", "")
        if step not in ALLOWED_CHECK_STEPS:
            return redirect("check", assignment_id=assignment_id)

        try:
            question = int(request.POST.get("question", "0"))
        except (TypeError, ValueError):
            return redirect("check", assignment_id=assignment_id)

        rpc_step = "write" if step == "skip" else step
        if step == "skip":
            written = ""
        elif "answer" in request.POST:
            written = request.POST.get("answer")
        else:
            written = None

        try:
            await rpc(
                request,
                "advance_assignment_check",
                target=str(assignment_id),
                question=question,
                step=rpc_step,
                written=written,
            )
        except RateLimited:
            return redirect(f"{reverse('check', args=[assignment_id])}?notice={RATE_LIMITED_NOTICE}")
        except StateConflict:
            return redirect("check", assignment_id=assignment_id)

        return redirect("check", assignment_id=assignment_id)

    rate_limited = request.GET.get("notice") == RATE_LIMITED_NOTICE
    state = None
    try:
        state = await rpc(request, "read_assignment_check", target=str(assignment_id))
    except StateConflict:
        return redirect("followup", assignment_id=assignment_id)
    except RateLimited:
        rate_limited = True

    if not rate_limited and not state:
        raise Http404("Assignment check not found")

    if isinstance(state, dict) and state.get("phase") == "followup_active":
        return redirect("followup", assignment_id=assignment_id)

    phase = state.get("phase") if isinstance(state, dict) else None
    progress = None
    if isinstance(state, dict) and "question" in state and "total" in state:
        progress = _build_progress(int(state["question"]), int(state["total"]))

    verdict = state.get("verdict") if isinstance(state, dict) else None
    feedback_audio = (
        _safe_https_url(state.get("audio"))
        if phase == "feedback" and isinstance(state, dict)
        else None
    )
    result_ring = None
    if phase == "result" and isinstance(state, dict):
        result_ring = _build_result_ring(
            int(state.get("correct") or 0),
            int(state.get("total") or 0),
            int(state["required"]) if state.get("required") is not None else None,
            bool(state.get("passed")),
        )

    context = {
        "student": user,
        "display_name": _display_name(user),
        "assignment_id": assignment_id,
        "rate_limited": rate_limited,
        "rate_limited_message": RATE_LIMITED_MESSAGE,
        "state": state,
        "phase": phase,
        "progress": progress,
        "verdict_label": VERDICT_LABELS.get(verdict, "") if verdict else "",
        "feedback_audio": feedback_audio,
        "result_ring": result_ring,
    }
    return await sync_to_async(render)(request, "check.html", context)


@login_required
@require_GET
async def followup(request, assignment_id):
    user = await request.auser()
    return await sync_to_async(render)(request, "soon.html", {
        "student": user,
        "display_name": _display_name(user),
        "page_title": "Разбор ошибок и повторная проверка",
        "description": "Этот раздел переносится и скоро появится здесь. Текущий прогресс по заданию сохранён.",
    })


@login_required
@require_GET
async def review(request, session_id=None):
    user = await request.auser()
    return await sync_to_async(render)(request, "soon.html", {
        "student": user,
        "display_name": _display_name(user),
        "page_title": "Интервальное повторение",
        "description": "Раздел повторения переносится и скоро появится здесь. Ваша очередь и сроки повторения сохраняются.",
    })
