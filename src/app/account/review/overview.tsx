import Link from "next/link";
import { Button, buttonVariants } from "@/components/ui/button";
import { AnimatedNumber } from "@/components/app/animated-number";
import { cn } from "@/lib/utils";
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

export const tile = "flex flex-col gap-3 rounded-3xl border bg-card p-5 sm:p-6";

/** Review queue tile: how many words are due now and the next due time (SPEC §4, §7). */
export function ReviewTile({ data, emphasize = false }: { data: ReviewOverview; emphasize?: boolean }) {
  const ctaVariant = emphasize ? "default" : "outline";
  return <section id="review" aria-labelledby="review-title" className={tile}>
    <h2 id="review-title" className="text-xs font-medium tracking-wider uppercase text-muted-foreground">Повторение</h2>
    <p className="flex items-baseline gap-2">
      <AnimatedNumber value={data.due_count} className="font-display text-5xl font-semibold tabular-nums tracking-tight" />
      <span className="text-muted-foreground">к повторению</span>
    </p>
    <p className="text-sm text-muted-foreground">
      {data.next_due_at
        ? <>Ближайшее — <time dateTime={data.next_due_at}>{tashkentDateTime.format(new Date(data.next_due_at))}</time></>
        : data.due_count > 0 ? "Можно начинать." : "Сейчас слов к повторению нет."}
    </p>
    {(data.active_session_id || data.due_count > 0) && <div className="mt-auto pt-1">
      {data.active_session_id
        ? <Link href={`/account/review/${data.active_session_id}`} prefetch={false} className={buttonVariants({ variant: ctaVariant, className: "lift w-full" })}>Продолжить повторение</Link>
        : <form action={startReview}><Button variant={ctaVariant} className="lift w-full">Повторить</Button></form>}
    </div>}
  </section>;
}

function Ring({ percent }: { percent: number | null }) {
  const r = 26;
  const length = 2 * Math.PI * r;
  return <svg viewBox="0 0 64 64" className="size-16 shrink-0 -rotate-90" aria-hidden="true">
    <circle cx="32" cy="32" r={r} fill="none" strokeWidth="7" className="stroke-muted" />
    {percent !== null && percent > 0 && <circle
      cx="32" cy="32" r={r} fill="none" strokeWidth="7" strokeLinecap="round"
      strokeDasharray={`${length * percent / 100} ${length}`}
      className={cn("ring-draw", percent >= 80 ? "stroke-success" : percent >= 50 ? "stroke-primary" : "stroke-warning")}
    />}
  </svg>;
}

/**
 * Progress: words mastered for good, then delayed-recall accuracy per interval
 * with its denominator, never a bare count of viewed cards (SPEC §1, §7, §9).
 */
export function ProgressTile({ data }: { data: ReviewOverview }) {
  const { intervals } = data;
  const hasAnyResults = intervals.some(({ total }) => total > 0);
  return (
    <section aria-labelledby="progress-title" className={cn(tile, "gap-5 lg:flex-row lg:items-center lg:gap-8")}>
      <div className="flex flex-col gap-1 lg:w-52 lg:shrink-0 lg:border-r lg:pr-8">
        <h2 id="progress-title" className="text-xs font-semibold tracking-wider uppercase text-muted-foreground">
          Выучено навсегда
        </h2>
        <AnimatedNumber value={data.mastered_count} className="font-display text-5xl font-semibold tabular-nums tracking-tight" />
        <p className="text-xs text-muted-foreground">слов прошли все ступени</p>
      </div>
      <div className="flex min-w-0 flex-1 flex-col gap-3">
        <div className="flex flex-wrap items-baseline justify-between gap-2">
          <h3 className="text-xs font-semibold tracking-wider uppercase text-muted-foreground">
            Лестница интервального повторения
          </h3>
          {!hasAnyResults && (
            <span className="text-xs text-muted-foreground">Точность появится после первых повторений</span>
          )}
        </div>
        {intervals.length === 0 ? (
          <p className="text-sm text-muted-foreground">Пока нет результатов.</p>
        ) : !hasAnyResults ? (
          <ol className="grid grid-cols-2 gap-2.5 min-[34rem]:grid-cols-3 lg:grid-cols-5">
            {intervals.map(({ interval, minutes }, idx) => (
              <li key={interval} className="flex flex-col gap-1.5 rounded-xl bg-muted/50 px-3 py-2.5">
                <div className="flex items-center justify-between gap-2">
                  <span className="inline-flex size-5 items-center justify-center rounded-full bg-primary/10 text-xs font-semibold text-primary tabular-nums">
                    {idx + 1}
                  </span>
                  {minutes ? (
                    <span className="text-xs font-semibold tabular-nums text-foreground/80">{formatDuration(minutes)}</span>
                  ) : null}
                </div>
                <span className="text-xs font-medium text-muted-foreground">{intervalLabels[interval]}</span>
              </li>
            ))}
          </ol>
        ) : (
          <ul className="grid grid-cols-2 gap-x-4 gap-y-5 min-[34rem]:grid-cols-3 lg:grid-cols-5">
            {intervals.map(({ interval, minutes, correct, total }) => {
              const percent = total > 0 ? Math.round(correct * 100 / total) : null;
              return (
                <li key={interval} className="flex flex-col items-center gap-2 text-center">
                  <div className="relative grid place-items-center">
                    <Ring percent={percent} />
                    <span className="absolute font-display text-sm font-semibold tabular-nums" aria-hidden="true">
                      {percent === null ? "—" : `${percent}%`}
                    </span>
                  </div>
                  <div className="flex min-w-0 flex-col items-center text-sm">
                    <span className="font-medium">{intervalLabels[interval]}</span>
                    <span className="text-muted-foreground tabular-nums">
                      {percent === null ? "Нет данных" : `${correct} из ${total}`}
                    </span>
                    {minutes ? <span className="text-xs tabular-nums text-muted-foreground">{formatDuration(minutes)}</span> : null}
                  </div>
                </li>
              );
            })}
          </ul>
        )}
      </div>
    </section>
  );
}
