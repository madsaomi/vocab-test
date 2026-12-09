import {
  getPronunciationProvider, isMockPronunciationProvider, signPronunciationAttempt, signPronunciationWordRequest,
} from "../../../../server/pronunciation";
import { normalizeConfidence } from "../../../../server/pronunciation-canonical";
import { isRateLimited, rateLimitedResponse } from "../../../../server/rate-limit";
import { currentAccount, supabase } from "../../../../server/supabase";

const uuid = /^[a-f0-9]{8}(-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i;
const sessionKinds = new Set(["check", "followup", "review"]);
const maxAudioBytes = 2 * 1024 * 1024;

// SPEC §12: the context carries no spelling; the word comes only from pronunciation_expected_word.
type QuestionContext = {
  audio: string | null;
  attempts_used: number;
  max_attempts: number;
};

export async function POST(request: Request) {
  const client = await supabase();
  const account = await currentAccount(client);
  if (!account) {
    return Response.json({ error: "unauthorized" }, { status: 401 });
  }

  let form: FormData;
  try {
    form = await request.formData();
  } catch {
    return Response.json({ error: "invalid_form_data" }, { status: 400 });
  }

  const sessionKind = form.get("session_kind");
  const sessionIdRaw = form.get("session_id");
  const roundRaw = form.get("round_number");
  const questionRaw = form.get("question");
  const unavailableReasonRaw = form.get("unavailable_reason");
  const attemptKeyRaw = form.get("attempt_key");
  const audioFile = form.get("audio");

  const roundNumber = typeof roundRaw === "string" ? Number.parseInt(roundRaw, 10) : Number.NaN;
  const question = typeof questionRaw === "string" ? Number.parseInt(questionRaw, 10) : Number.NaN;
  const attemptKey = attemptKeyRaw === null || attemptKeyRaw === ""
    ? null
    : typeof attemptKeyRaw === "string" && uuid.test(attemptKeyRaw)
      ? attemptKeyRaw.toLowerCase()
      : "invalid";

  if (
    typeof sessionKind !== "string" || !sessionKinds.has(sessionKind)
    || typeof sessionIdRaw !== "string" || !uuid.test(sessionIdRaw)
    || !Number.isInteger(roundNumber) || roundNumber < 0
    || !Number.isInteger(question) || question < 1
    || attemptKey === "invalid"
  ) {
    return Response.json({ error: "invalid_payload" }, { status: 400 });
  }
  const sessionId = sessionIdRaw.toLowerCase();

  const { data: ctxData, error: ctxError } = await client.rpc("pronunciation_question_context", {
    session_kind: sessionKind,
    session_id: sessionId,
    round_number: roundNumber,
    question,
  });

  if (isRateLimited(ctxError)) return rateLimitedResponse(ctxError);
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
    // The expected word is released only against this server's fresh signature (never sent to the browser).
    const wordIssuedAt = Date.now();
    const wordSignature = signPronunciationWordRequest({
      learnerId: account.id, sessionKind, sessionId, roundNumber, question, issuedAt: wordIssuedAt,
    });
    if (!wordSignature) {
      return Response.json({ error: "pronunciation_signing_not_configured" }, { status: 503 });
    }
    const { data: expectedWord, error: wordError } = await client.rpc("pronunciation_expected_word", {
      session_kind: sessionKind,
      session_id: sessionId,
      round_number: roundNumber,
      question,
      signature: wordSignature,
      issued_at: wordIssuedAt,
    });
    if (isRateLimited(wordError)) return rateLimitedResponse(wordError);
    if (wordError?.code === "55000") {
      return Response.json({ error: "pronunciation_signing_not_configured" }, { status: 503 });
    }
    if (wordError?.code === "42501" && wordError.message.startsWith("pronunciation_word_signature_")) {
      return Response.json({ error: "pronunciation_signature_rejected" }, { status: 409 });
    }
    if (wordError?.code === "42501") return Response.json({ error: "forbidden" }, { status: 403 });
    if (wordError?.code === "22023") return Response.json({ error: "invalid_payload" }, { status: 400 });
    if (wordError || typeof expectedWord !== "string") {
      return Response.json({ error: "context_lookup_failed" }, { status: 500 });
    }

    const audioBytes = new Uint8Array(await audioFile.arrayBuffer());
    const hint = isMockPronunciationProvider() && typeof form.get("mock_hint") === "string"
      ? (form.get("mock_hint") as string)
      : null;
    outcome = await getPronunciationProvider().evaluate({
      expectedWord,
      audioBytes,
      mimeType: audioFile.type || "audio/webm",
      hint,
    });
  }

  // 'correct' and 'issue' are accepted by the database only with the server's signature over this exact
  // result, the learner and the attempt number it expects next. 'unavailable' is client-reportable.
  const confidence = normalizeConfidence(outcome.confidence);
  let signature: string | null = null;
  let issuedAt: number | null = null;
  if (outcome.status !== "unavailable") {
    issuedAt = Date.now();
    signature = signPronunciationAttempt({
      learnerId: account.id,
      sessionKind,
      sessionId,
      roundNumber,
      question,
      attemptNumber: ctx.attempts_used + 1,
      status: outcome.status,
      confidence,
      reason: outcome.reason,
      provider: outcome.provider,
      modelVersion: outcome.modelVersion,
      issuedAt,
    });
    if (!signature) {
      return Response.json({ error: "pronunciation_signing_not_configured" }, { status: 503 });
    }
  }

  const { data: attemptData, error: attemptError } = await client.rpc("record_pronunciation_attempt", {
    session_kind: sessionKind,
    session_id: sessionId,
    round_number: roundNumber,
    question,
    status: outcome.status,
    confidence,
    reason: outcome.reason,
    provider: outcome.provider,
    model_version: outcome.modelVersion,
    signature,
    issued_at: issuedAt,
    attempt_key: attemptKey,
  });

  if (isRateLimited(attemptError)) return rateLimitedResponse(attemptError);
  if (attemptError?.code === "55000") {
    return Response.json({ error: "pronunciation_signing_not_configured" }, { status: 503 });
  }
  if (attemptError?.code === "42501" && attemptError.message.startsWith("pronunciation_signature_")) {
    return Response.json({ error: "pronunciation_signature_rejected" }, { status: 409 });
  }
  if (attemptError?.code === "42501") return Response.json({ error: "forbidden" }, { status: 403 });
  if (attemptError?.code === "22023") return Response.json({ error: "invalid_payload" }, { status: 400 });
  if (attemptError) return Response.json({ error: "recording_failed" }, { status: 500 });

  return Response.json(attemptData, { headers: { "Cache-Control": "private, no-store" } });
}
