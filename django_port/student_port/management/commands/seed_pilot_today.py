from datetime import datetime, time

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from ...models import Assignment, Item, Student


GROUP_NAME = "Тестовый набор (pilot)"

WORD_PAIRS = [
    ("путешествие", "journey"),
    ("приключение", "adventure"),
    ("свобода", "freedom"),
    ("знание", "knowledge"),
    ("смелость", "courage"),
    ("мудрость", "wisdom"),
    ("терпение", "patience"),
    ("доверие", "trust"),
    ("честность", "honesty"),
    ("доброта", "kindness"),
    ("мир", "peace"),
    ("надежда", "hope"),
    ("дружба", "friendship"),
    ("время", "time"),
    ("дорога", "road"),
    ("дом", "home"),
    ("сон", "sleep"),
    ("хлеб", "bread"),
    ("радость", "joy"),
    ("любовь", "love"),
]


class Command(BaseCommand):
    help = "Create today's pilot test assignment for an existing student."

    def add_arguments(self, parser):
        parser.add_argument("--username", required=True, help="Login of an existing student.")
        parser.add_argument("--words", type=int, default=10, help="Number of translation questions.")

    @transaction.atomic
    def handle(self, *args, **options):
        username = options["username"]
        words = options["words"]
        if words < 1:
            raise CommandError("--words must be at least 1.")
        if words > len(WORD_PAIRS):
            raise CommandError(f"Only {len(WORD_PAIRS)} word pairs are available.")

        student = Student.objects.select_for_update().filter(username=username).first()
        if student is None:
            raise CommandError("Student not found.")

        day = timezone.localdate()
        if Assignment.objects.filter(student=student, assigned_on=day, group_name=GROUP_NAME).exists():
            self.stdout.write("created_assignments: 0\ncreated_items: 0")
            return

        deadline = timezone.make_aware(datetime.combine(day, time(23, 59)), timezone.get_current_timezone())
        assignment = Assignment.objects.create(
            student=student,
            group_name=GROUP_NAME,
            assigned_on=day,
            study_day=0,
            deadline_at=deadline,
        )
        pairs = WORD_PAIRS[:words]
        Item.objects.bulk_create([
            Item(
                assignment=assignment,
                position=position,
                prompt=prompt,
                expected=expected,
                alternatives=[],
                approved_spellings=[],
            )
            for position, (prompt, expected) in enumerate(pairs, start=1)
        ])

        self.stdout.write(f"created_assignments: 1\ncreated_items: {len(pairs)}")
