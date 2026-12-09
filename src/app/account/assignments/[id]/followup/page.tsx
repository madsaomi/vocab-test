import Link from "next/link";
import { notFound, redirect } from "next/navigation";
import { isRateLimited, RATE_LIMITED_MESSAGE, RATE_LIMITED_NOTICE } from "../../../../../server/rate-limit";
import { currentAccount, supabase } from "../../../../../server/supabase";
import { pronunciationNeedsWav } from "../../../../../server/pronunciation";
import { FocusTracker } from "../focus-tracker";
import { PronunciationStep, type PronunciationRestore } from "../pronunciation-step";
import { AnswerFeedback, MissedWords, WrittenAnswer, type MissedWord, type Verdict } from "../question-controls";
import { ActionRow, QuestionPrompt, ResultHeadline, SessionCard } from "../session-ui";
import { submitFollowupStep } from "./actions";
import { Button, buttonVariants } from "@/components/ui/button";
import { Notice, Page, PageHeader } from "@/components/app/page";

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
  let rateLimited = (await searchParams).notice === RATE_LIMITED_NOTICE;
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
    const { data: ctx, error: ctxError } = await client.rpc("pronunciation_question_context", {
      session_kind: "followup", session_id: id, round_number: state.round, question: state.question,
    });
    // Over the limit the step would look like a first attempt: say why instead (SPEC §8, §12).
    if (isRateLimited(ctxError)) rateLimited = true;
    if (ctx) {
      const { attempts_used, max_attempts, issue_recorded, audio } = ctx as PronunciationRestore;
      restored = { attempts_used, max_attempts, issue_recorded, audio };
    }
  }
  const action = submitFollowupStep.bind(null, id, round, "question" in state ? state.question : 0);

  return <Page>
    <PageHeader title={title} back={{ href: "/account", label: "Кабинет", prefetch: false }} />
    {rateLimited && <Notice tone="error">{RATE_LIMITED_MESSAGE}</Notice>}
    <SessionCard>
      {state.phase === "result" && <>
        <ResultHeadline
          passed={state.passed}
          title={state.passed ? "Задание выполнено" : "Задание пока открыто"}
          correct={state.attempts > 1 ? state.correct : state.first_correct}
          total={state.total}
        >
          {!state.passed && <>Для выполнения нужно {state.required} из {state.total}.</>}
        </ResultHeadline>
        <dl className="grid gap-3 sm:grid-cols-3">
          <div className="rounded-xl bg-muted/60 p-4"><dt className="text-sm text-muted-foreground">Первая проверка</dt><dd className="text-lg font-semibold tabular-nums">{state.first_correct} из {state.total}</dd></div>
          {state.attempts > 1 && <div className="rounded-xl bg-muted/60 p-4"><dt className="text-sm text-muted-foreground">Последняя проверка</dt><dd className="text-lg font-semibold tabular-nums">{state.correct} из {state.total}</dd></div>}
          <div className="rounded-xl bg-muted/60 p-4"><dt className="text-sm text-muted-foreground">Всего проверок</dt><dd className="text-lg font-semibold tabular-nums">{state.attempts}</dd></div>
        </dl>
        {state.passed && <MissedWords words={state.missed} />}
        {state.pause && <Notice tone="info">
          Вы прошли два раунда разбора и повторной проверки. Сделайте перерыв и вернитесь к заданию позже.
        </Notice>}
        <ActionRow align="center">
          <Link href="/account" prefetch={false} className={buttonVariants({ variant: "outline" })}>
            {state.passed ? "Вернуться в кабинет" : "Вернуться позже"}
          </Link>
          {state.next_round !== null && !state.passed && <form action={action}>
            <Button name="step" value={state.pause ? "resume_after_break" : "start_correction"}>
              {state.pause ? "Продолжить после перерыва" : "Разобрать ошибки"}
            </Button>
          </form>}
        </ActionRow>
      </>}
      {"question" in state && <>
        <FocusTracker
          sessionKind="followup"
          sessionId={id}
          roundNumber={state.round}
          question={state.question}
          phase={state.phase === "correction_feedback" ? "feedback" : state.phase}
        />
        <QuestionPrompt question={state.question} total={state.total} prompt={state.prompt} />
      </>}
      {state.phase === "retake_ready" && <>
        <div className="flex flex-col items-center gap-2 py-4 text-center">
          <h2 className="text-xl font-semibold">Повторная проверка</h2>
          <p className="text-muted-foreground">Вспомните все слова задания по русским переводам.</p>
        </div>
        <ActionRow align="center">
          <form action={action}><Button name="step" value="start_retake">Начать повторную проверку</Button></form>
        </ActionRow>
      </>}
      {state.phase === "correction_question" && (
        <WrittenAnswer
          key={`correction-${state.round}-${state.question}`}
          action={action}
          correction
          sessionContext={{ sessionKind: "followup", sessionId: id, roundNumber: state.round, question: state.question }}
        />
      )}
      {state.phase === "correction_feedback" && <>
        <AnswerFeedback answer={state.answer} expected={state.expected} audio={state.audio} />
        <ActionRow>
          <form action={action}><Button name="step" value="correction_next">
            {state.question === state.total ? "Завершить разбор" : "Следующее слово"}
          </Button></form>
        </ActionRow>
      </>}
      {state.phase === "question" && (
        <WrittenAnswer
          key={`retake-${state.round}-${state.question}`}
          action={action}
          sessionContext={{ sessionKind: "followup", sessionId: id, roundNumber: state.round, question: state.question }}
        />
      )}
      {state.phase === "pronunciation" && <PronunciationStep
        key={`${state.round}-${state.question}`}
        sessionKind="followup" sessionId={id} roundNumber={state.round} question={state.question} fallbackAction={action}
        restored={restored}
        useWav={pronunciationNeedsWav()}
      />}
      {state.phase === "feedback" && <>
        <AnswerFeedback answer={state.answer} expected={state.expected} audio={state.audio} verdict={state.verdict} />
        <ActionRow>
          <form action={action}><Button name="step" value="next">
            {state.question === state.total ? "Показать результат" : "Следующее слово"}
          </Button></form>
        </ActionRow>
      </>}
    </SessionCard>
  </Page>;
}
