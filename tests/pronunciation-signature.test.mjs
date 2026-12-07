import assert from "node:assert/strict";
import test from "node:test";
import { createHmac } from "node:crypto";
import { execFileSync } from "node:child_process";
import {
  canonicalPronunciationAttempt, canonicalPronunciationWordRequest, normalizeConfidence,
} from "../src/server/pronunciation-canonical.ts";

// The Next.js server (TypeScript) and record_pronunciation_attempt (SQL) must compute the same signature,
// otherwise every 'correct'/'issue' result is rejected. This pins both sides to one format.
const secret = process.env.PRONUNCIATION_SIGNING_SECRET ?? "";

function runSql(sql, vars) {
  const args = ["exec", "-i", "supabase_db_stanford-vocabulary", "psql", "-U", "postgres", "-At",
    "-v", "ON_ERROR_STOP=1"];
  for (const [name, value] of Object.entries(vars)) args.push("-v", `${name}=${value}`);
  return execFileSync("docker", args, { input: sql, encoding: "utf8" }).trim();
}

function sqlSignature(attempt) {
  const vars = {
    learner: attempt.learnerId, kind: attempt.sessionKind, session: attempt.sessionId,
    round: String(attempt.roundNumber), question: String(attempt.question), attempt: String(attempt.attemptNumber),
    status: attempt.status, confidence: attempt.confidence === null ? "" : String(attempt.confidence),
    reason: attempt.reason ?? "", reason_is_null: attempt.reason === null ? "1" : "0",
    provider: attempt.provider, model: attempt.modelVersion, issued: String(attempt.issuedAt),
  };
  const sql = `select private.pronunciation_attempt_signature(
    :'learner'::uuid, :'kind', :'session'::uuid, :'round'::integer, :'question'::integer, :'attempt'::integer,
    :'status', nullif(:'confidence', '')::numeric,
    case when :'reason_is_null' = '1' then null else :'reason' end,
    :'provider', :'model', :'issued'::bigint);`;
  return runSql(sql, vars);
}

const base = {
  learnerId: "00000000-0000-4000-8000-000000000001",
  sessionKind: "check",
  sessionId: "10000000-0000-4000-8000-0000000000aa",
  roundNumber: 0,
  question: 1,
  attemptNumber: 1,
  status: "correct",
  confidence: normalizeConfidence(0.92),
  reason: null,
  provider: "mock",
  modelVersion: "mock-1",
  issuedAt: 1796000000123,
};

const cases = [
  ["plain correct", {}],
  ["issue with Cyrillic, emoji, newline and pipe in text fields", {
    status: "issue", confidence: normalizeConfidence(0.4), reason: "ударение\nне там | 🎤",
    provider: "провайдер|x", modelVersion: "v2\n🚀",
  }],
  ["confidence 0 and an empty reason", { status: "issue", confidence: 0, reason: "" }],
  ["confidence 1, follow-up round, later attempt", {
    sessionKind: "followup", roundNumber: 2, question: 7, attemptNumber: 4, confidence: 1,
  }],
  ["confidence rounded from more decimals", { confidence: normalizeConfidence(0.12349) }],
  ["null confidence", { status: "issue", confidence: null, reason: "low_quality" }],
  ["uppercase UUIDs", {
    learnerId: "ABCDEF00-0000-4000-8000-000000000001", sessionId: "ABCDEF00-0000-4000-8000-0000000000BB",
    sessionKind: "review",
  }],
];

test("pronunciation signatures match between the TypeScript server and the database", () => {
  assert.ok(secret.length >= 32, "PRONUNCIATION_SIGNING_SECRET must be set in .env.local (see README)");
  for (const [name, overrides] of cases) {
    const attempt = { ...base, ...overrides };
    const expected = createHmac("sha256", secret).update(canonicalPronunciationAttempt(attempt), "utf8").digest("hex");
    assert.equal(sqlSignature(attempt), expected,
      `${name}: SQL and TypeScript signatures differ (format drift, or the env key differs from private.app_secrets)`);
  }
});

// SPEC §12: the route obtains the expected word from public.pronunciation_expected_word with a second
// signed payload (pronunciation-word-v1). Needs migration 20261207000900 applied.
function sqlWordSignature(request) {
  return runSql(`select private.pronunciation_word_signature(
    :'learner'::uuid, :'kind', :'session'::uuid, :'round'::integer, :'question'::integer, :'issued'::bigint);`, {
    learner: request.learnerId, kind: request.sessionKind, session: request.sessionId,
    round: String(request.roundNumber), question: String(request.question), issued: String(request.issuedAt),
  });
}

const wordCases = [
  ["check question", {
    learnerId: base.learnerId, sessionKind: "check", sessionId: base.sessionId, roundNumber: 0, question: 1,
    issuedAt: base.issuedAt,
  }],
  ["follow-up round, uppercase UUIDs", {
    learnerId: "ABCDEF00-0000-4000-8000-000000000001", sessionKind: "followup",
    sessionId: "ABCDEF00-0000-4000-8000-0000000000BB", roundNumber: 3, question: 12, issuedAt: 1796000000999,
  }],
];

test("expected-word request signatures match between the TypeScript server and the database", () => {
  assert.ok(secret.length >= 32, "PRONUNCIATION_SIGNING_SECRET must be set in .env.local (see README)");
  for (const [name, request] of wordCases) {
    const expected = createHmac("sha256", secret).update(canonicalPronunciationWordRequest(request), "utf8").digest("hex");
    assert.equal(sqlWordSignature(request), expected,
      `${name}: SQL and TypeScript word signatures differ (format drift, or the env key differs from private.app_secrets)`);
    const attemptPayload = canonicalPronunciationAttempt({ ...base, ...request });
    assert.notEqual(canonicalPronunciationWordRequest(request), attemptPayload, `${name}: payloads must differ`);
  }
});
