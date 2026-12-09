import assert from "node:assert/strict";
import test from "node:test";

const provider = process.env.PRONUNCIATION_PROVIDER ?? "";
const voskUrl = process.env.VOSK_SERVICE_URL?.trim() ?? "";
const voskToken = process.env.VOSK_SERVICE_TOKEN ?? "";

function buildSilenceWav(durationSeconds = 0.5, sampleRate = 16_000) {
  const numSamples = Math.floor(durationSeconds * sampleRate);
  const dataBytes = numSamples * 2;
  const buf = Buffer.alloc(44 + dataBytes);
  buf.write("RIFF", 0);
  buf.writeUInt32LE(36 + dataBytes, 4);
  buf.write("WAVE", 8);
  buf.write("fmt ", 12);
  buf.writeUInt32LE(16, 16); // PCM chunk size
  buf.writeUInt16LE(1, 20); // PCM format
  buf.writeUInt16LE(1, 22); // mono
  buf.writeUInt32LE(sampleRate, 24);
  buf.writeUInt32LE(sampleRate * 2, 28); // byte rate
  buf.writeUInt16LE(2, 32); // block align
  buf.writeUInt16LE(16, 34); // bits per sample
  buf.write("data", 36);
  buf.writeUInt32LE(dataBytes, 40);
  return buf;
}

test("Vosk pronunciation service health, auth, audio validation, and OOV detection", async (t) => {
  if (provider !== "vosk" || !voskUrl || voskToken.length < 32) {
    t.skip("Vosk service is not configured in local env");
    return;
  }

  const health = await fetch(new URL("/healthz", voskUrl));
  assert.equal(health.status, 200);
  assert.deepEqual(await health.json(), { ok: true });

  const recognizeUrl = new URL("/v1/recognize", voskUrl);
  const wav = buildSilenceWav(0.5);

  const noAuth = await fetch(recognizeUrl, {
    method: "POST",
    headers: { "Content-Type": "audio/wav", "X-Expected-Word": "apple" },
    body: wav,
  });
  assert.equal(noAuth.status, 401);

  const badAudio = await fetch(recognizeUrl, {
    method: "POST",
    headers: {
      Authorization: `Bearer ${voskToken}`,
      "Content-Type": "audio/wav",
      "X-Expected-Word": "apple",
    },
    body: Buffer.from("not-a-wav"),
  });
  assert.equal(badAudio.status, 415);

  const silenceRes = await fetch(recognizeUrl, {
    method: "POST",
    headers: {
      Authorization: `Bearer ${voskToken}`,
      "Content-Type": "audio/wav",
      "X-Expected-Word": "apple",
    },
    body: wav,
  });
  assert.equal(silenceRes.status, 200);
  const silenceBody = await silenceRes.json();
  assert.deepEqual(silenceBody.expected, ["apple"]);
  assert.deepEqual(silenceBody.missing_from_model, []);
  assert.deepEqual(silenceBody.words, []);
  assert.ok(typeof silenceBody.model_version === "string" && silenceBody.model_version.length > 0);

  const oovRes = await fetch(recognizeUrl, {
    method: "POST",
    headers: {
      Authorization: `Bearer ${voskToken}`,
      "Content-Type": "audio/wav",
      "X-Expected-Word": "xyzzyquuxnotaword",
    },
    body: wav,
  });
  assert.equal(oovRes.status, 200);
  const oovBody = await oovRes.json();
  assert.deepEqual(oovBody.missing_from_model, ["xyzzyquuxnotaword"]);
});
