import { isRateLimited, rateLimitedResponse } from "../../../../../server/rate-limit";
import {
  isConflictErrorMessage,
  isUuid,
  noStoreJson,
  parseSessionAnswerPayload,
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

  let body: unknown;
  try {
    body = await request.json();
  } catch {
    return noStoreJson({ error: "invalid_json" }, 400);
  }

  const parsed = parseSessionAnswerPayload(body);
  if (!parsed.ok) {
    return noStoreJson({ error: parsed.error }, 400);
  }

  const { data, error } = await client.rpc("submit_session_answer", {
    target: id.toLowerCase(),
    question: parsed.data.question,
    written: parsed.data.written,
    client_event_id: parsed.data.client_event_id,
    session_kind: parsed.data.session_kind,
    round_number: parsed.data.round_number,
    step: parsed.data.step,
  });

  if (isRateLimited(error)) return rateLimitedResponse(error);
  if (error?.code === "42501") return noStoreJson({ error: "forbidden" }, 403);
  if (error?.code === "22023") return noStoreJson({ error: "invalid_payload" }, 400);
  if (error?.code === "P0409") {
    const conflict = isConflictErrorMessage(error.message) ? error.message : "already_answered";
    return noStoreJson({ error: conflict }, 409);
  }
  if (error || !data) {
    return noStoreJson({ error: "answer_recording_failed" }, 500);
  }

  return noStoreJson(data, 200);
}
