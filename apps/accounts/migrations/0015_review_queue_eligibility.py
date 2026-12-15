from django.db import migrations


_OVERVIEW = """
create or replace function public.review_overview() returns jsonb
language plpgsql stable security definer set search_path = ''
as $$
declare
  learner uuid := auth.uid();
  queue jsonb;
  intervals jsonb;
begin
  if not private.has_role('student') then raise insufficient_privilege; end if;
  %s

  with results as (
    select h.interval_key, count(*) as total, count(*) filter (where h.verdict in ('correct', 'spelling')) as correct
    from public.review_history h
    where h.student_id = learner and h.source_kind = 'review' and h.interval_key is not null
    group by h.interval_key
  )
  select jsonb_agg(jsonb_build_object('interval', stage.key, 'minutes', stage.minutes,
    'correct', coalesce(r.correct, 0), 'total', coalesce(r.total, 0)) order by stage.ordinal)
  into intervals
  from public.review_settings settings
  cross join lateral unnest(array['2h', '2d', '7d', '30d', '60d'], array[
    settings.short_minutes, 1440 * settings.day_two, 1440 * settings.day_week,
    1440 * settings.day_month, 1440 * settings.day_extended
  ]) with ordinality as stage(key, minutes, ordinal)
  left join results r on r.interval_key = stage.key
  where settings.id;

  return queue || jsonb_build_object('intervals', intervals, 'active_session_id', (
    select s.id from public.review_sessions s where s.student_id = learner and s.finished_at is null
  ));
end
$$;
"""

_ORIGINAL_QUEUE = """
select jsonb_build_object(
  'due_count', count(*) filter (where s.next_due_at <= now()),
  'next_due_at', min(s.next_due_at) filter (where s.next_due_at > now()),
  'mastered_count', count(*) filter (where s.mastered_at is not null)
) into queue from public.learner_word_state s where s.student_id = learner;
"""

_ELIGIBLE_QUEUE = """
-- Match start_review_session's pending correction/retake exclusion. Mastery and
-- any already active review session must remain visible.
with blocked as (
  select distinct v.sense_id from public.assignments a
  join public.assignment_checks c on c.assignment_id = a.id
  join public.assignment_items i on i.assignment_id = a.id
  join public.word_versions v on v.id = i.word_version_id
  where a.student_id = learner and a.completed_at is null and c.finished_at is not null
)
select jsonb_build_object(
  'due_count', count(*) filter (where s.next_due_at <= now() and b.sense_id is null),
  'next_due_at', min(s.next_due_at) filter (where s.next_due_at > now() and b.sense_id is null),
  'mastered_count', count(*) filter (where s.mastered_at is not null)
) into queue from public.learner_word_state s
left join blocked b on b.sense_id = s.sense_id
where s.student_id = learner;
"""


class Migration(migrations.Migration):
    dependencies = [("student_port", "0014_transfer_student")]
    operations = [
        migrations.RunSQL(_OVERVIEW % _ELIGIBLE_QUEUE, _OVERVIEW % _ORIGINAL_QUEUE),
    ]
