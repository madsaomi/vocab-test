/* Focus telemetry client (port of focus-tracker.tsx -> POST /api/sessions/events with CSRF). */
(function () {
  "use strict";

  var SESSION_KINDS = { check: true, followup: true, review: true };
  var PHASES = { question: true, pronunciation: true, correction_question: true, feedback: true };
  var UUID_RE = /^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i;
  var ACTIVE_TICK_MS = 15000;
  var MIN_ACTIVE_MS = 1000;
  var MAX_DURATION_MS = 86400000;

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

  function isMicPermissionPending() {
    var state = window.__svMicPermission;
    if (!state) return false;
    return state.pendingCount > 0 || Date.now() < state.graceUntilMs;
  }

  function initFocusTracker() {
    var el = document.querySelector("[data-focus-tracker]");
    if (!el) return;

    var endpoint = el.getAttribute("data-focus-endpoint") || "/api/sessions/events";
    var sessionKind = el.getAttribute("data-focus-kind") || "";
    var sessionId = el.getAttribute("data-focus-session") || "";
    var roundNumber = parseInt(el.getAttribute("data-focus-round") || "0", 10);
    var question = parseInt(el.getAttribute("data-focus-question") || "", 10);
    var phase = el.getAttribute("data-focus-phase") || "";

    if (
      !SESSION_KINDS[sessionKind] ||
      !UUID_RE.test(sessionId) ||
      !Number.isInteger(roundNumber) || roundNumber < 0 ||
      !Number.isInteger(question) || question < 0 ||
      !PHASES[phase]
    ) {
      return;
    }

    var away = null;
    var activeStartMs = null;
    var pageHiddenSent = false;

    function now() {
      return Date.now();
    }

    function makePayload(signal, startedMs, endedMs, clientEventId) {
      var safeEnded = Math.max(startedMs, endedMs);
      return {
        session_kind: sessionKind,
        session_id: sessionId,
        round_number: roundNumber,
        question: question,
        phase: phase,
        signal: signal,
        started_at: new Date(startedMs).toISOString(),
        ended_at: new Date(safeEnded).toISOString(),
        duration_ms: Math.min(MAX_DURATION_MS, Math.max(0, Math.round(safeEnded - startedMs))),
        client_event_id: clientEventId,
      };
    }

    function sendEvent(payload, keepalive) {
      var token = getCsrfToken();
      var headers = { "Content-Type": "application/json" };
      if (token) {
        headers["X-CSRFToken"] = token;
      }
      // Always use fetch with X-CSRFToken (navigator.sendBeacon cannot attach CSRF headers);
      // keepalive lets pagehide events finish during navigation/unload.
      try {
        window.fetch(endpoint, {
          method: "POST",
          headers: headers,
          body: JSON.stringify(payload),
          credentials: "same-origin",
          keepalive: Boolean(keepalive),
        }).catch(function () {});
      } catch (_err) {
        // Ignore network/abort errors cleanly.
      }
    }

    function isFocusedAndVisible() {
      return !document.hidden && (typeof document.hasFocus !== "function" || document.hasFocus());
    }

    function flushActive(keepalive) {
      if (activeStartMs === null) return;
      var startedMs = activeStartMs;
      var endedMs = now();
      activeStartMs = isFocusedAndVisible() && !keepalive ? endedMs : null;
      if (endedMs - startedMs >= MIN_ACTIVE_MS) {
        sendEvent(makePayload("active_tick", startedMs, endedMs, generateUuid()), keepalive);
      }
    }

    function startAway(signal) {
      // The microphone prompt takes focus: that blur is not an absence (SPEC §8), but the
      // time is not active either. Leaving the tab while the prompt is open still counts.
      if (away === null && signal === "window_blur" && isMicPermissionPending()) {
        flushActive(false);
        return;
      }
      flushActive(false);
      if (away === null) {
        away = { signal: signal, startedMs: now(), eventId: generateUuid() };
      } else if (signal === "visibility_hidden" && away.signal === "window_blur") {
        // Merge duplicate blur + visibilitychange into one episode preferring visibility_hidden.
        away.signal = "visibility_hidden";
      }
    }

    function endAway(keepalive) {
      if (away) {
        var episode = away;
        away = null;
        sendEvent(makePayload(episode.signal, episode.startedMs, now(), episode.eventId), keepalive);
      }
      if (!keepalive && isFocusedAndVisible() && activeStartMs === null) {
        activeStartMs = now();
      }
    }

    if (isFocusedAndVisible()) {
      activeStartMs = now();
    } else {
      startAway(document.hidden ? "visibility_hidden" : "window_blur");
    }

    function onVisibilityChange() {
      if (document.hidden) {
        startAway("visibility_hidden");
      } else if (typeof document.hasFocus !== "function" || document.hasFocus()) {
        endAway(false);
      }
    }

    function onBlur() {
      startAway(document.hidden ? "visibility_hidden" : "window_blur");
    }

    function onFocus() {
      if (!document.hidden) {
        endAway(false);
      }
    }

    function onPageHide() {
      if (pageHiddenSent) return;
      pageHiddenSent = true;
      window.clearInterval(intervalId);
      flushActive(true);
      if (away) {
        var episode = away;
        away = null;
        sendEvent(makePayload(episode.signal, episode.startedMs, now(), episode.eventId), true);
      } else {
        var ts = now();
        sendEvent(makePayload("pagehide", ts, ts, generateUuid()), true);
      }
    }

    function onPasteOrDrop(event) {
      var target = event.target;
      if (target instanceof HTMLInputElement && target.name === "answer") {
        var ts = now();
        sendEvent(makePayload("paste_attempt", ts, ts, generateUuid()), false);
      }
    }

    var intervalId = window.setInterval(function () {
      if (isFocusedAndVisible()) {
        flushActive(false);
      }
    }, ACTIVE_TICK_MS);

    document.addEventListener("visibilitychange", onVisibilityChange);
    window.addEventListener("blur", onBlur);
    window.addEventListener("focus", onFocus);
    window.addEventListener("pagehide", onPageHide);
    document.addEventListener("paste", onPasteOrDrop, true);
    document.addEventListener("drop", onPasteOrDrop, true);
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", initFocusTracker);
  } else {
    initFocusTracker();
  }
})();
