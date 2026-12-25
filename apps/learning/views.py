from datetime import date, datetime, timedelta
import difflib
from hashlib import sha256
import math
from pathlib import Path
from zoneinfo import ZoneInfo

from asgiref.sync import sync_to_async
from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.contrib.staticfiles import finders
from django.core.cache import cache
from django.http import Http404, HttpResponse
from django.shortcuts import redirect, render
from django.templatetags.static import static
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_GET, require_http_methods, require_safe

from apps.core.db import RateLimited, StateConflict, rpc
from apps.pronunciation.service import provider_configured, step_context
from apps.core.validation import InputError, clean_answer, clean_int

TASHKENT_TZ = ZoneInfo("Asia/Tashkent")

RATE_LIMITED_NOTICE = "rate_limited"
INVALID_ANSWER_NOTICE = "invalid_answer"
INVALID_ANSWER_MESSAGE = "Введите ответ: от 1 до 250 символов, без управляющих символов."
RATE_LIMITED_MESSAGE = "Слишком много запросов подряд. Подождите немного и попробуйте снова."

ALLOWED_CHECK_STEPS = frozenset({"start", "write", "skip", "unavailable", "next"})
ALLOWED_FOLLOWUP_STEPS = frozenset({
    "start_correction",
    "resume_after_break",
    "correction_write",
    "correction_skip",
    "correction_next",
    "start_retake",
    "write",
    "skip",
    "unavailable",
    "next",
})
ALLOWED_REVIEW_STEPS = frozenset({"write", "skip", "unavailable", "next"})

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
    "spelling": "Почти: одна буква",
    "incorrect": "Неверно",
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
    "сен.",
    "окт.",
    "нояб.",
    "дек.",
)


def _bounded_int(value, low=0, high=10000):
    # ASCII digits only: int() alone accepts "٣", "1_0", " 1" and "+1".
    try:
        return clean_int(value, min=low, max=high)
    except InputError:
        return None


def _written_answer(post):
    """The student's answer from a POST: (written, error). Whitespace-only is an error."""
    if "answer" not in post:
        return None, None
    try:
        return clean_answer(post.get("answer")), None
    except InputError as exc:
        return None, str(exc)


def _invalid_answer_redirect(route, **kwargs):
    return redirect(f"{reverse(route, kwargs=kwargs)}?notice={INVALID_ANSWER_NOTICE}")


def _answer_error(request):
    return INVALID_ANSWER_MESSAGE if request.GET.get("notice") == INVALID_ANSWER_NOTICE else None


async def _skip_pronunciation(request, phase, name, **params):
    """While voice is off, take the step of the «continue without assessment» button for the student."""
    if phase != "pronunciation" or provider_configured():
        return False
    try:
        await rpc(request, name, step="unavailable", written="", **params)
    except (RateLimited, StateConflict):
        return False  # The page with the button is shown instead.
    return True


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


def _missing_answers(state, correct):
    if not state or state.get("phase") != "result" or state.get("passed"):
        return None
    missing = int(state.get("required") or 0) - int(correct or 0)
    return _plural_ru(missing, "ответа", "ответов", "ответов") if missing > 0 else None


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


def _format_tashkent_deadline(iso_ts: str | datetime | None) -> str | None:
    if not iso_ts:
        return None
    try:
        if isinstance(iso_ts, datetime):
            dt = iso_ts
        elif isinstance(iso_ts, str):
            normalized = iso_ts[:-1] + "+00:00" if iso_ts.endswith("Z") else iso_ts
            dt = datetime.fromisoformat(normalized)
        else:
            return None
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=TASHKENT_TZ)
        else:
            dt = dt.astimezone(TASHKENT_TZ)
    except (TypeError, ValueError):
        return None
    if (dt.hour, dt.minute) == (0, 0):
        # Midnight is exclusive: name the last day the work is still accepted.
        dt -= timedelta(days=1)
        return f"до конца дня {dt.day} {MONTHS_GEN_RU[dt.month]} {dt.year} г."
    # Name the local date as well as the hour, including on an overdue assignment.
    return f"до {dt:%H:%M} {dt.day} {MONTHS_GEN_RU[dt.month]} {dt.year} г."


def _append_diff_part(parts: list[dict], text: str, changed: bool) -> None:
    if not text:
        return
    if parts and parts[-1]["changed"] == changed:
        parts[-1]["text"] += text
    else:
        parts.append({"text": text, "changed": changed})


def _diff_spelling(answer: str | None, expected: str | None) -> dict:
    raw_answer = (answer or "").strip()
    raw_expected = (expected or "").strip()
    if not raw_answer or not raw_expected:
        return {
            "answer": [{"text": raw_answer, "changed": False}] if raw_answer else [],
            "expected": [{"text": raw_expected, "changed": False}] if raw_expected else [],
        }

    cmp_answer = raw_answer.lower()
    cmp_expected = raw_expected.lower()
    src_answer = raw_answer if len(cmp_answer) == len(raw_answer) else cmp_answer
    src_expected = raw_expected if len(cmp_expected) == len(raw_expected) else cmp_expected

    matcher = difflib.SequenceMatcher(None, cmp_answer, cmp_expected, autojunk=False)
    answer_parts: list[dict] = []
    expected_parts: list[dict] = []

    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        changed = tag != "equal"
        _append_diff_part(answer_parts, src_answer[i1:i2], changed)
        _append_diff_part(expected_parts, src_expected[j1:j2], changed)

    return {
        "answer": answer_parts,
        "expected": expected_parts,
    }


def _spelling_diff_for_state(phase: str | None, state: dict | None) -> dict | None:
    if (
        phase in ("feedback", "correction_feedback")
        and isinstance(state, dict)
        and state.get("verdict") == "spelling"
    ):
        return _diff_spelling(state.get("answer"), state.get("expected"))
    return None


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


# Index the packaged recordings once. Never probe the filesystem during a lesson.
_BEGINNER_AUDIO = frozenset(
    path.stem for path in (Path(__file__).resolve().parents[2] / "static" / "beginner").glob("*.mp3")
)


def _word_language(place: object) -> str:
    """The language being learned, from a level ("German A1") or a unit ("Lektion 3")."""
    return "de" if str(place or "").startswith(("German", "Lektion")) else "en"


def _listening_audio(word: object, original: object, language: str = "en") -> str | None:
    if isinstance(word, str) and language == "en":  # "orange" must not be read out in English
        normalized = " ".join(word.casefold().replace("’", "'").split())
        key = sha256(normalized.encode()).hexdigest()[:20]
        if key in _BEGINNER_AUDIO:
            return static(f"beginner/{key}.mp3")
    return _safe_https_url(original)


def _seconds_until_check(studied_at: object) -> int | None:
    """Seconds before the check opens (0 when open), None while the cards are not finished."""
    if not settings.CHECK_DELAY_MINUTES:
        return 0
    if not studied_at:
        return None
    if isinstance(studied_at, str):
        studied_at = datetime.fromisoformat(studied_at)
    opens = studied_at + timedelta(minutes=settings.CHECK_DELAY_MINUTES)
    return max(0, math.ceil((opens - timezone.now()).total_seconds()))


async def _check_wait(request, assignment_id) -> int | None:
    if not settings.CHECK_DELAY_MINUTES:
        return 0
    return _seconds_until_check(await rpc(request, "my_assignment_studied_at", target=str(assignment_id)))


def _decorate_assignment(item: dict) -> dict:
    assignment_id = item["id"]
    started = bool(item.get("assessment_started"))
    finished = bool(item.get("assessment_finished"))
    followup_state = item.get("followup_state")
    studied = started or finished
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
        wait = _seconds_until_check(item.get("studied_at"))
        if wait is None:
            secondary = None  # the check opens only after the cards
        elif item.get("studied_at"):
            studied = True
            status_label = "Слова изучены"
            primary, secondary = secondary, {**primary, "label": "Повторить слова"}
            if wait:
                primary["label"] = f"Проверка через {math.ceil(wait / 60)} мин"

    short_date = _format_short_date(item.get("date", ""))
    deadline_at = item.get("deadline") or item.get("deadline_at")
    deadline_time = _format_tashkent_deadline(deadline_at)

    return {
        "id": assignment_id,
        "date": item.get("date", ""),
        "short_date": short_date,
        "deadline_at": deadline_at,
        "deadline_time": deadline_time,
        "deadline_label": deadline_time or short_date,
        "day": item.get("day"),
        "group": item.get("group", ""),
        "word_count": word_total,
        "word_count_label": _word_count(word_total),
        "studied": studied,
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


WEEKDAYS_SHORT = ("пн", "вт", "ср", "чт", "пт", "сб", "вс")


def _decorate_progress(data: dict | None) -> dict | None:
    """Shape public.my_progress_overview() for the dashboard. Real data only (DESIGN.md)."""
    if not isinstance(data, dict):
        return None
    stages = [s for s in data.get("stages") or [] if isinstance(s, dict)]
    mastered = int(data.get("mastered") or 0)
    forecast_raw = [f for f in data.get("forecast") or [] if isinstance(f, dict)]
    peak = max([int(f.get("count") or 0) for f in forecast_raw] + [0])
    forecast = []
    for index, item in enumerate(forecast_raw):
        count = int(item.get("count") or 0)
        try:
            weekday = WEEKDAYS_SHORT[date.fromisoformat(item["day"]).weekday()]
        except (KeyError, ValueError):
            weekday = ""
        forecast.append({
            "day": item.get("day"),
            "label": "сегодня" if index == 0 else weekday,
            "count": count,
            "height": round(100 * count / peak) if peak else 0,
            "today": index == 0,
        })
    activity_raw = [a for a in data.get("activity") or [] if isinstance(a, dict)]
    active_peak = max([int(a.get("count") or 0) for a in activity_raw] + [0])
    cells = []
    for item in activity_raw:
        count = int(item.get("count") or 0)
        level = 0 if not count else min(3, 1 + (3 * count - 1) // max(active_peak, 1))
        cells.append({"day": item.get("day"), "count": count, "level": level})
    streak = int(data.get("streak") or 0)
    has_words = mastered > 0 or any(int(s.get("count") or 0) for s in stages)
    return {
        "stages": [{"label": s.get("label"), "count": int(s.get("count") or 0)} for s in stages],
        "mastered": mastered,
        "in_progress": sum(int(s.get("count") or 0) for s in stages),
        "has_words": has_words,
        "forecast": forecast if peak else [],
        "activity": cells if active_peak else [],
        "active_days": sum(1 for c in cells if c["count"]),
        "streak": streak,
        "streak_label": f"{_plural_ru(streak, 'день', 'дня', 'дней')} подряд" if streak else "",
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


def _pwa_asset(name, content_type):
    source = finders.find(name)
    if source is None:
        raise Http404
    try:
        content = Path(source).read_bytes()
    except FileNotFoundError as exc:
        raise Http404 from exc
    return HttpResponse(content, content_type=content_type, headers={"Cache-Control": "no-cache"})


@require_safe
def service_worker(request):
    response = _pwa_asset("sw.js", "application/javascript")
    response["Service-Worker-Allowed"] = "/"
    return response


@require_safe
def web_manifest(request):
    return _pwa_asset("manifest.webmanifest", "application/manifest+json")


def _today_plan(todays: list[dict], overdue: list[dict], review: dict | None) -> tuple[dict | None, list[dict]]:
    """One main task by priority (DESIGN.md §2) and the remaining rows for «Ещё сегодня».

    Order: unfinished check -> today's lesson -> debts to work through -> review."""
    open_items = sorted(todays, key=lambda i: i["date"]) + sorted(overdue, key=lambda i: i["date"])
    started = [i for i in open_items if i["assessment_started"] and not i["assessment_finished"]]
    fresh_today = [i for i in todays if not i["assessment_started"] and not i["assessment_finished"]]
    debts = [i for i in open_items if i["assessment_finished"] or i in overdue]
    review_due = review if review and review["due_active"] else None

    if started:
        main = {"kind": "check", "item": started[0]}
    elif fresh_today:
        main = {"kind": "lesson", "item": fresh_today[0]}
    elif debts:
        main = {"kind": "debt", "item": debts[0]}
    elif review_due:
        main = {"kind": "review", "item": None}
    else:
        return None, []

    main_item = main["item"]
    rest = []
    for item in open_items:
        if item is main_item:
            continue
        kind = "debt" if (item in overdue or item["assessment_finished"]) else "lesson"
        if item["assessment_started"] and not item["assessment_finished"]:
            kind = "check"
        rest.append({"kind": kind, "item": item})
    if review_due and main["kind"] != "review":
        rest.append({"kind": "review", "item": None})
    return main, rest


REVIEW_EMPTY_NOTICE = "review_empty"


async def _dashboard_progress(request, student_id, review):
    if not review:
        return await rpc(request, "my_progress_overview")
    # The live review query includes the durations used for progress labels.
    minutes = ",".join(str(item["minutes"]) for item in review.get("intervals") or [])
    key = f"progress:v1:{student_id}:{review['progress_day']}:{review['progress_revision']}:{minutes}"
    progress = await cache.aget(key)
    if progress is None:
        progress = await rpc(request, "my_progress_overview")
        if isinstance(progress, dict):
            await cache.aset(key, progress, timeout=60)
    return progress


@login_required
@require_GET
async def today(request):
    user = await request.auser()

    rate_limited = request.GET.get("notice") == RATE_LIMITED_NOTICE
    review_empty = request.GET.get("notice") == REVIEW_EMPTY_NOTICE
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
            review_raw = await rpc(request, "dashboard_review")
        except RateLimited:
            rate_limited = True
        except Http404:
            review_raw = None

    progress_raw = None
    if not not_student and not rate_limited:
        try:
            progress_raw = await _dashboard_progress(request, user.pk, review_raw)
        except RateLimited:
            rate_limited = True
        except Http404:
            progress_raw = None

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
    main_task, more_tasks = _today_plan(todays, overdue, review_data)

    context = {
        "student": user,
        "display_name": _display_name(user),
        "rate_limited": rate_limited,
        "rate_limited_message": RATE_LIMITED_MESSAGE,
        "review_empty": review_empty,
        "not_student": not_student,
        "has_dashboard": isinstance(daily_raw, dict),
        "today_iso": today_iso,
        "today_long_date": _format_long_date(today_iso),
        "main_task": main_task,
        "more_tasks": more_tasks,
        "overdue_count_label": _assignment_count(len(overdue)),
        "review": review_data,
        "progress": _decorate_progress(progress_raw),
    }
    return await sync_to_async(render)(request, "today.html", context)


@login_required
@require_GET
async def assignment_redirect(request, assignment_id):
    return redirect("check", assignment_id=assignment_id)


@login_required
@require_http_methods(["GET", "POST"])
async def study(request, assignment_id):
    user = await request.auser()
    if request.method == "POST":  # the last card: the pause before the check starts now
        await rpc(request, "finish_study", target=str(assignment_id))
        return redirect("check", assignment_id=assignment_id)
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
    word_lang = _word_language((assignment_data or {}).get("level"))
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
                "audio": _listening_audio(item.get("word"), item.get("audio"), word_lang),
                "audio_id": f"word-audio-{item.get('position')}",
                "ipa": item.get("ipa"),
                "forms": item.get("forms"),
            })

    context = {
        "student": user,
        "display_name": _display_name(user),
        "assignment_id": assignment_id,
        "assignment": assignment_data,
        "words": words,
        "word_lang": word_lang,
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

        question = _bounded_int(request.POST.get("question", "0"))
        if question is None:
            return redirect("check", assignment_id=assignment_id)
        if step == "start" and await _check_wait(request, assignment_id) != 0:
            return redirect("check", assignment_id=assignment_id)

        rpc_step = "write" if step == "skip" else step
        if step == "skip":
            written = ""
        else:
            written, answer_error = _written_answer(request.POST)
            if answer_error:
                return _invalid_answer_redirect("check", assignment_id=assignment_id)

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
    wait_seconds = 0
    if phase == "ready":
        wait_seconds = await _check_wait(request, assignment_id)
        if wait_seconds is None:
            return redirect("study", assignment_id=assignment_id)
    if await _skip_pronunciation(
        request, phase, "advance_assignment_check", target=str(assignment_id), question=(state or {}).get("question"),
    ):
        return redirect("check", assignment_id=assignment_id)
    word_lang = _word_language(state and await rpc(request, "my_assignment_level", target=str(assignment_id)))
    progress = None
    if isinstance(state, dict) and "question" in state and "total" in state:
        progress = _build_progress(int(state["question"]), int(state["total"]))

    verdict = state.get("verdict") if isinstance(state, dict) else None
    feedback_audio = (
        _listening_audio(state.get("expected"), state.get("audio"), word_lang)
        if phase == "feedback" and isinstance(state, dict)
        else None
    )
    spelling_diff = _spelling_diff_for_state(phase, state)
    result_ring = None
    if phase == "result" and isinstance(state, dict):
        result_ring = _build_result_ring(
            int(state.get("correct") or 0),
            int(state.get("total") or 0),
            int(state["required"]) if state.get("required") is not None else None,
            bool(state.get("passed")),
        )
    is_last_question = (
        isinstance(state, dict)
        and state.get("question") is not None
        and state.get("question") == state.get("total")
    )
    pronunciation, restore_limited = await step_context(request, state, "check", assignment_id)

    context = {
        "student": user,
        "display_name": _display_name(user),
        "assignment_id": assignment_id,
        "rate_limited": rate_limited or restore_limited,
        "answer_error": _answer_error(request),
        "rate_limited_message": RATE_LIMITED_MESSAGE,
        "state": state,
        "phase": phase,
        "pronunciation": pronunciation,
        "voice_on": provider_configured(),
        "progress": progress,
        "close_url": reverse("today"),
        "progress_label": "Ход проверки",
        "wait_seconds": wait_seconds,
        "wait_label": f"{wait_seconds // 60}:{wait_seconds % 60:02d}",
        "missing_answers": _missing_answers(state, state.get("correct")) if state else None,
        "include_round": False,
        "write_step": "write",
        "skip_step": "skip",
        "show_verdict": True,
        "next_step": "next",
        "next_label": "Показать результат" if is_last_question else "Следующее слово",
        "verdict_label": VERDICT_LABELS.get(verdict, "") if verdict else "",
        "spelling_diff": spelling_diff,
        "feedback_audio": feedback_audio,
        "word_lang": word_lang,
        "result_ring": result_ring,
    }
    return await sync_to_async(render)(request, "check.html", context)


@login_required
@require_http_methods(["GET", "POST"])
async def followup(request, assignment_id):
    user = await request.auser()

    if request.method == "POST":
        step = request.POST.get("step", "")
        if step not in ALLOWED_FOLLOWUP_STEPS:
            return redirect("followup", assignment_id=assignment_id)

        round_number = _bounded_int(request.POST.get("round_number", "0"))
        question = _bounded_int(request.POST.get("question", "0"))
        if round_number is None or question is None:
            return redirect("followup", assignment_id=assignment_id)

        if step == "skip":
            rpc_step = "write"
            written = ""
        elif step == "correction_skip":
            rpc_step = "correction_write"
            written = ""
        else:
            rpc_step = step
            written, answer_error = _written_answer(request.POST)
            if answer_error:
                return _invalid_answer_redirect("followup", assignment_id=assignment_id)

        try:
            await rpc(
                request,
                "advance_assignment_followup",
                target=str(assignment_id),
                round_number=round_number,
                question=question,
                step=rpc_step,
                written=written,
            )
        except RateLimited:
            return redirect(f"{reverse('followup', args=[assignment_id])}?notice={RATE_LIMITED_NOTICE}")
        except StateConflict:
            return redirect("followup", assignment_id=assignment_id)

        return redirect("followup", assignment_id=assignment_id)

    rate_limited = request.GET.get("notice") == RATE_LIMITED_NOTICE
    state = None
    try:
        state = await rpc(request, "read_assignment_followup", target=str(assignment_id))
    except StateConflict:
        return redirect("check", assignment_id=assignment_id)
    except RateLimited:
        rate_limited = True

    if not rate_limited and not state:
        raise Http404("Assignment followup not found")

    phase = state.get("phase") if isinstance(state, dict) else None
    is_correction = phase in ("correction_question", "correction_feedback")
    if phase == "result":
        page_title = "Результат проверки"
    elif is_correction:
        page_title = "Разбор ошибок"
    else:
        page_title = "Повторная проверка"

    if isinstance(state, dict):
        if phase == "result":
            round_number = int(state["next_round"]) if state.get("next_round") is not None else 0
        else:
            round_number = int(state.get("round") or 0)
    else:
        round_number = 0

    if await _skip_pronunciation(
        request, phase, "advance_assignment_followup", target=str(assignment_id), round_number=round_number,
        question=(state or {}).get("question"),
    ):
        return redirect("followup", assignment_id=assignment_id)
    word_lang = _word_language(state and await rpc(request, "my_assignment_level", target=str(assignment_id)))
    progress = None
    if isinstance(state, dict) and "question" in state and "total" in state:
        progress = _build_progress(int(state["question"]), int(state["total"]))

    verdict = state.get("verdict") if isinstance(state, dict) else None
    feedback_audio = (
        _listening_audio(state.get("expected"), state.get("audio"), word_lang)
        if phase in ("feedback", "correction_feedback") and isinstance(state, dict)
        else None
    )
    spelling_diff = _spelling_diff_for_state(phase, state)

    is_last_question = (
        isinstance(state, dict)
        and state.get("question") is not None
        and state.get("question") == state.get("total")
    )
    if phase == "correction_feedback":
        next_step = "correction_next"
        next_label = "Завершить разбор" if is_last_question else "Следующее слово"
    else:
        next_step = "next"
        next_label = "Показать результат" if is_last_question else "Следующее слово"

    result_correct = 0
    has_next_round = False
    if phase == "result" and isinstance(state, dict):
        attempts = int(state.get("attempts") or 1)
        result_correct = (
            int(state.get("correct") or 0)
            if attempts > 1
            else int(state.get("first_correct") or 0)
        )
        has_next_round = state.get("next_round") is not None

    pronunciation, restore_limited = await step_context(
        request, state, "followup", assignment_id, round_number,
    )
    context = {
        "student": user,
        "display_name": _display_name(user),
        "assignment_id": assignment_id,
        "page_title": page_title,
        "rate_limited": rate_limited or restore_limited,
        "answer_error": _answer_error(request),
        "rate_limited_message": RATE_LIMITED_MESSAGE,
        "state": state,
        "phase": phase,
        "pronunciation": pronunciation,
        "round_number": round_number,
        "include_round": True,
        "progress": progress,
        "close_url": reverse("today"),
        "counter_prefix": "Разбор ошибок" if is_correction else "Повторная проверка",
        "progress_label": "Ход разбора" if is_correction else "Ход повторной проверки",
        "write_step": "correction_write" if phase == "correction_question" else "write",
        "skip_step": "correction_skip" if phase == "correction_question" else "skip",
        "show_verdict": phase == "feedback",
        "next_step": next_step,
        "next_label": next_label,
        "verdict_label": VERDICT_LABELS.get(verdict, "") if verdict else "",
        "spelling_diff": spelling_diff,
        "feedback_audio": feedback_audio,
        "word_lang": word_lang,
        "result_correct": result_correct,
        "missing_answers": _missing_answers(state, result_correct),
        "has_next_round": has_next_round,
    }
    return await sync_to_async(render)(request, "followup.html", context)


@login_required
@require_http_methods(["GET", "POST"])
async def review_start(request):
    if request.method == "POST":
        try:
            session_id = await rpc(request, "start_review_session")
        except RateLimited:
            return redirect(f"{reverse('today')}?notice={RATE_LIMITED_NOTICE}")
        except StateConflict:
            return redirect(f"{reverse('today')}#review")

        if session_id:
            return redirect("review_session", session_id=session_id)
        return redirect(f"{reverse('today')}?notice={REVIEW_EMPTY_NOTICE}#review")

    try:
        overview = await rpc(request, "review_overview")
    except RateLimited:
        return redirect(f"{reverse('today')}?notice={RATE_LIMITED_NOTICE}")
    except Http404:
        return redirect("today")

    active_session_id = overview.get("active_session_id") if isinstance(overview, dict) else None
    if active_session_id:
        return redirect("review_session", session_id=active_session_id)
    return redirect(f"{reverse('today')}#review")


@login_required
@require_http_methods(["GET", "POST"])
async def review_session(request, session_id):
    user = await request.auser()

    if request.method == "POST":
        step = request.POST.get("step", "")
        if step not in ALLOWED_REVIEW_STEPS:
            return redirect("review_session", session_id=session_id)

        question = _bounded_int(request.POST.get("question", "0"))
        if question is None:
            return redirect("review_session", session_id=session_id)

        rpc_step = "write" if step == "skip" else step
        if step == "skip":
            written = ""
        else:
            written, answer_error = _written_answer(request.POST)
            if answer_error:
                return _invalid_answer_redirect("review_session", session_id=session_id)

        try:
            await rpc(
                request,
                "advance_review_session",
                target=str(session_id),
                question=question,
                step=rpc_step,
                written=written,
            )
        except RateLimited:
            return redirect(f"{reverse('review_session', args=[session_id])}?notice={RATE_LIMITED_NOTICE}")
        except StateConflict:
            return redirect("review_session", session_id=session_id)

        return redirect("review_session", session_id=session_id)

    rate_limited = request.GET.get("notice") == RATE_LIMITED_NOTICE
    state = None
    try:
        state = await rpc(request, "read_review_session", target=str(session_id))
    except RateLimited:
        rate_limited = True

    if not rate_limited and not state:
        raise Http404("Review session not found")

    phase = state.get("phase") if isinstance(state, dict) else None
    if await _skip_pronunciation(
        request, phase, "advance_review_session", target=str(session_id), question=(state or {}).get("question"),
    ):
        return redirect("review_session", session_id=session_id)
    word_lang = _word_language((state or {}).get("context"))  # a review mixes groups; its context starts with the unit
    progress = None
    if isinstance(state, dict) and "question" in state and "total" in state:
        progress = _build_progress(int(state["question"]), int(state["total"]))

    verdict = state.get("verdict") if isinstance(state, dict) else None
    feedback_audio = (
        _listening_audio(state.get("expected"), state.get("audio"), word_lang)
        if phase == "feedback" and isinstance(state, dict)
        else None
    )
    spelling_diff = _spelling_diff_for_state(phase, state)
    is_last_question = (
        isinstance(state, dict)
        and state.get("question") is not None
        and state.get("question") == state.get("total")
    )
    pronunciation, restore_limited = await step_context(request, state, "review", session_id)

    context = {
        "student": user,
        "display_name": _display_name(user),
        "session_id": session_id,
        "rate_limited": rate_limited or restore_limited,
        "answer_error": _answer_error(request),
        "rate_limited_message": RATE_LIMITED_MESSAGE,
        "state": state,
        "phase": phase,
        "pronunciation": pronunciation,
        "progress": progress,
        "close_url": f"{reverse('today')}#review",
        "include_round": False,
        "write_step": "write",
        "skip_step": "skip",
        "show_verdict": phase == "feedback",
        "next_step": "next",
        "next_label": "Показать результат" if is_last_question else "Следующее слово",
        "verdict_label": VERDICT_LABELS.get(verdict, "") if verdict else "",
        "spelling_diff": spelling_diff,
        "feedback_audio": feedback_audio,
        "word_lang": word_lang,
    }
    return await sync_to_async(render)(request, "review.html", context)
