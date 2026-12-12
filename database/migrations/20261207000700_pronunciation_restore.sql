-- SPEC §8: after a page reload the pronunciation step must restore its state from the server, not from
-- React state: attempts used, the attempt limit, whether an 'issue' attempt was already recorded and the
-- reference audio. SPEC §5/§12: the reference audio must not be revealed before the first oral attempt,
-- so 'audio' is now null until at least one attempt exists (the API route does not use it; it uses only
-- 'word' and 'attempts_used', whose meaning is unchanged because the signed attempt number depends on it).
-- Body copied from 20261206001200 (the only definition), parameters qualified.
create or replace function public.pronunciation_question_context(
  session_kind text,
  session_id uuid,
  round_number integer,
  question integer
)
returns jsonb language plpgsql stable security definer set search_path = ''
as $$
declare
  learner uuid := auth.uid();
  qrow record;
  attempts_used integer;
  issue_recorded boolean;
begin
  if not private.has_role('student') then raise insufficient_privilege; end if;
  if pronunciation_question_context.session_kind is null
    or pronunciation_question_context.session_kind not in ('check', 'followup', 'review')
    or pronunciation_question_context.session_id is null
    or pronunciation_question_context.round_number is null or pronunciation_question_context.round_number < 0
    or pronunciation_question_context.question is null or pronunciation_question_context.question < 1 then
    raise invalid_parameter_value;
  end if;

  select * into qrow
  from private.lookup_pronunciation_question(learner, pronunciation_question_context.session_kind,
    pronunciation_question_context.session_id, pronunciation_question_context.round_number,
    pronunciation_question_context.question);
  if not found then raise insufficient_privilege; end if;

  select count(*)::integer, coalesce(bool_or(r.status = 'issue'), false)
  into attempts_used, issue_recorded
  from public.pronunciation_results r
  where r.student_id = learner and r.session_kind = pronunciation_question_context.session_kind
    and r.session_id = pronunciation_question_context.session_id
    and r.round_number = pronunciation_question_context.round_number
    and r.question = pronunciation_question_context.question;

  return jsonb_build_object(
    'word', qrow.word,
    'audio', case when attempts_used > 0 then qrow.audio end,
    'attempts_used', attempts_used,
    'max_attempts', 4,
    'issue_recorded', issue_recorded
  );
end
$$;

revoke all on function public.pronunciation_question_context(text,uuid,integer,integer)
  from public, anon, authenticated;
grant execute on function public.pronunciation_question_context(text,uuid,integer,integer) to authenticated;
