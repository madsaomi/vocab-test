import { notFound, redirect } from "next/navigation";
import { accountRoles, currentAccount, supabase } from "../../../../../server/supabase";
import { changeCalendar } from "./actions";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { formGrid, formStack, Notice, Page, PageHeader, Panel } from "@/components/app/page";
import { cn } from "@/lib/utils";

const weekdays = ["Понедельник", "Вторник", "Среда", "Четверг", "Пятница"];
const statuses: Record<string, string> = {
  before_start: "До старта",
  review_only: "Без новых слов",
  pause: "Пауза",
};

function dateLabel(date: string) {
  return date.split("-").reverse().join(".");
}

function validDate(value: string | undefined): value is string {
  if (!value || !/^\d{4}-\d{2}-\d{2}$/.test(value) || value < "0001-01-01" || value > "9999-12-01") return false;
  const parsed = new Date(value);
  return Number.isFinite(parsed.getTime()) && parsed.toISOString().startsWith(value);
}

export default async function CalendarPage({ params, searchParams }: {
  params: Promise<{ id: string }>;
  searchParams: Promise<{ from?: string; status?: string }>;
}) {
  const client = await supabase(true);
  const account = await currentAccount(client);
  if (!account) redirect("/");
  const roles = await accountRoles(client, account.id);
  if (roles.error) throw new Error("Role lookup failed");
  if (!roles.data.some(({ role }) => role === "admin")) redirect("/account");

  const { id } = await params;
  if (!/^[a-f0-9]{8}(-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i.test(id)) notFound();
  const group = await client.from("groups")
    .select("name, starts_on, words_per_day, teaching_days").eq("id", id).maybeSingle();
  if (group.error) throw new Error("Group lookup failed");
  if (!group.data) notFound();

  const { from, status } = await searchParams;
  const currentDate = new Intl.DateTimeFormat("sv-SE", { timeZone: "Asia/Tashkent", dateStyle: "short" }).format(new Date());
  const fromDate = validDate(from) ? from : group.data.starts_on;
  const [preview, pauses] = await Promise.all([
    client.rpc("preview_group_calendar", { target: id, from_day: fromDate, day_count: 14 }),
    client.from("group_pauses").select("id, first_day, last_day, reason")
      .eq("group_id", id).gte("last_day", currentDate).order("first_day"),
  ]);
  if (preview.error || pauses.error) throw new Error("Calendar lookup failed");
  const action = changeCalendar.bind(null, id, fromDate);

  return <Page width="wide">
    <PageHeader
      title={`Календарь группы «${group.data.name}»`}
      description={`Старт ${dateLabel(group.data.starts_on)}. Часовой пояс — Ташкент.`}
      back={{ href: "/admin/groups", label: "Учебные группы" }}
    />
    {status === "saved" && <Notice tone="success">Календарь сохранён.</Notice>}
    {status === "error" && <Notice tone="error">Изменение не сохранено. Проверьте даты паузы или настройки учебных дней.</Notice>}
    <div className="grid items-start gap-6 lg:grid-cols-2">
    <Panel title="Предпросмотр на 14 дней">
      <form method="get" className="flex flex-col gap-3 sm:flex-row sm:items-end">
        <label className="flex-1">Показать с даты<input name="from" type="date" required defaultValue={fromDate} max="9999-12-01" /></label>
        <Button variant="outline">Показать</Button>
      </form>
      <ul className="flex flex-col divide-y overflow-hidden rounded-lg border">
        {(preview.data as { calendar_date: string; status: string; study_day: number | null; new_words: number }[]).map((day) =>
          <li key={day.calendar_date} className={cn("flex items-center justify-between gap-3 px-4 py-2.5 text-sm", !day.study_day && "bg-muted/50 text-muted-foreground")}>
            <time dateTime={day.calendar_date} className="tabular-nums">{dateLabel(day.calendar_date)}</time>
            {day.study_day
              ? <span className="font-medium text-foreground">День {day.study_day} · {day.new_words} слов</span>
              : <Badge variant={day.status === "pause" ? "warning" : "outline"}>{statuses[day.status]}</Badge>}
          </li>
        )}
      </ul>
    </Panel>
    <div className="flex flex-col gap-6">
    <Panel title="Учебные дни">
      <form action={action} className={formStack}>
        <input type="hidden" name="mode" value="settings" />
        <label>Новых слов в учебный день<input type="number" name="words" min={1} max={100} required defaultValue={group.data.words_per_day} /></label>
        <fieldset>
          <legend>Дни с новой лексикой</legend>
          <div className="grid sm:grid-cols-2">
            {weekdays.map((label, index) => <label className="roster-choice" key={label}>
              <input type="checkbox" name="weekdays" value={index + 1} defaultChecked={group.data.teaching_days.includes(index + 1)} />
              {label}
            </label>)}
          </div>
        </fieldset>
        <Button className="w-full sm:w-fit">Сохранить настройки</Button>
      </form>
    </Panel>
    <Panel title="Праздники и паузы">
      {pauses.data.length > 0 && <ul className="flex flex-col gap-2">
        {pauses.data.map((pause) => <li key={pause.id}>
          <form action={action} className="flex flex-wrap items-center justify-between gap-3 rounded-lg bg-muted/60 px-4 py-3">
            <input type="hidden" name="mode" value="cancel" />
            <input type="hidden" name="pause" value={pause.id} />
            <p className="text-sm"><span className="font-medium tabular-nums">{dateLabel(pause.first_day)} — {dateLabel(pause.last_day)}</span>. {pause.reason}</p>
            {pause.first_day > currentDate && <Button variant="destructive" size="sm">Отменить паузу</Button>}
          </form>
        </li>)}
      </ul>}
      <form action={action} className={formStack}>
        <input type="hidden" name="mode" value="pause" />
        <div className={formGrid}>
          <label>Первый день паузы<input type="date" name="first" required /></label>
          <label>Последний день включительно<input type="date" name="last" required /></label>
        </div>
        <label>Причина<input name="reason" maxLength={120} required /></label>
        <Button variant="outline" className="w-full sm:w-fit">Добавить паузу</Button>
      </form>
    </Panel>
    </div>
    </div>
  </Page>;
}
