import { redirect } from "next/navigation";
import { DailyWork } from "./daily-work";
import { ReviewOverviewPanel } from "./review/overview";
import { signOutEverywhere } from "../actions";
import { isRateLimited, RATE_LIMITED_MESSAGE, RATE_LIMITED_NOTICE } from "../../server/rate-limit";
import { accountRoles, currentAccount, supabase } from "../../server/supabase";

export default async function Account({ searchParams }: { searchParams: Promise<{ status?: string; notice?: string }> }) {
  const { status, notice } = await searchParams;
  const client = await supabase(true);
  const account = await currentAccount(client);
  if (!account) redirect("/");
  const { data: roles, error } = await accountRoles(client, account.id);
  if (error) throw new Error("Role lookup failed");
  const [daily, review] = roles.some(({ role }) => role === "student")
    ? await Promise.all([client.rpc("my_daily_work"), client.rpc("review_overview")])
    : [null, null];
  // SPEC §12: over the request limit the cabinet still opens and asks to wait instead of failing.
  const rateLimited = notice === RATE_LIMITED_NOTICE || isRateLimited(daily?.error);
  if (daily?.error && !isRateLimited(daily.error)) throw new Error("Daily assignment lookup failed");
  if (review?.error) throw new Error("Review overview lookup failed");
  const labels: Record<string, string> = {
    student: "Ученик", teacher: "Преподаватель", manager: "Менеджер", admin: "Администратор",
  };
  return <>
    <h1>{account.display_name}</h1>
    <p>{roles.map(({ role }) => labels[role]).join(", ")}</p>
    {rateLimited && <p role="alert">{RATE_LIMITED_MESSAGE}</p>}
    {daily?.data && <DailyWork today={daily.data.today} assignments={daily.data.assignments} />}
    {review && <ReviewOverviewPanel data={review.data} />}
    {roles.some(({ role }) => role === "teacher") && <p><a href="/teacher">Отчёты по группам</a></p>}
    {roles.some(({ role }) => role === "manager") && <p><a href="/manager">Задолженность учеников</a></p>}
    {status === "revoke" && <p role="alert">Не удалось завершить сессии. Попробуйте снова.</p>}
    {roles.some(({ role }) => role === "admin") && <nav aria-label="Администрирование">
      <p><a href="/admin/groups">Учебные группы</a></p>
      <p><a href="/admin/vocabulary">Импорт словаря</a></p>
      <p><a href="/admin/review">Настройки повторения</a></p>
    </nav>}
    <a href="/password">Сменить пароль</a>
    <form action={signOutEverywhere}><button>Выйти на всех устройствах</button></form>
  </>;
}
