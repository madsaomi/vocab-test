"""Self-hosted speech recognition for pronunciation checks (SPEC §6).

Receives a short 16 kHz mono 16-bit PCM WAV and the expected English word, runs Vosk offline and returns
the recognized words with per-word confidence. The pass/issue decision lives in the Django adapter, so
thresholds stay configurable there. Audio is processed in memory and never stored or logged.
"""

import hmac
import io
import json
import logging
import math
import os
import re
import wave
from contextlib import asynccontextmanager

import anyio
from fastapi import FastAPI, Header, HTTPException, Request
from vosk import KaldiRecognizer, Model, SetLogLevel

SAMPLE_RATE = 16_000
MAX_SECONDS = 10
MAX_BYTES = 44 + SAMPLE_RATE * 2 * MAX_SECONDS + 1024  # header slack for extra RIFF chunks
MAX_ALTERNATIVES = 10
WORD_PATTERN = re.compile(r"[a-z']+")

MODEL_PATH = os.environ.get("VOSK_MODEL_PATH", "/models/vosk")
TOKEN = os.environ.get("VOSK_SERVICE_TOKEN", "")
MODEL_VERSION = (os.environ.get("VOSK_MODEL_VERSION") or "").strip() or os.path.basename(MODEL_PATH.rstrip("/")) or "vosk"
# Recognition is CPU-bound: run it off the event loop, at most one decode per core.
DECODE_LIMIT = anyio.CapacityLimiter(max(1, int(os.environ.get("VOSK_MAX_PARALLEL", os.cpu_count() or 1))))

logger = logging.getLogger("pronunciation-vosk")
state: dict = {}


@asynccontextmanager
async def lifespan(_: FastAPI):
    if len(TOKEN) < 32:
        raise RuntimeError("VOSK_SERVICE_TOKEN must be at least 32 characters")
    SetLogLevel(-1)
    state["model"] = Model(MODEL_PATH)  # shared by all recognizers; loaded once
    yield
    state.clear()


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)


def authorize(header: str | None) -> None:
    expected = f"Bearer {TOKEN}".encode()
    if not hmac.compare_digest((header or "").encode(), expected):
        raise HTTPException(status_code=401, detail="unauthorized")


def expected_tokens(word: str) -> list[str]:
    cleaned = re.sub(r"\([^)]*\)", " ", word.lower()).replace("’", "'").replace("-", " ")
    return WORD_PATTERN.findall(cleaned)


def read_pcm(body: bytes) -> bytes:
    try:
        with wave.open(io.BytesIO(body), "rb") as audio:
            if (audio.getnchannels(), audio.getsampwidth(), audio.getframerate(), audio.getcomptype()) != (1, 2, SAMPLE_RATE, "NONE"):
                raise HTTPException(status_code=415, detail="unsupported_audio")
            if audio.getnframes() == 0 or audio.getnframes() > SAMPLE_RATE * MAX_SECONDS:
                raise HTTPException(status_code=413 if audio.getnframes() else 400, detail="invalid_duration")
            frames = audio.getnframes()
            pcm = audio.readframes(frames)
            if len(pcm) != frames * 2:  # truncated data chunk
                raise HTTPException(status_code=415, detail="unsupported_audio")
            return pcm
    except (wave.Error, EOFError) as error:
        raise HTTPException(status_code=415, detail="unsupported_audio") from error


def trim_padding(pcm: bytes) -> bytes:
    """Keep 250 ms of trailing digital silence for acoustic context."""
    end = len(pcm.rstrip(b"\x00"))
    if not end:
        return b""
    # A quiet final sample can have a zero high byte. Keep both bytes.
    return pcm[:end + end % 2 + SAMPLE_RATE * 2 // 4]


def decode(model: Model, pcm: bytes) -> list[dict]:
    pcm = trim_padding(pcm)
    if not pcm:
        return []
    recognizer = KaldiRecognizer(model, SAMPLE_RATE)
    recognizer.SetMaxAlternatives(MAX_ALTERNATIVES)
    recognizer.AcceptWaveform(pcm)  # in one piece, so a pause does not split the alternatives
    return probabilities(json.loads(recognizer.FinalResult()).get("alternatives", []))


def probabilities(alternatives: list[dict]) -> list[dict]:
    """Turn log scores into shares of 1, the most likely alternative first."""
    if not alternatives:
        return []
    best = max(item["confidence"] for item in alternatives)
    weights = [math.exp(item["confidence"] - best) for item in alternatives]
    heard = [
        {"words": item["text"].split(), "conf": round(weight / sum(weights), 4)}
        for item, weight in zip(alternatives, weights)
    ]
    return sorted(heard, key=lambda item: -item["conf"])


@app.get("/healthz")
def healthz() -> dict:
    return {"ok": "model" in state}


@app.post("/v1/recognize")
async def recognize(
    request: Request,
    authorization: str | None = Header(default=None),
    x_expected_word: str | None = Header(default=None),
) -> dict:
    authorize(authorization)
    if not x_expected_word or len(x_expected_word) > 120:
        raise HTTPException(status_code=400, detail="invalid_word")
    tokens = expected_tokens(x_expected_word)
    if not tokens:
        raise HTTPException(status_code=400, detail="invalid_word")

    declared = request.headers.get("content-length")
    if declared is not None and (not declared.isdigit() or int(declared) > MAX_BYTES):
        raise HTTPException(status_code=413, detail="audio_too_large")
    body = bytearray()
    async for chunk in request.stream():
        body.extend(chunk)
        if len(body) > MAX_BYTES:
            raise HTTPException(status_code=413, detail="audio_too_large")

    pcm = read_pcm(bytes(body))
    model: Model = state["model"]
    missing = [token for token in tokens if model.vosk_model_find_word(token) < 0]
    alternatives = await anyio.to_thread.run_sync(decode, model, pcm, limiter=DECODE_LIMIT)
    # The likeliest words alone: for benchmark.ps1 and for a web version that predates `alternatives`.
    words = [
        {"word": word, "conf": round(sum(item["conf"] for item in alternatives if word in item["words"]), 4)}
        for word in (alternatives[0]["words"] if alternatives else [])
    ]
    return {
        "expected": tokens,
        "missing_from_model": missing,
        "alternatives": alternatives,
        "words": words,
        "model_version": MODEL_VERSION,
    }
