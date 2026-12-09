import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { randomUUID } from "node:crypto";
import test from "node:test";
import { createServerClient } from "@supabase/ssr";

const url = process.env.NEXT_PUBLIC_SUPABASE_URL;
const key = process.env.NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY;
const origin = process.env.APP_ORIGIN ?? "http://localhost:3000";
const password = "LocalVocabulary123!";

function createEphemeralStudent(label) {
  const id = randomUUID();
  const email = `ephemeral-${id}@example.test`;
  runSql(`
    begin;
    insert into auth.users (
      instance_id, id, aud, role, email, encrypted_password, email_confirmed_at,
      created_at, updated_at, raw_app_meta_data, raw_user_meta_data,
      confirmation_token, email_change, email_change_token_new, recovery_token
    ) values (
      '00000000-0000-0000-0000-000000000000', '${id}', 'authenticated', 'authenticated',
      '${email}', extensions.crypt('${password}', extensions.gen_salt('bf')), now(),
      now(), now(), '{"provider":"email","providers":["email"]}', '{}', '', '', '', ''
    );
    insert into auth.identities (provider_id, user_id, identity_data, provider, last_sign_in_at, created_at, updated_at)
    values (
      '${id}', '${id}',
      jsonb_build_object('sub', '${id}', 'email', '${email}', 'email_verified', true),
      'email', now(), now(), now()
    );
    insert into public.profiles (id, display_name) values ('${id}', '${label}');
    insert into public.user_roles (user_id, role) values ('${id}', 'student');
    commit;
  `);
  return { id, email };
}

function cleanupEphemeralStudentSql(userId) {
  return `
    delete from private.rate_limit_counters where user_id = '${userId}';
    delete from public.session_answer_events where student_id = '${userId}';
    delete from public.pronunciation_results where student_id = '${userId}';
    delete from public.review_history where student_id = '${userId}';
    delete from public.learner_word_state where student_id = '${userId}';
    delete from public.user_roles where user_id = '${userId}';
    delete from public.profiles where id = '${userId}';
    delete from auth.identities where user_id = '${userId}';
    delete from auth.sessions where user_id = '${userId}';
    delete from auth.users where id = '${userId}';
  `;
}

for (const address of [url, origin]) {
  assert.ok(
    ["localhost", "127.0.0.1"].includes(new URL(address).hostname),
    "The suite must only target the local fixture environment",
  );
}

function runSql(input) {
  return execFileSync(
    "docker",
    ["exec", "-i", "supabase_db_stanford-vocabulary", "psql", "-U", "postgres", "-At", "-v", "ON_ERROR_STOP=1"],
    { input, encoding: "utf8" },
  ).trim();
}

async function signIn(emailOrName) {
  const email = emailOrName.includes("@") ? emailOrName : `${emailOrName}@example.test`;
  const cookies = new Map();
  const client = createServerClient(url, key, {
    cookies: {
      getAll: () => [...cookies].map(([cookieName, value]) => ({ name: cookieName, value })),
      setAll: (values) => {
        for (const { name: cookieName, value } of values) {
          if (value) cookies.set(cookieName, value);
          else cookies.delete(cookieName);
        }
      },
    },
  });
  const { error } = await client.auth.signInWithPassword({
    email,
    password,
  });
  assert.ifError(error);
  const cookie = [...cookies].map(([cookieName, value]) => `${cookieName}=${value}`).join("; ");
  return {
    client,
    request: (path, options = {}) =>
      fetch(new URL(path, origin), {
        ...options,
        redirect: "manual",
        headers: {
          cookie,
          ...options.headers,
        },
      }),
    jsonPost: (path, body, headers = {}) =>
      fetch(new URL(path, origin), {
        method: "POST",
        redirect: "manual",
        headers: {
          cookie,
          "content-type": "application/json",
          ...headers,
        },
        body: body === undefined ? undefined : typeof body === "string" ? body : JSON.stringify(body),
      }),
  };
}

function assertNoSecretLeak(payload, forbiddenStrings) {
  const forbiddenKeys = ["expected", "word", "audio", "reference_audio", "verdict"];
  for (const forbiddenKey of forbiddenKeys) {
    assert.equal(
      Object.hasOwn(payload, forbiddenKey) && payload[forbiddenKey] !== undefined,
      false,
      `Response must not expose ${forbiddenKey} before pronunciation finishes`,
    );
  }
  const withoutOwnAnswer = { ...payload };
  delete withoutOwnAnswer.answer;
  const serialized = JSON.stringify(withoutOwnAnswer);
  for (const secret of forbiddenStrings) {
    assert.equal(
      serialized.includes(secret),
      false,
      `Response must not leak secret value "${secret}"`,
    );
  }
}

async function finalizePronunciationUnavailable(actor, { sessionKind, sessionId, roundNumber, question }) {
  const form = new FormData();
  form.set("session_kind", sessionKind);
  form.set("session_id", sessionId);
  form.set("round_number", String(roundNumber));
  form.set("question", String(question));
  form.set("unavailable_reason", "mic_unavailable");
  form.set("attempt_key", randomUUID());
  const response = await actor.request("/api/sessions/pronunciation", {
    method: "POST",
    body: form,
  });
  assert.equal(response.status, 200);
  const body = await response.json();
  assert.equal(body.finalized, true);
  assert.equal(body.final_status, "unavailable");
  return body;
}

test("API v1 session endpoints enforce auth, ownership, and input validation", async () => {
  const owner = createEphemeralStudent("API v1 Auth Owner");
  const other = createEphemeralStudent("API v1 Auth Other");
  const group = randomUUID();
  const assignment = randomUUID();
  const batch = randomUUID();
  const sense = randomUUID();
  const version = randomUUID();
  const today = "(now() at time zone 'Asia/Tashkent')::date";

  runSql(`
    begin;
    insert into public.groups(id, name, level, starts_on)
      values ('${group}', 'API v1 Auth Fixture', '${group}', ${today});
    insert into public.vocabulary_imports(id, owner_id, file_hash, rows, committed_at)
      values ('${batch}', '00000000-0000-4000-8000-000000000005', md5('${batch}') || md5('${batch}'), '[]', now());
    insert into public.word_senses(id, word_key, sense_key) values ('${sense}', '${group}', 'primary');
    insert into public.word_versions(id, sense_id, version, import_id, content)
      values ('${version}', '${sense}', 1, '${batch}', jsonb_build_object(
        'level', '${group}', 'day', 1, 'word', 'quizzical', 'translation', 'Вопросительный', 'audio', 'https://example.test/quizzical.ogg'));
    insert into public.assignments(id, student_id, group_id, assigned_on, study_day, deadline_at)
      values ('${assignment}', '${owner.id}', '${group}', ${today}, 1,
        (${today} + 1)::timestamp at time zone 'Asia/Tashkent');
    insert into public.assignment_items(assignment_id, position, word_version_id)
      values ('${assignment}', 1, '${version}');
    commit;
  `);

  try {
    const unauthAns = await fetch(new URL(`/api/sessions/${assignment}/answers`, origin), {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ client_event_id: randomUUID(), question: 1, answer: "quizzical" }),
    });
    assert.equal(unauthAns.status, 401);
    assert.equal(unauthAns.headers.get("cache-control"), "private, no-store");
    assert.deepEqual(await unauthAns.json(), { error: "unauthorized" });

    const unauthFinish = await fetch(new URL(`/api/sessions/${assignment}/finish`, origin), {
      method: "POST",
    });
    assert.equal(unauthFinish.status, 401);
    assert.equal(unauthFinish.headers.get("cache-control"), "private, no-store");
    assert.deepEqual(await unauthFinish.json(), { error: "unauthorized" });

    const studentAUser = await signIn(owner.email);
    const studentBUser = await signIn(other.email);
    const teacherUser = await signIn("teacher");

    // Wrong student & teacher are forbidden (403)
    const forbiddenStudent = await studentBUser.jsonPost(`/api/sessions/${assignment}/answers`, {
      client_event_id: randomUUID(),
      question: 1,
      answer: "quizzical",
    });
    assert.equal(forbiddenStudent.status, 403);
    assert.equal(forbiddenStudent.headers.get("cache-control"), "private, no-store");
    assert.deepEqual(await forbiddenStudent.json(), { error: "forbidden" });

    const forbiddenTeacherFinish = await teacherUser.jsonPost(`/api/sessions/${assignment}/finish`, {});
    assert.equal(forbiddenTeacherFinish.status, 403);
    assert.deepEqual(await forbiddenTeacherFinish.json(), { error: "forbidden" });

    // Invalid UUID path parameter -> 400
    const badId = await studentAUser.jsonPost("/api/sessions/not-a-uuid/answers", {
      client_event_id: randomUUID(),
      question: 1,
      answer: "quizzical",
    });
    assert.equal(badId.status, 400);
    assert.equal((await badId.json()).error, "invalid_id");

    const badFinishId = await studentAUser.jsonPost("/api/sessions/not-a-uuid/finish", {});
    assert.equal(badFinishId.status, 400);
    assert.equal((await badFinishId.json()).error, "invalid_id");

    // Invalid JSON -> 400
    const badJson = await studentAUser.jsonPost(`/api/sessions/${assignment}/answers`, "{broken");
    assert.equal(badJson.status, 400);
    assert.equal((await badJson.json()).error, "invalid_json");

    // Invalid payloads -> 400
    const invalidPayloads = [
      { client_event_id: "   ", question: 1, answer: "a" },
      { client_event_id: "x".repeat(121), question: 1, answer: "a" },
      { client_event_id: randomUUID(), question: 0, answer: "a" },
      { client_event_id: randomUUID(), question: 1.5, answer: "a" },
      { client_event_id: randomUUID(), question: 1 }, // missing answer without skip
      { client_event_id: randomUUID(), question: 1, answer: "a".repeat(251) },
      { client_event_id: randomUUID(), question: 1, answer: "a", skip: true, step: "write" },
      { client_event_id: randomUUID(), question: 1, answer: "a", skip: true, step: "correction_write" },
      { client_event_id: randomUUID(), question: 1, answer: "a", session_kind: "invalid" },
      { client_event_id: randomUUID(), question: 1, answer: "a", round_number: -1 },
      { client_event_id: randomUUID(), question: 1, answer: "a", step: "bad_step" },
    ];
    for (const payload of invalidPayloads) {
      const res = await studentAUser.jsonPost(`/api/sessions/${assignment}/answers`, payload);
      assert.equal(res.status, 400, `Expected 400 for payload ${JSON.stringify(payload)}`);
      assert.equal((await res.json()).error, "invalid_payload");
    }

    const badFinishBody = await studentAUser.jsonPost(`/api/sessions/${assignment}/finish`, {
      session_kind: "unknown",
    });
    assert.equal(badFinishBody.status, 400);
    assert.equal((await badFinishBody.json()).error, "invalid_payload");

    const badFinishJson = await studentAUser.jsonPost(`/api/sessions/${assignment}/finish`, "{not-json");
    assert.equal(badFinishJson.status, 400);
    assert.equal((await badFinishJson.json()).error, "invalid_json");
  } finally {
    runSql(`
      begin;
      delete from public.assignment_items where assignment_id = '${assignment}';
      delete from public.assignments where id = '${assignment}';
      delete from public.word_versions where id = '${version}';
      delete from public.word_senses where id = '${sense}';
      delete from public.vocabulary_imports where id = '${batch}';
      delete from public.groups where id = '${group}';
      ${cleanupEphemeralStudentSql(owner.id)}
      ${cleanupEphemeralStudentSql(other.id)}
      commit;
    `);
  }
});

test("API v1 check + followup lifecycle: idempotency, answer-key guard, conflicts, and finish", async () => {
  const learner = createEphemeralStudent("API v1 Check/Followup Learner");
  const group = randomUUID();
  const assignment = randomUUID();
  const batch = randomUUID();
  const sense1 = randomUUID();
  const sense2 = randomUUID();
  const version1 = randomUUID();
  const version2 = randomUUID();
  const word1 = "zephyrwave";
  const word2 = "emberquill";
  const audio1 = "https://example.test/zephyrwave.ogg";
  const audio2 = "https://example.test/emberquill.ogg";
  const today = "(now() at time zone 'Asia/Tashkent')::date";

  runSql(`
    begin;
    insert into public.groups(id, name, level, starts_on)
      values ('${group}', 'API v1 Check/Followup Fixture', '${group}', ${today});
    insert into public.vocabulary_imports(id, owner_id, file_hash, rows, committed_at)
      values ('${batch}', '00000000-0000-4000-8000-000000000005', md5('${batch}') || md5('${batch}'), '[]', now());
    insert into public.word_senses(id, word_key, sense_key)
      values ('${sense1}', '${group}-1', 'primary'), ('${sense2}', '${group}-2', 'primary');
    insert into public.word_versions(id, sense_id, version, import_id, content)
      values
        ('${version1}', '${sense1}', 1, '${batch}', jsonb_build_object(
          'level', '${group}', 'day', 1, 'word', '${word1}', 'translation', 'Подсказка 1', 'audio', '${audio1}')),
        ('${version2}', '${sense2}', 1, '${batch}', jsonb_build_object(
          'level', '${group}', 'day', 1, 'word', '${word2}', 'translation', 'Подсказка 2', 'audio', '${audio2}'));
    insert into public.assignments(id, student_id, group_id, assigned_on, study_day, deadline_at)
      values ('${assignment}', '${learner.id}', '${group}', ${today}, 1,
        (${today} + 1)::timestamp at time zone 'Asia/Tashkent');
    insert into public.assignment_items(assignment_id, position, word_version_id)
      values ('${assignment}', 1, '${version1}'), ('${assignment}', 2, '${version2}');
    commit;
  `);

  try {
    const actor = await signIn(learner.email);

    // Calling /answers or /finish before check starts -> 409 session_not_started
    const notStartedAns = await actor.jsonPost(`/api/sessions/${assignment}/answers`, {
      client_event_id: randomUUID(),
      question: 1,
      answer: "attempt",
    });
    assert.equal(notStartedAns.status, 409);
    assert.equal((await notStartedAns.json()).error, "session_not_started");

    const notStartedFinish = await actor.jsonPost(`/api/sessions/${assignment}/finish`, {});
    assert.equal(notStartedFinish.status, 409);
    assert.equal((await notStartedFinish.json()).error, "session_not_started");

    // Start check
    const startRes = await actor.client.rpc("advance_assignment_check", {
      target: assignment,
      question: 0,
      step: "start",
    });
    assert.ifError(startRes.error);

    // Read actual randomized question order (1 -> { word, audio }, 2 -> { word, audio })
    const checkOrderRows = runSql(`
      select json_agg(json_build_object('question', q.question, 'word', v.content->>'word', 'audio', v.content->>'audio') order by q.question)::text
      from public.assignment_check_questions q
      join public.assignment_items i on i.assignment_id = q.assignment_id and i.position = q.item_position
      join public.word_versions v on v.id = i.word_version_id
      where q.assignment_id = '${assignment}';
    `);
    const checkByQ = new Map(JSON.parse(checkOrderRows).map((r) => [r.question, r]));
    const checkQ1 = checkByQ.get(1);
    const checkQ2 = checkByQ.get(2);
    assert.ok(checkQ1 && checkQ2);

    // Out-of-order Q2 before Q1 -> 409 question_out_of_order
    const outOfOrder = await actor.jsonPost(`/api/sessions/${assignment}/answers`, {
      client_event_id: randomUUID(),
      question: 2,
      answer: checkQ2.word,
    });
    assert.equal(outOfOrder.status, 409);
    assert.equal((await outOfOrder.json()).error, "question_out_of_order");

    // Submit Q1 via /answers (omitting session_kind to test inference)
    const q1EventId = randomUUID();
    const q1Res = await actor.jsonPost(`/api/sessions/${assignment}/answers`, {
      client_event_id: q1EventId,
      question: 1,
      answer: "wrong-spelling",
    });
    assert.equal(q1Res.status, 200);
    assert.equal(q1Res.headers.get("cache-control"), "private, no-store");
    const q1Body = await q1Res.json();
    assert.equal(q1Body.session_id, assignment);
    assert.equal(q1Body.session_kind, "check");
    assert.equal(q1Body.question, 1);
    assert.equal(q1Body.phase, "pronunciation");
    assert.equal(q1Body.answer, "wrong-spelling");
    assert.equal(q1Body.accepted, true);
    assert.equal(q1Body.replayed, false);
    assertNoSecretLeak(q1Body, [word1, word2, audio1, audio2]);

    // Idempotent retry with same client_event_id -> 200 replayed: true, still no secret leak!
    const q1Replay = await actor.jsonPost(`/api/sessions/${assignment}/answers`, {
      client_event_id: q1EventId,
      question: 1,
      answer: "wrong-spelling",
    });
    assert.equal(q1Replay.status, 200);
    const q1ReplayBody = await q1Replay.json();
    assert.equal(q1ReplayBody.replayed, true);
    assert.equal(q1ReplayBody.phase, "pronunciation");
    assert.equal(q1ReplayBody.answer, "wrong-spelling");
    assertNoSecretLeak(q1ReplayBody, [word1, word2, audio1, audio2]);

    // Reusing same client_event_id for a different question -> 409 client_event_id_conflict
    const conflictEvent = await actor.jsonPost(`/api/sessions/${assignment}/answers`, {
      client_event_id: q1EventId,
      question: 2,
      answer: checkQ2.word,
    });
    assert.equal(conflictEvent.status, 409);
    assert.equal((await conflictEvent.json()).error, "client_event_id_conflict");

    // Submitting Q1 again with a different client_event_id -> 409 already_answered (immutable first attempt)
    const doubleSubmit = await actor.jsonPost(`/api/sessions/${assignment}/answers`, {
      client_event_id: randomUUID(),
      question: 1,
      answer: checkQ1.word,
    });
    assert.equal(doubleSubmit.status, 409);
    assert.equal((await doubleSubmit.json()).error, "already_answered");

    // Trying to submit Q2 while Q1 pronunciation is still pending -> 409 question_out_of_order
    const q2TooEarly = await actor.jsonPost(`/api/sessions/${assignment}/answers`, {
      client_event_id: randomUUID(),
      question: 2,
      answer: checkQ2.word,
    });
    assert.equal(q2TooEarly.status, 409);
    assert.equal((await q2TooEarly.json()).error, "question_out_of_order");

    // Trying to finish before Q1 pronunciation & Q2 complete -> 409 session_incomplete
    const finishIncomplete = await actor.jsonPost(`/api/sessions/${assignment}/finish`, {});
    assert.equal(finishIncomplete.status, 409);
    assert.equal((await finishIncomplete.json()).error, "session_incomplete");

    // Finalize Q1 pronunciation as unavailable
    await finalizePronunciationUnavailable(actor, {
      sessionKind: "check",
      sessionId: assignment,
      roundNumber: 0,
      question: 1,
    });

    // Submit Q2 using skip: true without answer
    const q2EventId = randomUUID();
    const q2Res = await actor.jsonPost(`/api/sessions/${assignment}/answers`, {
      client_event_id: q2EventId,
      question: 2,
      skip: true,
    });
    assert.equal(q2Res.status, 200);
    const q2Body = await q2Res.json();
    assert.equal(q2Body.phase, "pronunciation");
    assert.equal(q2Body.answer, "");
    assert.equal(q2Body.replayed, false);
    assertNoSecretLeak(q2Body, [word1, word2, audio1, audio2]);

    await finalizePronunciationUnavailable(actor, {
      sessionKind: "check",
      sessionId: assignment,
      roundNumber: 0,
      question: 2,
    });

    // Finish check with empty body
    const finishRes = await actor.request(`/api/sessions/${assignment}/finish`, { method: "POST" });
    assert.equal(finishRes.status, 200);
    assert.equal(finishRes.headers.get("cache-control"), "private, no-store");
    const finishBody = await finishRes.json();
    assert.equal(finishBody.session_id, assignment);
    assert.equal(finishBody.session_kind, "check");
    assert.equal(finishBody.phase, "result");
    assert.equal(finishBody.already_finished, false);
    assert.equal(finishBody.correct, 0);
    assert.equal(finishBody.total, 2);
    assert.equal(finishBody.passed, false);
    assert.equal(finishBody.missed.length, 2);
    assert.deepEqual(
      finishBody.missed.map((m) => [m.expected, m.answer]),
      [
        [checkQ1.word, "wrong-spelling"],
        [checkQ2.word, ""],
      ],
    );

    // Idempotent finish replay
    const finishReplay = await actor.jsonPost(`/api/sessions/${assignment}/finish`, {});
    assert.equal(finishReplay.status, 200);
    const finishReplayBody = await finishReplay.json();
    assert.equal(finishReplayBody.already_finished, true);
    assert.equal(finishReplayBody.phase, "result");
    assert.equal(finishReplayBody.missed.length, 2);

    // New answer after check finished -> 409 session_finished
    const postFinishAns = await actor.jsonPost(`/api/sessions/${assignment}/answers`, {
      client_event_id: randomUUID(),
      session_kind: "check",
      question: 2,
      answer: checkQ2.word,
    });
    assert.equal(postFinishAns.status, 409);
    assert.equal((await postFinishAns.json()).error, "session_finished");

    // Start followup correction round (round_number = 1)
    const startFollowup = await actor.client.rpc("advance_assignment_followup", {
      target: assignment,
      round_number: 1,
      question: 0,
      step: "start_correction",
    });
    assert.ifError(startFollowup.error);

    // Retrying check's Q1 client_event_id with omitted session_kind STILL replays check (idempotency before kind inference)
    const crossPhaseReplay = await actor.jsonPost(`/api/sessions/${assignment}/answers`, {
      client_event_id: q1EventId,
      question: 1,
      answer: "wrong-spelling",
    });
    assert.equal(crossPhaseReplay.status, 200);
    const crossPhaseBody = await crossPhaseReplay.json();
    assert.equal(crossPhaseBody.session_kind, "check");
    assert.equal(crossPhaseBody.replayed, true);

    // Also calling /finish with explicit session_kind: "check" after followup started still returns check result
    const explicitCheckFinish = await actor.jsonPost(`/api/sessions/${assignment}/finish`, {
      session_kind: "check",
    });
    assert.equal(explicitCheckFinish.status, 200);
    const explicitCheckFinishBody = await explicitCheckFinish.json();
    assert.equal(explicitCheckFinishBody.session_kind, "check");
    assert.equal(explicitCheckFinishBody.already_finished, true);

    // Read actual correction order
    const corrOrderRows = runSql(`
      select json_agg(json_build_object('question', q.question, 'word', v.content->>'word', 'audio', v.content->>'audio') order by q.question)::text
      from public.assignment_followup_questions q
      join public.assignment_items i on i.assignment_id = q.assignment_id and i.position = q.item_position
      join public.word_versions v on v.id = i.word_version_id
      where q.assignment_id = '${assignment}' and q.round_number = 1 and q.kind = 'correction';
    `);
    const corrByQ = new Map(JSON.parse(corrOrderRows).map((r) => [r.question, r]));
    const corrQ1 = corrByQ.get(1);
    const corrQ2 = corrByQ.get(2);
    assert.ok(corrQ1 && corrQ2);

    // Followup correction Q1 & Q2
    const corr1 = await actor.jsonPost(`/api/sessions/${assignment}/answers`, {
      client_event_id: randomUUID(),
      session_kind: "followup",
      round_number: 1,
      step: "correction_write",
      question: 1,
      answer: corrQ1.word,
    });
    assert.equal(corr1.status, 200);
    const corr1Body = await corr1.json();
    assert.equal(corr1Body.session_kind, "followup");
    assert.equal(corr1Body.phase, "correction_feedback");
    assert.equal(corr1Body.verdict, "correct");
    assert.equal(corr1Body.expected, corrQ1.word);

    // Wrong step for correction phase -> 400
    const badPhaseStep = await actor.jsonPost(`/api/sessions/${assignment}/answers`, {
      client_event_id: randomUUID(),
      session_kind: "followup",
      round_number: 1,
      step: "write",
      question: 2,
      answer: corrQ2.word,
    });
    assert.equal(badPhaseStep.status, 400);

    const corr2 = await actor.jsonPost(`/api/sessions/${assignment}/answers`, {
      client_event_id: randomUUID(),
      session_kind: "followup",
      round_number: 1,
      step: "correction_write",
      question: 2,
      answer: corrQ2.word,
    });
    assert.equal(corr2.status, 200);

    // Finish correction -> retake_ready
    const finishCorr = await actor.jsonPost(`/api/sessions/${assignment}/finish`, {
      session_kind: "followup",
      round_number: 1,
    });
    assert.equal(finishCorr.status, 200);
    const finishCorrBody = await finishCorr.json();
    assert.equal(finishCorrBody.phase, "retake_ready");
    assert.equal(finishCorrBody.already_finished, false);

    // Replay finish correction -> already_finished: true
    const finishCorrReplay = await actor.jsonPost(`/api/sessions/${assignment}/finish`, {
      session_kind: "followup",
      round_number: 1,
    });
    assert.equal(finishCorrReplay.status, 200);
    assert.equal((await finishCorrReplay.json()).already_finished, true);

    // Start retake
    const startRetake = await actor.client.rpc("advance_assignment_followup", {
      target: assignment,
      round_number: 1,
      question: 0,
      step: "start_retake",
    });
    assert.ifError(startRetake.error);

    // Read actual retake order
    const retakeOrderRows = runSql(`
      select json_agg(json_build_object('question', q.question, 'word', v.content->>'word', 'audio', v.content->>'audio') order by q.question)::text
      from public.assignment_followup_questions q
      join public.assignment_items i on i.assignment_id = q.assignment_id and i.position = q.item_position
      join public.word_versions v on v.id = i.word_version_id
      where q.assignment_id = '${assignment}' and q.round_number = 1 and q.kind = 'retake';
    `);
    const retakeByQ = new Map(JSON.parse(retakeOrderRows).map((r) => [r.question, r]));
    const retakeQ1 = retakeByQ.get(1);
    const retakeQ2 = retakeByQ.get(2);
    assert.ok(retakeQ1 && retakeQ2);

    // Retake Q1 & Q2 (must NOT leak word/audio before pronunciation)
    const ret1 = await actor.jsonPost(`/api/sessions/${assignment}/answers`, {
      client_event_id: randomUUID(),
      session_kind: "followup",
      round_number: 1,
      step: "write",
      question: 1,
      answer: retakeQ1.word,
    });
    assert.equal(ret1.status, 200);
    const ret1Body = await ret1.json();
    assert.equal(ret1Body.phase, "pronunciation");
    assertNoSecretLeak(ret1Body, [word1, word2, audio1, audio2]);
    await finalizePronunciationUnavailable(actor, {
      sessionKind: "followup",
      sessionId: assignment,
      roundNumber: 1,
      question: 1,
    });

    const ret2 = await actor.jsonPost(`/api/sessions/${assignment}/answers`, {
      client_event_id: randomUUID(),
      session_kind: "followup",
      round_number: 1,
      step: "write",
      question: 2,
      answer: retakeQ2.word,
    });
    assert.equal(ret2.status, 200);
    assertNoSecretLeak(await ret2.json(), [word1, word2, audio1, audio2]);
    await finalizePronunciationUnavailable(actor, {
      sessionKind: "followup",
      sessionId: assignment,
      roundNumber: 1,
      question: 2,
    });

    // Finish followup retake -> passed result
    const finishRetake = await actor.jsonPost(`/api/sessions/${assignment}/finish`, {
      session_kind: "followup",
      round_number: 1,
    });
    assert.equal(finishRetake.status, 200);
    const finishRetakeBody = await finishRetake.json();
    assert.equal(finishRetakeBody.session_kind, "followup");
    assert.equal(finishRetakeBody.phase, "result");
    assert.equal(finishRetakeBody.passed, true);
    assert.equal(finishRetakeBody.correct, 2);
    assert.equal(finishRetakeBody.already_finished, false);
  } finally {
    runSql(`
      begin;
      delete from public.assignment_followup_questions where assignment_id = '${assignment}';
      delete from public.assignment_followup_rounds where assignment_id = '${assignment}';
      delete from public.assignment_check_questions where assignment_id = '${assignment}';
      delete from public.assignment_checks where assignment_id = '${assignment}';
      delete from public.assignment_items where assignment_id = '${assignment}';
      delete from public.assignments where id = '${assignment}';
      delete from public.review_history where sense_id in ('${sense1}', '${sense2}');
      delete from public.learner_word_state where sense_id in ('${sense1}', '${sense2}');
      delete from public.word_versions where id in ('${version1}', '${version2}');
      delete from public.word_senses where id in ('${sense1}', '${sense2}');
      delete from public.vocabulary_imports where id = '${batch}';
      delete from public.groups where id = '${group}';
      ${cleanupEphemeralStudentSql(learner.id)}
      commit;
    `);
  }
});

test("API v1 review session supports answers, answer-key guard, and idempotent finish", async () => {
  const learner = createEphemeralStudent("API v1 Review Learner");
  const batch = randomUUID();
  const sense = randomUUID();
  const version = randomUUID();
  const reviewSession = randomUUID();
  const word = "velvetmoon";
  const audio = "https://example.test/velvetmoon.ogg";

  runSql(`
    begin;
    insert into public.vocabulary_imports(id, owner_id, file_hash, rows, committed_at)
      values ('${batch}', '00000000-0000-4000-8000-000000000005', md5('${batch}') || md5('${batch}'), '[]', now());
    insert into public.word_senses(id, word_key, sense_key) values ('${sense}', '${sense}', 'primary');
    insert into public.word_versions(id, sense_id, version, import_id, content)
      values ('${version}', '${sense}', 1, '${batch}', jsonb_build_object(
        'level', 'Beginner', 'day', 1, 'word', '${word}', 'translation', 'Бархатная луна', 'audio', '${audio}'));
    insert into public.review_sessions(id, student_id, current_question)
      values ('${reviewSession}', '${learner.id}', 1);
    insert into public.review_session_questions(session_id, question, word_version_id, presented_at)
      values ('${reviewSession}', 1, '${version}', now());
    commit;
  `);

  try {
    const actor = await signIn(learner.email);
    const eventId = randomUUID();
    const ansRes = await actor.jsonPost(`/api/sessions/${reviewSession}/answers`, {
      client_event_id: eventId,
      session_kind: "review",
      question: 1,
      answer: "wrong-review",
    });
    assert.equal(ansRes.status, 200);
    const ansBody = await ansRes.json();
    assert.equal(ansBody.session_kind, "review");
    assert.equal(ansBody.phase, "pronunciation");
    assert.equal(ansBody.replayed, false);
    assertNoSecretLeak(ansBody, [word, audio]);

    await finalizePronunciationUnavailable(actor, {
      sessionKind: "review",
      sessionId: reviewSession,
      roundNumber: 0,
      question: 1,
    });

    const finRes = await actor.jsonPost(`/api/sessions/${reviewSession}/finish`, { session_kind: "review" });
    assert.equal(finRes.status, 200);
    const finBody = await finRes.json();
    assert.equal(finBody.session_kind, "review");
    assert.equal(finBody.phase, "result");
    assert.equal(finBody.already_finished, false);
    assert.equal(finBody.total, 1);
    assert.equal(finBody.correct, 0);

    const finReplay = await actor.jsonPost(`/api/sessions/${reviewSession}/finish`, {});
    assert.equal(finReplay.status, 200);
    assert.equal((await finReplay.json()).already_finished, true);
  } finally {
    runSql(`
      begin;
      delete from public.review_session_questions where session_id = '${reviewSession}';
      delete from public.review_sessions where id = '${reviewSession}';
      delete from public.review_history where sense_id = '${sense}';
      delete from public.learner_word_state where sense_id = '${sense}';
      delete from public.word_versions where id = '${version}';
      delete from public.word_senses where id = '${sense}';
      delete from public.vocabulary_imports where id = '${batch}';
      ${cleanupEphemeralStudentSql(learner.id)}
      commit;
    `);
  }
});

test("API v1 returns 429 with Retry-After when rate limit is exceeded (parallel-safe counter seeding)", async () => {
  const isolatedUser = randomUUID();
  const isolatedEmail = `ratelimit-${isolatedUser}@example.test`;
  const group = randomUUID();
  const assignment = randomUUID();
  const batch = randomUUID();
  const sense = randomUUID();
  const version = randomUUID();
  const today = "(now() at time zone 'Asia/Tashkent')::date";

  runSql(`
    begin;
    insert into auth.users (
      instance_id, id, aud, role, email, encrypted_password, email_confirmed_at,
      created_at, updated_at, raw_app_meta_data, raw_user_meta_data,
      confirmation_token, email_change, email_change_token_new, recovery_token
    ) values (
      '00000000-0000-0000-0000-000000000000', '${isolatedUser}', 'authenticated', 'authenticated',
      '${isolatedEmail}', extensions.crypt('${password}', extensions.gen_salt('bf')), now(),
      now(), now(), '{"provider":"email","providers":["email"]}', '{}', '', '', '', ''
    );
    insert into auth.identities (provider_id, user_id, identity_data, provider, last_sign_in_at, created_at, updated_at)
    values (
      '${isolatedUser}', '${isolatedUser}',
      jsonb_build_object('sub', '${isolatedUser}', 'email', '${isolatedEmail}', 'email_verified', true),
      'email', now(), now(), now()
    );
    insert into public.profiles (id, display_name) values ('${isolatedUser}', 'Rate Limit Fixture');
    insert into public.user_roles (user_id, role) values ('${isolatedUser}', 'student');

    insert into public.groups(id, name, level, starts_on)
      values ('${group}', 'API v1 Rate Limit Fixture', '${group}', ${today});
    insert into public.vocabulary_imports(id, owner_id, file_hash, rows, committed_at)
      values ('${batch}', '00000000-0000-4000-8000-000000000005', md5('${batch}') || md5('${batch}'), '[]', now());
    insert into public.word_senses(id, word_key, sense_key) values ('${sense}', '${group}', 'primary');
    insert into public.word_versions(id, sense_id, version, import_id, content)
      values ('${version}', '${sense}', 1, '${batch}', jsonb_build_object(
        'level', '${group}', 'day', 1, 'word', 'cobalt', 'translation', 'Кобальт', 'audio', 'https://example.test/cobalt.ogg'));
    insert into public.assignments(id, student_id, group_id, assigned_on, study_day, deadline_at)
      values ('${assignment}', '${isolatedUser}', '${group}', ${today}, 1,
        (${today} + 1)::timestamp at time zone 'Asia/Tashkent');
    insert into public.assignment_items(assignment_id, position, word_version_id)
      values ('${assignment}', 1, '${version}');
    commit;
  `);

  try {
    const actor = await signIn(isolatedEmail);
    await actor.client.rpc("advance_assignment_check", {
      target: assignment,
      question: 0,
      step: "start",
    });

    // Seed private.rate_limit_counters for THIS isolated user up to (max_calls - 1) so the 1st HTTP call succeeds
    // and the 2nd hits P0429 without touching global public.rate_limit_settings.
    runSql(`
      insert into private.rate_limit_counters (user_id, bucket, window_start, calls)
      select
        '${isolatedUser}'::uuid,
        s.bucket,
        date_bin(make_interval(secs => s.window_seconds), now(), timestamptz '2000-01-01 00:00:00+00'),
        greatest(1, s.max_calls - 1)
      from public.rate_limit_settings s
      where s.bucket = 'check_step'
      on conflict (user_id, bucket, window_start) do update set calls = excluded.calls;
    `);

    const eventId = randomUUID();
    const allowedCall = await actor.jsonPost(`/api/sessions/${assignment}/answers`, {
      client_event_id: eventId,
      question: 1,
      answer: "cobalt",
    });
    assert.equal(allowedCall.status, 200);

    const limitedCall = await actor.jsonPost(`/api/sessions/${assignment}/answers`, {
      client_event_id: eventId,
      question: 1,
      answer: "cobalt",
    });
    assert.equal(limitedCall.status, 429);
    assert.equal(limitedCall.headers.get("cache-control"), "private, no-store");
    const retryAfter = Number.parseInt(limitedCall.headers.get("retry-after") ?? "", 10);
    assert.ok(Number.isInteger(retryAfter) && retryAfter > 0);
    const body = await limitedCall.json();
    assert.equal(body.error, "rate_limited");
    assert.ok(typeof body.message === "string" && body.message.length > 0);
  } finally {
    runSql(`
      begin;
      delete from private.rate_limit_counters where user_id = '${isolatedUser}';
      delete from public.session_answer_events where student_id = '${isolatedUser}';
      delete from public.assignment_check_questions where assignment_id = '${assignment}';
      delete from public.assignment_checks where assignment_id = '${assignment}';
      delete from public.assignment_items where assignment_id = '${assignment}';
      delete from public.assignments where id = '${assignment}';
      delete from public.word_versions where id = '${version}';
      delete from public.word_senses where id = '${sense}';
      delete from public.vocabulary_imports where id = '${batch}';
      delete from public.groups where id = '${group}';
      delete from public.user_roles where user_id = '${isolatedUser}';
      delete from public.profiles where id = '${isolatedUser}';
      delete from auth.identities where user_id = '${isolatedUser}';
      delete from auth.sessions where user_id = '${isolatedUser}';
      delete from auth.users where id = '${isolatedUser}';
      commit;
    `);
  }
});
