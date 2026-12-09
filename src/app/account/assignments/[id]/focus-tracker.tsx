"use client";

import { useEffect, useRef } from "react";
import { isMicPermissionPending } from "./mic-permission";

type SessionKind = "check" | "followup" | "review";
type Phase = "question" | "pronunciation" | "correction_question" | "feedback";
type FocusSignal = "visibility_hidden" | "window_blur" | "pagehide" | "paste_attempt" | "active_tick";

type FocusTrackerProps = {
  sessionKind: SessionKind;
  sessionId: string;
  roundNumber?: number;
  question: number;
  phase: Phase;
};

type AwayEpisode = {
  signal: "visibility_hidden" | "window_blur";
  startedMs: number;
  eventId: string;
};

function sendEvent(
  payload: {
    session_kind: SessionKind;
    session_id: string;
    round_number: number;
    question: number;
    phase: Phase;
    signal: FocusSignal;
    started_at: string;
    ended_at: string;
    duration_ms: number;
    client_event_id: string;
  },
  useBeacon = false,
) {
  const body = JSON.stringify(payload);
  if (useBeacon && typeof navigator !== "undefined" && typeof navigator.sendBeacon === "function") {
    const sent = navigator.sendBeacon("/api/sessions/events", new Blob([body], { type: "application/json" }));
    if (sent) return;
  }
  void fetch("/api/sessions/events", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body,
    keepalive: useBeacon,
  }).catch(() => {});
}

export function FocusTracker({
  sessionKind,
  sessionId,
  roundNumber = 0,
  question,
  phase,
}: FocusTrackerProps) {
  const awayRef = useRef<AwayEpisode | null>(null);
  const activeStartRef = useRef<number | null>(null);

  useEffect(() => {
    const now = () => Date.now();
    const makePayload = (
      signal: FocusSignal,
      startedMs: number,
      endedMs: number,
      clientEventId: string,
    ) => ({
      session_kind: sessionKind,
      session_id: sessionId,
      round_number: roundNumber,
      question,
      phase,
      signal,
      started_at: new Date(startedMs).toISOString(),
      ended_at: new Date(Math.max(startedMs, endedMs)).toISOString(),
      duration_ms: Math.min(86400000, Math.max(0, Math.round(endedMs - startedMs))),
      client_event_id: clientEventId,
    });

    const isFocusedAndVisible = () =>
      !document.hidden && (typeof document.hasFocus !== "function" || document.hasFocus());

    const flushActive = (useBeacon: boolean) => {
      if (activeStartRef.current === null) return;
      const startedMs = activeStartRef.current;
      const endedMs = now();
      activeStartRef.current = isFocusedAndVisible() && !useBeacon ? endedMs : null;
      if (endedMs - startedMs >= 1000) {
        sendEvent(makePayload("active_tick", startedMs, endedMs, crypto.randomUUID()), useBeacon);
      }
    };

    const startAway = (signal: "visibility_hidden" | "window_blur") => {
      // The microphone prompt takes focus: that blur is not an absence (SPEC §8), but the
      // time is not active either. Leaving the tab while the prompt is open still counts.
      if (awayRef.current === null && signal === "window_blur" && isMicPermissionPending()) {
        flushActive(false);
        return;
      }
      flushActive(false);
      if (awayRef.current === null) {
        awayRef.current = { signal, startedMs: now(), eventId: crypto.randomUUID() };
      } else if (signal === "visibility_hidden" && awayRef.current.signal === "window_blur") {
        // Merge duplicate blur+visibilitychange into one episode preferring visibility_hidden
        awayRef.current.signal = "visibility_hidden";
      }
    };

    const endAway = (useBeacon: boolean) => {
      const episode = awayRef.current;
      if (episode) {
        awayRef.current = null;
        sendEvent(makePayload(episode.signal, episode.startedMs, now(), episode.eventId), useBeacon);
      }
      if (!useBeacon && isFocusedAndVisible() && activeStartRef.current === null) {
        activeStartRef.current = now();
      }
    };

    if (isFocusedAndVisible()) {
      activeStartRef.current = now();
    } else {
      startAway(document.hidden ? "visibility_hidden" : "window_blur");
    }

    const onVisibilityChange = () => {
      if (document.hidden) {
        startAway("visibility_hidden");
      } else if (typeof document.hasFocus !== "function" || document.hasFocus()) {
        endAway(false);
      }
    };

    const onBlur = () => {
      startAway(document.hidden ? "visibility_hidden" : "window_blur");
    };

    const onFocus = () => {
      if (!document.hidden) {
        endAway(false);
      }
    };

    const onPageHide = () => {
      flushActive(true);
      const episode = awayRef.current;
      if (episode) {
        awayRef.current = null;
        sendEvent(makePayload(episode.signal, episode.startedMs, now(), episode.eventId), true);
      } else {
        const ts = now();
        sendEvent(makePayload("pagehide", ts, ts, crypto.randomUUID()), true);
      }
    };

    // Dropped text is blocked in the answer field like a paste and is logged the same way.
    const onDrop = (event: DragEvent) => {
      const target = event.target;
      if (target instanceof HTMLInputElement && target.name === "answer") {
        const ts = now();
        sendEvent(makePayload("paste_attempt", ts, ts, crypto.randomUUID()), false);
      }
    };

    const onPaste = (event: ClipboardEvent) => {
      const target = event.target;
      if (target instanceof HTMLInputElement && target.name === "answer") {
        const ts = now();
        sendEvent(makePayload("paste_attempt", ts, ts, crypto.randomUUID()), false);
      }
    };

    const intervalId = window.setInterval(() => {
      if (isFocusedAndVisible()) {
        flushActive(false);
      }
    }, 15000);

    document.addEventListener("visibilitychange", onVisibilityChange);
    window.addEventListener("blur", onBlur);
    window.addEventListener("focus", onFocus);
    window.addEventListener("pagehide", onPageHide);
    document.addEventListener("paste", onPaste, true);
    document.addEventListener("drop", onDrop, true);

    return () => {
      window.clearInterval(intervalId);
      document.removeEventListener("visibilitychange", onVisibilityChange);
      window.removeEventListener("blur", onBlur);
      window.removeEventListener("focus", onFocus);
      window.removeEventListener("pagehide", onPageHide);
      document.removeEventListener("paste", onPaste, true);
      document.removeEventListener("drop", onDrop, true);
      flushActive(true);
      if (awayRef.current) {
        const episode = awayRef.current;
        awayRef.current = null;
        sendEvent(makePayload(episode.signal, episode.startedMs, now(), episode.eventId), true);
      }
    };
  }, [sessionKind, sessionId, roundNumber, question, phase]);

  return null;
}
