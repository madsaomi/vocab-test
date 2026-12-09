import Link from "next/link";
import { RepeatIcon } from "lucide-react";
import { Button, buttonVariants } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle, CardDescription } from "@/components/ui/card";
import { SectionTitle, Stat } from "@/components/app/page";
import { startReview } from "./actions";

const intervalLabels = {
  "2h": "Первая ступень",
  "2d": "Вторая ступень",
  "7d": "Третья ступень",
  "30d": "Четвёртая ступень",
  "60d": "Длительное повторение",
};

const tashkentDateTime = new Intl.DateTimeFormat("ru-RU", {
  dateStyle: "medium", timeStyle: "short", timeZone: "Asia/Tashkent",
});

function formatDuration(minutes: number) {
  if (minutes % 1440 === 0) return `${minutes / 1440} дн.`;
  if (minutes % 60 === 0) return `${minutes / 60} ч`;
  return `${minutes} мин`;
}

export type ReviewOverview = {
  due_count: number;
  next_due_at: string | null;
  active_session_id: string | null;
  mastered_count: number;
  intervals: { interval: keyof typeof intervalLabels; minutes?: number; correct: number; total: number }[];
};

export function ReviewOverviewPanel({ data }: { data: ReviewOverview }) {
  return <section id="review" className="flex flex-col gap-3">
    <SectionTitle>Повторение</SectionTitle>
    <Card className="gap-5 py-5">
      <CardHeader className="px-5">
        <div className="flex items-start gap-3">
          <span aria-hidden="true" className="grid size-11 shrink-0 place-items-center rounded-lg bg-accent text-accent-foreground">
            <RepeatIcon className="size-5" />
          </span>
          <div className="flex flex-col gap-1">
            <CardTitle className="text-lg font-semibold">
              {data.due_count > 0 ? `Слов к повторению сейчас — ${data.due_count}` : "Сейчас слов к повторению нет"}
            </CardTitle>
            {data.next_due_at && <CardDescription>
              Ближайшее повторение — <time dateTime={data.next_due_at}>{tashkentDateTime.format(new Date(data.next_due_at))}</time> по Ташкенту.
            </CardDescription>}
          </div>
        </div>
      </CardHeader>
      <CardContent className="flex flex-col gap-5 px-5">
        {data.active_session_id
          ? <Link href={`/account/review/${data.active_session_id}`} prefetch={false} className={buttonVariants({ className: "w-full sm:w-fit" })}>Продолжить повторение</Link>
          : data.due_count > 0 && <form action={startReview}><Button className="w-full sm:w-fit">Повторить</Button></form>}
        <div className="grid grid-cols-2 gap-3">
          <Stat label="К повторению" value={data.due_count} />
          <Stat label="Окончательно выучено" value={data.mastered_count} />
        </div>
        <div className="flex flex-col gap-3">
          <h3 className="font-semibold">Результаты повторения</h3>
          {data.intervals.length > 0 ? <ul className="flex flex-col gap-3">
            {data.intervals.map(({ interval, minutes, correct, total }) => {
              const percent = total > 0 ? Math.round(correct * 100 / total) : null;
              return <li key={interval} className="flex flex-col gap-1.5">
                <div className="flex flex-wrap items-baseline justify-between gap-x-3 text-sm">
                  <span className="font-medium">
                    {intervalLabels[interval]}
                    {minutes ? <span className="font-normal text-muted-foreground"> · сейчас {formatDuration(minutes)}</span> : null}
                  </span>
                  <span className="tabular-nums text-muted-foreground">
                    {percent === null ? "Нет данных" : `${percent}% · ${correct} из ${total}`}
                  </span>
                </div>
                <div className="h-2 overflow-hidden rounded-full bg-muted" aria-hidden="true">
                  <div className="h-full rounded-full bg-primary" style={{ width: `${percent ?? 0}%` }} />
                </div>
              </li>;
            })}
          </ul> : <p className="text-sm text-muted-foreground">Пока нет результатов.</p>}
        </div>
      </CardContent>
    </Card>
  </section>;
}
