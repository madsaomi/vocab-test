import "server-only";

// SPEC §12: rate limits are enforced in the database (private.enforce_rate_limit, migration
// 20261207000900). Over the limit an RPC raises SQLSTATE P0429 'rate_limited' with the detail
// 'bucket=<name>;retry_after=<seconds>'. Routes answer HTTP 429, pages show RATE_LIMITED_MESSAGE.

export const RATE_LIMITED_CODE = "P0429";
export const RATE_LIMITED_MESSAGE = "Слишком много запросов подряд. Подождите немного и попробуйте снова.";
/** Query parameter value that server actions redirect with and pages turn into RATE_LIMITED_MESSAGE. */
export const RATE_LIMITED_NOTICE = "rate_limited";

type RpcError = { code?: string | null; details?: string | null } | null | undefined;

export function isRateLimited(error: RpcError): boolean {
  return error?.code === RATE_LIMITED_CODE;
}

export function retryAfterSeconds(error: RpcError): number {
  const value = Number.parseInt(/(?:^|;)retry_after=(\d+)/.exec(error?.details ?? "")?.[1] ?? "", 10);
  return Number.isInteger(value) && value > 0 ? Math.min(value, 86400) : 60;
}

export function rateLimitedResponse(error: RpcError): Response {
  return Response.json(
    { error: "rate_limited", message: RATE_LIMITED_MESSAGE },
    { status: 429, headers: { "Retry-After": String(retryAfterSeconds(error)), "Cache-Control": "private, no-store" } },
  );
}
