"use client";

import { useRouter } from "next/navigation";
import { useEffect, useRef, useState } from "react";
import { beginMicPermissionRequest, endMicPermissionRequest } from "./mic-permission";

type SessionKind = "check" | "followup" | "review";
type QuestionAction = (form: FormData) => Promise<void>;

type AttemptResponse = {
  finalized: boolean;
  final_status: "correct" | "issue" | "unavailable" | null;
  attempts_used: number;
  max_attempts: number;
  reference_audio: string | null;
};

type PronunciationStepProps = {
  sessionKind: SessionKind;
  sessionId: string;
  roundNumber?: number;
  question: number;
  fallbackAction: QuestionAction;
};

export function PronunciationStep({
  sessionKind,
  sessionId,
  roundNumber = 0,
  question,
  fallbackAction,
}: PronunciationStepProps) {
  const router = useRouter();
  const recorderRef = useRef<MediaRecorder | null>(null);
  const streamRef = useRef<MediaStream | null>(null);
  const chunksRef = useRef<Blob[]>([]);
  const permissionPendingRef = useRef(false);

  const [recording, setRecording] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [attemptsUsed, setAttemptsUsed] = useState(0);
  const [maxAttempts, setMaxAttempts] = useState(4);
  const [referenceAudio, setReferenceAudio] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  // A non-final attempt is always an "issue" result; the server keeps that status (SPEC §6).
  const [issueRecorded, setIssueRecorded] = useState(false);

  useEffect(() => {
    return () => {
      if (permissionPendingRef.current) {
        permissionPendingRef.current = false;
        endMicPermissionRequest(0);
      }
      if (recorderRef.current && recorderRef.current.state !== "inactive") {
        recorderRef.current.stop();
      }
      streamRef.current?.getTracks().forEach((track) => track.stop());
    };
  }, []);

  async function submitAttempt(audioBlob: Blob | null, unavailableReason?: string) {
    setSubmitting(true);
    setNotice(null);
    try {
      const form = new FormData();
      form.append("session_kind", sessionKind);
      form.append("session_id", sessionId);
      form.append("round_number", String(roundNumber));
      form.append("question", String(question));
      if (unavailableReason) {
        form.append("unavailable_reason", unavailableReason);
      } else if (audioBlob) {
        form.append("audio", audioBlob, "recording.webm");
      }

      const response = await fetch("/api/sessions/pronunciation", {
        method: "POST",
        body: form,
      });

      if (!response.ok) {
        setNotice("Не удалось оценить произношение. Вы можете продолжить без оценки произношения.");
        return;
      }

      const result = (await response.json()) as AttemptResponse;
      setAttemptsUsed(result.attempts_used);
      setMaxAttempts(result.max_attempts);
      setReferenceAudio(result.reference_audio);

      if (result.finalized) {
        router.refresh();
      } else {
        setIssueRecorded(true);
        setNotice(`Попробуйте произнести слово ещё раз (попытка ${result.attempts_used} из ${result.max_attempts}).`);
      }
    } catch {
      setNotice("Ошибка сети при проверке произношения. Вы можете продолжить без оценки.");
    } finally {
      setSubmitting(false);
    }
  }

  async function startRecording() {
    if (permissionPendingRef.current) return;
    setNotice(null);
    if (
      typeof navigator === "undefined"
      || !navigator.mediaDevices?.getUserMedia
      || typeof MediaRecorder === "undefined"
    ) {
      setNotice("Запись звука не поддерживается в этом браузере.");
      return;
    }

    try {
      let stream: MediaStream;
      permissionPendingRef.current = true;
      beginMicPermissionRequest();
      try {
        stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      } finally {
        if (permissionPendingRef.current) {
          permissionPendingRef.current = false;
          endMicPermissionRequest();
        }
      }
      streamRef.current = stream;
      chunksRef.current = [];
      const recorder = new MediaRecorder(stream);
      recorderRef.current = recorder;

      recorder.ondataavailable = (event) => {
        if (event.data.size > 0) chunksRef.current.push(event.data);
      };
      recorder.onstop = () => {
        stream.getTracks().forEach((track) => track.stop());
        streamRef.current = null;
        recorderRef.current = null;
        setRecording(false);
        const blob = new Blob(chunksRef.current, { type: recorder.mimeType || "audio/webm" });
        chunksRef.current = [];
        void submitAttempt(blob);
      };

      recorder.start();
      setRecording(true);
    } catch {
      setNotice("Микрофон недоступен или доступ запрещён. Вы можете продолжить без оценки произношения.");
    }
  }

  function stopRecording() {
    if (recorderRef.current && recorderRef.current.state !== "inactive") {
      recorderRef.current.stop();
    }
  }

  return <>
    <p>Произнесите английское слово вслух для оценки произношения.</p>
    {notice && <p role="status">{notice}</p>}
    {attemptsUsed > 0 && referenceAudio?.startsWith("https://") && (
      <audio controls preload="none" src={referenceAudio} aria-label="Эталонное произношение" style={{ maxWidth: "100%" }} />
    )}
    <p>
      {!recording
        ? <button type="button" onClick={startRecording} disabled={submitting || attemptsUsed >= maxAttempts}>
          {attemptsUsed > 0 ? "Повторить запись" : "Записать произношение"}
        </button>
        : <button type="button" onClick={stopRecording}>Остановить и проверить</button>}
    </p>
    <form action={fallbackAction}>
      <button name="step" value="unavailable" disabled={recording || submitting}>
        {issueRecorded ? "Продолжить" : "Продолжить без оценки произношения"}
      </button>
    </form>
  </>;
}
