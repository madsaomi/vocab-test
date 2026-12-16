"""Synthetic data at scale for the staff screens (DESIGN.md §9): ~130 students in 4 groups.

Development only: refuses to run unless DEBUG is on. The rows are inserted as the database
owner (the same connection `load_seed` uses) and shaped like what the real flows leave behind:
answers go through the `assignment_check_questions` pronunciation trigger, so `review_history`
and `learner_word_state` are filled by the production function `private.apply_review_outcome`.

Idempotent: every row it owns has a recognisable id or e-mail, a second run changes nothing.
`--reset` removes only those rows. Passwords are never set (unusable), nothing secret is printed.
"""
import json
import random
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction

from apps.accounts.models import Account

TZ = ZoneInfo("Asia/Tashkent")
TEACHER_EMAIL = "teacher@example.test"
MANAGER_EMAIL = "manager@example.test"
EMAIL_TEMPLATE = "student-scale-{:03d}@example.test"
EMAIL_LIKE = "student-scale-%@example.test"
STUDENT_ID = "5ca1e000-0000-4000-8000-{:012d}"
GROUP_ID = "5ca1e000-0000-4000-9000-{:012d}"
GROUP_ID_LIKE = "5ca1e000-0000-4000-9000-%"
GUARDIAN_ID = "5ca1e000-0000-4000-a000-{:012d}"
GUARDIAN_ID_LIKE = "5ca1e000-0000-4000-a000-%"
GUARDIAN_SHARE = 0.70   # about 70% of the students get a parent card
GUARDIAN_LINKED_SHARE = 0.62  # of those: linked with a Telegram chat; the rest wait for the code
CHAT_ID_BASE = 7_000_000_000
STUDENT_COUNT = 130
GROUPS = [
    ("Beginner В", 33),
    ("Beginner Г", 33),
    ("Beginner Д", 32),
    ("Beginner Е", 32),
]
PROVIDER = "seed-scale"

# Common Uzbek and Karakalpak names; every surname takes the feminine «-а».
MALE_FIRST = ["Азиз", "Бобур", "Жасур", "Сардор", "Улугбек", "Шохрух", "Отабек", "Фаррух", "Дилшод", "Санжар",
              "Темур", "Ислом", "Айдос", "Арслан", "Нурлан", "Бахтияр", "Парахат", "Азамат", "Куаныш", "Алишер",
              "Мурат", "Досбол", "Рустам", "Байрам"]
FEMALE_FIRST = ["Малика", "Дилноза", "Нигора", "Зарина", "Мадина", "Севара", "Гулнора", "Феруза", "Камола", "Шахноза",
                "Нилуфар", "Юлдуз", "Айгуль", "Гулайым", "Айзада", "Перизат", "Гулназ", "Бибинур", "Дилбар", "Арзайым",
                "Сарбиназ", "Айсулу", "Жулдыз", "Гулбахар"]
SURNAME_STEMS = ["Рахимов", "Каримов", "Юсупов", "Ахмедов", "Исмаилов", "Хасанов", "Турсунов", "Усманов", "Мирзаев",
                 "Абдуллаев", "Саидов", "Шарипов", "Назаров", "Эргашев", "Холматов",
                 "Утепбергенов", "Ешимбетов", "Каипов", "Бекмуратов", "Реймов", "Алламбергенов", "Турдымуратов",
                 "Сапарбаев", "Есенов", "Жумамуратов", "Палымбетов", "Кутлымуратов", "Досназаров", "Ережепов",
                 "Байниязов"]
# The fixture accounts of seed.sql get names too, so every demo screen shows people, not «Ученик А».
FIXTURE_NAMES = {
    "student-a@example.test": "Айдос Утепбергенов",
    "student-b@example.test": "Малика Каримова",
    TEACHER_EMAIL: "Гулнора Юсупова",
    MANAGER_EMAIL: "Бахтияр Ешимбетов",
    "admin@example.test": "Севара Рахимова",
}

DISTINCT_PROFILES = [
    ("diligent", 0.40, 0.92, 0.99),
    ("average", 0.27, 0.78, 0.96),
    ("debtor", 0.17, 0.70, 0.62),
    ("struggler", 0.10, 0.45, 0.80),
    ("newcomer", 0.06, 0.80, 0.97),
]


def _full_name(index):
    rng = random.Random(1000 + index)
    male = index % 2 == 0
    first = rng.choice(MALE_FIRST if male else FEMALE_FIRST)
    stem = SURNAME_STEMS[(index * 7 + rng.randrange(len(SURNAME_STEMS))) % len(SURNAME_STEMS)]
    surname = stem if male else stem + "а"
    return f"{first} {surname}"


def _unique_names(count):
    names, seen, index = [], set(), 0
    while len(names) < count:
        name = _full_name(index)
        index += 1
        if name in seen:
            continue
        seen.add(name)
        names.append(name)
    return names


def _typo(word, rng):
    if len(word) < 4:
        return word + word[-1]
    position = rng.randrange(1, len(word) - 1)
    return word[:position] + word[position + 1:]


class Command(BaseCommand):
    help = "Create ~130 synthetic students in 4 groups with assignments, answers and pronunciation data (DEBUG only)."

    def add_arguments(self, parser):
        parser.add_argument("--reset", action="store_true", help="Remove only the rows this command created.")

    def handle(self, *args, **options):
        if not settings.DEBUG:
            raise CommandError("seed_scale only runs with DJANGO_DEBUG=1 (development databases).")
        with transaction.atomic():
            with connection.cursor() as cursor:
                cursor.execute("select pg_advisory_xact_lock(1801290425)")
            if options["reset"]:
                removed = self._reset()
                self.stdout.write(f"seed_scale: removed {removed} students and their data")
                return
            self._seed()

    # --- reset -------------------------------------------------------------------------------

    def _reset(self):
        with connection.cursor() as cursor:
            cursor.execute("select id from public.profiles p where p.id::text like '5ca1e000-%'")
            ids = [row[0] for row in cursor.fetchall()]
            cursor.execute("select id from public.guardians where id::text like %s", [GUARDIAN_ID_LIKE])
            guardian_ids = [row[0] for row in cursor.fetchall()]
            if guardian_ids:
                for statement in (
                    "delete from public.delivery_attempts where notification_id in "
                    "(select id from public.notifications where guardian_id = any(%s))",
                    "delete from public.notifications where guardian_id = any(%s)",
                    "delete from public.guardian_links where guardian_id = any(%s)",
                    "delete from public.guardians where id = any(%s)",
                ):
                    cursor.execute(statement, [guardian_ids])
            if ids:
                for statement in (
                    "delete from public.pronunciation_results where student_id = any(%s)",
                    "delete from public.focus_events where student_id = any(%s)",
                    "delete from public.review_history where student_id = any(%s)",
                    "delete from public.learner_word_state where student_id = any(%s)",
                    "delete from public.assignment_check_questions where assignment_id in "
                    "(select id from public.assignments where student_id = any(%s))",
                    "delete from public.assignment_checks where assignment_id in "
                    "(select id from public.assignments where student_id = any(%s))",
                    "delete from public.assignment_items where assignment_id in "
                    "(select id from public.assignments where student_id = any(%s))",
                    "delete from public.assignments where student_id = any(%s)",
                    "delete from public.manager_students where student_id = any(%s)",
                    "delete from public.enrollments where student_id = any(%s)",
                    "delete from public.user_roles where user_id = any(%s)",
                    "delete from public.profiles where id = any(%s)",
                    "delete from auth.users where id = any(%s)",
                ):
                    cursor.execute(statement, [ids])
            cursor.execute("delete from public.teacher_groups where group_id::text like %s", [GROUP_ID_LIKE])
            cursor.execute("delete from public.group_calendar_anchors where group_id::text like %s", [GROUP_ID_LIKE])
            cursor.execute("delete from public.groups where id::text like %s", [GROUP_ID_LIKE])
        Account.objects.filter(email__startswith="student-scale-", email__endswith="@example.test").delete()
        return len(ids)

    # --- seed --------------------------------------------------------------------------------

    def _seed(self):
        with connection.cursor() as cursor:
            cursor.execute("select id from auth.users where email = %s", [TEACHER_EMAIL])
            teacher = cursor.fetchone()
            cursor.execute("select id from auth.users where email = %s", [MANAGER_EMAIL])
            manager = cursor.fetchone()
            if not teacher or not manager:
                raise CommandError("teacher@example.test / manager@example.test are missing: run load_seed first.")
            teacher_id, manager_id = teacher[0], manager[0]
            for email, name in FIXTURE_NAMES.items():
                cursor.execute("update public.profiles set display_name = %s where id = "
                               "(select id from auth.users where email = %s)", [name, email])
                Account.objects.filter(email=email).update(display_name=name)
            cursor.execute("select count(*) from public.profiles where id::text like '5ca1e000-%'")
            existing = cursor.fetchone()[0]
            if existing >= STUDENT_COUNT:
                self.stdout.write(f"seed_scale: already loaded ({existing} students); use --reset to rebuild")
                self._guardians(cursor)
                return
            if existing:
                self.stdout.write(f"seed_scale: partial data found ({existing} students), rebuilding")
                self._reset()

            cursor.execute(
                "select distinct on (sense_id) id, content from public.word_versions "
                "where content->>'level' = 'Beginner' order by sense_id, version desc"
            )
            by_day = {}
            for version_id, content in cursor.fetchall():
                content = json.loads(content) if isinstance(content, str) else content
                by_day.setdefault(int(content["day"]), []).append((version_id, content["word"]))
            if not by_day:
                raise CommandError("No demo vocabulary: run `load_seed --demo` first.")
            for words in by_day.values():
                words.sort(key=lambda item: item[1])

            today = datetime.now(TZ).date()
            days = []
            cursor_day = today
            while len(days) < min(6, len(by_day)):
                if cursor_day.weekday() < 5:
                    days.append(cursor_day)
                cursor_day -= timedelta(days=1)
            days.reverse()
            study_days = sorted(by_day)[: len(days)]

            names = _unique_names(STUDENT_COUNT)
            group_ids = []
            for position, (name, _size) in enumerate(GROUPS, start=1):
                group_id = GROUP_ID.format(position)
                group_ids.append(group_id)
                cursor.execute(
                    "insert into public.groups (id, name, level, starts_on, manager_id) values (%s, %s, 'Beginner', %s, %s)",
                    [group_id, name, days[0], manager_id],
                )
                cursor.execute("insert into public.teacher_groups values (%s, %s)", [teacher_id, group_id])

            counts = {"students": 0, "assignments": 0, "answers": 0, "pronunciation": 0}
            student_index = 0
            kinds = {}
            for group_id, (_name, size) in zip(group_ids, GROUPS):
                for _ in range(size):
                    student_index += 1
                    kinds[student_index] = self._student(cursor, student_index, names[student_index - 1], group_id,
                                                         manager_id, days, study_days, by_day, counts)
            self._simulate_reviews(cursor, kinds)
            self._guardians(cursor)
        self.stdout.write(
            "seed_scale: {students} students, {assignments} assignments, {answers} answers, "
            "{pronunciation} pronunciation attempts".format(**counts)
        )

    # --- reviews ----------------------------------------------------------------------------

    def _simulate_reviews(self, cursor, kinds):
        """Diligent, average and newcomer students did their interval reviews: their overdue words move
        1-10 days into the future. Debtors and strugglers keep a partial backlog (a few of them none),
        so the manager overview shows a realistic share of debtors instead of everybody."""
        counts = {"cleared": 0, "partial": 0}
        for index, kind in kinds.items():
            rng = random.Random(5000 + index)
            if kind in ("debtor", "struggler"):
                clear_all = rng.random() < (0.2 if kind == "debtor" else 0.3)
                keep = rng.randint(30, 85) if kind == "debtor" else rng.randint(20, 70)
                moved_percent = 100 if clear_all else keep
            else:
                moved_percent = 100
            counts["cleared" if moved_percent == 100 else "partial"] += 1
            cursor.execute(
                "update public.learner_word_state set next_due_at = now() + make_interval(days => 1 + "
                "abs(hashtext(word_version_id::text)) %% 10, hours => abs(hashtext(sense_id::text)) %% 24) "
                "where student_id = %s and next_due_at < now() "
                "and abs(hashtext(word_version_id::text || student_id::text)) %% 100 < %s",
                [STUDENT_ID.format(index), moved_percent],
            )
        self.stdout.write("seed_scale: reviews — {cleared} students caught up, {partial} with a backlog".format(**counts))

    # --- parents -----------------------------------------------------------------------------

    def _guardians(self, cursor):
        """Parent cards for ~70% of the scale students: linked to Telegram, waiting for a code, or none.

        Idempotent (skipped when the cards exist). Link codes are random and never printed."""
        cursor.execute("select count(*) from public.guardians where id::text like %s", [GUARDIAN_ID_LIKE])
        if cursor.fetchone()[0]:
            self.stdout.write("seed_scale: parents already loaded")
            return
        cursor.execute("select id from public.profiles where id::text like '5ca1e000-0000-4000-8000-%' order by id")
        students = [row[0] for row in cursor.fetchall()]
        names = _unique_names(STUDENT_COUNT)
        today = datetime.now(TZ).date()
        counts = {"linked": 0, "pending": 0, "expired": 0, "notifications": 0}
        linked_guardians = []
        for index, student_id in enumerate(students, start=1):
            rng = random.Random(9000 + index)
            if rng.random() >= GUARDIAN_SHARE:
                continue
            student_name = names[index - 1]
            stem = student_name.split()[-1]
            if stem.endswith("а"):  # a girl's surname; the family stem is the male form
                stem = stem[:-1]
            mother = rng.random() < 0.6
            surname = stem + "а" if mother else stem
            first = rng.choice(FEMALE_FIRST if mother else MALE_FIRST)
            phone = f"+998 {rng.choice([90, 91, 93, 94, 97, 99])} {rng.randint(100, 999)} {rng.randint(10, 99)} {rng.randint(10, 99)}"
            guardian_id = GUARDIAN_ID.format(index)
            linked = rng.random() < GUARDIAN_LINKED_SHARE
            cursor.execute(
                "insert into public.guardians (id, display_name, contact_phone, telegram_chat_id, consent_given_at) "
                "values (%s, %s, %s, %s, %s)",
                [guardian_id, f"{first} {surname}", phone, CHAT_ID_BASE + index if linked else None,
                 datetime.now(TZ) if linked else None],
            )
            if linked:
                cursor.execute(
                    "insert into public.guardian_links (guardian_id, student_id, linked_at) values (%s, %s, now())",
                    [guardian_id, student_id],
                )
                linked_guardians.append(guardian_id)
                counts["linked"] += 1
            else:
                expired = rng.random() < 0.2
                cursor.execute(
                    "insert into public.guardian_links (guardian_id, student_id, link_code, link_code_expires_at) "
                    "values (%s, %s, upper(substr(replace(gen_random_uuid()::text, '-', ''), 1, 12)), "
                    "now() + make_interval(hours => %s))",
                    [guardian_id, student_id, -20 if expired else rng.randint(6, 70)],
                )
                counts["expired" if expired else "pending"] += 1

        # A few notifications in every status, for the notification history of «Родители».
        statuses = ["sent", "sent", "sent", "sent", "sent", "pending", "failed_retryable", "failed_permanent", "dry_run",
                    "sent", "sent", "failed_permanent"]
        for number, (guardian_id, status) in enumerate(zip(linked_guardians, statuses)):
            report_date = today - timedelta(days=number % 5)
            sent = status == "sent"
            cursor.execute(
                "insert into public.notifications (guardian_id, report_date, dedup_key, status, message_text, "
                "attempt_count, last_error, sent_at) values (%s, %s, %s, %s, %s, %s, %s, %s) on conflict (dedup_key) do nothing",
                [guardian_id, report_date, f"scale-{guardian_id}-{report_date.isoformat()}", status,
                 f"📚 Stanford Vocabulary · {report_date:%d.%m.%Y}\n\n👤 Ученик\n⛔ Задание не выполнено",
                 0 if status in ("pending", "dry_run") else (3 if status == "failed_permanent" else 2 if status == "failed_retryable" else 1),
                 {"failed_retryable": "Telegram: превышено время ожидания", "failed_permanent": "Telegram: чат не найден"}.get(status),
                 datetime.now(TZ) - timedelta(days=number % 5, hours=1) if sent else None],
            )
            counts["notifications"] += 1
        self.stdout.write(
            "seed_scale: parents — {linked} linked, {pending} waiting for a code, {expired} with an expired code, "
            "{notifications} notifications".format(**counts)
        )

    def _student(self, cursor, index, name, group_id, manager_id, days, study_days, by_day, counts):
        rng = random.Random(index)
        student_id = STUDENT_ID.format(index)
        email = EMAIL_TEMPLATE.format(index)
        pick = rng.random()
        total = 0.0
        profile = DISTINCT_PROFILES[0]
        for candidate in DISTINCT_PROFILES:
            total += candidate[1]
            if pick <= total:
                profile = candidate
                break
        kind, _share, accuracy, completion = profile
        # About a third of the students use the microphone; the rest have no assessment.
        mic = rng.random() < 0.58
        strict_voice = rng.random() < 0.22  # pronounces worse than they spell

        cursor.execute(
            "insert into auth.users (instance_id, id, aud, role, email, encrypted_password, email_confirmed_at, "
            "created_at, updated_at, raw_app_meta_data, raw_user_meta_data, confirmation_token, email_change, "
            "email_change_token_new, recovery_token) values ('00000000-0000-0000-0000-000000000000', %s, "
            "'authenticated', 'authenticated', %s, '', now(), now(), now(), "
            "'{\"provider\":\"email\",\"providers\":[\"email\"]}', '{}', '', '', '', '')",
            [student_id, email],
        )
        cursor.execute("insert into public.profiles (id, display_name) values (%s, %s)", [student_id, name])
        cursor.execute("insert into public.user_roles (user_id, role) values (%s, 'student')", [student_id])
        account = Account(id=student_id, username=email, email=email, display_name=name)
        account.set_unusable_password()
        account.save(force_insert=True)

        first_day = len(days) - 3 if kind == "newcomer" else 0
        cursor.execute("insert into public.enrollments (group_id, student_id, enrolled_on) values (%s, %s, %s)",
                       [group_id, student_id, days[first_day]])
        cursor.execute("insert into public.manager_students values (%s, %s)", [manager_id, student_id])
        counts["students"] += 1

        now = datetime.now(TZ)
        for offset, (day, study_day) in enumerate(zip(days, study_days)):
            if offset < first_day:
                continue
            is_today = day == now.date()
            deadline = datetime.combine(day + timedelta(days=1), datetime.min.time(), tzinfo=TZ)
            if is_today:
                state = rng.choices(["done", "progress", "none"],
                                    [0.55 if kind == "diligent" else 0.3, 0.2, 0.25 if kind == "diligent" else 0.5])[0]
            else:
                state = "done" if rng.random() < completion else rng.choices(["none", "progress"], [0.7, 0.3])[0]
            words = by_day[study_day]
            cursor.execute(
                "insert into public.assignments (student_id, group_id, assigned_on, study_day, deadline_at) "
                "values (%s, %s, %s, %s, %s) returning id",
                [student_id, group_id, day, study_day, deadline],
            )
            assignment_id = cursor.fetchone()[0]
            counts["assignments"] += 1
            cursor.executemany(
                "insert into public.assignment_items (assignment_id, position, word_version_id) values (%s, %s, %s)",
                [(assignment_id, position, version_id) for position, (version_id, _w) in enumerate(words, start=1)],
            )
            if state == "none":
                continue

            size = len(words)
            answered = size if state == "done" else rng.randint(2, size - 2)
            order = list(range(1, size + 1))
            rng.shuffle(order)
            start = datetime.combine(day, datetime.min.time(), tzinfo=TZ) + timedelta(hours=rng.randint(9, 20),
                                                                                    minutes=rng.randint(0, 59))
            if is_today:
                start = min(start, now - timedelta(minutes=rng.randint(15, 180)))
            finished_at = start + timedelta(seconds=40 * answered + 60) if state == "done" else None
            cursor.execute(
                "insert into public.assignment_checks (assignment_id, current_question, started_at, finished_at) "
                "values (%s, %s, %s, %s)",
                [assignment_id, min(answered + 1, size) if state == "progress" else size, start, finished_at],
            )
            cursor.executemany(
                "insert into public.assignment_check_questions (assignment_id, question, item_position) values (%s, %s, %s)",
                [(assignment_id, question, position) for question, position in enumerate(order, start=1)],
            )

            outcomes = []
            for question in range(1, answered + 1):
                position = order[question - 1]
                word = words[position - 1][1]
                roll = rng.random()
                if roll < accuracy:
                    verdict, raw, reason = "correct", word, "exact"
                elif roll < accuracy + (1 - accuracy) * 0.35:
                    verdict, raw, reason = "spelling", _typo(word, rng), "typo"
                else:
                    verdict, raw, reason = "incorrect", rng.choice(["не знаю", word[::-1], _typo(word[::-1], rng)]), "wrong"
                answered_at = start + timedelta(seconds=40 * question)
                cursor.execute(
                    "update public.assignment_check_questions set raw_answer = %s, normalized_answer = %s, verdict = %s, "
                    "grading_reason = %s, answered_at = %s where assignment_id = %s and question = %s",
                    [raw, raw.lower(), verdict, reason, answered_at, assignment_id, question],
                )
                counts["answers"] += 1
                outcomes.append((question, verdict, answered_at))

            for question, verdict, answered_at in outcomes:
                status, attempts = self._pronunciation(rng, mic, strict_voice, verdict)
                recorded_at = answered_at + timedelta(seconds=8)
                for number, (attempt_status, confidence, reason) in enumerate(attempts, start=1):
                    cursor.execute(
                        "insert into public.pronunciation_results (student_id, session_kind, session_id, round_number, "
                        "question, attempt_number, status, confidence, reason, provider, model_version, created_at) "
                        "values (%s, 'check', %s, 0, %s, %s, %s, %s, %s, %s, 'scale-1', %s)",
                        [student_id, assignment_id, question, number, attempt_status, confidence, reason, PROVIDER,
                         recorded_at - timedelta(seconds=(len(attempts) - number) * 6)],
                    )
                    counts["pronunciation"] += 1
                # The trigger writes review_history / learner_word_state through apply_review_outcome.
                cursor.execute(
                    "update public.assignment_check_questions set pronunciation_status = %s, pronunciation_reason = %s, "
                    "pronunciation_recorded_at = %s where assignment_id = %s and question = %s",
                    [status, attempts[-1][2], recorded_at, assignment_id, question],
                )

            if state == "done":
                late = kind != "diligent" and finished_at < now - timedelta(hours=6) and rng.random() < 0.18
                completed_at = max(finished_at, deadline + timedelta(hours=rng.randint(2, 20))) if late else finished_at
                completed_at = min(completed_at, now - timedelta(minutes=1))
                cursor.execute("update public.assignments set completed_at = %s where id = %s", [completed_at, assignment_id])
                self._focus(cursor, rng, student_id, assignment_id, start, answered, kind)
        return kind

    @staticmethod
    def _pronunciation(rng, mic, strict_voice, verdict):
        """(final status, [(attempt status, confidence, reason), ...]) for one answered question."""
        if not mic:
            return "unavailable", [("unavailable", None, "microphone unavailable")]
        if rng.random() < 0.06:
            return "unavailable", [("unavailable", None, "no speech detected")]
        issue_chance = 0.26 if strict_voice else 0.04
        if verdict != "correct":
            issue_chance += 0.08
        if rng.random() < issue_chance:
            tries = rng.randint(1, 2)
            return "issue", [("issue", round(rng.uniform(0.2, 0.55), 3), "sounds differ") for _ in range(tries)]
        if rng.random() < 0.25:
            return "correct", [("issue", round(rng.uniform(0.3, 0.55), 3), "sounds differ"),
                               ("correct", round(rng.uniform(0.75, 0.97), 3), None)]
        return "correct", [("correct", round(rng.uniform(0.72, 0.99), 3), None)]

    @staticmethod
    def _focus(cursor, rng, student_id, assignment_id, start, answered, kind):
        rows = [
            (student_id, assignment_id, 1, "question", "active_tick", start, 30000 * answered, f"scale-tick-{assignment_id}"),
        ]
        away = {"diligent": 0.02, "average": 0.07, "debtor": 0.14, "struggler": 0.14, "newcomer": 0.05}[kind]
        for number in range(rng.choices([0, 1, 2, 3, 4], [1 - away, away * 0.5, away * 0.25, away * 0.15, away * 0.1])[0]):
            signal = rng.choice(["visibility_hidden", "window_blur", "pagehide"])
            rows.append((student_id, assignment_id, rng.randint(1, answered), "question", signal,
                         start + timedelta(seconds=10 * (number + 1)), rng.randint(3000, 60000),
                         f"scale-{signal}-{assignment_id}-{number}"))
        if rng.random() < away * 0.12:
            rows.append((student_id, assignment_id, rng.randint(1, answered), "question", "paste_attempt",
                         start + timedelta(seconds=25), 0, f"scale-paste-{assignment_id}"))
        cursor.executemany(
            "insert into public.focus_events (student_id, session_kind, session_id, round_number, question, phase, signal, "
            "started_at, ended_at, duration_ms, client_event_id) "
            "values (%s, 'check', %s, 0, %s, %s, %s, %s, %s::timestamptz + make_interval(secs => %s / 1000.0), %s, %s)",
            [(sid, aid, question, phase, signal, started, started, duration, duration, client_id)
             for sid, aid, question, phase, signal, started, duration, client_id in rows],
        )
