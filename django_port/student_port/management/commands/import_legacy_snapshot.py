import os
import uuid

import psycopg
from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction
from django.utils import timezone
from psycopg.rows import dict_row

from ...grading import normalize
from ...models import Answer, Assignment, Item, KnownSpelling, Student


STUDENTS = """
select p.id, p.display_name, p.active, u.email, u.encrypted_password, u.email_confirmed_at
from public.profiles p
join public.user_roles r on r.user_id = p.id and r.role = 'student'
join auth.users u on u.id = p.id
where u.email is not null and u.deleted_at is null
"""

ASSIGNMENTS = """
select a.id, a.student_id, g.name as group_name, a.assigned_on, a.study_day, a.deadline_at, a.completed_at
from public.assignments a
join public.groups g on g.id = a.group_id
where a.student_id = any(%s)
"""

ITEMS = """
select i.assignment_id, i.position, i.word_version_id, q.raw_answer, q.normalized_answer,
       q.verdict, q.grading_reason, q.answered_at
from public.assignment_items i
left join public.assignment_check_questions q
    on q.assignment_id = i.assignment_id and q.item_position = i.position
where i.assignment_id = any(%s)
"""

TODAY_PLANS = """
select g.id as group_id, g.name as group_name, e.student_id,
       c.calendar_date as assigned_on, c.study_day, c.deadline_at,
       array(
           select v.id from (
               select distinct on (sense_id) id, content
               from public.word_versions where created_at < c.deadline_at
               order by sense_id, version desc
           ) v
           where v.content->>'level' = g.level and (v.content->>'day')::integer = c.study_day
           order by v.content->>'word_key', v.content->>'sense_key'
       ) as word_ids
from public.enrollments e
join public.profiles p on p.id = e.student_id and p.active
join public.groups g on g.id = e.group_id and g.starts_on <= %(day)s
cross join lateral private.group_calendar(g.id, %(day)s, 1) c
where e.student_id = any(%(students)s) and e.withdrawn_at is null and e.enrolled_on <= %(day)s
  and c.study_day is not null
  and not exists (
      select 1 from public.assignments a
      where a.student_id = e.student_id and a.group_id = g.id
        and (a.assigned_on = c.calendar_date or a.study_day = c.study_day)
  )
"""


class Command(BaseCommand):
    help = "Import a read-only snapshot, adding only rows missing from the target."

    def add_arguments(self, parser):
        parser.add_argument("--plan-today", action="store_true", help="Copy today's published plan when not issued yet.")
        parser.add_argument("--dry-run", action="store_true", help="Count what would be added and roll back the target.")

    @transaction.atomic
    def handle(self, *args, **options):
        dsn = os.environ.get("LEGACY_READ_DSN")
        if not dsn:
            raise CommandError("Set LEGACY_READ_DSN for the source database.")

        with connection.cursor() as target:
            target.execute("select pg_advisory_xact_lock(1801290423)")

        # Source is opened strictly read-only: every statement below is a SELECT,
        # and the transaction itself is set to READ ONLY so no INSERT/UPDATE can run.
        with psycopg.connect(dsn, row_factory=dict_row) as source:
            source.execute("set transaction isolation level repeatable read read only")
            students = source.execute(STUDENTS).fetchall()
            ids = [row["id"] for row in students]
            assignments = source.execute(ASSIGNMENTS, (ids,)).fetchall()
            items = source.execute(ITEMS, ([row["id"] for row in assignments],)).fetchall()
            versions = {row["id"]: row for row in source.execute("select id, sense_id, content from public.word_versions")}
            approved = {}
            for row in source.execute("select sense_id, spelling from public.approved_spelling_variants"):
                approved.setdefault(row["sense_id"], []).append(row["spelling"])

            planned = []
            if options["plan_today"]:
                for row in source.execute(TODAY_PLANS, {"day": timezone.localdate(), "students": ids}):
                    if not row["word_ids"]:
                        continue
                    planned.append(row)

        # Existing target identities, so we never update or delete an existing row.
        existing_student_ids = set(Student.objects.values_list("id", flat=True))
        existing_assignment_ids = set(Assignment.objects.values_list("id", flat=True))
        planned_guard = set(Assignment.objects.values_list("student_id", "group_name", "assigned_on", "study_day"))
        existing_item_ids = {
            (assignment_id, position): pk
            for pk, assignment_id, position in Item.objects.values_list("pk", "assignment_id", "position")
        }
        existing_item_keys = set(existing_item_ids)
        # Items already answered in the pilot keep that answer: the source never overwrites it.
        answered_item_ids = set(Answer.objects.values_list("item_id", flat=True))
        existing_spellings = set(KnownSpelling.objects.values_list("spelling", flat=True))

        # Issue today's plan only when the target does not have it yet.
        for row in planned:
            if (row["student_id"], row["group_name"], row["assigned_on"], row["study_day"]) in planned_guard:
                continue
            row_id = uuid.uuid4()
            assignments.append({
                key: row[key] for key in ("group_name", "student_id", "assigned_on", "study_day", "deadline_at")
            } | {"id": row_id})
            items.extend(
                {"assignment_id": row_id, "position": position, "word_version_id": version}
                for position, version in enumerate(row["word_ids"], start=1)
            )

        students_added = 0
        for row in students:
            if row["id"] in existing_student_ids:
                continue
            username = row["email"].lower()
            if len(username) > 150:
                raise CommandError("A source student login exceeds Django's username limit.")
            student = Student(
                id=row["id"], username=username, email=username, display_name=row["display_name"],
                is_active=bool(row["active"] and row["email_confirmed_at"]),
            )
            password = row["encrypted_password"] or ""
            if password.startswith(("$2a$", "$2b$", "$2y$")):
                student.password = "bcrypt$" + password
            else:
                student.set_unusable_password()
            student.save(force_insert=True)
            students_added += 1
        students_already = len(students) - students_added

        to_add_assignments = [Assignment(**row) for row in assignments if row["id"] not in existing_assignment_ids]
        assignments_added = len(to_add_assignments)
        assignments_already = len(assignments) - assignments_added
        Assignment.objects.bulk_create(to_add_assignments)

        to_add_items = []
        answers_to_add = []
        items_added = 0
        items_already = 0
        answers_added = 0
        answers_already = 0
        skipped_missing_word = 0

        for row in items:
            key = (row["assignment_id"], row["position"])
            has_answer = bool(row.get("answered_at") and row.get("verdict"))
            if key in existing_item_keys:
                items_already += 1
                if has_answer and existing_item_ids[key] in answered_item_ids:
                    answers_already += 1
                elif has_answer:
                    # The item came over earlier without an answer: copy the source answer now.
                    answers_to_add.append((
                        Item(pk=existing_item_ids[key]),
                        row["raw_answer"] or "",
                        row["normalized_answer"] or "",
                        row["verdict"],
                        row["grading_reason"] or "",
                        row["answered_at"],
                    ))
                    answers_added += 1
                continue
            version = versions.get(row["word_version_id"])
            if version is None:
                skipped_missing_word += 1
                continue
            content = version["content"]
            item = Item(
                assignment_id=row["assignment_id"],
                position=row["position"],
                prompt=content["translation"],
                expected=content["word"],
                alternatives=content.get("alternative_answers") or [],
                approved_spellings=approved.get(version["sense_id"], []),
            )
            to_add_items.append(item)
            items_added += 1
            if has_answer:
                answers_to_add.append((
                    item,
                    row["raw_answer"] or "",
                    row["normalized_answer"] or "",
                    row["verdict"],
                    row["grading_reason"] or "",
                    row["answered_at"],
                ))
                answers_added += 1

        Item.objects.bulk_create(to_add_items)
        Answer.objects.bulk_create([
            Answer(item=item, raw=raw, normalized=normalized, verdict=verdict, reason=reason, answered_at=answered_at)
            for item, raw, normalized, verdict, reason, answered_at in answers_to_add
        ])

        spellings = {
            normalize(word)
            for version in versions.values()
            for word in [version["content"]["word"], *(version["content"].get("alternative_answers") or [])]
        }
        to_add_spellings = [KnownSpelling(spelling=word) for word in spellings if word not in existing_spellings]
        spellings_added = len(to_add_spellings)
        spellings_already = len(spellings) - spellings_added
        KnownSpelling.objects.bulk_create(to_add_spellings)

        if options["dry_run"]:
            transaction.set_rollback(True)

        self.stdout.write(f"students: added {students_added}, already {students_already}")
        self.stdout.write(f"assignments: added {assignments_added}, already {assignments_already}")
        self.stdout.write(f"items: added {items_added}, already {items_already}, skipped_missing_word {skipped_missing_word}")
        self.stdout.write(f"answers: added {answers_added}, already {answers_already}")
        self.stdout.write(f"known_spellings: added {spellings_added}, already {spellings_already}")
