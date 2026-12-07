import { isRateLimited, rateLimitedResponse } from "../../../../server/rate-limit";
import { currentAccount, supabase } from "../../../../server/supabase";

const uuid = /^[a-f0-9]{8}(-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i;
const sessionKinds = new Set(["check", "followup", "review"]);
const phases = new Set(["question", "pronunciation", "correction_question", "feedback"]);
const signals = new Set(["visibility_hidden", "window_blur", "pagehide", "paste_attempt", "active_tick"]);

function validTimestamp(value: unknown): number | null {
  if (typeof value !== "string") return null;
  const ms = Date.parse(value);
  return Number.isFinite(ms) ? ms : null;
}

export async function POST(request: Request) {
  const client = await supabase();
  if (!(await currentAccount(client))) {
    return Response.json({ error: "unauthorized" }, { status: 401 });
  }

  let body: unknown;
  try {
    body = await request.json();
  } catch {
    return Response.json({ error: "invalid_json" }, { status: 400 });
  }
  if (!body || typeof body !== "object") {
    return Response.json({ error: "invalid_payload" }, { status: 400 });
  }

  const payload = body as Record<string, unknown>;
  const sessionKind = payload.session_kind;
  const sessionId = payload.session_id;
  const roundNumber = payload.round_number;
  const question = payload.question;
  const phase = payload.phase;
  const signal = payload.signal;
  const startedAt = payload.started_at;
  const endedAt = payload.ended_at;
  const durationMs = payload.duration_ms;
  const clientEventId = payload.client_event_id;

  const startedMs = validTimestamp(startedAt);
  const endedMs = validTimestamp(endedAt);
  const eventId = typeof clientEventId === "string" ? clientEventId.trim() : "";

  if (
    typeof sessionKind !== "string" || !sessionKinds.has(sessionKind)
    || typeof sessionId !== "string" || !uuid.test(sessionId)
    || typeof roundNumber !== "number" || !Number.isInteger(roundNumber) || roundNumber < 0
    || typeof question !== "number" || !Number.isInteger(question) || question < 0
    || typeof phase !== "string" || !phases.has(phase)
    || typeof signal !== "string" || !signals.has(signal)
    || startedMs === null || endedMs === null || endedMs < startedMs
    || typeof durationMs !== "number" || !Number.isInteger(durationMs) || durationMs < 0 || durationMs > 86400000
    || eventId.length < 1 || eventId.length > 120
  ) {
    return Response.json({ error: "invalid_payload" }, { status: 400 });
  }

  const { error } = await client.rpc("record_focus_event", {
    session_kind: sessionKind,
    session_id: sessionId,
    round_number: roundNumber,
    question,
    phase,
    signal,
    started_at: startedAt as string,
    ended_at: endedAt as string,
    duration_ms: durationMs,
    client_event_id: eventId,
  });

  // Per-minute limit or the per-session cap of focus events (both P0429); the tracker ignores the answer.
  if (isRateLimited(error)) return rateLimitedResponse(error);
  if (error?.code === "42501") return Response.json({ error: "forbidden" }, { status: 403 });
  if (error?.code === "22023") return Response.json({ error: "invalid_payload" }, { status: 400 });
  if (error) return Response.json({ error: "event_recording_failed" }, { status: 500 });

  return new Response(null, { status: 204 });
}
