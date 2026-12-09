import Link from "next/link";
import { buttonVariants } from "@/components/ui/button";
import { SectionTitle, StatusText } from "@/components/app/page";
import { cn } from "@/lib/utils";
import { ProgressTile, ReviewTile, tile, type ReviewOverview } from "./review/overview";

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

/**
 * Every listed assignment is still open (completed ones are not returned), so a finished
 * check here means the pass mark was missed: never show it as passed (SPEC §4, §5).
 */
function statusOf(item: Assignment): { label: string; tone: "neutral" | "warning" } {
  if (item.assessment_finished) {
    const labels = { correction: "Идёт разбор ошибок", retake: "Повторная проверка", pause: "Перерыв после двух попыток", result: "Порог пока не набран" };
    return { label: item.followup_state ? labels[item.followup_state] : "Порог не набран, нужен разбор ошибок", tone: "warning" };
  }
  return { label: item.assessment_started ? "Проверка начата" : "Не начато", tone: "neutral" };
}

const longDate = new Intl.DateTimeFormat("ru-RU", { weekday: "long", day: "numeric", month: "long", timeZone: "UTC" });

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

/** The main tile: today's date and today's new words, with the study and check actions (SPEC §4). */
function TodayTile({ today, items }: { today: string; items: Assignment[] }) {
  const date = longDate.format(new Date(`${today}T00:00:00Z`));
  if (items.length === 0) {
    return <section
      aria-labelledby="today-title"
      className="flex flex-col gap-3 rounded-3xl border bg-card p-5 sm:col-span-2 sm:flex-row sm:items-center sm:justify-between sm:gap-8 sm:p-6"
    >
      <div className="flex flex-col gap-1">
        <h2 id="today-title" className="text-xs font-medium tracking-wider uppercase text-muted-foreground">Сегодня</h2>
        <p className="font-display text-2xl font-semibold tracking-tight first-letter:uppercase sm:text-3xl">
          <time dateTime={today}>{date}</time>
        </p>
      </div>
      <p className="max-w-sm text-sm text-muted-foreground">
        Новых слов сегодня нет. Хорошее время повторить слова и закрыть долги.
      </p>
    </section>;
  }

  return <section aria-labelledby="today-title" className="flex flex-col gap-5 rounded-3xl bg-primary p-6 text-primary-foreground sm:col-span-2 sm:p-8 lg:row-span-2">
    <div className="flex flex-col gap-1">
      <h2 id="today-title" className="text-xs font-medium tracking-wider uppercase text-primary-foreground/70">Сегодня</h2>
      <p className="font-display text-2xl font-semibold tracking-tight first-letter:uppercase sm:text-3xl">
        <time dateTime={today}>{date}</time>
      </p>
    </div>
    <ul className="mt-auto flex flex-col divide-y divide-primary-foreground/15">
      {items.map((item) => {
        const { primary, secondary } = actions(item);
        const status = statusOf(item);
        return <li key={item.id} className="flex flex-col gap-4 py-4 first:pt-0 last:pb-0">
          <div className="flex flex-wrap items-end justify-between gap-x-4 gap-y-1">
            <p className="flex flex-col">
              <span className="text-sm text-primary-foreground/70">День {item.day} · {item.group}</span>
              <span className="font-display text-5xl font-semibold tabular-nums tracking-tight sm:text-6xl">{wordCount(item.word_count)}</span>
            </p>
            <span className="flex items-center gap-2 pb-2 text-sm font-medium">
              <span aria-hidden="true" className={cn("size-2 rounded-full", status.tone === "warning" ? "bg-warning" : "bg-primary-foreground/60")} />{status.label}
            </span>
          </div>
          <div className="flex flex-wrap gap-2 [&>*]:flex-1 sm:[&>*]:flex-none">
            <Link href={primary.href} prefetch={false} className={cn(buttonVariants({ size: "lg" }), "lift bg-primary-foreground text-primary hover:bg-primary-foreground/90")}>{primary.label}</Link>
            {secondary && <Link href={secondary.href} prefetch={false} className={cn(buttonVariants({ variant: "outline", size: "lg" }), "border-primary-foreground/30 bg-transparent text-primary-foreground hover:bg-primary-foreground/10 hover:text-primary-foreground dark:bg-transparent")}>{secondary.label}</Link>}
          </div>
        </li>;
      })}
    </ul>
  </section>;
}

/** Debt is shown apart from new words and review, and never written off (SPEC §3). */
function DebtTile({ count }: { count: number }) {
  return <section aria-labelledby="debt-title" className={cn(tile, count > 0 && "border-destructive/40")}>
    <h2 id="debt-title" className="text-xs font-medium tracking-wider uppercase text-muted-foreground">Задолженность</h2>
    {count > 0
      ? <>
        <p className="flex items-baseline gap-2">
          <span className="font-display text-5xl font-semibold tabular-nums tracking-tight text-destructive">{count}</span>
          <span className="text-muted-foreground">{count === 1 ? "задание" : count < 5 ? "задания" : "заданий"}</span>
        </p>
        <a href="#debt" className={cn(buttonVariants({ variant: "outline" }), "mt-auto w-full")}>Закрыть долги</a>
      </>
      : <>
        <p className="font-display text-2xl font-semibold tracking-tight">Долгов нет</p>
        <StatusText tone="success">Все прошлые задания закрыты</StatusText>
      </>}
  </section>;
}

function DebtRow({ item }: { item: Assignment }) {
  const { primary, secondary } = actions(item);
  return <li className="flex flex-col gap-4 p-4 sm:flex-row sm:items-center sm:gap-6 sm:p-5">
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
  </li>;
}

export function StudentDashboard({ today, assignments, review }: {
  today: string; assignments: Assignment[]; review: ReviewOverview | null;
}) {
  const todays = assignments.filter((item) => item.date === today);
  const overdue = assignments.filter((item) => item.date < today);
  const hasToday = todays.length > 0;
  return <>
    <div className={cn("grid gap-3 sm:grid-cols-2", hasToday && "lg:grid-cols-3")}>
      <TodayTile today={today} items={todays} />
      {review && <ReviewTile data={review} emphasize={!hasToday} />}
      <DebtTile count={overdue.length} />
      {review && <ProgressTile data={review} fullSpan={hasToday ? "lg:col-span-3" : ""} />}
    </div>
    {overdue.length > 0 && <section id="debt" aria-labelledby="debt-list-title" className="flex scroll-mt-24 flex-col gap-3">
      <SectionTitle><span id="debt-list-title">Задолженность по дням</span></SectionTitle>
      <ul className="flex flex-col divide-y overflow-hidden rounded-2xl border bg-card">
        {overdue.map((item) => <DebtRow key={item.id} item={item} />)}
      </ul>
    </section>}
  </>;
}
