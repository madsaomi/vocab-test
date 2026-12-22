import hashlib
import json
from asgiref.sync import sync_to_async
from django.db import DatabaseError
from django.http import HttpResponse
from django.shortcuts import render
from django.views.decorators.http import require_http_methods
from psycopg import Error as PsycopgError
from apps.dictionary.dictionary_exchange import export_dictionary, prepare_import
from apps.core.db import RateLimited, query, rpc
from apps.accounts.roles import role_required
from apps.core.staff_ui import kpi, pct
from apps.learning.views import RATE_LIMITED_MESSAGE, _display_name
from apps.dictionary.vocabulary_xlsx import TEMPLATE, VocabularyValidationError, read_vocabulary, vocabulary_error_message
from apps.core.admin_helpers import UUID_RE, _sqlstate, _pg_message, _datetime_label


async def _own_imports_summary(request):
    """Committed imports visible to this admin. vocabulary_imports RLS shows each admin only
    their own rows, so the KPI is labelled «Ваши импорты» rather than claiming a global count."""
    return await query(
        request,
        "select count(*)::int as n, max(committed_at) as last_at from public.vocabulary_imports "
        "where committed_at is not null",
    )


def level_language(level):
    return "Немецкий" if str(level).startswith("German") else "Английский"


def _vocabulary_stats(words):
    """Per-level and per-unit tables of the latest word versions."""
    total = sum(row["words"] for row in words)
    by_level = {}
    for row in words:
        level = by_level.setdefault(row["level"], {"level": row["level"], "words": 0, "units": 0})
        level["words"] += row["words"]
        level["units"] += 1
    levels = [
        {**level, "language": level_language(level["level"]), "share": pct(level["words"], total) or 0}
        for level in by_level.values()
    ]
    units = [
        {
            "level": row["level"], "unit": row["unit"], "words": row["words"],
            "days": (f"{row['first_day']}–{row['last_day']}" if row["first_day"] != row["last_day"] else str(row["first_day"])),
            "share": pct(row["words"], by_level[row["level"]]["words"]) or 0,
        }
        for row in words
    ]
    for level in levels:
        level["rows"] = [unit for unit in units if unit["level"] == level["level"]]
    return {"total": total, "levels": levels, "units": units}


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
            "group by 1, 2 order by 1, 4, 2",  # units in teaching order: "Unit 10" after "Unit 2"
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
