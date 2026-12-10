import uuid

from django.contrib.auth.models import AbstractUser
from django.db import models


class Student(AbstractUser):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    display_name = models.CharField(max_length=160)


class Assignment(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    student = models.ForeignKey(Student, on_delete=models.PROTECT)
    group_name = models.CharField(max_length=160)
    assigned_on = models.DateField()
    study_day = models.PositiveIntegerField()
    deadline_at = models.DateTimeField()
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        indexes = [models.Index(fields=["student", "assigned_on"])]


class Item(models.Model):
    assignment = models.ForeignKey(Assignment, on_delete=models.CASCADE, related_name="items")
    position = models.PositiveIntegerField()
    prompt = models.TextField()
    expected = models.TextField()
    alternatives = models.JSONField(default=list)
    approved_spellings = models.JSONField(default=list)

    class Meta:
        ordering = ["position"]
        constraints = [
            models.UniqueConstraint(fields=["assignment", "position"], name="student_item_position_unique"),
        ]


class KnownSpelling(models.Model):
    spelling = models.TextField(primary_key=True)


class Answer(models.Model):
    item = models.OneToOneField(Item, on_delete=models.PROTECT, related_name="answer")
    raw = models.TextField()
    normalized = models.TextField()
    verdict = models.CharField(max_length=10)
    reason = models.CharField(max_length=40)
    answered_at = models.DateTimeField()
