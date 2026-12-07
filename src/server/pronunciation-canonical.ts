// No "server-only" guard on purpose: this module holds no secret and tests import it in plain Node
// (tests/pronunciation-signature.test.mjs). The key and signing live in ./pronunciation.ts (server-only).
// Canonical payload of a server-assessed pronunciation attempt. It holds no secret and must stay
// byte-for-byte identical to private.pronunciation_attempt_signature
// (supabase/migrations/20261207000500_signed_pronunciation.sql): fields joined by "\n", free-text fields
// hex-encoded as UTF-8 so they cannot contain the separator, confidence with exactly 3 decimals.

export type SignedPronunciationAttempt = {
  learnerId: string;
  sessionKind: string;
  sessionId: string;
  roundNumber: number;
  question: number;
  attemptNumber: number;
  status: string;
  /** Already rounded to 3 decimals, see normalizeConfidence. */
  confidence: number | null;
  reason: string | null;
  provider: string;
  modelVersion: string;
  /** Unix epoch milliseconds. */
  issuedAt: number;
};

/** Rounds to the 3 decimals the database stores (numeric(4,3)); send this value to the RPC. */
export function normalizeConfidence(confidence: number | null): number | null {
  return confidence === null ? null : Number(confidence.toFixed(3));
}

const hex = (value: string) => Buffer.from(value, "utf8").toString("hex");

export function canonicalPronunciationAttempt(attempt: SignedPronunciationAttempt): string {
  return [
    "pronunciation-attempt-v1",
    attempt.learnerId.toLowerCase(),
    attempt.sessionKind,
    attempt.sessionId.toLowerCase(),
    String(attempt.roundNumber),
    String(attempt.question),
    String(attempt.attemptNumber),
    attempt.status,
    attempt.confidence === null ? "" : attempt.confidence.toFixed(3),
    hex(attempt.provider),
    hex(attempt.modelVersion),
    hex(attempt.reason ?? ""),
    String(attempt.issuedAt),
  ].join("\n");
}

// Request for the expected word of one question (public.pronunciation_expected_word). Separate payload
// with its own version tag, so an attempt signature never unlocks the word and vice versa. Must stay
// byte-for-byte identical to private.pronunciation_word_signature
// (supabase/migrations/20261207000900_spec12_answers_and_rate_limits.sql).
export type SignedPronunciationWordRequest = {
  learnerId: string;
  sessionKind: string;
  sessionId: string;
  roundNumber: number;
  question: number;
  /** Unix epoch milliseconds. */
  issuedAt: number;
};

export function canonicalPronunciationWordRequest(request: SignedPronunciationWordRequest): string {
  return [
    "pronunciation-word-v1",
    request.learnerId.toLowerCase(),
    request.sessionKind,
    request.sessionId.toLowerCase(),
    String(request.roundNumber),
    String(request.question),
    "expected_word",
    String(request.issuedAt),
  ].join("\n");
}
