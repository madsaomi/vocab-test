import Link from "next/link";
import { notFound, redirect } from "next/navigation";
import { RATE_LIMITED_MESSAGE, RATE_LIMITED_NOTICE } from "../../../../../server/rate-limit";
import { currentAccount, supabase } from "../../../../../server/supabase";
import { FocusTracker } from "../focus-tracker";
import { PronunciationStep, type PronunciationRestore } from "../pronunciation-step";
import { AnswerFeedback, MissedWords, WrittenAnswer, type MissedWord, type Verdict } from "../question-controls";
import { submitFollowupStep } from "./actions";

type Progress = { round: number; question: number; total: number; prompt: string };
type Feedback = { answer: string; expected: string; audio: string | null; verdict: Verdict };
type Result = {
  phase: "result";
  first_correct: number;
  correct: number;
  total: number;
  required: number;
  passed: boolean;
  attempts: number;
  pause: boolean;
  next_round: number | null;
  missed: MissedWord[];
};
type State =
  | Result
  | ({ phase: "correction_question" } & Progress)
  | ({ phase: "correction_feedback" } & Progress & Feedback)
  | { phase: "retake_ready"; round: number }
  | ({ phase: "question" | "pronunciation" } & Progress)
  | ({ phase: "feedback" } & Progress & Feedback);

export default async function FollowupPage({ params, searchParams }: {
  params: Promise<{ id: string }>; searchParams: Promise<{ notice?: string }>;
}) {
  const { id } = await params;
  const rateLimited = (await searchParams).notice === RATE_LIMITED_NOTICE;
  if (!/^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i.test(id)) notFound();

  const client = await supabase(true);
  if (!(await currentAccount(client))) redirect("/");
  const { data, error } = await client.rpc("read_assignment_followup", { target: id });
  if (error?.code === "42501") notFound();
  if (error) throw new Error("Assignment followup lookup failed");
  const state = data as State;
  const correction = state.phase === "correction_question" || state.phase === "correction_feedback";
  const title = state.phase === "result" ? "Результат проверки" : correction ? "Разбор ошибок" : "Повторная проверка";
  const round = state.phase === "result" ? state.next_round ?? 0 : state.round;
  // Restores attempts, issue state and reference audio after a reload (SPEC §8); the word is not passed on.
  let restored: PronunciationRestore | null = null;
  if (state.phase === "pronunciation") {
    const { data: ctx } = await client.rpc("pronunciation_question_context", {
      session_kind: "followup", session_id: id, round_number: state.round, question: state.question,
    });
    if (ctx) {
      const { attempts_used, max_attempts, issue_recorded, audio } = ctx as PronunciationRestore;
      restored = { attempts_used, max_attempts, issue_recorded, audio };
    }
  }
  const action = submitFollowupStep.bind(null, id, round, "question" in state ? state.question : 0);

  return <>
    <p><Link href="/account" prefetch={false}>Кабинет</Link></p>
    <h1>{title}</h1>
    {rateLimited && <p role="alert">{RATE_LIMITED_MESSAGE}</p>}
    {state.phase === "result" && <>
      <h2>{state.passed ? "Задание выполнено" : "Задание пока открыто"}</h2>
      <ul>
        <li>Первая проверка — {state.first_correct} из {state.total}</li>
        {state.attempts > 1 && <li>Последняя проверка — {state.correct} из {state.total}</li>}
        <li>Всего проверок — {state.attempts}</li>
      </ul>
      {state.passed && <MissedWords words={state.missed} />}
      {!state.passed && <p>Для выполнения нужно {state.required} из {state.total}.</p>}
      {state.pause && <>
        <p>Вы прошли два раунда разбора и повторной проверки. Сделайте перерыв и вернитесь к заданию позже.</p>
        <Link href="/account" prefetch={false}>Вернуться позже</Link>
      </>}
      {state.next_round !== null && !state.passed && <form action={action}>
        <button name="step" value={state.pause ? "resume_after_break" : "start_correction"}>
          {state.pause ? "Продолжить после перерыва" : "Разобрать ошибки"}
        </button>
      </form>}
      {!state.pause && <Link href="/account" prefetch={false}>{state.passed ? "Вернуться в кабинет" : "Вернуться позже"}</Link>}
    </>}
    {"question" in state && <>
      <FocusTracker
        sessionKind="followup"
        sessionId={id}
        roundNumber={state.round}
        question={state.question}
        phase={state.phase === "correction_feedback" ? "feedback" : state.phase}
      />
      <p>Слово {state.question} из {state.total}</p>
      <h2>{state.prompt}</h2>
    </>}
    {state.phase === "retake_ready" && <>
      <p>Вспомните все слова задания по русским переводам.</p>
      <form action={action}><button name="step" value="start_retake">Начать повторную проверку</button></form>
    </>}
    {state.phase === "correction_question" && <WrittenAnswer action={action} correction />}
    {state.phase === "correction_feedback" && <>
      <AnswerFeedback answer={state.answer} expected={state.expected} audio={state.audio} />
      <form action={action}><button name="step" value="correction_next">
        {state.question === state.total ? "Завершить разбор" : "Следующее слово"}
      </button></form>
    </>}
    {state.phase === "question" && <WrittenAnswer action={action} />}
    {state.phase === "pronunciation" && <PronunciationStep
      key={`${state.round}-${state.question}`}
      sessionKind="followup" sessionId={id} roundNumber={state.round} question={state.question} fallbackAction={action}
      restored={restored}
    />}
    {state.phase === "feedback" && <>
      <AnswerFeedback answer={state.answer} expected={state.expected} audio={state.audio} verdict={state.verdict} />
      <form action={action}><button name="step" value="next">
        {state.question === state.total ? "Показать результат" : "Следующее слово"}
      </button></form>
    </>}
  </>;
}
