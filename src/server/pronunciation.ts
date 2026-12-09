import "server-only";
import { createHmac } from "node:crypto";
import { voskPronunciationProvider } from "./vosk-pronunciation";
import {
  canonicalPronunciationAttempt, canonicalPronunciationWordRequest,
  type SignedPronunciationAttempt, type SignedPronunciationWordRequest,
} from "./pronunciation-canonical";

export type PronunciationStatus = "correct" | "issue" | "unavailable";

export type PronunciationOutcome = {
  status: PronunciationStatus;
  confidence: number | null;
  reason: string | null;
  provider: string;
  modelVersion: string;
};

export type PronunciationInput = {
  expectedWord: string;
  audioBytes: Uint8Array;
  mimeType: string;
  hint?: string | null;
};

export interface PronunciationProvider {
  evaluate(input: PronunciationInput): Promise<PronunciationOutcome>;
}

const unconfiguredProvider: PronunciationProvider = {
  async evaluate() {
    return {
      status: "unavailable",
      confidence: null,
      reason: "provider_not_configured",
      provider: "unconfigured",
      modelVersion: "none",
    };
  },
};

const mockProvider: PronunciationProvider = {
  async evaluate(input) {
    if (input.audioBytes.byteLength === 0) {
      return {
        status: "unavailable",
        confidence: null,
        reason: "empty_audio",
        provider: "mock",
        modelVersion: "mock-v1",
      };
    }
    if (input.hint === "issue") {
      return {
        status: "issue",
        confidence: 0.45,
        reason: "pronunciation_issue",
        provider: "mock",
        modelVersion: "mock-v1",
      };
    }
    return {
      status: "correct",
      confidence: 0.92,
      reason: null,
      provider: "mock",
      modelVersion: "mock-v1",
    };
  },
};

// The mock lets the client choose the outcome (mock_hint), so it is refused in production builds and
// the deployment falls back to the unconfigured provider. Note that `next start` runs with
// NODE_ENV=production: use `next dev` to exercise the mock locally.
export function isMockPronunciationProvider(): boolean {
  return process.env.PRONUNCIATION_PROVIDER === "mock" && process.env.NODE_ENV !== "production";
}

export function isPronunciationConfigured(): boolean {
  return isMockPronunciationProvider() || voskPronunciationProvider() !== null;
}

/** The Vosk service accepts only 16 kHz mono PCM WAV, so the recorder must encode WAV for it. */
export function pronunciationNeedsWav(): boolean {
  return !isMockPronunciationProvider() && voskPronunciationProvider() !== null;
}

export function getPronunciationProvider(): PronunciationProvider {
  if (isMockPronunciationProvider()) {
    return mockProvider;
  }
  return voskPronunciationProvider() ?? unconfiguredProvider;
}

/**
 * HMAC-SHA256 (hex) of the attempt with PRONUNCIATION_SIGNING_SECRET, verified by
 * public.record_pronunciation_attempt. Returns null when the secret is not configured; callers must
 * then fail closed instead of recording an unsigned result. Never log or return the secret or signature.
 */
export function signPronunciationAttempt(attempt: SignedPronunciationAttempt): string | null {
  return sign(canonicalPronunciationAttempt(attempt));
}

/**
 * HMAC-SHA256 (hex) of a request for the expected word, verified by public.pronunciation_expected_word
 * (SPEC §12: the student-callable context no longer returns the spelling). Same key and the same
 * fail-closed rule as signPronunciationAttempt. The word it unlocks goes only to the provider.
 */
export function signPronunciationWordRequest(request: SignedPronunciationWordRequest): string | null {
  return sign(canonicalPronunciationWordRequest(request));
}

function sign(payload: string): string | null {
  const secret = process.env.PRONUNCIATION_SIGNING_SECRET ?? "";
  if (secret.length < 32) return null;
  return createHmac("sha256", secret).update(payload, "utf8").digest("hex");
}
