import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { randomUUID } from "node:crypto";
import test from "node:test";
import { createServerClient } from "@supabase/ssr";

const url = process.env.NEXT_PUBLIC_SUPABASE_URL;
const key = process.env.NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY;
const origin = process.env.APP_ORIGIN ?? "http://localhost:3000";

for (const address of [url, origin]) {
  assert.ok(["localhost", "127.0.0.1"].includes(new URL(address).hostname),
    "The suite must only target the local fixture environment");
}

function runFixtureSql(input) {
  execFileSync("docker", ["exec", "-i", "supabase_db_stanford-vocabulary", "psql", "-U", "postgres",
    "-v", "ON_ERROR_STOP=1"], { input });
}

test("learner can use study, first check, correction and retake forms", async () => {
  const group = randomUUID();
  const assignment = randomUUID();
  const batch = randomUUID();
  const sense = randomUUID();
  const version = randomUUID();
  const student = "00000000-0000-4000-8000-000000000001";
  const admin = "00000000-0000-4000-8000-000000000005";
  const word = "zebradar";
  const prompt = "Метка контрольной карточки";
  const audio = "https://example.test/zebradar.ogg";
  const today = "(now() at time zone 'Asia/Tashkent')::date";
  const check = `/account/assignments/${assignment}/check`;
  const study = `/account/assignments/${assignment}/study`;
  const followup = `/account/assignments/${assignment}/followup`;

  runFixtureSql(`
    begin;
    insert into public.groups(id, name, level, starts_on)
      values ('${group}', 'HTTP assessment fixture', '${group}', ${today});
    insert into public.vocabulary_imports(id, owner_id, file_hash, rows, committed_at)
      values ('${batch}', '${admin}', md5('${batch}') || md5('${batch}'), '[]', now());
    insert into public.word_senses(id, word_key, sense_key) values ('${sense}', '${group}', 'primary');
    insert into public.word_versions(id, sense_id, version, import_id, content)
      values ('${version}', '${sense}', 1, '${batch}', jsonb_build_object(
        'level', '${group}', 'day', 1, 'word', '${word}', 'translation', '${prompt}', 'audio', '${audio}'));
    insert into public.assignments(id, student_id, group_id, assigned_on, study_day, deadline_at)
      values ('${assignment}', '${student}', '${group}', ${today}, 1,
        (${today} + 1)::timestamp at time zone 'Asia/Tashkent');
    insert into public.assignment_items(assignment_id, position, word_version_id)
      values ('${assignment}', 1, '${version}');
    commit;
  `);
  try {
    const cookies = new Map();
    const client = createServerClient(url, key, {
      cookies: {
        getAll: () => [...cookies].map(([name, value]) => ({ name, value })),
        setAll: (values) => {
          for (const { name, value } of values) {
            if (value) cookies.set(name, value);
            else cookies.delete(name);
          }
        },
      },
    });
    const { error } = await client.auth.signInWithPassword({
      email: "student-a@example.test", password: "LocalVocabulary123!",
    });
    assert.ifError(error);
    const cookie = [...cookies].map(([name, value]) => `${name}=${value}`).join("; ");
    const request = (path, options = {}) => fetch(new URL(path, origin), {
      ...options, redirect: "manual", headers: { cookie, ...options.headers },
    });
    const render = async (path) => {
      const response = await request(path);
      assert.equal(response.status, 200);
      return response.text();
    };
    const submit = async (html, step, answer, path = check) => {
      const form = html.match(/<form\b[^>]*>[\s\S]*?<\/form>/g)
        ?.find((markup) => markup.includes(`value="${step}"`));
      assert.ok(form, `Missing form for ${step}`);
      const actionFields = [...form.matchAll(/<input\b[^>]*\bname="(\$ACTION_[^"]+)"[^>]*>/g)];
      assert.ok(actionFields.length, "Expected a Next.js server action");
      const body = new FormData();
      for (const [tag, name] of actionFields) {
        const value = tag.match(/\bvalue="([^"]*)"/)?.[1] ?? "";
        body.append(name, value.replaceAll("&quot;", '"').replaceAll("&#x27;", "'").replaceAll("&amp;", "&"));
      }
      body.set("step", step);
      if (answer !== undefined) body.set("answer", answer);
      const response = await request(path, { method: "POST", body, headers: { Origin: origin } });
      assert.equal(response.status, 303);
      assert.equal(response.headers.get("location"), path);
    };

    const cards = await render(study);
    assert.ok(cards.includes(word) && cards.includes(audio) && cards.includes(prompt));
    await submit(await render(check), "start");
    const activeStudy = await request(study);
    assert.equal(activeStudy.status, 307);
    assert.equal(activeStudy.headers.get("location"), check);

    const question = await render(check);
    assert.ok(question.includes(prompt) && !question.includes(word) && !question.includes(audio));
    await submit(question, "write", "another answer");

    const resumed = await render(check);
    assert.match(resumed, /Продолжить без оценки произношения/);
    assert.ok(!resumed.includes(word) && !resumed.includes(audio));
    await submit(resumed, "unavailable");
    const feedback = await render(check);
    assert.ok(feedback.includes("another answer") && feedback.includes(word) && feedback.includes(audio));
    await submit(feedback, "next");
    assert.ok((await render(check)).includes(followup));

    const follow = async (step, answer) => submit(await render(followup), step, answer, followup);
    await follow("start_correction");
    await follow("correction_write", word);
    await follow("correction_next");
    await follow("start_retake");
    for (const [route, destination] of [[study, check], [check, followup]]) {
      const response = await request(route);
      assert.equal(response.status, 307);
      assert.equal(response.headers.get("location"), destination);
    }
    const retake = await render(followup);
    assert.ok(retake.includes(prompt) && !retake.includes(word) && !retake.includes(audio));
    await follow("write", word);
    await follow("unavailable");
    await follow("next");
    assert.match(await render(followup), /Задание выполнено/);
  } finally {
    runFixtureSql(`
      begin;
      delete from public.assignment_followup_questions where assignment_id = '${assignment}';
      delete from public.assignment_followup_rounds where assignment_id = '${assignment}';
      delete from public.assignment_check_questions where assignment_id = '${assignment}';
      delete from public.assignment_checks where assignment_id = '${assignment}';
      delete from public.assignment_items where assignment_id = '${assignment}';
      delete from public.assignments where id = '${assignment}';
      delete from public.review_history where sense_id = '${sense}';
      delete from public.learner_word_state where sense_id = '${sense}';
      delete from public.word_versions where id = '${version}';
      delete from public.word_senses where id = '${sense}';
      delete from public.vocabulary_imports where id = '${batch}';
      delete from public.groups where id = '${group}';
      delete from public.audit_logs where relation_name = 'groups' and subject->>'id' = '${group}';
      commit;
    `);
  }
});
