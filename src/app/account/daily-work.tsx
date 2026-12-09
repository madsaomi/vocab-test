import Link from "next/link";
import { BookOpenIcon, CalendarClockIcon } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { buttonVariants } from "@/components/ui/button";
import { EmptyState, SectionTitle } from "@/components/app/page";
import { cn } from "@/lib/utils";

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

function wordCount(count: number) {
  const mod10 = count % 10;
  const mod100 = count % 100;
  if (mod10 === 1 && mod100 !== 11) return `${count} слово`;
  if (mod10 >= 2 && mod10 <= 4 && (mod100 < 12 || mod100 > 14)) return `${count} слова`;
  return `${count} слов`;
}

function AssignmentCard({ item, overdue }: { item: Assignment; overdue: boolean }) {
  const path = `/account/assignments/${item.id}`;
  const primary = item.assessment_finished
    ? { href: `${path}/followup`, label: item.followup_state ? followupLabels[item.followup_state] : "Разобрать ошибки" }
    : { href: `${path}/check`, label: item.assessment_started ? "Продолжить проверку" : "Начать проверку" };
  return <li className="flex flex-col gap-4 rounded-xl border bg-card p-4 sm:flex-row sm:items-center sm:justify-between">
    <div className="flex min-w-0 items-start gap-3">
      <span aria-hidden="true" className={cn(
        "grid size-11 shrink-0 place-items-center rounded-lg",
        overdue ? "bg-destructive/10 text-destructive" : "bg-secondary text-secondary-foreground",
      )}>
        {overdue ? <CalendarClockIcon className="size-5" /> : <BookOpenIcon className="size-5" />}
      </span>
      <div className="flex min-w-0 flex-col gap-1">
        <div className="flex flex-wrap items-center gap-2">
          <span className="font-semibold">День {item.day}</span>
          {overdue && <Badge variant="destructive">Просрочено</Badge>}
          {item.assessment_finished && !overdue && <Badge variant="secondary">Проверка пройдена</Badge>}
        </div>
        <span className="text-sm text-muted-foreground">
          {item.date.split("-").reverse().join(".")} · {item.group} · {wordCount(item.word_count)}
        </span>
      </div>
    </div>
    <div className="flex flex-wrap gap-2 sm:shrink-0">
      {!item.assessment_started && <Link href={`${path}/study`} prefetch={false} className={buttonVariants({ variant: "outline" })}>Изучить</Link>}
      <Link href={primary.href} prefetch={false} className={buttonVariants()}>{primary.label}</Link>
    </div>
  </li>;
}

export function DailyWork({ today, assignments }: { today: string; assignments: Assignment[] }) {
  const sections = [
    { title: "Новые слова сегодня", overdue: false, items: assignments.filter((item) => item.date === today), empty: "На сегодня новых слов нет." },
    { title: "Задолженность", overdue: true, items: assignments.filter((item) => item.date < today), empty: "Просроченных заданий нет." },
  ];
  return <>{sections.map(({ title, items, empty, overdue }) => <section key={title} className="flex flex-col gap-3">
    <SectionTitle>{title}</SectionTitle>
    {items.length === 0
      ? <EmptyState>{empty}</EmptyState>
      : <ul className="flex flex-col gap-3">
        {items.map((item) => <AssignmentCard key={item.id} item={item} overdue={overdue} />)}
      </ul>}
  </section>)}</>;
}
