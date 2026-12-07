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
  if (!Number.isInteger(chatId) || chatId <= 0) {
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
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        chat_id: chatId,
        text,
        disable_web_page_preview: true,
      }),
    });

    const bodyText = (await response.text()).slice(0, 500);
    if (response.ok) {
      return {
        status: "sent",
        providerResponse: bodyText,
        errorMessage: null,
      };
    }

    if (response.status === 429 || response.status >= 500) {
      return {
        status: "failed_retryable",
        providerResponse: bodyText,
        errorMessage: `http_${response.status}`,
      };
    }

    return {
      status: "failed_permanent",
      providerResponse: bodyText,
      errorMessage: `http_${response.status}`,
    };
  } catch (err) {
    return {
      status: "failed_retryable",
      providerResponse: null,
      errorMessage: err instanceof Error ? err.message.slice(0, 200) : "network_error",
    };
  }
}
