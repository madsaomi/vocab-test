import assert from "node:assert/strict";
import test from "node:test";
import { createServerClient } from "@supabase/ssr";
import { createClient } from "@supabase/supabase-js";

const url = process.env.NEXT_PUBLIC_SUPABASE_URL;
const key = process.env.NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY;
const serviceKey = process.env.SUPABASE_SERVICE_ROLE_KEY;
const origin = process.env.APP_ORIGIN ?? "http://localhost:3000";
const webhookSecret = process.env.TELEGRAM_WEBHOOK_SECRET ?? "";
const cronSecret = process.env.CRON_SECRET ?? "";
const studentManagerId = "00000000-0000-4000-8000-000000000004";
const password = "LocalVocabulary123!";

for (const address of [url, origin]) {
  assert.ok(["localhost", "127.0.0.1"].includes(new URL(address).hostname),
    "The suite must only target the local fixture environment");
}

async function signIn(name) {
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
    email: `${name}@example.test`, password,
  });
  assert.ifError(error);
  return client;
}

test("Telegram webhook enforces secret, rejects group chats, and confirms guardian link codes", async (t) => {
  if (!webhookSecret) {
    t.skip("TELEGRAM_WEBHOOK_SECRET is not set in local env");
    return;
  }

  const endpoint = new URL("/api/telegram/webhook", origin);

  const missingSecret = await fetch(endpoint, { method: "POST", body: "{}" });
  assert.equal(missingSecret.status, 401);

  const wrongSecret = await fetch(endpoint, {
    method: "POST",
    headers: { "x-telegram-bot-api-secret-token": "wrong-secret" },
    body: "{}",
  });
  assert.equal(wrongSecret.status, 401);

  const badJson = await fetch(endpoint, {
    method: "POST",
    headers: { "x-telegram-bot-api-secret-token": webhookSecret },
    body: "{not-json",
  });
  assert.equal(badJson.status, 400);

  const groupChat = await fetch(endpoint, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      "x-telegram-bot-api-secret-token": webhookSecret,
    },
    body: JSON.stringify({
      message: { chat: { id: -100123456, type: "supergroup" }, text: "/start ABC12345" },
    }),
  });
  assert.equal(groupChat.status, 200);
  assert.deepEqual(await groupChat.json(), { ok: true, rejected: "group_chat_forbidden" });

  const bareStart = await fetch(endpoint, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      "x-telegram-bot-api-secret-token": webhookSecret,
    },
    body: JSON.stringify({
      message: { chat: { id: 770001, type: "private" }, text: "/start" },
    }),
  });
  assert.equal(bareStart.status, 200);
  const bareReply = await bareStart.json();
  assert.equal(bareReply.method, "sendMessage");
  assert.equal(bareReply.chat_id, 770001);
  assert.match(bareReply.text, /код/i);

  if (!serviceKey) {
    t.skip("SUPABASE_SERVICE_ROLE_KEY is required to isolate synthetic student fixture");
    return;
  }

  const adminDb = createClient(url, serviceKey, {
    auth: { autoRefreshToken: false, persistSession: false },
  });
  const syntheticEmail = `tg-http-${Date.now()}-${Math.floor(Math.random() * 1e6)}@example.test`;
  const { data: createdUser, error: userErr } = await adminDb.auth.admin.createUser({
    email: syntheticEmail,
    password,
    email_confirm: true,
  });
  assert.ifError(userErr);
  const isolatedStudentId = createdUser.user.id;
  let guardianId = null;

  try {
    const { error: profErr } = await adminDb.from("profiles").insert({
      id: isolatedStudentId,
      display_name: "Тестовый ученик TG HTTP",
      active: true,
    });
    assert.ifError(profErr);
    const { error: roleErr } = await adminDb.from("user_roles").insert({
      user_id: isolatedStudentId,
      role: "student",
    });
    assert.ifError(roleErr);
    const admin = await signIn("admin");
    const { data: created, error: createError } = await admin.rpc("create_guardian_link_code", {
      target_student: isolatedStudentId,
      guardian_name: "Тестовый родитель HTTP",
      guardian_phone: "+998901112233",
    });
    assert.ifError(createError);
    assert.ok(created?.link_code && created?.guardian_id);
    guardianId = created.guardian_id;

    const chatId = 8899001122;
    const confirm = await fetch(endpoint, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "x-telegram-bot-api-secret-token": webhookSecret,
      },
      body: JSON.stringify({
        message: { chat: { id: chatId, type: "private" }, text: `/start ${created.link_code}` },
      }),
    });
    assert.equal(confirm.status, 200);
    const confirmReply = await confirm.json();
    assert.equal(confirmReply.method, "sendMessage");
    assert.equal(confirmReply.chat_id, chatId);
    assert.match(confirmReply.text, /Готово/);

    // Reusing the same one-time code must fail cleanly.
    const reuse = await fetch(endpoint, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "x-telegram-bot-api-secret-token": webhookSecret,
      },
      body: JSON.stringify({
        message: { chat: { id: chatId, type: "private" }, text: `/start ${created.link_code}` },
      }),
    });
    assert.equal(reuse.status, 200);
    const reuseReply = await reuse.json();
    assert.match(reuseReply.text, /не подошёл|истёк/i);
  } finally {
    if (guardianId) {
      await adminDb.from("guardian_links").delete().eq("guardian_id", guardianId);
      await adminDb.from("guardians").delete().eq("id", guardianId);
    }
    await adminDb.from("manager_students").delete().eq("student_id", isolatedStudentId);
    await adminDb.from("user_roles").delete().eq("user_id", isolatedStudentId);
    await adminDb.from("profiles").delete().eq("id", isolatedStudentId);
    await adminDb.auth.admin.deleteUser(isolatedStudentId);
  }
});

test("Telegram digest cron endpoint enforces Bearer CRON_SECRET and respects dry_run", async (t) => {
  if (!cronSecret) {
    t.skip("CRON_SECRET is not set in local env");
    return;
  }

  const endpoint = new URL("/api/internal/telegram-digest", origin);

  const missingAuth = await fetch(endpoint);
  assert.equal(missingAuth.status, 401);

  const wrongAuth = await fetch(endpoint, {
    headers: { Authorization: "Bearer wrong-cron-secret" },
  });
  assert.equal(wrongAuth.status, 401);

  const dryRun = await fetch(endpoint, {
    headers: { Authorization: `Bearer ${cronSecret}` },
  });
  assert.equal(dryRun.status, 200);
  const payload = await dryRun.json();
  if (process.env.TELEGRAM_NOTIFICATIONS_ENABLED !== "true") {
    assert.deepEqual(payload, { processed: 0, dry_run: true });
  } else {
    assert.equal(typeof payload.processed, "number");
  }
});
