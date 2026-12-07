import { notFound, redirect } from "next/navigation";
import { accountRoles, currentAccount, supabase } from "../../../../../server/supabase";
import { changeCalendar } from "./actions";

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

  return <>
    <p><a href="/admin/groups">Учебные группы</a></p>
    <h1>Календарь группы «{group.data.name}»</h1>
    <p>Старт {dateLabel(group.data.starts_on)}. Часовой пояс — Ташкент.</p>
    {status === "saved" && <p role="status">Календарь сохранён.</p>}
    {status === "error" && <p role="alert">Изменение не сохранено. Проверьте даты паузы или настройки учебных дней.</p>}
    <h2>Предпросмотр на 14 дней</h2>
    <form method="get">
      <label>Показать с даты<input name="from" type="date" required defaultValue={fromDate} max="9999-12-01" /></label>
      <button>Показать</button>
    </form>
    <table className="calendar-table">
      <thead><tr><th scope="col">Дата</th><th scope="col">План новых слов</th></tr></thead>
      <tbody>{(preview.data as { calendar_date: string; status: string; study_day: number | null; new_words: number }[]).map((day) =>
        <tr key={day.calendar_date}>
          <td><time dateTime={day.calendar_date}>{dateLabel(day.calendar_date)}</time></td>
          <td>{day.study_day ? `День ${day.study_day} · ${day.new_words} слов` : statuses[day.status]}</td>
        </tr>
      )}</tbody>
    </table>
    <h2>Учебные дни</h2>
    <form action={action}>
      <input type="hidden" name="mode" value="settings" />
      <label>Новых слов в учебный день<input type="number" name="words" min={1} max={100} required defaultValue={group.data.words_per_day} /></label>
      <fieldset>
        <legend>Дни с новой лексикой</legend>
        {weekdays.map((label, index) => <label className="roster-choice" key={label}>
          <input type="checkbox" name="weekdays" value={index + 1} defaultChecked={group.data.teaching_days.includes(index + 1)} />
          {label}
        </label>)}
      </fieldset>
      <button>Сохранить настройки</button>
    </form>
    <h2>Праздники и паузы</h2>
    {pauses.data.map((pause) => <form key={pause.id} action={action}>
      <input type="hidden" name="mode" value="cancel" />
      <input type="hidden" name="pause" value={pause.id} />
      <p>{dateLabel(pause.first_day)} — {dateLabel(pause.last_day)}. {pause.reason}</p>
      {pause.first_day > currentDate && <button>Отменить паузу</button>}
    </form>)}
    <form action={action}>
      <input type="hidden" name="mode" value="pause" />
      <label>Первый день паузы<input type="date" name="first" required /></label>
      <label>Последний день включительно<input type="date" name="last" required /></label>
      <label>Причина<input name="reason" maxLength={120} required /></label>
      <button>Добавить паузу</button>
    </form>
  </>;
}
