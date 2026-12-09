// Pure decision rules for recognition-based pronunciation checks (SPEC §6). No server-only imports, so
// tests can load this file directly with Node's TypeScript support.

export type RecognizedWord = { word: string; conf: number };

export type RecognitionResult = {
  /** Words of the expected entry that the speech model cannot recognize at all. */
  missingFromModel: string[];
  words: RecognizedWord[];
};

export type PronunciationDecision = {
  status: "correct" | "issue" | "unavailable";
  confidence: number | null;
  reason: string | null;
};

export const DEFAULT_MIN_CONFIDENCE = 0.6;

/** Lowercase words of a dictionary entry: "(to) look after" -> ["look", "after"], "well-known" -> ["well", "known"]. */
export function expectedWords(entry: string): string[] {
  return entry.toLowerCase()
    .replace(/\([^)]*\)/g, " ")
    .replaceAll("’", "'")
    .replaceAll("-", " ")
    .match(/[a-z']+/g) ?? [];
}

/** Reads PRONUNCIATION_MIN_CONFIDENCE; out-of-range or malformed values fall back to the default. */
export function minConfidenceFrom(value: string | undefined): number {
  const parsed = value === undefined || value.trim() === "" ? Number.NaN : Number(value);
  return Number.isFinite(parsed) && parsed > 0 && parsed <= 1 ? parsed : DEFAULT_MIN_CONFIDENCE;
}

/**
 * The expected words must appear in order as a contiguous run of the recognized words ("an apple" passes
 * for "apple"). The run's weakest word sets the confidence.
 * - the entry is outside the model's vocabulary -> unavailable (technical: it
 *   cannot be judged, so it must not count against the learner);
 * - nothing recognized -> issue "no_speech" (retry; the step closes as an issue only if it persists);
 * - the expected words were heard with enough confidence -> correct;
 * - something else was heard, or the expected words only with low confidence -> issue (retry with the
 *   reference audio).
 */
export function decidePronunciation(
  entry: string,
  result: RecognitionResult,
  minConfidence = DEFAULT_MIN_CONFIDENCE,
): PronunciationDecision {
  const expected = expectedWords(entry);
  if (expected.length === 0) return { status: "unavailable", confidence: null, reason: "invalid_word" };
  if (result.missingFromModel.length > 0) {
    return { status: "unavailable", confidence: null, reason: "word_not_in_model" };
  }

  const heard = result.words
    .filter((item) => typeof item.word === "string" && Number.isFinite(item.conf))
    .map((item) => ({ word: item.word.toLowerCase(), conf: Math.min(1, Math.max(0, item.conf)) }));
  // Silence is usually a short or early recording: give the retries instead of closing the step.
  if (heard.length === 0) return { status: "issue", confidence: null, reason: "no_speech" };

  let best: number | null = null;
  for (let start = 0; start + expected.length <= heard.length; start += 1) {
    const run = heard.slice(start, start + expected.length);
    if (run.every((item, index) => item.word === expected[index])) {
      const confidence = Math.min(...run.map((item) => item.conf));
      best = best === null ? confidence : Math.max(best, confidence);
    }
  }

  if (best === null) return { status: "issue", confidence: null, reason: "different_word" };
  // Compare the raw value: rounding first would let 0.5996 pass a 0.6 threshold.
  const confidence = Math.round(best * 1000) / 1000;
  return best >= minConfidence
    ? { status: "correct", confidence, reason: null }
    : { status: "issue", confidence, reason: "low_confidence" };
}
