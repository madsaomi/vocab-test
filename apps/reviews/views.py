from asgiref.sync import sync_to_async
from django.db import DatabaseError
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.http import require_http_methods
from psycopg import Error as PsycopgError
from apps.core.db import InvalidInput, RateLimited, rpc
from apps.core.validation import InputError, clean_text
from apps.accounts.roles import role_required
from apps.core.staff_ui import kpi
from apps.learning.views import RATE_LIMITED_MESSAGE, RATE_LIMITED_NOTICE, _bounded_int, _display_name
from apps.core.admin_helpers import _sqlstate


REVIEW_MESSAGES = {
    "saved": "Настройки повторения сохранены.",
    "invalid": "Введите целые числа в допустимых пределах. Каждый интервал в днях должен быть больше предыдущего.",
    "error": "Сохранить настройки не удалось. Попробуйте ещё раз.",
    "mapping_saved": "Соответствие уровней сохранено.",
    "mapping_invalid": "Укажите уровень длиной до 60 символов и CEFR от A1 до C2. Каждый уровень можно указать только один раз.",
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
