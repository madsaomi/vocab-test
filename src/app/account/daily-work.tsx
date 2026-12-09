import Link from "next/link";
import {
  AlertCircleIcon,
  ArrowRightIcon,
  BookOpenIcon,
  CheckCircle2Icon,
  ClockIcon,
  RotateCcwIcon,
} from "lucide-react";
import { Button, buttonVariants } from "@/components/ui/button";
import { SectionTitle, StatusText } from "@/components/app/page";
import { cn } from "@/lib/utils";
import { startReview } from "./review/actions";
import { ProgressTile, type ReviewOverview } from "./review/overview";

type Assignment = {
  id: string; date: string; day: number; group: string;
  word_count: number; assessment_started: boolean; assessment_finished: boolean;
  followup_state?: "correction" | "retake" | "pause" | "result" | null;
};

const followupLabels = {
  correction: "Продолжить разбор ошибок",
  retake: "Продолжить повторную проверку",
  pause: "Вернуться после перерыва",
  result: "Посмотреть результат повторной проверки",
};

function statusOf(item: Assignment): { label: string; tone: "neutral" | "warning" } {
  if (item.assessment_finished) {
    const labels = {
      correction: "Идёт разбор ошибок",
      retake: "Повторная проверка",
      pause: "Перерыв после двух попыток",
      result: "Порог пока не набран",
    };
    return { label: item.followup_state ? labels[item.followup_state] : "Порог не набран, нужен разбор ошибок", tone: "warning" };
  }
  return { label: item.assessment_started ? "Проверка начата" : "Не начато", tone: "neutral" };
}

const longDate = new Intl.DateTimeFormat("ru-RU", { weekday: "long", day: "numeric", month: "long", timeZone: "UTC" });
const tashkentDateTime = new Intl.DateTimeFormat("ru-RU", {
  dateStyle: "medium", timeStyle: "short", timeZone: "Asia/Tashkent",
});

function wordCount(count: number) {
  const mod10 = count % 10;
  const mod100 = count % 100;
  if (mod10 === 1 && mod100 !== 11) return `${count} слово`;
  if (mod10 >= 2 && mod10 <= 4 && (mod100 < 12 || mod100 > 14)) return `${count} слова`;
  return `${count} слов`;
}

function actions(item: Assignment) {
  const path = `/account/assignments/${item.id}`;
  if (!item.assessment_started && !item.assessment_finished) {
    return {
      primary: { href: `${path}/study`, label: "Изучить слова" },
      secondary: { href: `${path}/check`, label: "Начать проверку" },
    };
  }
  return {
    primary: item.assessment_finished
      ? { href: `${path}/followup`, label: item.followup_state ? followupLabels[item.followup_state] : "Разобрать ошибки" }
      : { href: `${path}/check`, label: "Продолжить проверку" },
    secondary: null,
  };
}

/** Focused "what to do right now" hero card (SPEC §4). */
function NextActionHero({ today, todays, overdue, review }: {
  today: string;
  todays: Assignment[];
  overdue: Assignment[];
  review: ReviewOverview | null;
}) {
  const date = longDate.format(new Date(`${today}T00:00:00Z`));

  // 1. Today's new words are open -> primary focal hero.
  if (todays.length > 0) {
    return (
      <section aria-labelledby="today-title" className="flex flex-col gap-5 rounded-3xl bg-primary p-6 text-primary-foreground sm:p-8">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-col gap-1">
            <h2 id="today-title" className="text-xs font-semibold tracking-wider uppercase text-primary-foreground/75">
              Шаг 1 · Новые слова сегодня
            </h2>
            <p className="font-display text-2xl font-semibold tracking-tight first-letter:uppercase sm:text-3xl">
              <time dateTime={today}>{date}</time>
            </p>
          </div>
        </div>
        <ul className="flex flex-col divide-y divide-primary-foreground/15">
          {todays.map((item) => {
            const { primary, secondary } = actions(item);
            const status = statusOf(item);
            return (
              <li key={item.id} className="flex flex-col gap-4 py-4 first:pt-0 last:pb-0">
                <div className="flex flex-wrap items-end justify-between gap-x-4 gap-y-1">
                  <p className="flex flex-col">
                    <span className="text-sm text-primary-foreground/75">День {item.day} · {item.group}</span>
                    <span className="font-display text-5xl font-semibold tabular-nums tracking-tight sm:text-6xl">
                      {wordCount(item.word_count)}
                    </span>
                  </p>
                  <span className="flex items-center gap-2 pb-2 text-sm font-medium">
                    <span aria-hidden="true" className={cn("size-2 rounded-full", status.tone === "warning" ? "bg-warning" : "bg-primary-foreground/60")} />
                    {status.label}
                  </span>
                </div>
                <div className="flex flex-wrap gap-2 [&>*]:flex-1 sm:[&>*]:flex-none">
                  <Link href={primary.href} prefetch={false} className={cn(buttonVariants({ size: "lg" }), "lift bg-primary-foreground text-primary hover:bg-primary-foreground/90")}>
                    {primary.label}
                    <ArrowRightIcon data-icon="inline-end" aria-hidden="true" />
                  </Link>
                  {secondary && (
                    <Link href={secondary.href} prefetch={false} className={cn(buttonVariants({ variant: "outline", size: "lg" }), "border-primary-foreground/30 bg-transparent text-primary-foreground hover:bg-primary-foreground/10 hover:text-primary-foreground dark:bg-transparent")}>
                      {secondary.label}
                    </Link>
                  )}
                </div>
              </li>
            );
          })}
        </ul>
      </section>
    );
  }

  // 2. Review queue has due words or active session -> review hero.
  if (review && (review.active_session_id || review.due_count > 0)) {
    return (
      <section aria-labelledby="today-title" className="flex flex-col gap-5 rounded-3xl bg-primary p-6 text-primary-foreground sm:flex-row sm:items-center sm:justify-between sm:p-8">
        <div className="flex flex-col gap-1.5">
          <h2 id="today-title" className="text-xs font-semibold tracking-wider uppercase text-primary-foreground/75">
            Пора повторить слова · <time dateTime={today}>{date}</time>
          </h2>
          <p className="font-display text-4xl font-semibold tabular-nums tracking-tight sm:text-5xl">
            {wordCount(review.due_count)} к повторению
          </p>
          <p className="text-sm text-primary-foreground/80">
            Короткое повторение сейчас закрепит слова на следующую ступень.
          </p>
        </div>
        <div className="shrink-0">
          {review.active_session_id ? (
            <Link href={`/account/review/${review.active_session_id}`} prefetch={false} className={cn(buttonVariants({ size: "lg" }), "lift w-full bg-primary-foreground text-primary hover:bg-primary-foreground/90 sm:w-auto")}>
              Продолжить повторение
              <ArrowRightIcon data-icon="inline-end" aria-hidden="true" />
            </Link>
          ) : (
            <form action={startReview}>
              <Button size="lg" className="lift w-full bg-primary-foreground text-primary hover:bg-primary-foreground/90 sm:w-auto">
                Начать повторение
                <ArrowRightIcon data-icon="inline-end" aria-hidden="true" />
              </Button>
            </form>
          )}
        </div>
      </section>
    );
  }

  // 3. Overdue debt exists -> debt focus hero.
  if (overdue.length > 0) {
    return (
      <section aria-labelledby="today-title" className="flex flex-col gap-4 rounded-3xl border border-destructive/30 bg-destructive/5 p-6 sm:flex-row sm:items-center sm:justify-between sm:p-7">
        <div className="flex items-start gap-4">
          <div className="flex size-12 shrink-0 items-center justify-center rounded-2xl bg-destructive/15 text-destructive">
            <AlertCircleIcon className="size-6" aria-hidden="true" />
          </div>
          <div className="flex flex-col gap-1">
            <h2 id="today-title" className="text-xs font-semibold tracking-wider uppercase text-destructive">
              Нужно закрыть долги · <time dateTime={today}>{date}</time>
            </h2>
            <p className="font-display text-2xl font-semibold tracking-tight sm:text-3xl">
              Осталось {overdue.length} {overdue.length === 1 ? "задание" : overdue.length < 5 ? "задания" : "заданий"}
            </p>
            <p className="text-sm text-muted-foreground">
              Новых слов на сегодня нет — отличное время закрыть прошлые дни.
            </p>
          </div>
        </div>
        <a href="#debt" className={cn(buttonVariants({ variant: "destructive", size: "lg" }), "w-full shrink-0 sm:w-auto")}>
          Перейти к долгам
          <ArrowRightIcon data-icon="inline-end" aria-hidden="true" />
        </a>
      </section>
    );
  }

  // 4. Everything is done for today -> calm celebratory banner.
  return (
    <section aria-labelledby="today-title" className="flex flex-col gap-4 rounded-3xl border border-success/30 bg-success/8 p-6 sm:flex-row sm:items-center sm:justify-between sm:p-7">
      <div className="flex items-start gap-4">
        <div className="flex size-12 shrink-0 items-center justify-center rounded-2xl bg-success/15 text-success">
          <CheckCircle2Icon className="size-6" aria-hidden="true" />
        </div>
        <div className="flex flex-col gap-1">
          <h2 id="today-title" className="text-xs font-semibold tracking-wider uppercase text-success">
            <time dateTime={today} className="first-letter:uppercase">{date}</time>
          </h2>
          <p className="font-display text-2xl font-semibold tracking-tight sm:text-3xl">
            На сегодня всё выполнено
          </p>
          <p className="text-sm text-muted-foreground">
            {review?.next_due_at
              ? <>Ближайшее повторение — <time dateTime={review.next_due_at}>{tashkentDateTime.format(new Date(review.next_due_at))}</time>.</>
              : "Новых заданий и долгов сейчас нет. Слова появятся по расписанию вашей группы."}
          </p>
        </div>
      </div>
    </section>
  );
}

/** 3-step daily checklist strip: makes the student's daily routine immediately obvious. */
function DailyChecklist({ todays, overdue, review }: {
  todays: Assignment[];
  overdue: Assignment[];
  review: ReviewOverview | null;
}) {
  const newWordsDone = todays.length === 0;
  const reviewDue = review ? (review.due_count > 0 || Boolean(review.active_session_id)) : false;
  const hasDebt = overdue.length > 0;

  return (
    <div className="grid gap-3 sm:grid-cols-3">
      {/* Step 1: New Words */}
      <div className={cn("flex flex-col gap-2 rounded-2xl border bg-card p-5", !newWordsDone && "border-primary/40")}>
        <div className="flex items-center justify-between gap-2">
          <span className="inline-flex items-center gap-2 text-xs font-semibold tracking-wider uppercase text-muted-foreground">
            <BookOpenIcon className="size-3.5" aria-hidden="true" />
            1. Новые слова
          </span>
          {newWordsDone
            ? <CheckCircle2Icon className="size-4 text-success" aria-hidden="true" />
            : <ClockIcon className="size-4 text-primary" aria-hidden="true" />}
        </div>
        <p className="font-display text-xl font-semibold tracking-tight">
          {newWordsDone ? "На сегодня нет" : wordCount(todays.reduce((sum, a) => sum + a.word_count, 0))}
        </p>
        <p className="text-xs text-muted-foreground">
          {newWordsDone ? "Все сегодняшние слова пройдены или выходной." : "Изучите карточки и пройдите проверку на 80%."}
        </p>
      </div>

      {/* Step 2: Spaced Review */}
      <div id="review" className={cn("flex flex-col gap-2 rounded-2xl border bg-card p-5", reviewDue && "border-warning/50")}>
        <div className="flex items-center justify-between gap-2">
          <span className="inline-flex items-center gap-2 text-xs font-semibold tracking-wider uppercase text-muted-foreground">
            <RotateCcwIcon className="size-3.5" aria-hidden="true" />
            2. Повторение
          </span>
          {!reviewDue
            ? <CheckCircle2Icon className="size-4 text-success" aria-hidden="true" />
            : <ClockIcon className="size-4 text-warning-foreground" aria-hidden="true" />}
        </div>
        <p className="font-display text-xl font-semibold tabular-nums tracking-tight">
          {review ? (reviewDue ? `${review.due_count} к повторению` : "Очередь пуста") : "—"}
        </p>
        <p className="text-xs text-muted-foreground">
          {review?.next_due_at
            ? <>Следующее: <time dateTime={review.next_due_at}>{tashkentDateTime.format(new Date(review.next_due_at))}</time></>
            : reviewDue ? "Готово к запуску прямо сейчас." : "Слова появятся после первой проверки."}
        </p>
        {review && reviewDue && (
          <div className="mt-auto pt-2">
            {review.active_session_id ? (
              <Link href={`/account/review/${review.active_session_id}`} prefetch={false} className={buttonVariants({ variant: "outline", size: "sm", className: "w-full" })}>
                Продолжить
              </Link>
            ) : (
              <form action={startReview}>
                <Button variant="outline" size="sm" className="w-full">Повторить</Button>
              </form>
            )}
          </div>
        )}
      </div>

      {/* Step 3: Debt */}
      <div className={cn("flex flex-col gap-2 rounded-2xl border bg-card p-5", hasDebt && "border-destructive/40")}>
        <div className="flex items-center justify-between gap-2">
          <span className="inline-flex items-center gap-2 text-xs font-semibold tracking-wider uppercase text-muted-foreground">
            <AlertCircleIcon className="size-3.5" aria-hidden="true" />
            3. Задолженность
          </span>
          {!hasDebt
            ? <CheckCircle2Icon className="size-4 text-success" aria-hidden="true" />
            : <AlertCircleIcon className="size-4 text-destructive" aria-hidden="true" />}
        </div>
        <p className={cn("font-display text-xl font-semibold tabular-nums tracking-tight", hasDebt && "text-destructive")}>
          {hasDebt ? `${overdue.length} ${overdue.length === 1 ? "задание" : overdue.length < 5 ? "задания" : "заданий"}` : "Долгов нет"}
        </p>
        <p className="text-xs text-muted-foreground">
          {hasDebt ? "Прошлые задания не сгорают — их нужно закрыть." : "Все прошлые задания закрыты."}
        </p>
        {hasDebt && (
          <a href="#debt" className={buttonVariants({ variant: "outline", size: "sm", className: "mt-auto w-full" })}>
            Закрыть долги
          </a>
        )}
      </div>
    </div>
  );
}

function DebtRow({ item }: { item: Assignment }) {
  const { primary, secondary } = actions(item);
  return (
    <li className="flex flex-col gap-4 p-4 sm:flex-row sm:items-center sm:gap-6 sm:p-5">
      <div className="flex min-w-0 flex-1 items-center gap-4">
        <div className="flex w-14 shrink-0 flex-col items-center leading-none" aria-hidden="true">
          <span className="font-display text-4xl font-semibold tabular-nums tracking-tight">{item.day}</span>
          <span className="mt-1 text-xs text-muted-foreground">день</span>
        </div>
        <div className="flex min-w-0 flex-col gap-1">
          <span className="sr-only">День {item.day}.</span>
          <span className="font-medium">{wordCount(item.word_count)} · {item.group}</span>
          <span className="flex flex-wrap items-center gap-x-3 gap-y-1 text-sm text-muted-foreground">
            {item.date.split("-").reverse().join(".")}
            <StatusText tone="danger">Просрочено</StatusText>
            <span>{statusOf(item).label}</span>
          </span>
        </div>
      </div>
      <div className="flex flex-wrap gap-2 sm:shrink-0 [&>*]:flex-1 sm:[&>*]:flex-none">
        <Link href={primary.href} prefetch={false} className={buttonVariants()}>{primary.label}</Link>
        {secondary && <Link href={secondary.href} prefetch={false} className={buttonVariants({ variant: "outline" })}>{secondary.label}</Link>}
      </div>
    </li>
  );
}

export function StudentDashboard({ today, assignments, review }: {
  today: string; assignments: Assignment[]; review: ReviewOverview | null;
}) {
  const todays = assignments.filter((item) => item.date === today);
  const overdue = assignments.filter((item) => item.date < today);
  return (
    <div className="flex flex-col gap-5">
      <NextActionHero today={today} todays={todays} overdue={overdue} review={review} />
      <DailyChecklist todays={todays} overdue={overdue} review={review} />
      {review && <ProgressTile data={review} />}
      {overdue.length > 0 && (
        <section id="debt" aria-labelledby="debt-list-title" className="flex scroll-mt-24 flex-col gap-3">
          <SectionTitle><span id="debt-list-title">Задолженность по дням</span></SectionTitle>
          <ul className="flex flex-col divide-y overflow-hidden rounded-2xl border bg-card">
            {overdue.map((item) => <DebtRow key={item.id} item={item} />)}
          </ul>
        </section>
      )}
    </div>
  );
}
