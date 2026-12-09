import { timingSafeEqual } from "node:crypto";
import { createClient } from "@supabase/supabase-js";
import { sendTelegramNotification } from "../../../../server/notifications";

export const dynamic = "force-dynamic";

type Notification = {
  notification_id: string;
  chat_id: number;
  message_text: string;
};

export async function GET(request: Request) {
  const secret = process.env.CRON_SECRET;
  if (!secret) {
    return Response.json({ error: "digest_job_not_configured" }, { status: 503 });
  }
  const expected = Buffer.from(`Bearer ${secret}`);
  const provided = Buffer.from(request.headers.get("authorization") ?? "");
  if (provided.length !== expected.length || !timingSafeEqual(provided, expected)) {
    return Response.json({ error: "unauthorized" }, { status: 401 });
  }

  if (process.env.TELEGRAM_NOTIFICATIONS_ENABLED !== "true") {
    return Response.json({ processed: 0, dry_run: true });
  }

  const url = process.env.NEXT_PUBLIC_SUPABASE_URL;
  const key = process.env.SUPABASE_SERVICE_ROLE_KEY;
  if (!url || !key || !process.env.TELEGRAM_BOT_TOKEN) {
    return Response.json({ error: "digest_delivery_not_configured" }, { status: 503 });
  }

  const client = createClient(url, key, {
    auth: { autoRefreshToken: false, persistSession: false },
  });
  const { data, error } = await client.rpc("claim_due_telegram_notifications");
  if (error) {
    return Response.json({ error: "digest_claim_failed" }, { status: 503 });
  }

  const notifications: Notification[] = data ?? [];
  let processed = 0;
  let stale = 0;
  let failed = 0;
  // A few deliveries at a time: well under Telegram's rate limits and inside the 5-minute claim.
  const queue = [...notifications];
  async function deliverNext() {
    for (let notification = queue.shift(); notification; notification = queue.shift()) {
      const result = await sendTelegramNotification({
        chatId: notification.chat_id,
        text: notification.message_text,
      });
      const { error: recordError } = await client.rpc("record_notification_delivery", {
        target_notification: notification.notification_id,
        delivery_status: result.status,
        provider_response: result.providerResponse,
        error_message: result.errorMessage,
      });
      // 55000: the claim expired and the row was already recorded as delivery_outcome_unknown.
      if (!recordError) processed += 1;
      else if (recordError.code === "55000") stale += 1;
      else failed += 1;
    }
  }
  await Promise.all(Array.from({ length: Math.min(4, notifications.length) }, deliverNext));

  if (failed > 0) {
    return Response.json({ error: "digest_record_failed", processed, stale }, { status: 503 });
  }
  return Response.json({ processed, stale });
}
