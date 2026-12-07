import { getPronunciationProvider } from "../../../../server/pronunciation";
import { currentAccount, supabase } from "../../../../server/supabase";

const uuid = /^[a-f0-9]{8}(-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i;
const sessionKinds = new Set(["check", "followup", "review"]);
const maxAudioBytes = 2 * 1024 * 1024;

type QuestionContext = {
  word: string;
  audio: string | null;
  attempts_used: number;
  max_attempts: number;
};

export async function POST(request: Request) {
  const client = await supabase(true);
  if (!(await currentAccount(client))) {
    return Response.json({ error: "unauthorized" }, { status: 401 });
  }

  let form: FormData;
  try {
    form = await request.formData();
  } catch {
    return Response.json({ error: "invalid_form_data" }, { status: 400 });
  }

  const sessionKind = form.get("session_kind");
  const sessionId = form.get("session_id");
  const roundRaw = form.get("round_number");
  const questionRaw = form.get("question");
  const unavailableReasonRaw = form.get("unavailable_reason");
  const audioFile = form.get("audio");

  const roundNumber = typeof roundRaw === "string" ? Number.parseInt(roundRaw, 10) : Number.NaN;
  const question = typeof questionRaw === "string" ? Number.parseInt(questionRaw, 10) : Number.NaN;

  if (
    typeof sessionKind !== "string" || !sessionKinds.has(sessionKind)
    || typeof sessionId !== "string" || !uuid.test(sessionId)
    || !Number.isInteger(roundNumber) || roundNumber < 0
    || !Number.isInteger(question) || question < 1
  ) {
    return Response.json({ error: "invalid_payload" }, { status: 400 });
  }

  const { data: ctxData, error: ctxError } = await client.rpc("pronunciation_question_context", {
    session_kind: sessionKind,
    session_id: sessionId,
    round_number: roundNumber,
    question,
  });

  if (ctxError?.code === "42501") return Response.json({ error: "forbidden" }, { status: 403 });
  if (ctxError?.code === "22023") return Response.json({ error: "invalid_payload" }, { status: 400 });
  if (ctxError || !ctxData) return Response.json({ error: "context_lookup_failed" }, { status: 500 });

  const ctx = ctxData as QuestionContext;
  const unavailableReason = typeof unavailableReasonRaw === "string" ? unavailableReasonRaw.trim() : "";

  let outcome;
  if (unavailableReason.length > 0) {
    outcome = {
      status: "unavailable" as const,
      confidence: null,
      reason: unavailableReason.slice(0, 80),
      provider: "client",
      modelVersion: "none",
    };
  } else {
    if (!(audioFile instanceof File) || audioFile.size === 0 || audioFile.size > maxAudioBytes) {
      return Response.json({ error: "invalid_audio" }, { status: 400 });
    }
    const audioBytes = new Uint8Array(await audioFile.arrayBuffer());
    const hint = process.env.PRONUNCIATION_PROVIDER === "mock" && typeof form.get("mock_hint") === "string"
      ? (form.get("mock_hint") as string)
      : null;
    outcome = await getPronunciationProvider().evaluate({
      expectedWord: ctx.word,
      audioBytes,
      mimeType: audioFile.type || "audio/webm",
      hint,
    });
  }

  const { data: attemptData, error: attemptError } = await client.rpc("record_pronunciation_attempt", {
    session_kind: sessionKind,
    session_id: sessionId,
    round_number: roundNumber,
    question,
    status: outcome.status,
    confidence: outcome.confidence,
    reason: outcome.reason,
    provider: outcome.provider,
    model_version: outcome.modelVersion,
  });

  if (attemptError?.code === "42501") return Response.json({ error: "forbidden" }, { status: 403 });
  if (attemptError?.code === "22023") return Response.json({ error: "invalid_payload" }, { status: 400 });
  if (attemptError) return Response.json({ error: "recording_failed" }, { status: 500 });

  return Response.json(attemptData, { headers: { "Cache-Control": "private, no-store" } });
}
