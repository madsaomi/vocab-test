import Link from "next/link";
import type { ReactNode } from "react";
import { ArrowLeftIcon, CircleAlertIcon, CircleCheckIcon, InfoIcon } from "lucide-react";
import { cn } from "@/lib/utils";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { AnimatedNumber } from "./animated-number";

/** Page column: narrow for learner screens, wide for staff tables. */
export function Page({ width = "narrow", className, children }: {
  width?: "narrow" | "wide";
  className?: string;
  children: ReactNode;
}) {
  return <div className={cn("page-enter mx-auto flex w-full flex-col gap-8", width === "narrow" ? "max-w-2xl" : "max-w-5xl", className)}>
    {children}
  </div>;
}

export function BackLink({ href, children, prefetch }: { href: string; children: ReactNode; prefetch?: boolean }) {
  return <Link
    href={href}
    prefetch={prefetch}
    className="-ml-1 inline-flex min-h-11 w-fit items-center gap-1.5 rounded-lg px-1 text-sm font-medium text-muted-foreground hover:text-foreground"
  >
    <ArrowLeftIcon className="size-4" aria-hidden="true" />
    {children}
  </Link>;
}

export function PageHeader({ title, description, eyebrow, back, actions }: {
  title: ReactNode;
  description?: ReactNode;
  eyebrow?: ReactNode;
  back?: { href: string; label: string; prefetch?: boolean };
  actions?: ReactNode;
}) {
  return <header className="flex flex-col gap-3">
    {back && <BackLink href={back.href} prefetch={back.prefetch}>{back.label}</BackLink>}
    <div className="flex flex-wrap items-end justify-between gap-4">
      <div className="flex min-w-0 flex-col gap-1.5">
        {eyebrow && <p className="text-sm font-medium text-muted-foreground">{eyebrow}</p>}
        <h1 className="font-display text-3xl font-semibold tracking-tight sm:text-4xl">{title}</h1>
        {description && <p className="max-w-prose text-muted-foreground text-pretty">{description}</p>}
      </div>
      {actions && <div className="flex flex-wrap gap-2">{actions}</div>}
    </div>
  </header>;
}

const noticeIcons = { info: InfoIcon, error: CircleAlertIcon, success: CircleCheckIcon };

/** Status message. `role` defaults to alert for errors and status otherwise. */
export function Notice({ tone = "info", role, className, children }: {
  tone?: "info" | "error" | "success";
  role?: "alert" | "status";
  className?: string;
  children: ReactNode;
}) {
  const Icon = noticeIcons[tone];
  return <Alert
    role={role ?? (tone === "error" ? "alert" : "status")}
    variant={tone === "error" ? "destructive" : "default"}
    className={cn(
      "rounded-xl border-l-4 px-4 py-3 text-base",
      tone === "error" && "border-destructive/25 border-l-destructive bg-card",
      tone === "success" && "border-success/25 border-l-success bg-card text-success",
      tone === "info" && "border-border border-l-primary bg-card",
      className,
    )}
  >
    <Icon aria-hidden="true" />
    <AlertDescription className="text-current/90 text-pretty">{children}</AlertDescription>
  </Alert>;
}

export function SectionTitle({ children, description, as: Tag = "h2" }: {
  children: ReactNode;
  description?: ReactNode;
  as?: "h2" | "h3";
}) {
  return <div className="flex flex-col gap-1">
    <Tag className={cn("font-display font-semibold tracking-tight", Tag === "h2" ? "text-2xl" : "text-lg")}>{children}</Tag>
    {description && <p className="text-sm text-muted-foreground">{description}</p>}
  </div>;
}

/** Titled panel for a staff form or table: flat surface, hairline border, no shadow. */
export function Panel({ title, description, actions, className, children }: {
  title?: ReactNode;
  description?: ReactNode;
  actions?: ReactNode;
  className?: string;
  children: ReactNode;
}) {
  return <section className={cn("flex flex-col gap-5 rounded-2xl border bg-card p-5 sm:p-6", className)}>
    {(title || actions) && <div className="flex flex-wrap items-start justify-between gap-3">
      {title && <SectionTitle as="h2" description={description}>{title}</SectionTitle>}
      {actions && <div className="flex flex-wrap gap-2">{actions}</div>}
    </div>}
    {children}
  </section>;
}

export const formStack = "flex flex-col gap-4";
export const formGrid = "grid gap-4 sm:grid-cols-2";

export function EmptyState({ children }: { children: ReactNode }) {
  return <p className="border-t py-4 text-muted-foreground">{children}</p>;
}

/** Number with a label; used inside a divided row, so it carries no box of its own. */
export function Stat({ label, value, hint }: { label: ReactNode; value: ReactNode; hint?: ReactNode }) {
  return <div className="flex flex-col gap-0.5">
    <span className="font-display text-3xl font-semibold tabular-nums tracking-tight">
      {typeof value === "number" ? <AnimatedNumber value={value} /> : value}
    </span>
    <span className="text-sm text-muted-foreground">{label}</span>
    {hint && <span className="text-xs text-muted-foreground">{hint}</span>}
  </div>;
}

const statusTones = {
  neutral: "text-muted-foreground before:bg-muted-foreground/60",
  danger: "text-destructive before:bg-destructive",
  success: "text-success before:bg-success",
  warning: "text-warning-foreground before:bg-warning",
};

/** Status as coloured text with a dot, not a pill. */
export function StatusText({ tone = "neutral", children }: { tone?: keyof typeof statusTones; children: ReactNode }) {
  return <span className={cn(
    "inline-flex items-center gap-1.5 text-sm font-medium before:size-1.5 before:rounded-full before:content-['']",
    statusTones[tone],
  )}>{children}</span>;
}
