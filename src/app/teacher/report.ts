export const uuid = /^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i;

export const assignmentStatuses = {
  open: "Открыто",
  overdue: "Просрочено",
  completed: "Выполнено",
};

type AssignmentStatus = keyof typeof assignmentStatuses;
export type ReportQuery = Record<string, string | string[] | undefined>;

const tashkentDate = new Intl.DateTimeFormat("sv-SE", { timeZone: "Asia/Tashkent", dateStyle: "short" });
const tashkentDateTime = new Intl.DateTimeFormat("ru-RU", {
  timeZone: "Asia/Tashkent", dateStyle: "short", timeStyle: "short",
});

export function isDate(value: unknown): value is string {
  if (typeof value !== "string" || !/^\d{4}-\d{2}-\d{2}$/.test(value) || value.startsWith("0000")) return false;
  const parsed = new Date(value);
  return Number.isFinite(parsed.getTime()) && parsed.toISOString().slice(0, 10) === value;
}

export function defaultStart(end: string) {
  const date = new Date(end);
  date.setUTCDate(date.getUTCDate() - 29);
  const from = date.toISOString().slice(0, 10);
  return isDate(from) ? from : end;
}

export function reportFilters(query: ReportQuery) {
  const today = tashkentDate.format(new Date());
  let to = isDate(query.to) ? query.to : today;
  let from = isDate(query.from) ? query.from : defaultStart(to);
  const invalidPeriod = (query.from !== undefined && !isDate(query.from))
    || (query.to !== undefined && !isDate(query.to)) || from > to;
  if (invalidPeriod) {
    to = today;
    from = defaultStart(today);
  }
  const learner = typeof query.learner === "string" && uuid.test(query.learner) ? query.learner : null;
  const unit = typeof query.unit === "string" ? query.unit.trim() || null : null;
  const status = typeof query.status === "string" && Object.hasOwn(assignmentStatuses, query.status)
    ? query.status as AssignmentStatus
    : null;
  return { from, to, learner, unit, status, invalidPeriod };
}

export function reportSearch(filters: ReturnType<typeof reportFilters>) {
  const search = new URLSearchParams({ from: filters.from, to: filters.to });
  if (filters.unit) search.set("unit", filters.unit);
  if (filters.status) search.set("status", filters.status);
  return search.toString();
}

export function dateLabel(date: string) {
  return date.split("-").reverse().join(".");
}

export function timeLabel(dateTime: string) {
  return tashkentDateTime.format(new Date(dateTime));
}

export function ratio(correct: number | null, total: number | null) {
  return total && correct !== null ? `${Math.round(correct * 100 / total)}% (${correct} из ${total})` : "Нет данных";
}

export function durationLabel(seconds: number) {
  if (!seconds || seconds <= 0) return "Нет данных";
  if (seconds < 60) return `${seconds} с`;
  const mins = Math.floor(seconds / 60);
  const rem = seconds % 60;
  return rem > 0 ? `${mins} мин ${rem} с` : `${mins} мин`;
}
