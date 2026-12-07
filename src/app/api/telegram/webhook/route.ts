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

export async function POST(request: Request) {
  const expectedSecret = process.env.TELEGRAM_WEBHOOK_SECRET;
  if (!expectedSecret) {
    return Response.json({ error: "webhook_not_configured" }, { status: 503 });
  }

  const providedSecret = request.headers.get("x-telegram-bot-api-secret-token");
  if (providedSecret !== expectedSecret) {
    return Response.json({ error: "unauthorized" }, { status: 401 });
  }

  let update: TelegramUpdate;
  try {
    update = (await request.json()) as TelegramUpdate;
  } catch {
    return Response.json({ error: "invalid_json" }, { status: 400 });
  }

  const message = update?.message;
  const chatId = message?.chat?.id;
  const chatType = message?.chat?.type;
  const text = message?.text;

  if (!message || typeof text !== "string" || typeof chatId !== "number" || !Number.isInteger(chatId)) {
    return Response.json({ ok: true, ignored: true });
  }

  if (chatType !== "private" || chatId <= 0) {
    return Response.json({ ok: true, rejected: "group_chat_forbidden" });
  }

  const match = startCommand.exec(text.trim());
  if (!match) {
    return Response.json({ ok: true, ignored: true });
  }

  return Response.json({
    ok: true,
    command: "start",
    code: match[1].toUpperCase(),
    chat_id: chatId,
  });
}
