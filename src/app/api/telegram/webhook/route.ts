import { timingSafeEqual } from "node:crypto";
import { createClient } from "@supabase/supabase-js";

type TelegramUpdate = {
  message?: {
    text?: unknown;
    chat?: {
      id?: unknown;
      type?: unknown;
    };
  };
};

const startCommand = /^\/start(?:@\w+)?\s+([A-Z0-9]{6,32})$/i;

// A Telegram text message is at most 4096 characters, so a real update stays far below this.
const MAX_BODY_BYTES = 64 * 1024;

/** Reads the body as text, refusing anything over the limit without buffering it all first. */
async function readLimited(request: Request): Promise<string | null> {
  const declared = Number(request.headers.get("content-length"));
  if (Number.isFinite(declared) && declared > MAX_BODY_BYTES) return null;
  if (!request.body) return "";
  const reader = request.body.getReader();
  const chunks: Uint8Array[] = [];
  let size = 0;
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    size += value.byteLength;
    if (size > MAX_BODY_BYTES) {
      await reader.cancel();
      return null;
    }
    chunks.push(value);
  }
  return Buffer.concat(chunks).toString("utf8");
}

export async function POST(request: Request) {
  const expectedSecret = process.env.TELEGRAM_WEBHOOK_SECRET;
  if (!expectedSecret) {
    return Response.json({ error: "webhook_not_configured" }, { status: 503 });
  }

  const providedSecret = Buffer.from(request.headers.get("x-telegram-bot-api-secret-token") ?? "");
  const secret = Buffer.from(expectedSecret);
  if (providedSecret.length !== secret.length || !timingSafeEqual(providedSecret, secret)) {
    return Response.json({ error: "unauthorized" }, { status: 401 });
  }

  const body = await readLimited(request);
  if (body === null) {
    return Response.json({ error: "payload_too_large" }, { status: 413 });
  }
  let update: TelegramUpdate;
  try {
    update = JSON.parse(body) as TelegramUpdate;
  } catch {
    return Response.json({ error: "invalid_json" }, { status: 400 });
  }

  const message = update?.message;
  const chatId = message?.chat?.id;
  const chatType = message?.chat?.type;
  const text = message?.text;

  if (!message || typeof text !== "string" || typeof chatId !== "number" || !Number.isSafeInteger(chatId)) {
    return Response.json({ ok: true, ignored: true });
  }

  if (chatType !== "private" || chatId <= 0) {
    return Response.json({ ok: true, rejected: "group_chat_forbidden" });
  }

  const match = startCommand.exec(text.trim());
  if (!match) {
    if (/^\/start(?:@\w+)?$/i.test(text.trim())) {
      return reply(chatId, "Чтобы получать уведомления об учёбе ребёнка, отправьте /start и код, который выдал менеджер Stanford.");
    }
    // A code with the wrong shape (Cyrillic look-alike letters, a hyphen, extra words) gets an answer too.
    return /^\/start(?:@\w+)?\s+\S/i.test(text.trim())
      ? reply(chatId, "Код не подошёл. Проверьте, что он набран латинскими буквами и цифрами без пробелов, или попросите у менеджера Stanford новый код.")
      : Response.json({ ok: true, ignored: true });
  }

  const url = process.env.NEXT_PUBLIC_SUPABASE_URL;
  const key = process.env.SUPABASE_SERVICE_ROLE_KEY;
  if (!url || !key) {
    return Response.json({ error: "telegram_link_not_configured" }, { status: 503 });
  }

  const client = createClient(url, key, {
    auth: { autoRefreshToken: false, persistSession: false },
  });
  const { error } = await client.rpc("confirm_telegram_guardian_link", {
    code: match[1].toUpperCase(),
    chat_id: chatId,
  });
  if (error?.code === "22023") {
    return reply(chatId, "Код не подошёл или срок его действия истёк. Попросите у менеджера Stanford новый код.");
  }
  if (error) {
    return Response.json({ error: "telegram_link_failed" }, { status: 503 });
  }
  return reply(chatId, "Готово. Сюда будут приходить уведомления Stanford Vocabulary о пропущенных и просроченных заданиях.");
}

// Telegram accepts one Bot API call in the webhook response, so the reply needs no separate request
// and no bot token here. The text is generic: no learner data goes back to the chat.
function reply(chatId: number, text: string) {
  return Response.json({ method: "sendMessage", chat_id: chatId, text });
}
