import type { ReactNode } from "react";
import { CircleCheckIcon, CircleDashedIcon } from "lucide-react";
import { Card, CardContent } from "@/components/ui/card";
import { cn } from "@/lib/utils";

/** Progress line and the Russian prompt the learner answers from memory. */
export function QuestionPrompt({ question, total, prompt, context }: {
  question: number;
  total: number;
  prompt: string;
  context?: string | null;
}) {
  const percent = Math.round(((question - 1) / Math.max(total, 1)) * 100);
  return <div className="flex flex-col gap-4">
    <div className="flex flex-col gap-2">
      <div className="flex items-center justify-between text-sm">
        <span className="font-medium">Слово {question} из {total}</span>
        <span className="tabular-nums text-muted-foreground">{percent}%</span>
      </div>
      <div
        role="progressbar"
        aria-label="Ход проверки"
        aria-valuemin={0}
        aria-valuemax={total}
        aria-valuenow={question - 1}
        className="h-2 overflow-hidden rounded-full bg-muted"
      >
        <div className="h-full rounded-full bg-primary transition-[width] duration-300" style={{ width: `${percent}%` }} />
      </div>
    </div>
    <div className="flex flex-col gap-2 rounded-2xl bg-secondary/60 px-5 py-8 text-center">
      <span className="text-sm text-muted-foreground">Переведите на английский</span>
      <h2 className="text-3xl font-semibold tracking-tight break-words sm:text-4xl">{prompt}</h2>
      {context && <p className="text-muted-foreground">{context}</p>}
    </div>
  </div>;
}

/** White working surface that holds the current step of a session. */
export function SessionCard({ children, className }: { children: ReactNode; className?: string }) {
  return <Card className={cn("gap-6 py-5 shadow-sm sm:py-6", className)}>
    <CardContent className="flex flex-col gap-6 px-5 sm:px-6">{children}</CardContent>
  </Card>;
}

/** Outcome headline with a large score. */
export function ResultHeadline({ passed, title, correct, total, children }: {
  passed: boolean;
  title: string;
  correct: number;
  total: number;
  children?: ReactNode;
}) {
  const Icon = passed ? CircleCheckIcon : CircleDashedIcon;
  return <div className={cn(
    "flex flex-col items-center gap-3 rounded-2xl px-5 py-8 text-center",
    passed ? "bg-success/10" : "bg-accent",
  )}>
    <Icon aria-hidden="true" className={cn("size-10", passed ? "text-success" : "text-accent-foreground")} />
    <h2 className="text-2xl font-semibold tracking-tight">{title}</h2>
    <p className="text-4xl font-semibold tabular-nums tracking-tight">
      {correct}<span className="text-muted-foreground"> / {total}</span>
    </p>
    {children && <div className="text-muted-foreground">{children}</div>}
  </div>;
}

export function ActionRow({ children }: { children: ReactNode }) {
  return <div className="flex flex-col-reverse gap-2 sm:flex-row sm:flex-wrap sm:justify-end [&>*]:w-full sm:[&>*]:w-auto [&_button]:w-full">
    {children}
  </div>;
}
