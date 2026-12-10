from asgiref.sync import sync_to_async
from django.contrib.auth.decorators import login_required
from django.db import IntegrityError, transaction
from django.db.models import Count, Q
from django.http import HttpResponseBadRequest
from django.shortcuts import aget_object_or_404, get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_GET, require_http_methods

from .grading import PASSING_VERDICTS, grade, is_passing, normalize
from .models import Answer, Assignment


@login_required
@require_GET
async def today(request):
    student = await request.auser()
    day = timezone.localdate()
    work = Assignment.objects.filter(student=student, assigned_on__lte=day).annotate(
        total_items=Count("items", distinct=True),
        answered_items=Count("items", filter=Q(items__answer__isnull=False), distinct=True),
        correct_items=Count("items", filter=Q(items__answer__verdict__in=PASSING_VERDICTS), distinct=True),
    )
    return await sync_to_async(render)(request, "today.html", {
        "student": student,
        "today": day,
        "today_assignments": [item async for item in work.filter(assigned_on=day).order_by("deadline_at", "id")],
        "older_assignments": [item async for item in work.filter(assigned_on__lt=day).order_by("-assigned_on", "id")],
    })


@login_required
@require_http_methods(["GET", "POST"])
async def assignment(request, assignment_id):
    student = await request.auser()
    day = timezone.localdate()
    own = Assignment.objects.filter(student=student, assigned_on__lte=day)
    if request.method == "POST":
        await aget_object_or_404(own, pk=assignment_id)
        if not await sync_to_async(save_answer)(student.pk, day, assignment_id, request.POST):
            return HttpResponseBadRequest("Введите ответ длиной от 1 до 121 символа.")
        return redirect("assignment", assignment_id=assignment_id)

    work = await aget_object_or_404(own, pk=assignment_id)
    items = [item async for item in work.items.select_related("answer")]
    answered = [item for item in items if hasattr(item, "answer")]
    pending = None if work.completed_at else next((item for item in items if not hasattr(item, "answer")), None)
    correct_count = sum(1 for item in answered if item.answer.verdict in PASSING_VERDICTS)
    return await sync_to_async(render)(request, "assignment.html", {
        "student": student,
        "work": work,
        "pending": pending,
        "number": len(answered) + 1,
        "total": len(items),
        "answered": answered,
        "answered_count": len(answered),
        "correct_count": correct_count,
        "results": [] if pending else answered,
    })


@transaction.atomic
def save_answer(student_id, day, assignment_id, form):
    work = get_object_or_404(
        Assignment.objects.select_for_update(),
        pk=assignment_id,
        student_id=student_id,
        assigned_on__lte=day,
    )
    pending = work.items.filter(answer__isnull=True).first()
    if work.completed_at or not pending or form.get("item") != str(pending.pk):
        return True
    if form.get("skip") == "1":
        raw = ""
    else:
        raw = form.get("answer", "")
        if not raw.strip() or not normalize(raw) or len(raw) > 121 or "\0" in raw:
            return False
    normalized = normalize(raw)
    verdict, reason = grade(pending, normalized)
    now = timezone.now()
    try:
        with transaction.atomic():
            Answer.objects.create(
                item=pending,
                raw=raw,
                normalized=normalized,
                verdict=verdict,
                reason=reason,
                answered_at=now,
            )
    except IntegrityError:
        return True
    if not work.items.filter(answer__isnull=True).exists():
        total = work.items.count()
        correct = work.items.filter(answer__verdict__in=PASSING_VERDICTS).count()
        if is_passing(correct, total):
            work.completed_at = now
            work.save(update_fields=["completed_at"])
    return True
