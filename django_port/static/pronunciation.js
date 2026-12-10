/* Pronunciation recording and submission step (port of pronunciation-step.tsx + pronunciation-wav.ts). */
(function () {
  "use strict";

  var WAV_SAMPLE_RATE = 16000;
  var MAX_RECORDING_MS = 10000;
  var MIC_GRACE_MS = 1000;

  function generateUuid() {
    if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
      return crypto.randomUUID();
    }
    var bytes = new Uint8Array(16);
    if (typeof crypto !== "undefined" && typeof crypto.getRandomValues === "function") {
      crypto.getRandomValues(bytes);
    } else {
      for (var i = 0; i < 16; i += 1) {
        bytes[i] = Math.floor(Math.random() * 256);
      }
    }
    bytes[6] = (bytes[6] & 0x0f) | 0x40;
    bytes[8] = (bytes[8] & 0x3f) | 0x80;
    var hex = [];
    for (var j = 0; j < 16; j += 1) {
      hex.push((bytes[j] + 0x100).toString(16).slice(1));
    }
    return (
      hex.slice(0, 4).join("") + "-" +
      hex.slice(4, 6).join("") + "-" +
      hex.slice(6, 8).join("") + "-" +
      hex.slice(8, 10).join("") + "-" +
      hex.slice(10, 16).join("")
    );
  }

  function getCsrfToken() {
    var match = document.cookie.match(/(?:^|;\s*)csrftoken=([^;]+)/);
    if (match) {
      try {
        return decodeURIComponent(match[1]);
      } catch (_err) {
        return match[1];
      }
    }
    var input = document.querySelector('input[name="csrfmiddlewaretoken"]');
    return input ? input.value : "";
  }

  function getMicPermissionState() {
    if (!window.__svMicPermission) {
      window.__svMicPermission = { pendingCount: 0, graceUntilMs: 0 };
    }
    return window.__svMicPermission;
  }

  function beginMicPermissionRequest() {
    getMicPermissionState().pendingCount += 1;
  }

  function endMicPermissionRequest(graceMs) {
    var state = getMicPermissionState();
    state.pendingCount = Math.max(0, state.pendingCount - 1);
    var ms = typeof graceMs === "number" ? graceMs : MIC_GRACE_MS;
    if (state.pendingCount === 0 && ms > 0) {
      state.graceUntilMs = Math.max(state.graceUntilMs, Date.now() + ms);
    }
  }

  function isSafeHttpsUrl(value) {
    return typeof value === "string" && value.indexOf("https://") === 0;
  }

  function retryNotice(attemptsUsed, maxAttempts) {
    return "Попробуйте произнести слово ещё раз (попытка " + attemptsUsed + " из " + maxAttempts + ").";
  }

  /** Encode recorded audio into 16 kHz mono 16-bit PCM WAV (capped at 10 s) for Vosk. */
  async function pronunciationWav(recording) {
    var OfflineCtx = window.OfflineAudioContext || window.webkitOfflineAudioContext;
    if (!OfflineCtx) {
      throw new Error("OfflineAudioContext unsupported");
    }
    var decodeCtx = new OfflineCtx(1, 1, WAV_SAMPLE_RATE);
    var rawBuffer = await recording.arrayBuffer();
    var decoded = await decodeCtx.decodeAudioData(rawBuffer);
    var audio = decoded;

    if (decoded.sampleRate !== WAV_SAMPLE_RATE) {
      var targetLength = Math.max(
        1,
        Math.min(WAV_SAMPLE_RATE * 10, Math.ceil(decoded.duration * WAV_SAMPLE_RATE)),
      );
      var renderCtx = new OfflineCtx(1, targetLength, WAV_SAMPLE_RATE);
      var source = renderCtx.createBufferSource();
      source.buffer = decoded;
      source.connect(renderCtx.destination);
      source.start(0);
      audio = await renderCtx.startRendering();
    }

    var channels = [];
    for (var ch = 0; ch < audio.numberOfChannels; ch += 1) {
      channels.push(audio.getChannelData(ch));
    }
    var sampleCount = Math.min(audio.length, WAV_SAMPLE_RATE * 10);
    if (sampleCount === 0 || channels.length === 0) {
      throw new Error("Empty audio");
    }

    var dataBytes = sampleCount * 2;
    var wave = new DataView(new ArrayBuffer(44 + dataBytes));

    wave.setUint32(0, 0x52494646); // RIFF
    wave.setUint32(4, 36 + dataBytes, true);
    wave.setUint32(8, 0x57415645); // WAVE
    wave.setUint32(12, 0x666d7420); // fmt
    wave.setUint32(16, 16, true);
    wave.setUint16(20, 1, true); // PCM
    wave.setUint16(22, 1, true); // Mono
    wave.setUint32(24, WAV_SAMPLE_RATE, true);
    wave.setUint32(28, WAV_SAMPLE_RATE * 2, true);
    wave.setUint16(32, 2, true);
    wave.setUint16(34, 16, true);
    wave.setUint32(36, 0x64617461); // data
    wave.setUint32(40, dataBytes, true);

    for (var index = 0; index < sampleCount; index += 1) {
      var sum = 0;
      for (var c = 0; c < channels.length; c += 1) {
        sum += channels[c][index];
      }
      var sample = Math.min(1, Math.max(-1, sum / channels.length));
      wave.setInt16(44 + index * 2, sample * (sample < 0 ? 32768 : 32767), true);
    }

    return new Blob([wave.buffer], { type: "audio/wav" });
  }

  function initPronunciationStep() {
    var root = document.querySelector("[data-pronunciation-step]");
    if (!root) return;

    var endpoint = root.getAttribute("data-endpoint") || "/api/sessions/pronunciation";
    var useWav = root.getAttribute("data-use-wav") === "1" || root.getAttribute("data-use-wav") === "true";
    var attemptsUsed = parseInt(root.getAttribute("data-attempts-used") || "0", 10);
    if (!Number.isInteger(attemptsUsed) || attemptsUsed < 0) attemptsUsed = 0;
    var maxAttempts = parseInt(root.getAttribute("data-max-attempts") || "4", 10);
    if (!Number.isInteger(maxAttempts) || maxAttempts < 1) maxAttempts = 4;
    var issueRecorded = root.getAttribute("data-issue-recorded") === "1" || root.getAttribute("data-issue-recorded") === "true";

    var fieldInputs = root.querySelectorAll("input[data-pronunciation-field]");
    var statusEl = root.querySelector("[data-pronunciation-status]");
    var audioWrapEl = root.querySelector("[data-pronunciation-audio-wrap]");
    var audioEl = root.querySelector("[data-pronunciation-audio]");
    var attemptsEl = root.querySelector("[data-pronunciation-attempts]");
    var recordBtn = root.querySelector("[data-pronunciation-record]");
    var recordLabelEl = root.querySelector("[data-pronunciation-record-label]");
    var iconMicEl = root.querySelector("[data-pronunciation-icon-mic]");
    var iconStopEl = root.querySelector("[data-pronunciation-icon-stop]");
    var retryBtn = root.querySelector("[data-pronunciation-retry]");
    var fallbackBtn = root.querySelector("[data-pronunciation-fallback]");

    if (!recordBtn || !statusEl) return;

    var recorder = null;
    var stream = null;
    var chunks = [];
    var permissionPending = false;
    var recordingTimer = null;
    var active = true;

    var recording = false;
    var submitting = false;
    var finalized = false;
    var pendingRetry = null;
    var referenceAudio = audioEl && isSafeHttpsUrl(audioEl.getAttribute("src")) ? audioEl.getAttribute("src") : null;

    function setStatus(message, tone) {
      statusEl.textContent = message;
      if (tone) {
        statusEl.setAttribute("data-tone", tone);
      } else {
        statusEl.removeAttribute("data-tone");
      }
    }

    function stopTracks(mediaStream) {
      if (!mediaStream) return;
      var tracks = mediaStream.getTracks();
      for (var i = 0; i < tracks.length; i += 1) {
        try {
          tracks[i].stop();
        } catch (_err) {
          // Ignore track stop errors.
        }
      }
    }

    function setHidden(el, isHidden) {
      if (!el) return;
      if (isHidden) {
        el.setAttribute("hidden", "");
      } else {
        el.removeAttribute("hidden");
      }
    }

    function syncUi() {
      root.setAttribute("aria-busy", submitting ? "true" : "false");

      if (recording) {
        recordBtn.setAttribute("data-recording", "1");
        recordBtn.setAttribute("aria-pressed", "true");
        recordBtn.disabled = false;
        if (recordLabelEl) recordLabelEl.textContent = "Остановить и проверить";
        setHidden(iconMicEl, true);
        setHidden(iconStopEl, false);
      } else {
        recordBtn.removeAttribute("data-recording");
        recordBtn.setAttribute("aria-pressed", "false");
        recordBtn.disabled = submitting || finalized || attemptsUsed >= maxAttempts;
        if (recordLabelEl) {
          recordLabelEl.textContent = finalized
            ? "Переходим к результату…"
            : submitting
              ? "Проверяем произношение…"
              : (attemptsUsed > 0 ? "Повторить запись" : "Записать произношение");
        }
        setHidden(iconMicEl, false);
        setHidden(iconStopEl, true);
      }

      if (retryBtn) {
        setHidden(retryBtn, !(pendingRetry && !recording));
        retryBtn.disabled = submitting || finalized;
      }

      if (fallbackBtn) {
        fallbackBtn.disabled = recording || submitting || finalized;
        fallbackBtn.textContent = issueRecorded
          ? "Продолжить"
          : "Продолжить без оценки произношения";
      }

      if (attemptsEl) {
        if (attemptsUsed > 0) {
          attemptsEl.textContent = "Попытка " + attemptsUsed + " из " + maxAttempts;
          setHidden(attemptsEl, false);
        } else {
          attemptsEl.textContent = "";
          setHidden(attemptsEl, true);
        }
      }

      if (audioWrapEl && audioEl) {
        if (attemptsUsed > 0 && isSafeHttpsUrl(referenceAudio)) {
          if (audioEl.getAttribute("src") !== referenceAudio) {
            audioEl.setAttribute("src", referenceAudio);
          }
          setHidden(audioWrapEl, false);
        } else {
          setHidden(audioWrapEl, true);
        }
      }
    }

    async function submitAttempt(audioBlob, attemptKey) {
      var key = attemptKey || generateUuid();
      submitting = true;
      setStatus("Проверяем произношение…", "info");
      syncUi();

      try {
        var form = new FormData();
        for (var i = 0; i < fieldInputs.length; i += 1) {
          form.append(fieldInputs[i].name, fieldInputs[i].value);
        }
        form.append("attempt_key", key);

        if (audioBlob) {
          var payloadAudio = audioBlob;
          if (useWav) {
            try {
              payloadAudio = await pronunciationWav(audioBlob);
            } catch (_wavErr) {
              payloadAudio = null;
            }
            if (!active) return;
            if (!payloadAudio) {
              // Too short or undecodable on this device: let the learner record again or move on.
              pendingRetry = null;
              setStatus(
                "Запись не получилось обработать. Запишите слово ещё раз, чуть дольше, или продолжите без оценки произношения.",
                "near",
              );
              return;
            }
          }
          form.append("audio", payloadAudio, useWav ? "recording.wav" : "recording.webm");
        }

        var headers = {};
        var csrfToken = getCsrfToken();
        if (csrfToken) {
          headers["X-CSRFToken"] = csrfToken;
        }

        var response = await window.fetch(endpoint, {
          method: "POST",
          body: form,
          headers: headers,
          credentials: "same-origin",
        });

        if (!active) return;

        if (response.status === 429) {
          if (audioBlob) pendingRetry = { blob: audioBlob, attemptKey: key };
          setStatus(
            "Слишком много попыток подряд. Подождите минуту и попробуйте снова или продолжите без оценки произношения.",
            "bad",
          );
          return;
        }
        if (response.status === 401) {
          pendingRetry = null;
          setStatus("Сессия истекла. Обновите страницу и войдите снова.", "bad");
          return;
        }
        if (response.status === 413) {
          pendingRetry = null;
          setStatus(
            "Запись получилась слишком длинной. Запишите слово короче или продолжите без оценки произношения.",
            "near",
          );
          return;
        }
        if (response.status === 503) {
          if (audioBlob) pendingRetry = { blob: audioBlob, attemptKey: key };
          setStatus(
            "Сервис оценки произношения временно недоступен. Повторите отправку или продолжите без оценки произношения.",
            "near",
          );
          return;
        }
        if (!response.ok) {
          if (audioBlob) pendingRetry = { blob: audioBlob, attemptKey: key };
          setStatus(
            "Не удалось оценить произношение. Повторите отправку или продолжите без оценки произношения.",
            "near",
          );
          return;
        }

        var result = await response.json();
        if (!active) return;

        pendingRetry = null;
        if (typeof result.attempts_used === "number") {
          attemptsUsed = result.attempts_used;
        }
        if (typeof result.max_attempts === "number" && result.max_attempts > 0) {
          maxAttempts = result.max_attempts;
        }
        if (attemptsUsed > 0 && isSafeHttpsUrl(result.reference_audio)) {
          referenceAudio = result.reference_audio;
        }

        if (result.finalized) {
          finalized = true;
          setStatus(
            result.final_status === "correct"
              ? "Произношение засчитано. Переходим к результату…"
              : "Попытка сохранена. Переходим к результату…",
            result.final_status === "correct" ? "ok" : "info",
          );
          syncUi();
          // Server already finalized the question; reload GET page to display feedback (like Next.js router.refresh).
          window.location.assign(window.location.pathname);
        } else {
          issueRecorded = true;
          setStatus(retryNotice(attemptsUsed, maxAttempts), "near");
        }
      } catch (_err) {
        if (!active) return;
        if (audioBlob) pendingRetry = { blob: audioBlob, attemptKey: key };
        setStatus(
          "Ошибка сети при проверке произношения. Повторите отправку или продолжите без оценки.",
          "bad",
        );
      } finally {
        if (active) {
          submitting = false;
          syncUi();
        }
      }
    }

    function stopRecording() {
      if (recorder && recorder.state !== "inactive") {
        try {
          recorder.stop();
          return;
        } catch (_err) {
          // Falls through to the reset below.
        }
      }
      window.clearTimeout(recordingTimer);
      recordingTimer = null;
      stopTracks(stream);
      stream = null;
      recorder = null;
      recording = false;
      syncUi();
    }

    async function startRecording() {
      if (permissionPending || submitting || finalized || attemptsUsed >= maxAttempts) return;
      pendingRetry = null;

      if (
        typeof navigator === "undefined" ||
        !navigator.mediaDevices ||
        typeof navigator.mediaDevices.getUserMedia !== "function" ||
        typeof window.MediaRecorder === "undefined"
      ) {
        setStatus(
          "Запись звука не поддерживается в этом браузере. Вы можете продолжить без оценки произношения.",
          "bad",
        );
        syncUi();
        return;
      }

      setStatus("Запрашиваем доступ к микрофону…", "info");
      syncUi();

      var mediaStream = null;
      try {
        permissionPending = true;
        beginMicPermissionRequest();
        try {
          mediaStream = await navigator.mediaDevices.getUserMedia({ audio: true });
        } finally {
          if (permissionPending) {
            permissionPending = false;
            endMicPermissionRequest(MIC_GRACE_MS);
          }
        }

        if (!active) {
          stopTracks(mediaStream);
          return;
        }

        stream = mediaStream;
        chunks = [];
        var mediaRecorder = new window.MediaRecorder(mediaStream);
        recorder = mediaRecorder;

        mediaRecorder.ondataavailable = function (event) {
          if (event.data && event.data.size > 0) {
            chunks.push(event.data);
          }
        };

        mediaRecorder.onerror = function () {
          window.clearTimeout(recordingTimer);
          recordingTimer = null;
          stopTracks(mediaStream);
          stream = null;
          recorder = null;
          chunks = [];
          recording = false;
          setStatus(
            "Запись прервалась. Попробуйте ещё раз или продолжите без оценки произношения.",
            "near",
          );
          syncUi();
        };

        mediaRecorder.onstop = function () {
          window.clearTimeout(recordingTimer);
          recordingTimer = null;
          stopTracks(mediaStream);
          stream = null;
          recorder = null;
          recording = false;
          var recordedBlob = new Blob(chunks, { type: mediaRecorder.mimeType || "audio/webm" });
          chunks = [];
          syncUi();
          void submitAttempt(recordedBlob, generateUuid());
        };

        mediaRecorder.start();
        if (useWav) {
          recordingTimer = window.setTimeout(stopRecording, MAX_RECORDING_MS);
        }
        recording = true;
        setStatus("Идёт запись… Произнесите слово и нажмите «Остановить и проверить».", "recording");
        syncUi();
      } catch (_err) {
        stopTracks(stream);
        stream = null;
        recorder = null;
        recording = false;
        setStatus(
          "Микрофон недоступен или доступ запрещён. Проверьте разрешение в браузере или продолжите без оценки произношения.",
          "bad",
        );
        syncUi();
      }
    }

    recordBtn.addEventListener("click", function () {
      if (recording) {
        stopRecording();
      } else {
        void startRecording();
      }
    });

    if (retryBtn) {
      retryBtn.addEventListener("click", function () {
        if (pendingRetry && !recording && !submitting && !finalized) {
          void submitAttempt(pendingRetry.blob, pendingRetry.attemptKey);
        }
      });
    }

    window.addEventListener("pagehide", function () {
      active = false;
      pendingRetry = null;
      window.clearTimeout(recordingTimer);
      recordingTimer = null;
      if (permissionPending) {
        permissionPending = false;
        endMicPermissionRequest(0);
      }
      if (recorder && recorder.state !== "inactive") {
        recorder.onstop = null;
        try {
          recorder.stop();
        } catch (_err) {
          // Ignore stop failure during unload.
        }
      }
      stopTracks(stream);
      stream = null;
      recorder = null;
      chunks = [];
    });

    syncUi();
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", initPronunciationStep);
  } else {
    initPronunciationStep();
  }
})();
