import "server-only";
import type { PronunciationOutcome, PronunciationProvider } from "./pronunciation";
import { decidePronunciation, expectedWords, minConfidenceFrom, type RecognizedWord } from "./pronunciation-decision";

// 16 kHz mono 16-bit PCM, at most 10 seconds (matches pronunciation-wav.ts and the service).
const MAX_WAV_BYTES = 44 + 16_000 * 2 * 10;

type ServiceResponse = {
  missing_from_model?: unknown;
  words?: unknown;
  model_version?: unknown;
};

function unavailable(reason: string, modelVersion = "unknown"): PronunciationOutcome {
  return { status: "unavailable", confidence: null, reason, provider: "vosk", modelVersion };
}

function serviceConfig() {
  const url = process.env.VOSK_SERVICE_URL?.trim();
  const token = process.env.VOSK_SERVICE_TOKEN ?? "";
  if (process.env.PRONUNCIATION_PROVIDER !== "vosk" || !url || token.length < 32) return null;
  let endpoint: URL;
  try {
    endpoint = new URL("/v1/recognize", url);
  } catch {
    return null;
  }
  if (endpoint.protocol !== "https:" && endpoint.protocol !== "http:") return null;
  return { endpoint, token };
}

/** Self-hosted Vosk recognizer (services/pronunciation-vosk). Null when it is not configured. */
export function voskPronunciationProvider(): PronunciationProvider | null {
  const config = serviceConfig();
  if (!config) return null;
  const minConfidence = minConfidenceFrom(process.env.PRONUNCIATION_MIN_CONFIDENCE);

  return {
    async evaluate({ expectedWord, audioBytes, mimeType }) {
      // A header-only WAV is an empty recording (tapped and released at once): let the learner retry.
      if (mimeType === "audio/wav" && audioBytes.length === 44) {
        return { status: "issue", confidence: null, reason: "no_speech", provider: "vosk", modelVersion: "precheck" };
      }
      if (mimeType !== "audio/wav" || audioBytes.length < 44 || audioBytes.length > MAX_WAV_BYTES) {
        return unavailable("unsupported_audio");
      }
      // HTTP headers carry only Latin-1, so send the normalized ASCII words ("don’t" -> "don't").
      const headerWord = expectedWords(expectedWord).join(" ");
      if (!headerWord || headerWord.length > 120) return unavailable("invalid_word");

      let body: ServiceResponse;
      try {
        const response = await fetch(config.endpoint, {
          method: "POST",
          redirect: "error",
          signal: AbortSignal.timeout(8_000),
          headers: {
            Authorization: `Bearer ${config.token}`,
            "Content-Type": "audio/wav",
            "X-Expected-Word": headerWord,
          },
          body: Uint8Array.from(audioBytes),
        });
        if (response.status === 415 || response.status === 413) return unavailable("unsupported_audio");
        if (!response.ok) return unavailable("provider_error");
        body = await response.json() as ServiceResponse;
      } catch {
        return unavailable("provider_error");
      }

      const reported = typeof body.model_version === "string" ? body.model_version.trim().slice(0, 80) : "";
      const modelVersion = reported || "unknown";
      if (!Array.isArray(body.words) || !Array.isArray(body.missing_from_model)) {
        return unavailable("invalid_provider_result", modelVersion);
      }
      const words: RecognizedWord[] = body.words.flatMap((item: unknown) => {
        if (typeof item !== "object" || item === null) return [];
        const { word, conf } = item as { word?: unknown; conf?: unknown };
        return typeof word === "string" && typeof conf === "number" ? [{ word, conf }] : [];
      });
      const missingFromModel = body.missing_from_model.filter((item): item is string => typeof item === "string");

      const decision = decidePronunciation(expectedWord, { missingFromModel, words }, minConfidence);
      return { ...decision, provider: "vosk", modelVersion };
    },
  };
}
