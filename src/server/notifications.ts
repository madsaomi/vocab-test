import "server-only";

export type DeliveryStatus = "sent" | "failed_retryable" | "failed_permanent" | "dry_run";

export type DeliveryResult = {
  status: DeliveryStatus;
  providerResponse: string | null;
  errorMessage: string | null;
};

export async function sendTelegramNotification({
  chatId,
  text,
}: {
  chatId: number;
  text: string;
}): Promise<DeliveryResult> {
  if (!Number.isSafeInteger(chatId) || chatId <= 0) {
    return {
      status: "failed_permanent",
      providerResponse: null,
      errorMessage: "group_chat_forbidden",
    };
  }

  const enabled = process.env.TELEGRAM_NOTIFICATIONS_ENABLED === "true";
  const token = process.env.TELEGRAM_BOT_TOKEN;
  if (!enabled || !token) {
    return {
      status: "dry_run",
      providerResponse: "dry_run",
      errorMessage: null,
    };
  }

  try {
    const response = await fetch(`https://api.telegram.org/bot${token}/sendMessage`, {
      method: "POST",
      signal: AbortSignal.timeout(8_000),
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        chat_id: chatId,
        text,
        disable_web_page_preview: true,
      }),
    });

    // The body is not needed; failing to discard it must not turn a delivered message into "unknown".
    await response.body?.cancel().catch(() => undefined);
    if (response.ok) {
      return {
        status: "sent",
        providerResponse: null,
        errorMessage: null,
      };
    }

    if (response.status === 429) {
      return {
        status: "failed_retryable",
        providerResponse: null,
        errorMessage: `http_${response.status}`,
      };
    }

    return {
      status: "failed_permanent",
      providerResponse: null,
      errorMessage: response.status >= 500 ? "delivery_outcome_unknown" : `http_${response.status}`,
    };
  } catch {
    return {
      status: "failed_permanent",
      providerResponse: null,
      errorMessage: "delivery_outcome_unknown",
    };
  }
}
