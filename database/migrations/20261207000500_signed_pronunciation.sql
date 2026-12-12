-- Pronunciation results must come from the server-side provider, not from the learner.
-- record_pronunciation_attempt is callable by every student through PostgREST with their own JWT and
-- used to take status/confidence/provider/model_version from the caller, so a student could record
-- 'correct' for any of their questions. Now the Next.js server signs the provider result with
-- HMAC-SHA256 (PRONUNCIATION_SIGNING_SECRET) and this function verifies it against the same secret,
-- kept in private.app_secrets. 'correct' and 'issue' require a valid signature; 'unavailable'
-- (microphone denied, unsupported browser) is inherently reported by the client and stays allowed
-- unsigned. It can never yield 'correct' and, since 20261207000400, cannot replace an earlier 'issue'.
--
-- Signed payload (canonical string, fields joined by a newline, free-text fields hex-encoded as UTF-8
-- so no value can contain the separator; must match src/server/pronunciation-canonical.ts):
--   pronunciation-attempt-v1, learner (auth.uid()), session_kind, session_id, round_number, question,
--   attempt number expected next, status, confidence rounded to 3 decimals ('' when null),
--   hex(provider), hex(model_version), hex(reason or ''), issued_at (Unix epoch milliseconds).
-- Learner and attempt number are not parameters: the database fills them in itself, so a signature for
-- another learner, another question, or an attempt already used (replay) does not match.
-- issued_at must lie within the last 5 minutes and at most 30 s in the future.
-- The digest comparison is a plain equality on hex strings; SQL offers no constant-time comparison.
--
-- No secret is stored by this migration. Local development: supabase/seed.sql inserts a dev-only value.
-- Production: see README.md ("Оценка произношения").

create table private.app_secrets (
  name text primary key,
  value text not null check (length(value) >= 32),
  created_at timestamptz not null default now()
);
alter table private.app_secrets enable row level security;
revoke all on table private.app_secrets from public, anon, authenticated, service_role;

-- HMAC-SHA256 hex of the canonical attempt payload. Not security definer: it reads the secret only when
-- called from a security definer function owned by the table owner. Raises 55000
-- pronunciation_signing_not_configured when no secret is stored.
create function private.pronunciation_attempt_signature(
  learner uuid,
  p_session_kind text,
  p_session_id uuid,
  p_round_number integer,
  p_question integer,
  p_attempt integer,
  p_status text,
  p_confidence numeric,
  p_reason text,
  p_provider text,
  p_model_version text,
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
      'pronunciation-attempt-v1'
      || E'\n' || pronunciation_attempt_signature.learner::text
      || E'\n' || pronunciation_attempt_signature.p_session_kind
      || E'\n' || pronunciation_attempt_signature.p_session_id::text
      || E'\n' || pronunciation_attempt_signature.p_round_number::text
      || E'\n' || pronunciation_attempt_signature.p_question::text
      || E'\n' || pronunciation_attempt_signature.p_attempt::text
      || E'\n' || pronunciation_attempt_signature.p_status
      || E'\n' || coalesce(round(pronunciation_attempt_signature.p_confidence, 3)::text, '')
      || E'\n' || encode(convert_to(pronunciation_attempt_signature.p_provider, 'UTF8'), 'hex')
      || E'\n' || encode(convert_to(pronunciation_attempt_signature.p_model_version, 'UTF8'), 'hex')
      || E'\n' || encode(convert_to(coalesce(pronunciation_attempt_signature.p_reason, ''), 'UTF8'), 'hex')
      || E'\n' || pronunciation_attempt_signature.p_issued_at::text,
      'UTF8'),
    convert_to(secret, 'UTF8'),
    'sha256'), 'hex');
end
$$;
revoke all on function private.pronunciation_attempt_signature(uuid, text, uuid, integer, integer, integer,
  text, numeric, text, text, text, bigint) from public, anon, authenticated;

-- The unsigned 9-argument version must not stay callable.
drop function public.record_pronunciation_attempt(text, uuid, integer, integer, text, numeric, text, text, text);

-- Body copied from 20261207000400 with the signature check added after next_attempt is known.
create function public.record_pronunciation_attempt(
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
  if session_kind is null or session_kind not in ('check', 'followup', 'review')
    or session_id is null
    or round_number is null or round_number < 0
    or question is null or question < 1
    or status is null or status not in ('correct', 'issue', 'unavailable')
    or (confidence is not null and (confidence < 0 or confidence > 1))
    or provider is null or length(trim(provider)) = 0
    or model_version is null or length(trim(model_version)) = 0 then
    raise invalid_parameter_value;
  end if;

  select * into qrow
  from private.lookup_pronunciation_question(learner, session_kind, session_id, round_number, question);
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
    learner, session_kind, session_id, round_number, question, next_attempt,
    status, confidence, nullif(trim(reason), ''), trim(provider), trim(model_version)
  );

  should_finalize := status in ('correct', 'unavailable') or next_attempt >= 4;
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
      else coalesce(nullif(trim(reason), ''),
        case when status = 'issue' then 'pronunciation_issue' else 'provider_unavailable' end)
    end;
    received_at := clock_timestamp();

    if session_kind = 'check' then
      update public.assignment_check_questions q
      set pronunciation_status = final_status, pronunciation_reason = final_reason,
        pronunciation_recorded_at = received_at
      where q.assignment_id = record_pronunciation_attempt.session_id
        and q.question = record_pronunciation_attempt.question;
    elsif session_kind = 'followup' then
      update public.assignment_followup_questions q
      set pronunciation_status = final_status, pronunciation_reason = final_reason,
        pronunciation_recorded_at = received_at
      where q.assignment_id = record_pronunciation_attempt.session_id
        and q.round_number = record_pronunciation_attempt.round_number
        and q.kind = 'retake' and q.question = record_pronunciation_attempt.question;
    else
      perform private.apply_review_outcome(learner, qrow.word_version_id, 'review',
        session_id::text || '/' || question, received_at, qrow.verdict, final_status, qrow.response_ms);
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
