import type { ReactNode } from "react";
import { cn } from "@/lib/utils";
import { AnimatedNumber } from "@/components/app/animated-number";

/** Segmented progress (one segment per word) and the Russian prompt on the navy tile used for "Today". */
export function QuestionPrompt({ question, total, prompt, context }: {
  question: number;
  total: number;
  prompt: string;
  context?: string | null;
}) {
  const done = Math.max(0, question - 1);
  const segments = Math.max(total, 1);
  return <div className="flex flex-col gap-6">
    <div className="flex flex-col gap-2">
      <div className="flex items-baseline justify-between text-sm">
        <span className="font-medium">Слово {question} из {total}</span>
      </div>
      <div
        role="progressbar"
        aria-label="Ход проверки"
        aria-valuemin={0}
        aria-valuemax={total}
        aria-valuenow={done}
        className="flex h-1.5 gap-1"
      >
        {segments <= 40
          ? Array.from({ length: segments }, (_, index) => <span
            key={index}
            className={cn("flex-1 rounded-full transition-colors duration-300",
              index < done ? "bg-primary" : index === done ? "bg-primary/35" : "bg-muted")}
          />)
          : <span className="flex-1 overflow-hidden rounded-full bg-muted">
            <span className="block h-full rounded-full bg-primary" style={{ width: `${(done / segments) * 100}%` }} />
          </span>}
      </div>
    </div>
    <div key={question} className="flex flex-col gap-3 rounded-2xl bg-primary px-6 py-10 text-center text-primary-foreground animate-in fade-in zoom-in-[0.98] duration-300 sm:py-14">
      <span className="text-sm text-primary-foreground/70">Переведите на английский</span>
      <h2 className="font-display text-4xl font-semibold tracking-tight break-words sm:text-6xl">{prompt}</h2>
      {context && <p className="text-primary-foreground/80 italic">{context}</p>}
    </div>
  </div>;
}

/** Working surface that holds the current step of a session. */
export function SessionCard({ children, className }: { children: ReactNode; className?: string }) {
  return <div className={cn("flex flex-col gap-6 rounded-3xl border bg-card p-4 sm:p-6", className)}>
    {children}
  </div>;
}

/** Outcome: the score sits inside a ring, with a tick at the pass mark when there is one. */
export function ResultHeadline({ passed, title, correct, total, required, children }: {
  passed: boolean;
  title: string;
  correct: number;
  total: number;
  required?: number;
  children?: ReactNode;
}) {
  const r = 70;
  const length = 2 * Math.PI * r;
  const share = total > 0 ? correct / total : 0;
  const mark = required && total > 0 ? (required / total) * 360 : null;
  return <div className="flex flex-col items-center gap-3 border-b pb-6 pt-2 text-center">
    <div className="relative grid size-44 place-items-center">
      <svg viewBox="0 0 160 160" className="absolute inset-0 -rotate-90" aria-hidden="true">
        <circle cx="80" cy="80" r={r} fill="none" strokeWidth="12" className="stroke-muted" />
        {share > 0 && <circle cx="80" cy="80" r={r} fill="none" strokeWidth="12" strokeLinecap="round"
          strokeDasharray={`${length * share} ${length}`}
          className={cn("ring-draw", passed ? "stroke-success" : "stroke-warning")} />}
        {mark !== null && <line x1="140" y1="80" x2="158" y2="80" strokeWidth="3" strokeLinecap="round"
          className="stroke-foreground" transform={`rotate(${mark} 80 80)`} />}
      </svg>
      <p className="font-display text-5xl font-semibold tabular-nums tracking-tight">
        <AnimatedNumber value={correct} /><span className="text-2xl text-muted-foreground">/{total}</span>
      </p>
    </div>
    <h2 className={cn(
      "inline-flex items-center gap-2 text-base font-semibold before:size-2 before:rounded-full before:content-['']",
      passed ? "text-success before:bg-success" : "text-warning-foreground before:bg-warning",
    )}>{title}</h2>
    {children && <div className="max-w-sm text-muted-foreground text-pretty">{children}</div>}
  </div>;
}

/** Session buttons; on phones they float in a glass dock at the bottom of the screen. */
export function ActionRow({ children, align = "end" }: { children: ReactNode; align?: "end" | "center" }) {
  return <div className={cn(
    "action-dock flex flex-col-reverse gap-2 sm:flex-row sm:flex-wrap [&>*]:w-full sm:[&>*]:w-auto [&_button]:w-full",
    align === "center" ? "sm:justify-center" : "sm:justify-end",
  )}>
    {children}
  </div>;
}
