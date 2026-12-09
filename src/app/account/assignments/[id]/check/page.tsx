import Link from "next/link";
import { notFound, redirect } from "next/navigation";
import { isRateLimited, RATE_LIMITED_MESSAGE, RATE_LIMITED_NOTICE } from "../../../../../server/rate-limit";
import { currentAccount, supabase } from "../../../../../server/supabase";
import { pronunciationNeedsWav } from "../../../../../server/pronunciation";
import { FocusTracker } from "../focus-tracker";
import { PronunciationStep, type PronunciationRestore } from "../pronunciation-step";
import { AnswerFeedback, MissedWords, WrittenAnswer, type MissedWord, type Verdict } from "../question-controls";
import { ActionRow, QuestionPrompt, ResultHeadline, SessionCard } from "../session-ui";
import { submitCheckStep } from "./actions";
import { Button, buttonVariants } from "@/components/ui/button";
import { Notice, Page, PageHeader } from "@/components/app/page";

type Progress = { question: number; total: number; prompt: string };
type State =
  | { phase: "ready" }
  | { phase: "followup_active" }
  | ({ phase: "question" } & Progress)
  | ({ phase: "pronunciation"; answer: string } & Progress)
  | ({ phase: "feedback"; answer: string; expected: string; audio: string | null; verdict: Verdict } & Progress)
  | {
    phase: "result"; correct: number; total: number; required: number; passed: boolean;
    missed: MissedWord[];
  };

export default async function CheckPage({ params, searchParams }: {
  params: Promise<{ id: string }>; searchParams: Promise<{ notice?: string }>;
}) {
  const { id } = await params;
  let rateLimited = (await searchParams).notice === RATE_LIMITED_NOTICE;
  if (!/^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i.test(id)) notFound();
  const client = await supabase(true);
  if (!(await currentAccount(client))) redirect("/");
  const { data, error } = await client.rpc("read_assignment_check", { target: id });
  if (error?.code === "42501") notFound();
  const followupPath = `/account/assignments/${id}/followup`;
  if (error?.code === "55000") redirect(followupPath);
  if (error) throw new Error("Assignment check lookup failed");
  const state = data as State;
  if (state.phase === "followup_active") redirect(followupPath);
  const studyPath = `/account/assignments/${id}/study`;
  // Restores attempts, issue state and reference audio after a reload (SPEC §8); the word is not passed on.
  let restored: PronunciationRestore | null = null;
  if (state.phase === "pronunciation") {
    const { data: ctx, error: ctxError } = await client.rpc("pronunciation_question_context", {
      session_kind: "check", session_id: id, round_number: 0, question: state.question,
    });
    // Over the limit the step would look like a first attempt: say why instead (SPEC §8, §12).
    if (isRateLimited(ctxError)) rateLimited = true;
    if (ctx) {
      const { attempts_used, max_attempts, issue_recorded, audio } = ctx as PronunciationRestore;
      restored = { attempts_used, max_attempts, issue_recorded, audio };
    }
  }
  const action = submitCheckStep.bind(null, id, "question" in state ? state.question : 0);

  return <Page>
    <PageHeader title="Проверка слов" back={{ href: "/account", label: "Кабинет" }} />
    {rateLimited && <Notice tone="error">{RATE_LIMITED_MESSAGE}</Notice>}
    <SessionCard>
      {state.phase === "ready" && <>
        <div className="flex flex-col items-center gap-2 py-4 text-center">
          <h2 className="font-display text-3xl font-semibold tracking-tight">Готовы проверить себя?</h2>
          <p className="text-muted-foreground">Вспомните английское слово по русскому переводу.</p>
        </div>
        <ActionRow align="center">
          <Link href={studyPath} className={buttonVariants({ variant: "outline" })}>Вернуться к изучению</Link>
          <form action={action}><Button name="step" value="start">Начать проверку</Button></form>
        </ActionRow>
      </>}
      {"question" in state && <>
        <FocusTracker sessionKind="check" sessionId={id} question={state.question} phase={state.phase} />
        <QuestionPrompt question={state.question} total={state.total} prompt={state.prompt} />
      </>}
      {state.phase === "question" && (
        <WrittenAnswer
          key={state.question}
          action={action}
          sessionContext={{ sessionKind: "check", sessionId: id, roundNumber: 0, question: state.question }}
        />
      )}
      {state.phase === "pronunciation" && <PronunciationStep
        key={state.question} sessionKind="check" sessionId={id} question={state.question} fallbackAction={action}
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
      {state.phase === "result" && <>
        <ResultHeadline
          passed={state.passed}
          title={state.passed ? "Задание выполнено" : "Задание пока открыто"}
          correct={state.correct}
          total={state.total}
          required={state.required}
        >
          Первая проверка. Для выполнения нужно {state.required}.
        </ResultHeadline>
        <MissedWords words={state.missed} />
        <ActionRow align="center">
          <Link href={studyPath} className={buttonVariants({ variant: "outline" })}>Вернуться к изучению</Link>
          {!state.passed && <Link href={followupPath} prefetch={false} className={buttonVariants()}>Разобрать ошибки</Link>}
        </ActionRow>
      </>}
    </SessionCard>
  </Page>;
}
