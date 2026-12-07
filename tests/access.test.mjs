import assert from "node:assert/strict";
import test from "node:test";
import { createServerClient } from "@supabase/ssr";
import { createClient } from "@supabase/supabase-js";
import { createHash } from "node:crypto";
import { execFileSync } from "node:child_process";
import { readFile } from "node:fs/promises";
import ExcelJS from "exceljs";
import { readVocabulary } from "../src/server/vocabulary-xlsx.ts";

const url = process.env.NEXT_PUBLIC_SUPABASE_URL;
const key = process.env.NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY;
const origin = process.env.APP_ORIGIN ?? "http://localhost:3000";
const password = "LocalVocabulary123!";
const studentA = "00000000-0000-4000-8000-000000000001";
const studentB = "00000000-0000-4000-8000-000000000002";
const groupA = "10000000-0000-4000-8000-000000000001";
const groupB = "10000000-0000-4000-8000-000000000002";
const teacherId = "00000000-0000-4000-8000-000000000003";
const managerId = "00000000-0000-4000-8000-000000000004";
const adminId = "00000000-0000-4000-8000-000000000005";

for (const address of [url, origin]) {
  assert.ok(["localhost", "127.0.0.1"].includes(new URL(address).hostname),
    "The suite must only target the local fixture environment");
}

async function signIn(name, accountPassword = password) {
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
  const { data, error } = await client.auth.signInWithPassword({
    email: `${name}@example.test`, password: accountPassword,
  });
  assert.ifError(error);
  const cookie = [...cookies].map(([name, value]) => `${name}=${value}`).join("; ");
  return {
    client,
    token: data.session.access_token,
    api: (path, options = {}) => fetch(new URL(path, origin), {
      ...options, headers: { cookie, ...options.headers },
    }),
  };
}

test("students can access their own profile, including through the app API", async () => {
  const student = await signIn("student-a");
  assert.equal((await fetch(new URL("/api/me", origin))).status, 401);
  assert.equal((await student.api(`/api/profiles/${studentA}`)).status, 200);
  assert.equal((await student.api(`/api/profiles/${studentB}`)).status, 404);
  const { data, error } = await student.client.from("profiles").select("id");
  assert.ifError(error);
  assert.deepEqual(data, [{ id: studentA }]);
  const mutation = await student.client.from("user_roles").insert({ user_id: studentA, role: "admin" });
  assert.equal(mutation.error?.code, "42501");
});

test("teacher, manager and administrator see only their authorized resources", async () => {
  const teacher = await signIn("teacher");
  assert.equal((await teacher.api(`/api/groups/${groupA}`)).status, 200);
  assert.equal((await teacher.api(`/api/groups/${groupB}`)).status, 404);
  const groups = await teacher.client.from("groups").select("id").in("id", [groupA, groupB]);
  assert.ifError(groups.error);
  assert.deepEqual(groups.data, [{ id: groupA }]);
  const manager = await signIn("manager");
  assert.equal((await manager.api(`/api/profiles/${studentA}`)).status, 200);
  assert.equal((await manager.api(`/api/profiles/${studentB}`)).status, 404);
  const admin = await signIn("admin");
  const audit = await admin.client.from("audit_logs").select("id").limit(1);
  assert.ifError(audit.error);
  assert.equal(audit.data.length, 1);
  assert.equal((await admin.api(`/api/groups/${groupB}`)).status, 200);
});

test("public registration is disabled", async () => {
  const client = createClient(url, key, { auth: { persistSession: false } });
  const { error } = await client.auth.signUp({ email: "registration@example.test", password });
  assert.equal(error?.code, "signup_disabled");
});

test("daily work preserves group schedules and issued versions and is available to the learner", async () => {
  const sql = await readFile(new URL("./assignments.sql", import.meta.url));
  execFileSync("docker", ["exec", "-i", "supabase_db_stanford-vocabulary", "psql", "-U", "postgres",
    "-v", "ON_ERROR_STOP=1"], { input: sql });
  const student = await signIn("student-a");
  const result = await student.api("/api/me/today");
  assert.equal(result.status, 200);
  assert.ok(Array.isArray((await result.json()).assignments));
  assert.match(await (await student.api("/account")).text(), /Задолженность/);
  const teacher = await signIn("teacher");
  assert.equal((await teacher.api("/api/me/today")).status, 403);
});

test("study and assessment preserve the first attempt and gate feedback and completion", async () => {
  const sql = await readFile(new URL("./assessment.sql", import.meta.url));
  execFileSync("docker", ["exec", "-i", "supabase_db_stanford-vocabulary", "psql", "-U", "postgres",
    "-v", "ON_ERROR_STOP=1"], { input: sql });

  const student = await signIn("student-a");
  const unknown = "00000000-0000-4000-8000-000000000000";
  for (const page of ["study", "check"]) {
    const response = await student.api(`/account/assignments/${unknown}/${page}`, { redirect: "manual" });
    assert.equal(response.status, 404);
  }
});

test("spaced review schedules by learner, preserves history, and leaves excess words due", async () => {
  const sql = await readFile(new URL("./reviews.sql", import.meta.url));
  execFileSync("docker", ["exec", "-i", "supabase_db_stanford-vocabulary", "psql", "-U", "postgres",
    "-v", "ON_ERROR_STOP=1"], { input: sql });
  const student = await signIn("student-a");
  const dashboard = await student.api("/account");
  assert.equal(dashboard.status, 200);
  assert.match(await dashboard.text(), /id="review"/);
  const unknown = "00000000-0000-4000-8000-000000000000";
  assert.equal((await student.api(`/account/review/${unknown}`, { redirect: "manual" })).status, 404);
});

test("staff reports aggregate accuracy, isolate scope, and store oral checks separately", async () => {
  const sql = await readFile(new URL("./staff-reports.sql", import.meta.url));
  execFileSync("docker", ["exec", "-i", "supabase_db_stanford-vocabulary", "psql", "-U", "postgres",
    "-v", "ON_ERROR_STOP=1"], { input: sql });
});

test("pronunciation assessment enforces access, retries, and preserves written verdicts", async () => {
  const sql = await readFile(new URL("./pronunciation.sql", import.meta.url));
  execFileSync("docker", ["exec", "-i", "supabase_db_stanford-vocabulary", "psql", "-U", "postgres",
    "-v", "ON_ERROR_STOP=1"], { input: sql });
});

for (const file of ["spec12-answer-keys.sql", "spec12-rate-limits.sql"]) {
  test(file, async () => {
    const sql = await readFile(new URL(file, import.meta.url));
    execFileSync("docker", ["exec", "-i", "supabase_db_stanford-vocabulary", "psql", "-U", "postgres",
      "-v", "ON_ERROR_STOP=1"], { input: sql });
  });
}

test("focus telemetry deduplicates events, isolates learners, and surfaces teacher metrics", async () => {
  const sql = await readFile(new URL("./focus-telemetry.sql", import.meta.url));
  execFileSync("docker", ["exec", "-i", "supabase_db_stanford-vocabulary", "psql", "-U", "postgres",
    "-v", "ON_ERROR_STOP=1"], { input: sql });
});

test("parent notifications link private Telegram chats and build deduplicated daily summaries", async () => {
  const sql = await readFile(new URL("./parent-notifications.sql", import.meta.url));
  execFileSync("docker", ["exec", "-i", "supabase_db_stanford-vocabulary", "psql", "-U", "postgres",
    "-v", "ON_ERROR_STOP=1"], { input: sql });
});

test("calendar edits keep issued assignments and continue numbering from the last issued day", async () => {
  const sql = await readFile(new URL("./calendar.sql", import.meta.url));
  execFileSync("docker", ["exec", "-i", "supabase_db_stanford-vocabulary", "psql", "-U", "postgres",
    "-v", "ON_ERROR_STOP=1"], { input: sql });
});

test("group administration validates roles, creates groups through the form and updates access", async () => {
  const groupId = "10000000-0000-4000-8000-000000000099";
  const path = "/admin/groups";
  const student = await signIn("student-b");
  const admin = await signIn("admin");
  const teacher = await signIn("teacher");
  const manager = await signIn("manager");
  const fixture = {
    target: groupId, creating: true, group_name: "Beginner — проверка администрирования",
    group_level: "Beginner", start_date: "2026-12-14", teacher: teacherId, manager: managerId,
    students: [studentB],
  };
  const forbiddenPage = await student.api(path, { redirect: "manual" });
  assert.equal(forbiddenPage.headers.get("location"), "/account");
  const forbiddenSave = await student.client.rpc("save_group", fixture);
  assert.equal(forbiddenSave.error?.code, "42501");
  const invalidRole = await admin.client.rpc("save_group", { ...fixture, teacher: adminId });
  assert.equal(invalidRole.error?.code, "22023");

  const existing = await admin.api(`/api/groups/${groupId}`);
  const edit = existing.ok ? `${path}?edit=${groupId}` : path;
  const page = await admin.api(edit).then((response) => response.text());
  assert.match(page, /Учебные группы/);
  const action = page.match(/name="(\$ACTION_ID_[^"]+)"/)?.[1];
  assert.ok(action);
  const form = new FormData();
  form.set(action, "");
  form.set("id", groupId);
  form.set("mode", existing.ok ? "update" : "create");
  form.set("name", fixture.group_name);
  form.set("level", fixture.group_level);
  form.set("start", fixture.start_date);
  form.set("teacher", teacherId);
  form.set("manager", managerId);
  form.set("students", studentB);
  const saved = await admin.api(edit, {
    method: "POST", body: form, headers: { Origin: origin }, redirect: "manual",
  });
  assert.equal(saved.status, 303);
  assert.equal(saved.headers.get("location"), "/admin/groups?status=saved");
  try {
    assert.equal((await teacher.api(`/api/groups/${groupId}`)).status, 200);
    assert.equal((await student.api(`/api/groups/${groupId}`)).status, 200);
    assert.equal((await manager.api(`/api/profiles/${studentB}`)).status, 200);
  } finally {
    const removed = await admin.client.rpc("save_group", { ...fixture, creating: false, students: [] });
    assert.ifError(removed.error);
  }
  assert.equal((await student.api(`/api/groups/${groupId}`)).status, 404);
  assert.equal((await manager.api(`/api/profiles/${studentB}`)).status, 404);
  const roster = await admin.client.from("enrollments").select("withdrawn_at")
    .eq("group_id", groupId).eq("student_id", studentB).single();
  assert.ifError(roster.error);
  assert.ok(roster.data.withdrawn_at);
});

test("global sign-out revokes other sessions and their existing API access", async () => {
  const first = await signIn("student-b");
  const second = await signIn("student-b");
  assert.equal((await second.api("/api/me")).status, 200);
  const result = await first.client.auth.signOut({ scope: "global" });
  assert.ifError(result.error);
  assert.equal((await second.api("/api/me")).status, 401);
  const rest = await fetch(new URL("/rest/v1/profiles?select=id", url), {
    headers: { apikey: key, Authorization: `Bearer ${second.token}` },
  });
  assert.equal(rest.status, 200);
  assert.deepEqual(await rest.json(), []);
});

test("calendar numbers each group independently and skips weekends and future pauses", async () => {
  const admin = await signIn("admin");
  const student = await signIn("student-a");
  const preview = (client, target, from_day, day_count) =>
    client.rpc("preview_group_calendar", { target, from_day, day_count });
  const [first, second] = await Promise.all([
    preview(admin.client, groupA, "2026-12-11", 4),
    preview(admin.client, groupB, "2026-12-11", 4),
  ]);
  assert.ifError(first.error);
  assert.ifError(second.error);
  assert.deepEqual(first.data.map(({ study_day }) => study_day), [5, null, null, 6]);
  assert.deepEqual(second.data.map(({ study_day }) => study_day), [null, null, null, 1]);
  assert.equal(first.data[1].status, "review_only");
  assert.equal(new Date(second.data[3].deadline_at).toISOString(), "2026-12-14T19:00:00.000Z");
  const forbidden = await preview(student.client, groupA, "2026-12-11", 4);
  assert.equal(forbidden.error?.code, "42501");

  const target = "10000000-0000-4000-8000-000000000099";
  const monday = new Date("2099-01-01");
  monday.setUTCDate(monday.getUTCDate() + (8 - monday.getUTCDay()) % 7);
  const from_day = monday.toISOString().slice(0, 10);
  const config = await admin.client.rpc("configure_group_calendar", {
    target, word_count: 8, weekdays: [1, 3],
  });
  assert.ifError(config.error);
  try {
    const pause = await admin.client.rpc("schedule_group_pause", {
      target, first_day: from_day, last_day: from_day, reason: "Тестовая пауза",
    });
    assert.ifError(pause.error);
    try {
      const result = await preview(admin.client, target, from_day, 3);
      assert.ifError(result.error);
      assert.deepEqual(result.data.map(({ status, new_words }) => [status, new_words]),
        [["pause", 0], ["review_only", 0], ["new_words", 8]]);
      const page = await admin.api(`/admin/groups/${target}/calendar?from=${from_day}`);
      assert.equal(page.status, 200);
      assert.match(await page.text(), /Предпросмотр на 14 дней/);
    } finally {
      const canceled = await admin.client.rpc("cancel_group_pause", { target, pause_id: pause.data });
      assert.ifError(canceled.error);
    }
  } finally {
    const restored = await admin.client.rpc("configure_group_calendar", {
      target, word_count: 10, weekdays: [1, 2, 3, 4, 5],
    });
    assert.ifError(restored.error);
  }
});

test("XLSX validates rows and the published dictionary keeps stable version history", async () => {
  const template = await readFile(new URL("../public/vocabulary-template.xlsx", import.meta.url));
  const workbook = new ExcelJS.Workbook();
  await workbook.xlsx.load(template);
  const sheet = workbook.worksheets[0];
  const riverRow = sheet.addRow(["Фикстура импорта", "Unit 1", 1, "bank", "берег", "noun", "", "", "", "", "", "", "test-bank", "river"]);
  const financeRow = sheet.addRow(["Фикстура импорта", "Unit 1", 1, "bank", "банк", "noun", "", "", "", "", "", "", "test-bank", "finance"]);
  const bytes = Buffer.from(await workbook.xlsx.writeBuffer());
  const checked = await readVocabulary(bytes);
  assert.deepEqual(checked.errors, []);
  assert.equal(checked.rows.length, 2);
  assert.equal(checked.rows[0].cefr, undefined);
  sheet.getCell("O1").value = "CEFR";
  riverRow.getCell(15).value = " b1 ";
  financeRow.getCell(15).value = "beginner";
  sheet.getCell("C3").value = { formula: "1+1", result: 2 };
  const bad = await readVocabulary(Buffer.from(await workbook.xlsx.writeBuffer()));
  assert.equal(bad.rows[0].cefr, "B1");
  assert.ok(bad.errors.some((error) => error.includes(`Строка ${financeRow.number}`) && error.includes("CEFR")));
  assert.ok(bad.errors.some((error) => error.includes("Строка 3") && error.includes("Формулы запрещены")));
  await assert.rejects(readVocabulary(Buffer.from("not an xlsx")));

  const admin = await signIn("admin");
  const student = await signIn("student-a");
  const importPath = "/admin/vocabulary";
  const page = await admin.api(importPath);
  assert.equal(page.status, 200);
  const html = await page.text();
  assert.match(html, /Скачать шаблон XLSX/);
  const upload = new FormData();
  const actionFields = [...html.matchAll(/<input\b[^>]*\bname="(\$ACTION_[^"]+)"[^>]*>/g)];
  assert.ok(actionFields.length);
  for (const [tag, name] of actionFields) {
    const value = tag.match(/\bvalue="([^"]*)"/)?.[1] ?? "";
    upload.append(name, value.replaceAll("&quot;", '"').replaceAll("&amp;", "&"));
  }
  upload.set("file", new Blob([bytes]), "fixture.xlsx");
  const previewPage = await admin.api(importPath, { method: "POST", headers: { Origin: origin }, body: upload });
  assert.equal(previewPage.status, 200);
  assert.match(await previewPage.text(), /Подтвердить импорт/);
  const unavailable = await student.api(importPath, { redirect: "manual" });
  assert.equal(unavailable.headers.get("location"), "/account");
  const hash = (data) => createHash("sha256").update(data).digest("hex");
  const stage = (client, file_hash, payload) => client.rpc("stage_vocabulary", { file_hash, payload });
  const denied = await stage(student.client, hash(bytes), checked.rows);
  assert.equal(denied.error?.code, "42501");

  const first = await stage(admin.client, hash("stanford-import-fixture-original"), checked.rows);
  assert.ifError(first.error);
  const published = await admin.client.rpc("commit_vocabulary", { target: first.data });
  assert.ifError(published.error);
  assert.equal(published.data, 2);
  const duplicate = await stage(admin.client, hash("stanford-import-fixture-original"), checked.rows);
  assert.ifError(duplicate.error);
  assert.equal(duplicate.data, first.data);
  const repeated = await admin.client.rpc("commit_vocabulary", { target: first.data });
  assert.ifError(repeated.error);
  assert.equal(repeated.data, 2);

  const edited = { ...checked.rows[0], definition: "Land beside a river." };
  const update = await stage(admin.client, hash("stanford-import-fixture-edited"), [edited]);
  assert.ifError(update.error);
  const updated = await admin.client.rpc("commit_vocabulary", { target: update.data });
  assert.ifError(updated.error);
  assert.equal(updated.data, 1);

  const records = await admin.client.from("word_senses").select("sense_key, word_versions(version, content)")
    .eq("word_key", "test-bank").order("sense_key");
  assert.ifError(records.error);
  assert.deepEqual(records.data.map(({ sense_key }) => sense_key), ["finance", "river"]);
  const history = records.data[1].word_versions.sort((a, b) => a.version - b.version);
  assert.deepEqual(history.map(({ version, content }) => [version, content.definition]), [[1, ""], [2, edited.definition]]);

  const conflicting = { ...edited, word_key: "test-shore", sense_key: "shore", word: "shore" };
  const batch = await stage(admin.client, hash("stanford-import-fixture-conflict"), [conflicting]);
  assert.ifError(batch.error);
  const rejected = await admin.client.rpc("commit_vocabulary", { target: batch.data });
  assert.equal(rejected.error?.code, "22023");
  const absent = await admin.client.from("word_senses").select("id").eq("word_key", "test-shore");
  assert.ifError(absent.error);
  assert.deepEqual(absent.data, []);
});

test("recovery email grants a password change and the password can be restored", async () => {
  const email = "manager@example.test";
  const mailpit = "http://127.0.0.1:54324";
  const client = createClient(url, key, { auth: { persistSession: false } });
  const before = await fetch(`${mailpit}/api/v1/messages`).then((response) => response.json());
  const seen = new Set(before.messages.map(({ ID }) => ID));
  const reset = await client.auth.resetPasswordForEmail(email);
  assert.ifError(reset.error);
  let message;
  for (let attempt = 0; attempt < 30 && !message; attempt++) {
    const inbox = await fetch(`${mailpit}/api/v1/messages`).then((response) => response.json());
    message = inbox.messages.find(({ ID, To }) => !seen.has(ID) && To.some(({ Address }) => Address === email));
    if (!message) await new Promise((resolve) => setTimeout(resolve, 250));
  }
  assert.ok(message, "Recovery email was delivered to local Mailpit");
  const mail = await fetch(`${mailpit}/api/v1/message/${message.ID}`).then((response) => response.json());
  const href = mail.HTML.match(/href="([^"]+)"/)?.[1].replaceAll("&amp;", "&");
  assert.ok(href);
  const link = new URL(href);
  assert.equal(link.pathname, "/auth/confirm");
  const confirmed = await fetch(link, { redirect: "manual" });
  assert.equal(new URL(confirmed.headers.get("location")).pathname, "/password");
  const cookie = confirmed.headers.getSetCookie().map((value) => value.split(";")[0]).join("; ");
  const page = await fetch(new URL("/password", origin), { headers: { cookie } }).then((response) => response.text());
  const actionName = page.match(/name="(\$ACTION_ID_[^"]+)"/)?.[1];
  assert.ok(actionName, "Password page provides a server action");

  const updated = "LocalVocabularyUpdated123!";
  const form = new FormData();
  form.set(actionName, "");
  form.set("password", updated);
  form.set("confirmation", updated);
  const changed = await fetch(new URL("/password", origin), {
    method: "POST", body: form, headers: { cookie, Origin: origin }, redirect: "manual",
  });
  assert.equal(changed.status, 303);
  assert.equal(changed.headers.get("location"), "/?status=changed");
  const recovered = await signIn("manager", updated);
  try {
    assert.equal((await recovered.api("/api/me")).status, 200);
  } finally {
    const restored = await recovered.client.auth.updateUser({ password });
    assert.ifError(restored.error);
    const signedOut = await recovered.client.auth.signOut({ scope: "global" });
    assert.ifError(signedOut.error);
  }
});
