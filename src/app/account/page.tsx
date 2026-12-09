import Link from "next/link";
import { redirect } from "next/navigation";
import type { ComponentType } from "react";
import { BookMarkedIcon, ChevronRightIcon, KeyRoundIcon, SettingsIcon, UsersIcon, WalletCardsIcon, GraduationCapIcon } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button, buttonVariants } from "@/components/ui/button";
import { Notice, Page, PageHeader, SectionTitle } from "@/components/app/page";
import { DailyWork } from "./daily-work";
import { ReviewOverviewPanel } from "./review/overview";
import { signOutEverywhere } from "../actions";
import { isRateLimited, RATE_LIMITED_MESSAGE, RATE_LIMITED_NOTICE } from "../../server/rate-limit";
import { accountRoles, currentAccount, supabase } from "../../server/supabase";

type NavItem = { href: string; title: string; description: string; icon: ComponentType<{ className?: string }> };

function NavCards({ label, items }: { label: string; items: NavItem[] }) {
  return <nav aria-label={label} className="flex flex-col gap-3">
    <SectionTitle>{label}</SectionTitle>
    <ul className="grid gap-3 sm:grid-cols-2">
      {items.map(({ href, title, description, icon: Icon }) => <li key={href}>
        <Link href={href} prefetch={false} className="group flex h-full items-center gap-3 rounded-xl border bg-card p-4 transition-colors hover:border-primary/30 hover:bg-secondary/40">
          <span aria-hidden="true" className="grid size-11 shrink-0 place-items-center rounded-lg bg-secondary text-secondary-foreground">
            <Icon className="size-5" />
          </span>
          <span className="flex min-w-0 flex-1 flex-col">
            <span className="font-semibold">{title}</span>
            <span className="text-sm text-muted-foreground">{description}</span>
          </span>
          <ChevronRightIcon aria-hidden="true" className="size-4 text-muted-foreground transition-transform group-hover:translate-x-0.5" />
        </Link>
      </li>)}
    </ul>
  </nav>;
}

export default async function Account({ searchParams }: { searchParams: Promise<{ status?: string; notice?: string }> }) {
  const { status, notice } = await searchParams;
  const client = await supabase(true);
  const account = await currentAccount(client);
  if (!account) redirect("/");
  const { data: roles, error } = await accountRoles(client, account.id);
  if (error) throw new Error("Role lookup failed");
  const has = (role: string) => roles.some((item) => item.role === role);
  const [daily, review] = has("student")
    ? await Promise.all([client.rpc("my_daily_work"), client.rpc("review_overview")])
    : [null, null];
  // SPEC §12: over the request limit the cabinet still opens and asks to wait instead of failing.
  const rateLimited = notice === RATE_LIMITED_NOTICE || isRateLimited(daily?.error);
  if (daily?.error && !isRateLimited(daily.error)) throw new Error("Daily assignment lookup failed");
  if (review?.error) throw new Error("Review overview lookup failed");
  const labels: Record<string, string> = {
    student: "Ученик", teacher: "Преподаватель", manager: "Менеджер", admin: "Администратор",
  };

  const staff: NavItem[] = [
    ...(has("teacher") ? [{ href: "/teacher", title: "Отчёты по группам", description: "Точность, ошибки и устные проверки", icon: GraduationCapIcon }] : []),
    ...(has("manager") ? [{ href: "/manager", title: "Задолженность учеников", description: "Долги, родители и уведомления", icon: WalletCardsIcon }] : []),
  ];
  const admin: NavItem[] = has("admin") ? [
    { href: "/admin/groups", title: "Учебные группы", description: "Состав, преподаватели и календари", icon: UsersIcon },
    { href: "/admin/vocabulary", title: "Импорт словаря", description: "Загрузка XLSX и публикация слов", icon: BookMarkedIcon },
    { href: "/admin/review", title: "Настройки повторения", description: "Интервалы, сессии и уровни CEFR", icon: SettingsIcon },
  ] : [];

  return <Page>
    <PageHeader
      title={account.display_name}
      eyebrow={<span className="flex flex-wrap gap-1.5">
        {roles.map(({ role }) => <Badge key={role} variant="secondary">{labels[role]}</Badge>)}
      </span>}
    />
    {rateLimited && <Notice tone="error">{RATE_LIMITED_MESSAGE}</Notice>}
    {status === "revoke" && <Notice tone="error">Не удалось завершить сессии. Попробуйте снова.</Notice>}
    {daily?.data && <DailyWork today={daily.data.today} assignments={daily.data.assignments} />}
    {review && <ReviewOverviewPanel data={review.data} />}
    {staff.length > 0 && <NavCards label="Работа с учениками" items={staff} />}
    {admin.length > 0 && <NavCards label="Администрирование" items={admin} />}
    <section className="flex flex-col gap-3 border-t pt-6">
      <SectionTitle as="h2">Аккаунт</SectionTitle>
      <div className="flex flex-col gap-2 sm:flex-row">
        <Link href="/password" className={buttonVariants({ variant: "outline" })}>
          <KeyRoundIcon data-icon="inline-start" aria-hidden="true" />Сменить пароль
        </Link>
        <form action={signOutEverywhere}>
          <Button variant="ghost" className="w-full text-destructive hover:text-destructive">Выйти на всех устройствах</Button>
        </form>
      </div>
    </section>
  </Page>;
}
