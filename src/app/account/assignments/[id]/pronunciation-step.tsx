"use client";

import { useRouter } from "next/navigation";
import { useEffect, useRef, useState } from "react";
import { MicIcon } from "lucide-react";
import { Button } from "@/components/ui/button";
import { beginMicPermissionRequest, endMicPermissionRequest } from "./mic-permission";
import { pronunciationWav } from "./pronunciation-wav";

type SessionKind = "check" | "followup" | "review";
type QuestionAction = (form: FormData) => Promise<void>;

type AttemptResponse = {
  finalized: boolean;
  final_status: "correct" | "issue" | "unavailable" | null;
  attempts_used: number;
  max_attempts: number;
  reference_audio: string | null;
  replayed?: boolean;
};

type PendingAttempt = {
  blob: Blob;
  attemptKey: string;
};

// Server state of the current question (public.pronunciation_question_context), so a reload restores the
// step (SPEC §8). Never carries the word itself; audio is null before the first oral attempt (SPEC §5/§12).
export type PronunciationRestore = {
  attempts_used: number;
  max_attempts: number;
  issue_recorded: boolean;
  audio: string | null;
};

function retryNotice(attemptsUsed: number, maxAttempts: number) {
  return `Попробуйте произнести слово ещё раз (попытка ${attemptsUsed} из ${maxAttempts}).`;
}

type PronunciationStepProps = {
  sessionKind: SessionKind;
  sessionId: string;
  roundNumber?: number;
  question: number;
  fallbackAction: QuestionAction;
  restored?: PronunciationRestore | null;
  useWav?: boolean;
};

export function PronunciationStep({
  sessionKind,
  sessionId,
  roundNumber = 0,
  question,
  fallbackAction,
  restored,
  useWav = false,
}: PronunciationStepProps) {
  const router = useRouter();
  const recorderRef = useRef<MediaRecorder | null>(null);
  const streamRef = useRef<MediaStream | null>(null);
  const chunksRef = useRef<Blob[]>([]);
  const permissionPendingRef = useRef(false);
  const recordingTimer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  const mounted = useRef(false);

  const [recording, setRecording] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  // Set once the server finalises the question: controls stay off until the refreshed page
  // replaces this step, so a slow refresh cannot be raced by another click.
  const [finalized, setFinalized] = useState(false);
  const [attemptsUsed, setAttemptsUsed] = useState(restored?.attempts_used ?? 0);
  const [maxAttempts, setMaxAttempts] = useState(restored?.max_attempts ?? 4);
  const [referenceAudio, setReferenceAudio] = useState<string | null>(
    restored && restored.attempts_used > 0 ? restored.audio : null,
  );
  const [notice, setNotice] = useState<string | null>(
    restored && restored.attempts_used > 0 ? retryNotice(restored.attempts_used, restored.max_attempts) : null,
  );
  // A non-final attempt is always an "issue" result; the server keeps that status (SPEC §6).
  const [issueRecorded, setIssueRecorded] = useState(restored?.issue_recorded ?? false);
  // Keep the last unsent recording with its idempotency key so a network retry reuses the same key.
  const [pendingRetry, setPendingRetry] = useState<PendingAttempt | null>(null);

  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
      clearTimeout(recordingTimer.current);
      if (permissionPendingRef.current) {
        permissionPendingRef.current = false;
        endMicPermissionRequest(0);
      }
      if (recorderRef.current && recorderRef.current.state !== "inactive") {
        recorderRef.current.onstop = null;
        recorderRef.current.stop();
      }
      streamRef.current?.getTracks().forEach((track) => track.stop());
    };
  }, []);

  async function submitAttempt(audioBlob: Blob | null, unavailableReason?: string, attemptKey?: string) {
    const key = attemptKey ?? crypto.randomUUID();
    setSubmitting(true);
    setNotice(null);
    try {
      const form = new FormData();
      form.append("session_kind", sessionKind);
      form.append("session_id", sessionId);
      form.append("round_number", String(roundNumber));
      form.append("question", String(question));
      form.append("attempt_key", key);
      if (unavailableReason) {
        form.append("unavailable_reason", unavailableReason);
      } else if (audioBlob) {
        const audio = useWav ? await pronunciationWav(audioBlob).catch(() => null) : audioBlob;
        if (!mounted.current) return;
        if (!audio) {
          // Too short or undecodable on this device: let the learner record again or move on
          // themselves instead of closing the question as "unavailable" (SPEC §6).
          setPendingRetry(null);
          setNotice("Запись не получилось обработать. Запишите слово ещё раз, чуть дольше, или продолжите без оценки произношения.");
          return;
        }
        form.append("audio", audio, useWav ? "recording.wav" : "recording.webm");
      }

      const response = await fetch("/api/sessions/pronunciation", {
        method: "POST",
        body: form,
      });

      if (response.status === 429) {
        if (audioBlob) setPendingRetry({ blob: audioBlob, attemptKey: key });
        setNotice("Слишком много попыток подряд. Подождите минуту и попробуйте снова или продолжите без оценки произношения.");
        return;
      }
      if (!response.ok) {
        if (audioBlob) setPendingRetry({ blob: audioBlob, attemptKey: key });
        setNotice("Не удалось оценить произношение. Повторите отправку или продолжите без оценки произношения.");
        return;
      }

      const result = (await response.json()) as AttemptResponse;
      setPendingRetry(null);
      setAttemptsUsed(result.attempts_used);
      setMaxAttempts(result.max_attempts);
      setReferenceAudio(result.reference_audio);

      if (result.finalized) {
        setFinalized(true);
        router.refresh();
      } else {
        setIssueRecorded(true);
        setNotice(retryNotice(result.attempts_used, result.max_attempts));
      }
    } catch {
      if (audioBlob) setPendingRetry({ blob: audioBlob, attemptKey: key });
      setNotice("Ошибка сети при проверке произношения. Повторите отправку или продолжите без оценки.");
    } finally {
      setSubmitting(false);
    }
  }

  async function startRecording() {
    if (permissionPendingRef.current) return;
    setNotice(null);
    setPendingRetry(null);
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
      if (!mounted.current) {
        stream.getTracks().forEach((track) => track.stop());
        return;
      }
      streamRef.current = stream;
      chunksRef.current = [];
      const recorder = new MediaRecorder(stream);
      recorderRef.current = recorder;

      recorder.ondataavailable = (event) => {
        if (event.data.size > 0) chunksRef.current.push(event.data);
      };
      // The browser can abort a recording (incoming call, headset unplugged) without onstop.
      recorder.onerror = () => {
        clearTimeout(recordingTimer.current);
        stream.getTracks().forEach((track) => track.stop());
        streamRef.current = null;
        recorderRef.current = null;
        chunksRef.current = [];
        setRecording(false);
        setNotice("Запись прервалась. Попробуйте ещё раз или продолжите без оценки произношения.");
      };
      recorder.onstop = () => {
        clearTimeout(recordingTimer.current);
        stream.getTracks().forEach((track) => track.stop());
        streamRef.current = null;
        recorderRef.current = null;
        setRecording(false);
        const blob = new Blob(chunksRef.current, { type: recorder.mimeType || "audio/webm" });
        chunksRef.current = [];
        void submitAttempt(blob, undefined, crypto.randomUUID());
      };

      recorder.start();
      if (useWav) recordingTimer.current = setTimeout(stopRecording, 10_000);
      setRecording(true);
    } catch {
      streamRef.current?.getTracks().forEach((track) => track.stop());
      streamRef.current = null;
      recorderRef.current = null;
      setNotice("Микрофон недоступен или доступ запрещён. Вы можете продолжить без оценки произношения.");
    }
  }

  function stopRecording() {
    const recorder = recorderRef.current;
    if (recorder && recorder.state !== "inactive") {
      try {
        recorder.stop();
        return;
      } catch {
        // Falls through to the reset below.
      }
    }
    // Already stopped without onstop: release the microphone and unlock the controls.
    clearTimeout(recordingTimer.current);
    streamRef.current?.getTracks().forEach((track) => track.stop());
    streamRef.current = null;
    recorderRef.current = null;
    setRecording(false);
  }

  return <div className="flex flex-col gap-4">
    <p className="text-muted-foreground">Произнесите английское слово вслух для оценки произношения.</p>
    {notice && <p role="status" className="rounded-2xl border border-warning/40 bg-warning/10 px-4 py-3 text-sm">{notice}</p>}
    {attemptsUsed > 0 && referenceAudio?.startsWith("https://") && (
      <audio controls preload="none" src={referenceAudio} aria-label="Эталонное произношение" className="w-full" />
    )}
    <div className="flex flex-col items-center gap-3 rounded-2xl bg-muted/60 px-4 py-8">
      {!recording
        ? <Button type="button" size="lg" onClick={startRecording} disabled={submitting || finalized || attemptsUsed >= maxAttempts} className="lift h-14 w-full rounded-full px-8 sm:w-auto">
          <MicIcon data-icon="inline-start" aria-hidden="true" />
          {attemptsUsed > 0 ? "Повторить запись" : "Записать произношение"}
        </Button>
        : <Button type="button" size="lg" variant="destructive" onClick={stopRecording} className="h-14 w-full rounded-full px-8 sm:w-auto">
          <span aria-hidden="true" className="size-2.5 animate-pulse rounded-full bg-current" />
          Остановить и проверить
        </Button>}
      {pendingRetry && !recording && (
        <Button
          type="button"
          variant="secondary"
          disabled={submitting || finalized}
          onClick={() => void submitAttempt(pendingRetry.blob, undefined, pendingRetry.attemptKey)}
        >
          Повторить отправку записи
        </Button>
      )}
      {attemptsUsed > 0 && <span className="text-sm tabular-nums text-muted-foreground">Попытка {attemptsUsed} из {maxAttempts}</span>}
    </div>
    <form action={fallbackAction}>
      <Button name="step" value="unavailable" variant="outline" disabled={recording || submitting || finalized} className="w-full">
        {issueRecorded ? "Продолжить" : "Продолжить без оценки произношения"}
      </Button>
    </form>
  </div>;
}
