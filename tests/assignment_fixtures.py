from datetime import timedelta


def issue_day_one(cursor, today):
    """Exercise the weekday issuer, then date the fixture for today's page tests."""
    lesson = today + timedelta(days=7 - today.weekday()) if today.weekday() >= 5 else today
    cursor.execute("select private.issue_assignments(null, %s::date)", [lesson])
    if lesson != today:
        cursor.execute(
            """update public.assignments
               set assigned_on = %s, deadline_at = (%s::date + 1)::timestamp at time zone 'Asia/Tashkent'
               where assigned_on = %s and study_day = 1""",
            [today, today, lesson],
        )
