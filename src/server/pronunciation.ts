import "server-only";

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

export function isPronunciationConfigured(): boolean {
  return process.env.PRONUNCIATION_PROVIDER === "mock";
}

export function getPronunciationProvider(): PronunciationProvider {
  if (process.env.PRONUNCIATION_PROVIDER === "mock") {
    return mockProvider;
  }
  return unconfiguredProvider;
}
