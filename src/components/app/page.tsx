import Link from "next/link";
import type { ReactNode } from "react";
import { ArrowLeftIcon, CircleAlertIcon, CircleCheckIcon, InfoIcon } from "lucide-react";
import { cn } from "@/lib/utils";
import { Alert, AlertDescription } from "@/components/ui/alert";

/** Page column: narrow for learner screens, wide for staff tables. */
export function Page({ width = "narrow", className, children }: {
  width?: "narrow" | "wide";
  className?: string;
  children: ReactNode;
}) {
  return <div className={cn("mx-auto flex w-full flex-col gap-6", width === "narrow" ? "max-w-2xl" : "max-w-5xl", className)}>
    {children}
  </div>;
}

export function BackLink({ href, children, prefetch }: { href: string; children: ReactNode; prefetch?: boolean }) {
  return <Link
    href={href}
    prefetch={prefetch}
    className="inline-flex min-h-11 w-fit items-center gap-1.5 rounded-lg text-sm font-medium text-muted-foreground hover:text-foreground"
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
  return <header className="flex flex-col gap-2">
    {back && <BackLink href={back.href} prefetch={back.prefetch}>{back.label}</BackLink>}
    <div className="flex flex-wrap items-end justify-between gap-3">
      <div className="flex min-w-0 flex-col gap-1">
        {eyebrow && <p className="text-sm font-medium text-muted-foreground">{eyebrow}</p>}
        <h1 className="text-2xl font-semibold tracking-tight sm:text-3xl">{title}</h1>
        {description && <p className="text-muted-foreground">{description}</p>}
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
      "px-4 py-3 text-base",
      tone === "error" && "border-destructive/30 bg-destructive/5",
      tone === "success" && "border-success/30 bg-success/8 text-success",
      tone === "info" && "border-primary/15 bg-secondary/60",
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
  return <div className="flex flex-col gap-0.5">
    <Tag className="text-lg font-semibold tracking-tight">{children}</Tag>
    {description && <p className="text-sm text-muted-foreground">{description}</p>}
  </div>;
}

/** Titled white panel for a staff form or table. */
export function Panel({ title, description, actions, className, children }: {
  title?: ReactNode;
  description?: ReactNode;
  actions?: ReactNode;
  className?: string;
  children: ReactNode;
}) {
  return <section className={cn("flex flex-col gap-4 rounded-xl border bg-card p-5", className)}>
    {(title || actions) && <div className="flex flex-wrap items-start justify-between gap-3">
      {title && <SectionTitle description={description}>{title}</SectionTitle>}
      {actions && <div className="flex flex-wrap gap-2">{actions}</div>}
    </div>}
    {children}
  </section>;
}

export const formStack = "flex flex-col gap-4";
export const formGrid = "grid gap-4 sm:grid-cols-2";

export function EmptyState({ children }: { children: ReactNode }) {
  return <p className="rounded-xl border border-dashed px-4 py-6 text-center text-sm text-muted-foreground">{children}</p>;
}

export function Stat({ label, value, hint }: { label: ReactNode; value: ReactNode; hint?: ReactNode }) {
  return <div className="flex flex-col gap-1 rounded-xl border bg-card p-4">
    <span className="text-sm text-muted-foreground">{label}</span>
    <span className="text-2xl font-semibold tabular-nums tracking-tight">{value}</span>
    {hint && <span className="text-xs text-muted-foreground">{hint}</span>}
  </div>;
}
