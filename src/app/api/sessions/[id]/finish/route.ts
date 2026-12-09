import { isRateLimited, rateLimitedResponse } from "../../../../../server/rate-limit";
import {
  isConflictErrorMessage,
  isUuid,
  noStoreJson,
  parseSessionFinishRequest,
} from "../../../../../server/session-api-schemas";
import { currentAccount, supabase } from "../../../../../server/supabase";

export async function POST(request: Request, context: { params: Promise<{ id: string }> }) {
  const client = await supabase();
  if (!(await currentAccount(client))) {
    return noStoreJson({ error: "unauthorized" }, 401);
  }

  const { id } = await context.params;
  if (!isUuid(id)) {
    return noStoreJson({ error: "invalid_id" }, 400);
  }

  const parsed = await parseSessionFinishRequest(request);
  if (!parsed.ok) {
    return noStoreJson({ error: parsed.error }, 400);
  }

  const { data, error } = await client.rpc("finish_session", {
    target: id.toLowerCase(),
    session_kind: parsed.data.session_kind,
    round_number: parsed.data.round_number,
  });

  if (isRateLimited(error)) return rateLimitedResponse(error);
  if (error?.code === "42501") return noStoreJson({ error: "forbidden" }, 403);
  if (error?.code === "22023") return noStoreJson({ error: "invalid_payload" }, 400);
  if (error?.code === "P0409") {
    const conflict = isConflictErrorMessage(error.message) ? error.message : "session_incomplete";
    return noStoreJson({ error: conflict }, 409);
  }
  if (error || !data) {
    return noStoreJson({ error: "session_finish_failed" }, 500);
  }

  return noStoreJson(data, 200);
}
