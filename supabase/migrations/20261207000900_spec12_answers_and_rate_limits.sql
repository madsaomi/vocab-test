-- SPEC §12: «Авторизация, валидация схем, идемпотентность ответов и ограничение частоты запросов
-- обязательны. Не возвращать правильное написание и эталонное аудио до завершения первой устной попытки
-- (или фиксации статуса unavailable при технической невозможности записи).» SPEC §8: «Не выдавать ключи
-- будущих вопросов клиенту.» SPEC §1: numeric parameters are configurable.
--
-- Part A. No correct spelling before the first oral attempt.
-- public.pronunciation_question_context is callable by every student and returned 'word'. It no longer
-- does. The Next.js route, which needs the word for the provider, now calls
-- public.pronunciation_expected_word with a fresh HMAC-SHA256 made with PRONUNCIATION_SIGNING_SECRET
-- (same key as the attempt signature, stored in private.app_secrets, migration 20261207000500). A
-- student cannot produce it. Signed payload (must match canonicalPronunciationWordRequest in
-- src/server/pronunciation-canonical.ts), fields joined by a newline:
--   pronunciation-word-v1, learner (auth.uid()), session_kind, session_id, round_number, question,
--   purpose tag 'expected_word', issued_at (Unix epoch milliseconds).
-- The version tag differs from 'pronunciation-attempt-v1', so neither signature is valid for the other.
-- issued_at must lie within the last 60 s and at most 30 s in the future. The word is returned only for
-- the current question that has a written answer and no final pronunciation status yet.
-- Other paths: during an unfinished check, retake or review session, the study cards
-- (my_assignment_study) and the 'missed' lists of earlier results (first check, follow-up, finished
-- review sessions) no longer reveal words that are still waiting for their oral step there.
--
-- Part B. Rate limiting in the database (holds across server instances and for direct PostgREST calls).
-- private.enforce_rate_limit(bucket) counts calls per user, bucket and fixed window in
-- private.rate_limit_counters and raises SQLSTATE P0429 'rate_limited' (detail
-- 'bucket=<name>;retry_after=<seconds>') when the bucket's limit is exceeded. The raise rolls back the
-- increment and everything the call did. Limits live in public.rate_limit_settings, readable and
-- editable only by an administrator (get_rate_limit_settings / update_rate_limit_setting), audited.
-- Limitation: the counter is written in the caller's transaction, so a call that fails for another reason
-- (bad signature, wrong role, invalid parameters) rolls back its own increment and is not counted.
--
-- Function bodies are copied from their latest definitions (named at each function) with only the
-- marked changes; parameter references are qualified.

-- ---------------------------------------------------------------------------------------------------
-- Rate limit settings and counters
-- ---------------------------------------------------------------------------------------------------
create table public.rate_limit_settings (
  bucket text primary key check (bucket ~ '^[a-z_]{1,60}$'),
  max_calls integer not null check (max_calls between 1 and 1000000),
  -- Fixed window length; null only for focus_events_per_session, a total per session.
  window_seconds integer check (window_seconds is null or window_seconds between 1 and 86400),
  description text not null
);
alter table public.rate_limit_settings enable row level security;
revoke all on public.rate_limit_settings from public, anon, authenticated;
create trigger audit_change after insert or update or delete on public.rate_limit_settings
  for each row execute function private.audit_change();

-- Defaults: well above what a person can do by hand (a check step needs reading and typing; one
-- recorded pronunciation attempt needs speaking and a provider round trip; the focus tracker sends an
-- active tick every 15 s plus one event per away episode), far below what a script can send.
insert into public.rate_limit_settings (bucket, max_calls, window_seconds, description) values
  ('check_step', 240, 60, 'advance_assignment_check: шаги первичной проверки'),
  ('followup_step', 240, 60, 'advance_assignment_followup: шаги разбора ошибок и повторной проверки'),
  ('review_step', 240, 60, 'advance_review_session: шаги сессии повторения'),
  ('review_start', 20, 60, 'start_review_session: запуск сессии повторения'),
  ('daily_work', 60, 60, 'my_daily_work: открытие кабинета и выдача дневных заданий'),
  ('pronunciation_context', 60, 60, 'pronunciation_question_context: состояние шага произношения'),
  ('pronunciation_word', 30, 60, 'pronunciation_expected_word: слово для провайдера (только сервер)'),
  ('pronunciation_attempt', 30, 60, 'record_pronunciation_attempt: попытки произношения'),
  ('focus_event', 120, 60, 'record_focus_event: события переключений и активного времени'),
  ('focus_events_per_session', 5000, null, 'record_focus_event: всего событий на одну сессию (без окна)');

create table private.rate_limit_counters (
  user_id uuid not null,
  bucket text not null,
  window_start timestamptz not null,
  calls integer not null check (calls >= 1),
  primary key (user_id, bucket, window_start)
);
alter table private.rate_limit_counters enable row level security;
revoke all on private.rate_limit_counters from public, anon, authenticated;

-- Counts one call of auth.uid() in the bucket's current fixed window; raises P0429 above the limit.
-- now() keeps one transaction inside one window. Older windows of the same user and bucket are removed.
create function private.enforce_rate_limit(bucket_name text) returns void
language plpgsql security definer set search_path = ''
as $$
declare
  caller uuid := auth.uid();
  allowed integer;
  window_length integer;
  window_begin timestamptz;
  used integer;
begin
  if caller is null then raise insufficient_privilege; end if;
  select s.max_calls, s.window_seconds into allowed, window_length
    from public.rate_limit_settings s where s.bucket = enforce_rate_limit.bucket_name;
  if allowed is null or window_length is null then
    raise exception 'rate_limit_not_configured: %', enforce_rate_limit.bucket_name;
  end if;
  window_begin := date_bin(make_interval(secs => window_length), now(), timestamptz '2000-01-01 00:00:00+00');
  delete from private.rate_limit_counters c
    where c.user_id = caller and c.bucket = enforce_rate_limit.bucket_name and c.window_start < window_begin;
  insert into private.rate_limit_counters as c (user_id, bucket, window_start, calls)
    values (caller, enforce_rate_limit.bucket_name, window_begin, 1)
    on conflict (user_id, bucket, window_start) do update set calls = c.calls + 1
    returning c.calls into used;
  if used > allowed then
    raise exception using errcode = 'P0429', message = 'rate_limited',
      detail = format('bucket=%s;retry_after=%s', enforce_rate_limit.bucket_name,
        greatest(1, ceil(extract(epoch from
          window_begin + make_interval(secs => window_length) - now())))::integer);
  end if;
end
$$;
revoke all on function private.enforce_rate_limit(text) from public, anon, authenticated;

create function public.get_rate_limit_settings() returns jsonb
language plpgsql stable security definer set search_path = ''
as $$
begin
  if not private.has_role('admin') then raise insufficient_privilege; end if;
  return coalesce((select jsonb_agg(jsonb_build_object('bucket', s.bucket, 'max_calls', s.max_calls,
      'window_seconds', s.window_seconds, 'description', s.description) order by s.bucket)
    from public.rate_limit_settings s), '[]'::jsonb);
end
$$;

-- Changes one existing bucket. A windowed bucket keeps a window; the per-session cap keeps none.
create function public.update_rate_limit_setting(bucket_name text, new_max_calls integer,
  new_window_seconds integer default null)
returns void language plpgsql security definer set search_path = ''
as $$
declare
  existing_window integer;
begin
  if not private.has_role('admin') then raise insufficient_privilege; end if;
  select s.window_seconds into existing_window from public.rate_limit_settings s
    where s.bucket = update_rate_limit_setting.bucket_name for update;
  if not found
    or update_rate_limit_setting.new_max_calls is null
    or update_rate_limit_setting.new_max_calls not between 1 and 1000000
    or (existing_window is null) <> (update_rate_limit_setting.new_window_seconds is null)
    or update_rate_limit_setting.new_window_seconds not between 1 and 86400 then
    raise exception 'Invalid rate limit' using errcode = 'invalid_parameter_value';
  end if;
  update public.rate_limit_settings s
  set max_calls = update_rate_limit_setting.new_max_calls,
    window_seconds = update_rate_limit_setting.new_window_seconds
  where s.bucket = update_rate_limit_setting.bucket_name;
end
$$;
revoke all on function public.get_rate_limit_settings(), public.update_rate_limit_setting(text, integer, integer)
  from public, anon, authenticated;
grant execute on function public.get_rate_limit_settings(), public.update_rate_limit_setting(text, integer, integer)
  to authenticated;

-- ---------------------------------------------------------------------------------------------------
-- Part A: expected word only against a server signature
-- ---------------------------------------------------------------------------------------------------

-- HMAC-SHA256 hex of the canonical expected-word request. Not security definer, like
-- private.pronunciation_attempt_signature: it reads the secret only from a security definer caller.
-- Raises 55000 pronunciation_signing_not_configured when no secret is stored.
create function private.pronunciation_word_signature(
  learner uuid,
  p_session_kind text,
  p_session_id uuid,
  p_round_number integer,
  p_question integer,
  p_issued_at bigint
)
returns text language plpgsql stable set search_path = ''
as $$
declare
  secret text;
begin
  select s.value into secret from private.app_secrets s where s.name = 'pronunciation_signing_secret';
  if secret is null or length(secret) < 32 then
    raise exception using errcode = 'object_not_in_prerequisite_state',
      message = 'pronunciation_signing_not_configured';
  end if;
  return encode(extensions.hmac(
    convert_to(
      'pronunciation-word-v1'
      || E'\n' || pronunciation_word_signature.learner::text
      || E'\n' || pronunciation_word_signature.p_session_kind
      || E'\n' || pronunciation_word_signature.p_session_id::text
      || E'\n' || pronunciation_word_signature.p_round_number::text
      || E'\n' || pronunciation_word_signature.p_question::text
      || E'\n' || 'expected_word'
      || E'\n' || pronunciation_word_signature.p_issued_at::text,
      'UTF8'),
    convert_to(secret, 'UTF8'),
    'sha256'), 'hex');
end
$$;
revoke all on function private.pronunciation_word_signature(uuid, text, uuid, integer, integer, bigint)
  from public, anon, authenticated;

-- Called only by the Next.js pronunciation route with the student's JWT; the word goes to the provider
-- and is never returned to the browser.
create function public.pronunciation_expected_word(
  session_kind text,
  session_id uuid,
  round_number integer,
  question integer,
  signature text default null,
  issued_at bigint default null
)
returns text language plpgsql security definer set search_path = ''
as $$
declare
  learner uuid := auth.uid();
  qrow record;
  expected_signature text;
  now_ms bigint;
begin
  if not private.has_role('student') then raise insufficient_privilege; end if;
  perform private.enforce_rate_limit('pronunciation_word');
  if pronunciation_expected_word.session_kind is null
    or pronunciation_expected_word.session_kind not in ('check', 'followup', 'review')
    or pronunciation_expected_word.session_id is null
    or pronunciation_expected_word.round_number is null or pronunciation_expected_word.round_number < 0
    or pronunciation_expected_word.question is null or pronunciation_expected_word.question < 1 then
    raise invalid_parameter_value;
  end if;
  if pronunciation_expected_word.signature is null or pronunciation_expected_word.issued_at is null then
    raise exception using errcode = 'insufficient_privilege', message = 'pronunciation_word_signature_invalid';
  end if;
  expected_signature := private.pronunciation_word_signature(learner,
    pronunciation_expected_word.session_kind, pronunciation_expected_word.session_id,
    pronunciation_expected_word.round_number, pronunciation_expected_word.question,
    pronunciation_expected_word.issued_at);
  if lower(pronunciation_expected_word.signature) is distinct from expected_signature then
    raise exception using errcode = 'insufficient_privilege', message = 'pronunciation_word_signature_invalid';
  end if;
  now_ms := (extract(epoch from clock_timestamp()) * 1000)::bigint;
  if pronunciation_expected_word.issued_at < now_ms - 60 * 1000
    or pronunciation_expected_word.issued_at > now_ms + 30 * 1000 then
    raise exception using errcode = 'insufficient_privilege', message = 'pronunciation_word_signature_expired';
  end if;

  select * into qrow
  from private.lookup_pronunciation_question(learner, pronunciation_expected_word.session_kind,
    pronunciation_expected_word.session_id, pronunciation_expected_word.round_number,
    pronunciation_expected_word.question);
  if not found then raise insufficient_privilege; end if;
  return qrow.word;
end
$$;
revoke all on function public.pronunciation_expected_word(text, uuid, integer, integer, text, bigint)
  from public, anon, authenticated;
grant execute on function public.pronunciation_expected_word(text, uuid, integer, integer, text, bigint)
  to authenticated;

-- Copied from 20261207000700. Changes: no 'word' in the result; rate limited; volatile (it writes the
-- rate limit counter; PostgREST would run a stable function read-only).
create or replace function public.pronunciation_question_context(
  session_kind text,
  session_id uuid,
  round_number integer,
  question integer
)
returns jsonb language plpgsql security definer set search_path = ''
as $$
declare
  learner uuid := auth.uid();
  qrow record;
  attempts_used integer;
  issue_recorded boolean;
begin
  if not private.has_role('student') then raise insufficient_privilege; end if;
  perform private.enforce_rate_limit('pronunciation_context');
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

-- Copied from 20261207000500. Change: rate limited.
create or replace function public.record_pronunciation_attempt(
  session_kind text,
  session_id uuid,
  round_number integer,
  question integer,
  status text,
  confidence numeric,
  reason text,
  provider text,
  model_version text,
  signature text default null,
  issued_at bigint default null
)
returns jsonb language plpgsql security definer set search_path = ''
as $$
declare
  learner uuid := auth.uid();
  qrow record;
  next_attempt integer;
  should_finalize boolean;
  final_reason text;
  received_at timestamptz;
  final_status text;
  issue_reason text;
  expected_signature text;
  now_ms bigint;
begin
  if not private.has_role('student') then raise insufficient_privilege; end if;
  perform private.enforce_rate_limit('pronunciation_attempt');
  if record_pronunciation_attempt.session_kind is null
    or record_pronunciation_attempt.session_kind not in ('check', 'followup', 'review')
    or record_pronunciation_attempt.session_id is null
    or record_pronunciation_attempt.round_number is null or record_pronunciation_attempt.round_number < 0
    or record_pronunciation_attempt.question is null or record_pronunciation_attempt.question < 1
    or record_pronunciation_attempt.status is null
    or record_pronunciation_attempt.status not in ('correct', 'issue', 'unavailable')
    or (record_pronunciation_attempt.confidence is not null
      and (record_pronunciation_attempt.confidence < 0 or record_pronunciation_attempt.confidence > 1))
    or record_pronunciation_attempt.provider is null or length(trim(record_pronunciation_attempt.provider)) = 0
    or record_pronunciation_attempt.model_version is null
    or length(trim(record_pronunciation_attempt.model_version)) = 0 then
    raise invalid_parameter_value;
  end if;

  select * into qrow
  from private.lookup_pronunciation_question(learner, record_pronunciation_attempt.session_kind,
    record_pronunciation_attempt.session_id, record_pronunciation_attempt.round_number,
    record_pronunciation_attempt.question);
  if not found then raise insufficient_privilege; end if;

  select coalesce(max(r.attempt_number), 0)::integer + 1 into next_attempt
  from public.pronunciation_results r
  where r.student_id = learner and r.session_kind = record_pronunciation_attempt.session_kind
    and r.session_id = record_pronunciation_attempt.session_id
    and r.round_number = record_pronunciation_attempt.round_number
    and r.question = record_pronunciation_attempt.question;

  if next_attempt > 4 then raise invalid_parameter_value; end if;

  -- Only the server can vouch for 'correct' and 'issue'; a signature sent with 'unavailable' is checked too.
  if record_pronunciation_attempt.status <> 'unavailable' or record_pronunciation_attempt.signature is not null then
    if record_pronunciation_attempt.signature is null or record_pronunciation_attempt.issued_at is null then
      raise exception using errcode = 'insufficient_privilege', message = 'pronunciation_signature_invalid';
    end if;
    expected_signature := private.pronunciation_attempt_signature(learner,
      record_pronunciation_attempt.session_kind, record_pronunciation_attempt.session_id,
      record_pronunciation_attempt.round_number, record_pronunciation_attempt.question, next_attempt,
      record_pronunciation_attempt.status, record_pronunciation_attempt.confidence,
      record_pronunciation_attempt.reason, record_pronunciation_attempt.provider,
      record_pronunciation_attempt.model_version, record_pronunciation_attempt.issued_at);
    if lower(record_pronunciation_attempt.signature) is distinct from expected_signature then
      raise exception using errcode = 'insufficient_privilege', message = 'pronunciation_signature_invalid';
    end if;
    now_ms := (extract(epoch from clock_timestamp()) * 1000)::bigint;
    if record_pronunciation_attempt.issued_at < now_ms - 5 * 60 * 1000
      or record_pronunciation_attempt.issued_at > now_ms + 30 * 1000 then
      raise exception using errcode = 'insufficient_privilege', message = 'pronunciation_signature_expired';
    end if;
  end if;

  insert into public.pronunciation_results (
    student_id, session_kind, session_id, round_number, question, attempt_number,
    status, confidence, reason, provider, model_version
  ) values (
    learner, record_pronunciation_attempt.session_kind, record_pronunciation_attempt.session_id,
    record_pronunciation_attempt.round_number, record_pronunciation_attempt.question, next_attempt,
    record_pronunciation_attempt.status, record_pronunciation_attempt.confidence,
    nullif(trim(record_pronunciation_attempt.reason), ''), trim(record_pronunciation_attempt.provider),
    trim(record_pronunciation_attempt.model_version)
  );

  should_finalize := record_pronunciation_attempt.status in ('correct', 'unavailable') or next_attempt >= 4;
  if should_finalize then
    final_status := record_pronunciation_attempt.status;
    if final_status = 'unavailable' then
      issue_reason := private.pronunciation_issue_reason(learner, record_pronunciation_attempt.session_kind,
        record_pronunciation_attempt.session_id, record_pronunciation_attempt.round_number,
        record_pronunciation_attempt.question);
      if issue_reason is not null then final_status := 'issue'; end if;
    end if;
    final_reason := case
      when final_status = 'correct' then null
      when issue_reason is not null then issue_reason
      else coalesce(nullif(trim(record_pronunciation_attempt.reason), ''),
        case when record_pronunciation_attempt.status = 'issue' then 'pronunciation_issue'
          else 'provider_unavailable' end)
    end;
    received_at := clock_timestamp();

    if record_pronunciation_attempt.session_kind = 'check' then
      update public.assignment_check_questions q
      set pronunciation_status = final_status, pronunciation_reason = final_reason,
        pronunciation_recorded_at = received_at
      where q.assignment_id = record_pronunciation_attempt.session_id
        and q.question = record_pronunciation_attempt.question;
    elsif record_pronunciation_attempt.session_kind = 'followup' then
      update public.assignment_followup_questions q
      set pronunciation_status = final_status, pronunciation_reason = final_reason,
        pronunciation_recorded_at = received_at
      where q.assignment_id = record_pronunciation_attempt.session_id
        and q.round_number = record_pronunciation_attempt.round_number
        and q.kind = 'retake' and q.question = record_pronunciation_attempt.question;
    else
      perform private.apply_review_outcome(learner, qrow.word_version_id, 'review',
        record_pronunciation_attempt.session_id::text || '/' || record_pronunciation_attempt.question,
        received_at, qrow.verdict, final_status, qrow.response_ms);
      update public.review_session_questions q
      set pronunciation_status = final_status, pronunciation_reason = final_reason,
        pronunciation_recorded_at = received_at
      where q.session_id = record_pronunciation_attempt.session_id
        and q.question = record_pronunciation_attempt.question;
    end if;

    return jsonb_build_object(
      'finalized', true,
      'final_status', final_status,
      'attempts_used', next_attempt,
      'max_attempts', 4,
      'reference_audio', null
    );
  end if;

  return jsonb_build_object(
    'finalized', false,
    'final_status', null,
    'attempts_used', next_attempt,
    'max_attempts', 4,
    'reference_audio', qrow.audio
  );
end
$$;

revoke all on function public.record_pronunciation_attempt(text, uuid, integer, integer, text, numeric, text,
  text, text, text, bigint) from public, anon, authenticated;
grant execute on function public.record_pronunciation_attempt(text, uuid, integer, integer, text, numeric, text,
  text, text, text, bigint) to authenticated;

-- ---------------------------------------------------------------------------------------------------
-- Rate limits on the answer / advance functions
-- ---------------------------------------------------------------------------------------------------

-- Copied from 20261207000400. Change: rate limited.
create or replace function public.advance_assignment_check(target uuid, question integer, step text, written text default null)
returns void language plpgsql security definer set search_path = ''
as $$
declare
  assignment public.assignments%rowtype;
  check_session public.assignment_checks%rowtype;
  current_item public.assignment_check_questions%rowtype;
  study_order integer[];
  test_order integer[];
  answer_normalized text;
  total integer;
  correct integer;
  issue_reason text;
begin
  if not private.has_role('student') then raise insufficient_privilege; end if;
  perform private.enforce_rate_limit('check_step');
  select * into assignment from public.assignments a
    where a.id = advance_assignment_check.target and a.student_id = auth.uid() for update;
  if not found then raise insufficient_privilege; end if;
  if advance_assignment_check.step is null
    or advance_assignment_check.step not in ('start', 'write', 'unavailable', 'next') then
    raise invalid_parameter_value;
  end if;
  select * into check_session from public.assignment_checks c where c.assignment_id = advance_assignment_check.target;

  if advance_assignment_check.step = 'start' then
    if check_session.assignment_id is not null or assignment.completed_at is not null then return; end if;
    select array_agg(i.position order by i.position), array_agg(i.position order by random())
      into study_order, test_order from public.assignment_items i
      where i.assignment_id = advance_assignment_check.target;
    if test_order is null then raise no_data_found; end if;
    if cardinality(test_order) > 1 and test_order = study_order then
      test_order := test_order[2:cardinality(test_order)] || test_order[1];
    end if;
    insert into public.assignment_checks(assignment_id) values (advance_assignment_check.target);
    insert into public.assignment_check_questions(assignment_id, question, item_position)
    select advance_assignment_check.target, positions.ordinality, positions.position
    from unnest(test_order) with ordinality as positions(position, ordinality);
    return;
  end if;

  if check_session.assignment_id is null or check_session.finished_at is not null
    or advance_assignment_check.question is distinct from check_session.current_question then return; end if;
  select * into current_item from public.assignment_check_questions q
    where q.assignment_id = advance_assignment_check.target and q.question = check_session.current_question;

  if advance_assignment_check.step = 'write' and current_item.answered_at is null then
    if advance_assignment_check.written is null or length(advance_assignment_check.written) > 250 then
      raise invalid_parameter_value;
    end if;
    answer_normalized := lower(regexp_replace(normalize(advance_assignment_check.written),
      '^[[:space:]]+|[[:space:]]+$', '', 'g'));
    update public.assignment_check_questions q
    set raw_answer = advance_assignment_check.written, normalized_answer = answer_normalized,
      verdict = grade.verdict, grading_reason = grade.reason, answered_at = now()
    from public.assignment_items i
    cross join lateral private.grade_assignment_answer(i.word_version_id, answer_normalized) grade
    where i.assignment_id = q.assignment_id and i.position = q.item_position
      and q.assignment_id = advance_assignment_check.target and q.question = check_session.current_question;
  elsif advance_assignment_check.step = 'unavailable' and current_item.answered_at is not null
    and current_item.pronunciation_status is null then
    issue_reason := private.pronunciation_issue_reason(assignment.student_id, 'check',
      advance_assignment_check.target, 0, check_session.current_question);
    update public.assignment_check_questions q
    set pronunciation_status = case when issue_reason is null then 'unavailable' else 'issue' end,
      pronunciation_reason = coalesce(issue_reason, 'provider_not_configured'),
      pronunciation_recorded_at = now()
    where q.assignment_id = advance_assignment_check.target and q.question = check_session.current_question;
  elsif advance_assignment_check.step = 'next' and current_item.pronunciation_status is not null then
    if exists (
      select 1 from public.assignment_check_questions q
      where q.assignment_id = advance_assignment_check.target and q.question = check_session.current_question + 1
    ) then
      update public.assignment_checks c set current_question = c.current_question + 1
        where c.assignment_id = advance_assignment_check.target;
    else
      select count(*)::integer, count(*) filter (where q.verdict in ('correct', 'spelling'))::integer
        into total, correct from public.assignment_check_questions q
        where q.assignment_id = advance_assignment_check.target;
      update public.assignment_checks c set finished_at = now() where c.assignment_id = advance_assignment_check.target;
      if correct >= (4 * total + 4) / 5 then
        update public.assignments a set completed_at = now()
          where a.id = advance_assignment_check.target and a.completed_at is null;
      end if;
    end if;
  end if;
end
$$;

revoke all on function public.advance_assignment_check(uuid, integer, text, text) from public, anon, authenticated;
grant execute on function public.advance_assignment_check(uuid, integer, text, text) to authenticated;

-- Copied from 20261207000400. Change: rate limited.
create or replace function public.advance_assignment_followup(target uuid, round_number integer, question integer,
  step text, written text default null)
returns void language plpgsql security definer set search_path = ''
as $$
declare
  assignment public.assignments%rowtype;
  latest public.assignment_followup_rounds%rowtype;
  item public.assignment_followup_questions%rowtype;
  last_round integer;
  needs_break boolean;
  study_order integer[];
  test_order integer[];
  answer_normalized text;
  total integer;
  correct integer;
  issue_reason text;
begin
  if not private.has_role('student') then raise insufficient_privilege; end if;
  perform private.enforce_rate_limit('followup_step');
  select a.* into assignment
  from public.assignments a join public.assignment_checks c on c.assignment_id = a.id
  where a.id = advance_assignment_followup.target and a.student_id = auth.uid() and c.finished_at is not null
  for update of a;
  if not found then raise insufficient_privilege; end if;
  if advance_assignment_followup.step is null
    or advance_assignment_followup.step not in ('start_correction', 'resume_after_break', 'correction_write',
    'correction_next', 'start_retake', 'write', 'unavailable', 'next') then
    raise invalid_parameter_value;
  end if;
  if assignment.completed_at is not null then return; end if;

  select * into latest from public.assignment_followup_rounds r
    where r.assignment_id = advance_assignment_followup.target order by r.round_number desc limit 1;
  last_round := coalesce(latest.round_number, 0);

  if advance_assignment_followup.step in ('start_correction', 'resume_after_break') then
    needs_break := last_round > 0 and last_round % 2 = 0;
    if (latest.phase is not null and latest.phase <> 'finished')
      or advance_assignment_followup.round_number is distinct from last_round + 1
      or advance_assignment_followup.question is distinct from 0
      or needs_break <> (advance_assignment_followup.step = 'resume_after_break') then return; end if;
    select count(*), count(*) filter (where a.verdict in ('correct', 'spelling'))
      into total, correct from private.assignment_independent_answers(advance_assignment_followup.target, last_round) a;
    if correct >= (4 * total + 4) / 5 then return; end if;
    insert into public.assignment_followup_rounds(assignment_id, round_number, phase)
      values (advance_assignment_followup.target, last_round + 1, 'correction');
    insert into public.assignment_followup_questions(assignment_id, round_number, kind, question, item_position)
      select advance_assignment_followup.target, last_round + 1, 'correction', ordered.question, ordered.item_position
      from private.assignment_correction_order(advance_assignment_followup.target, last_round) ordered;
    return;
  end if;

  if latest.round_number is null or advance_assignment_followup.round_number is distinct from latest.round_number then
    return;
  end if;
  if advance_assignment_followup.step = 'start_retake' and latest.phase = 'retake_ready'
    and advance_assignment_followup.question = 0 then
    select array_agg(i.position order by i.position), array_agg(i.position order by random())
      into study_order, test_order from public.assignment_items i
      where i.assignment_id = advance_assignment_followup.target;
    if cardinality(test_order) > 1 and test_order = study_order then
      test_order := test_order[2:cardinality(test_order)] || test_order[1];
    end if;
    insert into public.assignment_followup_questions(assignment_id, round_number, kind, question, item_position)
      select advance_assignment_followup.target, last_round, 'retake', ordered.ordinality, ordered.position
      from unnest(test_order) with ordinality as ordered(position, ordinality);
    update public.assignment_followup_rounds r set phase = 'retake', current_question = 1
      where r.assignment_id = advance_assignment_followup.target and r.round_number = last_round;
    return;
  end if;

  if latest.phase not in ('correction', 'retake')
    or advance_assignment_followup.question is distinct from latest.current_question then return; end if;
  select * into item from public.assignment_followup_questions q
  where q.assignment_id = advance_assignment_followup.target and q.round_number = last_round
    and q.kind = latest.phase and q.question = latest.current_question;

  if item.answered_at is null and (
    (latest.phase = 'correction' and advance_assignment_followup.step = 'correction_write')
    or (latest.phase = 'retake' and advance_assignment_followup.step = 'write')
  ) then
    if advance_assignment_followup.written is null or length(advance_assignment_followup.written) > 250 then
      raise invalid_parameter_value;
    end if;
    answer_normalized := lower(regexp_replace(normalize(advance_assignment_followup.written),
      '^[[:space:]]+|[[:space:]]+$', '', 'g'));
    update public.assignment_followup_questions q
    set raw_answer = advance_assignment_followup.written, normalized_answer = answer_normalized,
      verdict = grade.verdict, grading_reason = grade.reason, answered_at = now()
    from public.assignment_items i
    cross join lateral private.grade_assignment_answer(i.word_version_id, answer_normalized) grade
    where i.assignment_id = q.assignment_id and i.position = q.item_position
      and q.assignment_id = advance_assignment_followup.target and q.round_number = last_round
      and q.kind = latest.phase and q.question = latest.current_question;
  elsif latest.phase = 'retake' and advance_assignment_followup.step = 'unavailable'
    and item.answered_at is not null and item.pronunciation_status is null then
    issue_reason := private.pronunciation_issue_reason(assignment.student_id, 'followup',
      advance_assignment_followup.target, last_round, latest.current_question);
    update public.assignment_followup_questions q
    set pronunciation_status = case when issue_reason is null then 'unavailable' else 'issue' end,
      pronunciation_reason = coalesce(issue_reason, 'provider_not_configured'),
      pronunciation_recorded_at = now()
    where q.assignment_id = advance_assignment_followup.target and q.round_number = last_round
      and q.kind = 'retake' and q.question = latest.current_question;
  elsif (latest.phase = 'correction' and advance_assignment_followup.step = 'correction_next'
      and item.answered_at is not null)
    or (latest.phase = 'retake' and advance_assignment_followup.step = 'next'
      and item.pronunciation_status is not null) then
    if exists (
      select 1 from public.assignment_followup_questions q
      where q.assignment_id = advance_assignment_followup.target and q.round_number = last_round
        and q.kind = latest.phase and q.question = latest.current_question + 1
    ) then
      update public.assignment_followup_rounds r set current_question = r.current_question + 1
        where r.assignment_id = advance_assignment_followup.target and r.round_number = last_round;
    elsif latest.phase = 'correction' then
      update public.assignment_followup_rounds r set phase = 'retake_ready'
        where r.assignment_id = advance_assignment_followup.target and r.round_number = last_round;
    else
      select count(*), count(*) filter (where a.verdict in ('correct', 'spelling'))
        into total, correct from private.assignment_independent_answers(advance_assignment_followup.target, last_round) a;
      update public.assignment_followup_rounds r set phase = 'finished', finished_at = now(), correct_count = correct
        where r.assignment_id = advance_assignment_followup.target and r.round_number = last_round;
      if correct >= (4 * total + 4) / 5 then
        update public.assignments a set completed_at = now()
          where a.id = advance_assignment_followup.target and a.completed_at is null;
      end if;
    end if;
  end if;
end
$$;

revoke all on function public.advance_assignment_followup(uuid, integer, integer, text, text)
  from public, anon, authenticated;
grant execute on function public.advance_assignment_followup(uuid, integer, integer, text, text) to authenticated;

-- Copied from 20261207000400. Change: rate limited.
create or replace function public.advance_review_session(target uuid, question integer, step text, written text default null)
returns void language plpgsql security definer set search_path = ''
as $$
declare
  review public.review_sessions%rowtype;
  item public.review_session_questions%rowtype;
  answer_normalized text;
  received_at timestamptz;
  response_time integer;
  issue_reason text;
begin
  if not private.has_role('student') then raise insufficient_privilege; end if;
  perform private.enforce_rate_limit('review_step');
  select * into review from public.review_sessions s
    where s.id = advance_review_session.target and s.student_id = auth.uid() for update;
  if not found then raise insufficient_privilege; end if;
  if advance_review_session.step is null or advance_review_session.step not in ('write', 'unavailable', 'next') then
    raise invalid_parameter_value;
  end if;
  if review.finished_at is not null or advance_review_session.question is distinct from review.current_question then
    return;
  end if;

  select * into item from public.review_session_questions q
    where q.session_id = advance_review_session.target and q.question = review.current_question;
  if advance_review_session.step = 'write' and item.answered_at is null then
    if advance_review_session.written is null or length(advance_review_session.written) > 250 then
      raise invalid_parameter_value;
    end if;
    received_at := clock_timestamp();
    response_time := least(2147483647, greatest(0,
      floor(1000 * extract(epoch from received_at - item.presented_at))))::integer;
    answer_normalized := lower(regexp_replace(normalize(advance_review_session.written),
      '^[[:space:]]+|[[:space:]]+$', '', 'g'));
    update public.review_session_questions q
    set raw_answer = advance_review_session.written, normalized_answer = answer_normalized, verdict = grade.verdict,
      grading_reason = grade.reason, answered_at = received_at, response_ms = response_time
    from private.grade_assignment_answer(item.word_version_id, answer_normalized) grade
    where q.session_id = advance_review_session.target and q.question = review.current_question;
  elsif advance_review_session.step = 'unavailable' and item.answered_at is not null
    and item.pronunciation_status is null then
    received_at := clock_timestamp();
    issue_reason := private.pronunciation_issue_reason(review.student_id, 'review',
      advance_review_session.target, 0, review.current_question);
    perform private.apply_review_outcome(review.student_id, item.word_version_id, 'review',
      advance_review_session.target::text || '/' || item.question, received_at, item.verdict,
      case when issue_reason is null then 'unavailable' else 'issue' end, item.response_ms);
    update public.review_session_questions q
    set pronunciation_status = case when issue_reason is null then 'unavailable' else 'issue' end,
      pronunciation_reason = coalesce(issue_reason, 'provider_not_configured'),
      pronunciation_recorded_at = received_at
    where q.session_id = advance_review_session.target and q.question = review.current_question;
  elsif advance_review_session.step = 'next' and item.pronunciation_status is not null then
    update public.review_session_questions q set presented_at = clock_timestamp()
      where q.session_id = advance_review_session.target and q.question = review.current_question + 1;
    if found then
      update public.review_sessions s set current_question = review.current_question + 1
        where s.id = advance_review_session.target;
    else
      update public.review_sessions s set finished_at = clock_timestamp() where s.id = advance_review_session.target;
    end if;
  end if;
end
$$;

revoke all on function public.advance_review_session(uuid, integer, text, text) from public, anon, authenticated;
grant execute on function public.advance_review_session(uuid, integer, text, text) to authenticated;

-- Copied from 20261206000600. Change: rate limited.
create or replace function public.start_review_session() returns uuid
language plpgsql security definer set search_path = ''
as $$
declare
  learner uuid := auth.uid();
  cutoff timestamptz;
  start_of_day timestamptz;
  target uuid;
  selected_versions uuid[];
begin
  if not private.has_role('student') then raise insufficient_privilege; end if;
  perform private.enforce_rate_limit('review_start');

  -- Serialize selection for this learner before inspecting the active session.
  perform pg_advisory_xact_lock(660006, hashtext(learner::text));
  select id into target from public.review_sessions s
    where s.student_id = learner and s.finished_at is null;
  if found then return target; end if;

  cutoff := clock_timestamp();
  start_of_day := date_trunc('day', cutoff at time zone 'Asia/Tashkent') at time zone 'Asia/Tashkent';
  with eligible as materialized (
    select w.word_version_id, lower(btrim(v.content->>'translation')) as prompt_key,
      w.next_due_at < start_of_day as overdue, w.weak,
      date_trunc('hour', w.next_due_at) as due_hour, random() as shuffle_key
    from public.learner_word_state w
    join public.word_versions v on v.id = w.word_version_id
    where w.student_id = learner and w.next_due_at <= cutoff
  ), best_per_prompt as (
    select distinct on (prompt_key) *
    from eligible
    order by prompt_key, overdue desc, weak desc, due_hour, shuffle_key
  ), selected as (
    select * from best_per_prompt
    order by overdue desc, weak desc, due_hour, shuffle_key
    limit (select s.session_limit from public.review_settings s where s.id)
  )
  select array_agg(word_version_id order by overdue desc, weak desc, due_hour, shuffle_key)
    into selected_versions from selected;
  if selected_versions is null then return null; end if;

  insert into public.review_sessions(student_id, started_at) values (learner, cutoff) returning id into target;
  insert into public.review_session_questions(session_id, question, word_version_id, presented_at)
    select target, q.ordinality, q.word_version_id, case when q.ordinality = 1 then cutoff end
    from unnest(selected_versions) with ordinality q(word_version_id, ordinality);
  return target;
end
$$;
revoke all on function public.start_review_session() from public, anon, authenticated;
grant execute on function public.start_review_session() to authenticated;

-- Copied from 20261206000400. Change: rate limited (it issues the day's assignments, a write).
create or replace function public.my_daily_work() returns jsonb
language plpgsql security definer set search_path = ''
as $$
declare today date := (now() at time zone 'Asia/Tashkent')::date;
begin
  if not private.has_role('student') then raise insufficient_privilege; end if;
  perform private.enforce_rate_limit('daily_work');
  perform private.issue_assignments(auth.uid(), today);
  return jsonb_build_object('today', today, 'assignments', coalesce((
    select jsonb_agg(jsonb_build_object(
      'id', a.id,
      'date', a.assigned_on,
      'day', a.study_day,
      'deadline', a.deadline_at,
      'group', g.name,
      'word_count', (select count(*) from public.assignment_items i where i.assignment_id = a.id),
      'assessment_started', (c.assignment_id is not null and c.finished_at is null)
        or coalesce(followup.phase = 'retake', false),
      'assessment_finished', c.finished_at is not null,
      'followup_state', case
        when followup.phase = 'correction' then 'correction'
        when followup.phase in ('retake_ready', 'retake') then 'retake'
        when followup.phase = 'finished' and followup.round_number % 2 = 0 then 'pause'
        when followup.phase = 'finished' then 'result'
      end
    ) order by a.assigned_on desc, g.name)
    from public.assignments a
    join public.groups g on g.id = a.group_id
    left join public.assignment_checks c on c.assignment_id = a.id
    left join lateral (
      select r.phase, r.round_number from public.assignment_followup_rounds r
      where r.assignment_id = a.id order by r.round_number desc limit 1
    ) followup on true
    where a.student_id = auth.uid() and a.completed_at is null and a.assigned_on <= today
  ), '[]'::jsonb));
end
$$;
revoke all on function public.my_daily_work() from public, anon, authenticated;
grant execute on function public.my_daily_work() to authenticated;

-- Copied from 20261207000100. Changes: rate limited; at most focus_events_per_session events per
-- learner and session (P0429 above it).
create or replace function public.record_focus_event(
  session_kind text,
  session_id uuid,
  round_number integer,
  question integer,
  phase text,
  signal text,
  started_at timestamptz,
  ended_at timestamptz,
  duration_ms integer,
  client_event_id text
)
returns void language plpgsql security definer set search_path = ''
as $$
declare
  session_cap integer;
begin
  if not private.has_role('student') then raise insufficient_privilege; end if;
  perform private.enforce_rate_limit('focus_event');

  if record_focus_event.session_kind is null
    or record_focus_event.session_kind not in ('check', 'followup', 'review')
    or record_focus_event.session_id is null
    or record_focus_event.round_number is null or record_focus_event.round_number < 0
    or record_focus_event.question is null or record_focus_event.question < 0
    or record_focus_event.phase is null
    or record_focus_event.phase not in ('question', 'pronunciation', 'correction_question', 'feedback')
    or record_focus_event.signal is null
    or record_focus_event.signal not in ('visibility_hidden', 'window_blur', 'pagehide', 'paste_attempt', 'active_tick')
    or record_focus_event.started_at is null or record_focus_event.ended_at is null
    or not isfinite(record_focus_event.started_at) or not isfinite(record_focus_event.ended_at)
    or record_focus_event.ended_at < record_focus_event.started_at
    or record_focus_event.duration_ms is null or record_focus_event.duration_ms < 0
    or record_focus_event.duration_ms > 86400000
    or record_focus_event.client_event_id is null or length(trim(record_focus_event.client_event_id)) < 1
    or length(trim(record_focus_event.client_event_id)) > 120 then
    raise invalid_parameter_value;
  end if;

  if record_focus_event.session_kind in ('check', 'followup') then
    if not exists (
      select 1 from public.assignments a where a.id = record_focus_event.session_id and a.student_id = auth.uid()
    ) then raise insufficient_privilege; end if;
  elsif record_focus_event.session_kind = 'review' then
    if not exists (
      select 1 from public.review_sessions s where s.id = record_focus_event.session_id and s.student_id = auth.uid()
    ) then raise insufficient_privilege; end if;
  else
    raise insufficient_privilege;
  end if;

  select s.max_calls into session_cap from public.rate_limit_settings s where s.bucket = 'focus_events_per_session';
  if session_cap is not null and (
    select count(*) from public.focus_events e
    where e.student_id = auth.uid() and e.session_kind = record_focus_event.session_kind
      and e.session_id = record_focus_event.session_id
  ) >= session_cap then
    raise exception using errcode = 'P0429', message = 'rate_limited',
      detail = 'bucket=focus_events_per_session;retry_after=0';
  end if;

  insert into public.focus_events (
    student_id, session_kind, session_id, round_number, question, phase, signal,
    started_at, ended_at, duration_ms, client_event_id
  ) values (
    auth.uid(), record_focus_event.session_kind, record_focus_event.session_id, record_focus_event.round_number,
    record_focus_event.question, record_focus_event.phase, record_focus_event.signal,
    record_focus_event.started_at, record_focus_event.ended_at, record_focus_event.duration_ms,
    trim(record_focus_event.client_event_id)
  )
  -- No conflict target: listing columns here collides with same-named parameters (42702).
  -- The only other unique key is the generated uuid primary key, so behaviour is unchanged.
  on conflict do nothing;
end
$$;

revoke all on function public.record_focus_event(text,uuid,integer,integer,text,text,timestamptz,timestamptz,integer,text)
  from public, anon, authenticated;
grant execute on function public.record_focus_event(text,uuid,integer,integer,text,text,timestamptz,timestamptz,integer,text)
  to authenticated;

-- ---------------------------------------------------------------------------------------------------
-- Part A: other paths to the spelling of a question that still waits for its oral step
-- ---------------------------------------------------------------------------------------------------

-- Word senses the learner is still being assessed on: every question of an unfinished first check,
-- of a running retake round or of an unfinished review session that has no final pronunciation status
-- yet (current and future questions).
create function private.pending_assessment_senses(learner uuid)
returns table (sense_id uuid) language sql stable set search_path = ''
as $$
  select v.sense_id
  from public.assignments a
  join public.assignment_checks c on c.assignment_id = a.id and c.finished_at is null
  join public.assignment_check_questions q on q.assignment_id = a.id and q.pronunciation_status is null
  join public.assignment_items i on i.assignment_id = a.id and i.position = q.item_position
  join public.word_versions v on v.id = i.word_version_id
  where a.student_id = pending_assessment_senses.learner
  union
  select v.sense_id
  from public.assignments a
  join public.assignment_followup_rounds r on r.assignment_id = a.id and r.phase = 'retake'
  join public.assignment_followup_questions q on q.assignment_id = a.id and q.round_number = r.round_number
    and q.kind = 'retake' and q.pronunciation_status is null
  join public.assignment_items i on i.assignment_id = a.id and i.position = q.item_position
  join public.word_versions v on v.id = i.word_version_id
  where a.student_id = pending_assessment_senses.learner
  union
  select v.sense_id
  from public.review_sessions s
  join public.review_session_questions q on q.session_id = s.id and q.pronunciation_status is null
  join public.word_versions v on v.id = q.word_version_id
  where s.student_id = pending_assessment_senses.learner and s.finished_at is null
$$;
revoke all on function private.pending_assessment_senses(uuid) from public, anon, authenticated;

-- Copied from 20261206000400. Change: also refused while any of its words waits for an oral step in
-- another check, retake or review session (message 'Words are being assessed elsewhere').
create or replace function public.my_assignment_study(target uuid) returns jsonb
language plpgsql security definer set search_path = ''
as $$
declare assignment public.assignments%rowtype;
begin
  if not private.has_role('student') then raise insufficient_privilege; end if;

  select a.* into assignment
  from public.assignments a
  where a.id = my_assignment_study.target and a.student_id = auth.uid()
    and a.assigned_on <= (now() at time zone 'Asia/Tashkent')::date
  for share;
  if not found then return null; end if;

  if exists (
    select 1 from public.assignment_checks c
    where c.assignment_id = my_assignment_study.target and c.finished_at is null
  ) or exists (
    select 1 from public.assignment_followup_rounds r
    where r.assignment_id = my_assignment_study.target and r.phase = 'retake'
  ) then
    raise object_not_in_prerequisite_state using message = 'Assessment is in progress';
  end if;

  if exists (
    select 1 from public.assignment_items i
    join public.word_versions v on v.id = i.word_version_id
    join private.pending_assessment_senses(auth.uid()) p on p.sense_id = v.sense_id
    where i.assignment_id = my_assignment_study.target
  ) then
    raise object_not_in_prerequisite_state using message = 'Words are being assessed elsewhere';
  end if;

  return (
    select jsonb_build_object(
      'id', assignment.id,
      'date', assignment.assigned_on,
      'day', assignment.study_day,
      'group', g.name,
      'words', (
        select coalesce(jsonb_agg(jsonb_build_object(
          'position', i.position,
          'word', v.content->>'word',
          'translation', v.content->>'translation',
          'part_of_speech', v.content->>'part_of_speech',
          'definition', v.content->>'definition',
          'example_1', v.content->>'example_1',
          'example_2', v.content->>'example_2',
          'image', v.content->>'image',
          'audio', v.content->>'audio'
        ) order by i.position), '[]'::jsonb)
        from public.assignment_items i
        join public.word_versions v on v.id = i.word_version_id
        where i.assignment_id = my_assignment_study.target
      )
    )
    from public.groups g where g.id = assignment.group_id
  );
end
$$;
revoke all on function public.my_assignment_study(uuid) from public, anon, authenticated;
grant execute on function public.my_assignment_study(uuid) to authenticated;

-- Copied from 20261206000200 (created as public.read_assignment_check, moved to schema private by
-- 20261206000400). Change: the result's 'missed' list leaves out words still waiting for an oral step.
create or replace function private.read_assignment_check(target uuid) returns jsonb
language plpgsql stable security definer set search_path = ''
as $$
declare
  check_session public.assignment_checks%rowtype;
  item record;
  total integer;
  correct integer;
  required integer;
  progress jsonb;
  missed jsonb;
begin
  if not private.has_role('student') or not exists (
    select 1 from public.assignments a where a.id = read_assignment_check.target and a.student_id = auth.uid()
  ) then raise insufficient_privilege; end if;

  select * into check_session from public.assignment_checks c where c.assignment_id = read_assignment_check.target;
  if not found then
    return jsonb_build_object('phase', 'ready');
  end if;
  select count(*)::integer, count(*) filter (where q.verdict in ('correct', 'spelling'))::integer
    into total, correct from public.assignment_check_questions q where q.assignment_id = read_assignment_check.target;
  required := (4 * total + 4) / 5;
  if check_session.finished_at is not null then
    select coalesce(jsonb_agg(jsonb_build_object('expected', v.content->>'word',
      'prompt', v.content->>'translation', 'answer', q.raw_answer, 'verdict', q.verdict)
      order by q.question), '[]'::jsonb) into missed
    from public.assignment_check_questions q
    join public.assignment_items i on i.assignment_id = q.assignment_id and i.position = q.item_position
    join public.word_versions v on v.id = i.word_version_id
    where q.assignment_id = read_assignment_check.target and q.verdict in ('incorrect', 'spelling')
      and not exists (select 1 from private.pending_assessment_senses(auth.uid()) p where p.sense_id = v.sense_id);
    return jsonb_build_object('phase', 'result', 'correct', correct, 'total', total,
      'required', required, 'passed', correct >= required, 'missed', missed);
  end if;

  select q.*, v.content into item
  from public.assignment_check_questions q
  join public.assignment_items i on i.assignment_id = q.assignment_id and i.position = q.item_position
  join public.word_versions v on v.id = i.word_version_id
  where q.assignment_id = read_assignment_check.target and q.question = check_session.current_question;
  progress := jsonb_build_object('question', item.question, 'total', total, 'prompt', item.content->>'translation');
  if item.answered_at is null then
    return progress || jsonb_build_object('phase', 'question');
  elsif item.pronunciation_status is null then
    return progress || jsonb_build_object('phase', 'pronunciation', 'answer', item.raw_answer);
  end if;
  return progress || jsonb_build_object('phase', 'feedback', 'answer', item.raw_answer,
    'expected', item.content->>'word', 'audio', item.content->>'audio', 'verdict', item.verdict,
    'pronunciation', item.pronunciation_status);
end
$$;
revoke all on function private.read_assignment_check(uuid) from public, anon, authenticated;

-- Copied from 20261206000400. Change: the result's 'missed' list leaves out words still waiting for an
-- oral step.
create or replace function public.read_assignment_followup(target uuid) returns jsonb
language plpgsql stable security definer set search_path = ''
as $$
declare
  assignment public.assignments%rowtype;
  latest public.assignment_followup_rounds%rowtype;
  item record;
  last_round integer;
  total integer;
  first_correct integer;
  required integer;
  progress jsonb;
  missed jsonb;
begin
  if not private.has_role('student') then raise insufficient_privilege; end if;
  select a.* into assignment
  from public.assignments a join public.assignment_checks c on c.assignment_id = a.id
  where a.id = read_assignment_followup.target and a.student_id = auth.uid() and c.finished_at is not null;
  if not found then raise insufficient_privilege; end if;

  select * into latest from public.assignment_followup_rounds r
    where r.assignment_id = read_assignment_followup.target order by r.round_number desc limit 1;
  if latest.phase = 'retake_ready' then
    return jsonb_build_object('phase', 'retake_ready', 'round', latest.round_number);
  end if;
  if latest.phase in ('correction', 'retake') then
    select count(*) into total from public.assignment_followup_questions q
    where q.assignment_id = read_assignment_followup.target and q.round_number = latest.round_number
      and q.kind = latest.phase;
    select q.*, v.content into item
    from public.assignment_followup_questions q
    join public.assignment_items i on i.assignment_id = q.assignment_id and i.position = q.item_position
    join public.word_versions v on v.id = i.word_version_id
    where q.assignment_id = read_assignment_followup.target and q.round_number = latest.round_number
      and q.kind = latest.phase and q.question = latest.current_question;
    progress := jsonb_build_object('round', latest.round_number, 'question', item.question,
      'total', total, 'prompt', item.content->>'translation');
    if item.answered_at is null then
      return progress || jsonb_build_object('phase', case when latest.phase = 'correction'
        then 'correction_question' else 'question' end);
    end if;
    if latest.phase = 'retake' and item.pronunciation_status is null then
      return progress || jsonb_build_object('phase', 'pronunciation', 'answer', item.raw_answer);
    end if;
    return progress || jsonb_build_object('phase', case when latest.phase = 'correction'
        then 'correction_feedback' else 'feedback' end,
      'answer', item.raw_answer, 'expected', item.content->>'word', 'audio', item.content->>'audio',
      'verdict', item.verdict, 'pronunciation', item.pronunciation_status);
  end if;

  last_round := coalesce(latest.round_number, 0);
  select count(*), count(*) filter (where a.verdict in ('correct', 'spelling'))
    into total, first_correct from private.assignment_independent_answers(read_assignment_followup.target, 0) a;
  required := (4 * total + 4) / 5;
  select coalesce(jsonb_agg(jsonb_build_object('expected', v.content->>'word',
    'prompt', v.content->>'translation', 'answer', a.raw_answer, 'verdict', a.verdict)
    order by a.question), '[]'::jsonb) into missed
  from private.assignment_independent_answers(read_assignment_followup.target, last_round) a
  join public.assignment_items i on i.assignment_id = read_assignment_followup.target and i.position = a.item_position
  join public.word_versions v on v.id = i.word_version_id
  where a.verdict in ('incorrect', 'spelling')
    and not exists (select 1 from private.pending_assessment_senses(auth.uid()) p where p.sense_id = v.sense_id);

  return jsonb_build_object('phase', 'result', 'first_correct', first_correct,
    'correct', coalesce(latest.correct_count, first_correct), 'total', total, 'required', required,
    'passed', coalesce(latest.correct_count, first_correct) >= required, 'attempts', last_round + 1,
    'pause', last_round > 0 and last_round % 2 = 0 and assignment.completed_at is null,
    'next_round', last_round + 1, 'missed', missed);
end
$$;
revoke all on function public.read_assignment_followup(uuid) from public, anon, authenticated;
grant execute on function public.read_assignment_followup(uuid) to authenticated;

-- Copied from 20261206000600. Change: a finished session's 'missed' list leaves out words still waiting
-- for an oral step (e.g. asked again in the next, unfinished session).
create or replace function public.read_review_session(target uuid) returns jsonb
language plpgsql stable security definer set search_path = ''
as $$
declare
  review public.review_sessions%rowtype;
  item record;
  total integer;
  correct integer;
  progress jsonb;
  missed jsonb;
begin
  if not private.has_role('student') then raise insufficient_privilege; end if;
  select * into review from public.review_sessions s
    where s.id = read_review_session.target and s.student_id = auth.uid();
  if not found then raise insufficient_privilege; end if;

  select count(*), count(*) filter (where q.verdict in ('correct', 'spelling')) into total, correct
  from public.review_session_questions q where q.session_id = read_review_session.target;
  if review.finished_at is not null then
    select coalesce(jsonb_agg(jsonb_build_object(
      'expected', v.content->>'word', 'prompt', v.content->>'translation',
      'answer', q.raw_answer, 'verdict', q.verdict
    ) order by q.question), '[]'::jsonb) into missed
    from public.review_session_questions q
    join public.word_versions v on v.id = q.word_version_id
    where q.session_id = read_review_session.target and q.verdict in ('incorrect', 'spelling')
      and not exists (select 1 from private.pending_assessment_senses(auth.uid()) p where p.sense_id = v.sense_id);
    return jsonb_build_object('id', read_review_session.target, 'phase', 'result', 'correct', correct,
      'total', total, 'missed', missed);
  end if;

  select q.*, v.content into item
  from public.review_session_questions q
  join public.word_versions v on v.id = q.word_version_id
  where q.session_id = read_review_session.target and q.question = review.current_question;
  progress := jsonb_build_object('id', read_review_session.target, 'question', item.question, 'total', total,
    'prompt', item.content->>'translation',
    'context', nullif(concat_ws(' · ', nullif(btrim(item.content->>'unit'), ''),
      nullif(btrim(item.content->>'part_of_speech'), '')), ''));
  if item.answered_at is null then
    return progress || jsonb_build_object('phase', 'question');
  end if;
  if item.pronunciation_status is null then
    return progress || jsonb_build_object('phase', 'pronunciation', 'answer', item.raw_answer);
  end if;
  return progress || jsonb_build_object('phase', 'feedback',
    'answer', item.raw_answer, 'expected', item.content->>'word', 'audio', item.content->>'audio',
    'verdict', item.verdict, 'pronunciation', item.pronunciation_status);
end
$$;
revoke all on function public.read_review_session(uuid) from public, anon, authenticated;
grant execute on function public.read_review_session(uuid) to authenticated;
