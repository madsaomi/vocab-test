import assert from "node:assert/strict";
import test from "node:test";
import {
  DEFAULT_MIN_CONFIDENCE, decidePronunciation, expectedWords, minConfidenceFrom,
} from "../src/server/pronunciation-decision.ts";

const heard = (...pairs) => ({ missingFromModel: [], words: pairs.map(([word, conf]) => ({ word, conf })) });

test("expectedWords strips notes, hyphens and curly apostrophes", () => {
  assert.deepEqual(expectedWords("(to) look after"), ["look", "after"]);
  assert.deepEqual(expectedWords("Well-known"), ["well", "known"]);
  assert.deepEqual(expectedWords("don’t"), ["don't"]);
  assert.deepEqual(expectedWords("  "), []);
});

test("a confidently recognized word is correct", () => {
  assert.deepEqual(decidePronunciation("apple", heard(["apple", 0.93])),
    { status: "correct", confidence: 0.93, reason: null });
});

test("extra words around the target are allowed", () => {
  assert.equal(decidePronunciation("apple", heard(["an", 0.8], ["apple", 0.9])).status, "correct");
});

test("phrases must match in order; the weakest word sets the confidence", () => {
  assert.deepEqual(decidePronunciation("look after", heard(["look", 0.95], ["after", 0.7])),
    { status: "correct", confidence: 0.7, reason: null });
  assert.equal(decidePronunciation("look after", heard(["after", 0.95], ["look", 0.95])).reason, "different_word");
});

test("low confidence is an issue, not a pass", () => {
  assert.deepEqual(decidePronunciation("ship", heard(["ship", 0.41])),
    { status: "issue", confidence: 0.41, reason: "low_confidence" });
});

test("a different word is an issue", () => {
  assert.deepEqual(decidePronunciation("ship", heard(["sheep", 0.9])),
    { status: "issue", confidence: null, reason: "different_word" });
});

test("silence is a retryable issue", () => {
  assert.deepEqual(decidePronunciation("ship", heard()), { status: "issue", confidence: null, reason: "no_speech" });
});

test("out-of-vocabulary and invalid entries are unavailable, never held against the learner", () => {
  assert.deepEqual(decidePronunciation("quokka", { missingFromModel: ["quokka"], words: [] }),
    { status: "unavailable", confidence: null, reason: "word_not_in_model" });
  assert.equal(decidePronunciation("(…)", heard(["a", 1])).reason, "invalid_word");
});

test("confidence is clamped to 0..1 and rounded to 3 decimals", () => {
  assert.equal(decidePronunciation("ship", heard(["ship", 1.7])).confidence, 1);
  assert.equal(decidePronunciation("ship", heard(["ship", 0.87654])).confidence, 0.877);
});

test("the threshold is configurable and validated", () => {
  assert.equal(minConfidenceFrom(undefined), DEFAULT_MIN_CONFIDENCE);
  assert.equal(minConfidenceFrom("0.75"), 0.75);
  for (const bad of ["", "abc", "0", "-1", "1.5"]) assert.equal(minConfidenceFrom(bad), DEFAULT_MIN_CONFIDENCE);
  assert.equal(decidePronunciation("ship", heard(["ship", 0.7]), 0.75).status, "issue");
  assert.equal(decidePronunciation("ship", heard(["ship", 0.5996])).status, "issue");
});
