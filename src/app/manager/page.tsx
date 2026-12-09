import { redirect } from "next/navigation";
import { ChevronDownIcon } from "lucide-react";
import { currentAccount, supabase } from "../../server/supabase";
import { GuardianLinkForm } from "./guardian-link-form";
import styles from "./report.module.css";
import { Button } from "@/components/ui/button";
import { EmptyState, Notice, Page, PageHeader, StatusText } from "@/components/app/page";
import { cn } from "@/lib/utils";

type AssignmentStatus = "overdue" | "pending" | "late" | "completed";

type Assignment = {
  id: string;
  student_id: string;
  group_name: string;
  date: string;
  study_day: number;
  deadline_at: string;
  completed_at: string | null;
  status: AssignmentStatus;
  correct: number | null;
  total: number;
  assessment_state: "not_started" | "in_progress" | "graded";
};

type NotificationStatus = "pending" | "sent" | "failed_retryable" | "failed_permanent" | "dry_run";

type NotificationRecord = {
  id: string;
  guardian_name: string;
  guardian_phone: string | null;
  report_date: string;
  status: NotificationStatus;
  attempt_count: number;
  last_error: string | null;
  sent_at: string | null;
  created_at: string;
};

type GuardianRecord = {
  guardian_id: string;
  name: string;
  phone: string | null;
  student_id: string;
  student_name: string;
  linked: boolean;
  telegram: boolean;
  code_expires_at: string | null;
};

type Dashboard = {
  today: string;
  closed_from: string;
  closed_to: string;
  students: { id: string; name: string; overdue: number; pending: number; late: number; review_overdue: number }[];
  assignments: Assignment[];
  unlinked_students: { id: string; name: string }[];
  guardians?: GuardianRecord[];
  notifications: NotificationRecord[];
};

const calendarDate = new Intl.DateTimeFormat("ru-RU", { dateStyle: "medium", timeZone: "Asia/Tashkent" });
const localTime = new Intl.DateTimeFormat("ru-RU", {
  dateStyle: "medium", timeStyle: "short", timeZone: "Asia/Tashkent",
});

const statusLabels: Record<AssignmentStatus, string> = {
  overdue: "Просрочено",
  pending: "В сроке",
  late: "Закрыто с опозданием",
  completed: "Закрыто в срок",
};

const deliveryStatusLabels: Record<NotificationStatus, string> = {
  pending: "В очереди",
  sent: "Доставлено",
  failed_retryable: "Повторная попытка",
  failed_permanent: "Ошибка доставки",
  dry_run: "Тестовый режим",
};

function optionalDate(value: string | string[] | undefined) {
  if (typeof value !== "string" || !/^\d{4}-\d{2}-\d{2}$/.test(value) || value.startsWith("0000")) return null;
  const date = new Date(value);
  return Number.isNaN(date.valueOf()) || date.toISOString().slice(0, 10) !== value ? null : value;
}

function AssignmentList({ assignments }: { assignments: Assignment[] }) {
  return <ul className={styles.assignments}>{assignments.map((task) => <li key={task.id}>
    <strong className={task.status === "overdue" ? styles.overdue : undefined}>{statusLabels[task.status]}</strong>
    <div>{task.group_name} · День {task.study_day} · <time dateTime={task.date}>{calendarDate.format(new Date(task.date))}</time></div>
    <div>Дедлайн <time dateTime={task.deadline_at}>{localTime.format(new Date(task.deadline_at))}</time></div>
    {task.completed_at && <div>Закрыто <time dateTime={task.completed_at}>{localTime.format(new Date(task.completed_at))}</time></div>}
    {task.correct !== null && <div>Последний результат — {task.correct} из {task.total}</div>}
    {!task.completed_at && task.assessment_state !== "graded" &&
      <div>{task.assessment_state === "in_progress" ? "Проверка в процессе" : "Проверка ещё не началась"}</div>}
  </li>)}</ul>;
}

export default async function ManagerPage({ searchParams }: {
  searchParams: Promise<{ from?: string | string[]; to?: string | string[] }>;
}) {
  const client = await supabase(true);
  if (!(await currentAccount(client))) redirect("/");

  const params = await searchParams;
  const from = optionalDate(params.from);
  const to = optionalDate(params.to);
  const invalid = Boolean((params.from && !from) || (params.to && !to) || (from && to && from > to));
  const { data, error } = await client.rpc("manager_dashboard", invalid ? {} : { closed_from: from, closed_to: to });
  if (error?.code === "42501") redirect("/account");
  if (error?.code === "22023") redirect("/manager");
  if (error) throw new Error("Manager dashboard lookup failed");
  const report = data as Dashboard;
  const guardians = report.guardians ?? [];
  const linkedGuardians = Array.from(
    new Map(
      guardians
        .filter((g) => g.linked)
        .map((g) => [g.guardian_id, { id: g.guardian_id, name: g.name, phone: g.phone }]),
    ).values(),
  );
  const nowMs = Date.now();
  const byStudent = new Map<string, Assignment[]>();
  for (const assignment of report.assignments) {
    const current = byStudent.get(assignment.student_id) ?? [];
    current.push(assignment);
    byStudent.set(assignment.student_id, current);
  }

  return <Page width="wide">
    <PageHeader
      title="Задолженность учеников"
      description={<>На <time dateTime={report.today}>{calendarDate.format(new Date(report.today))}</time> по Ташкенту.</>}
      back={{ href: "/account", label: "Кабинет" }}
    />
    {invalid && <Notice tone="error">Проверьте даты периода.</Notice>}
    <form className="flex flex-col gap-3 rounded-2xl border bg-card p-5 sm:flex-row sm:items-end sm:px-6">
      <fieldset className={`${styles.filters} flex-1 border-0 p-0`}>
        <legend className="mb-3 px-0 text-sm font-semibold">Период для закрытых заданий</legend>
        <label>С <input name="from" type="date" defaultValue={report.closed_from} required /></label>
        <label>По <input name="to" type="date" defaultValue={report.closed_to} required /></label>
      </fieldset>
      <Button>Показать</Button>
    </form>
    {report.students.length === 0 && <EmptyState>Закреплённых учеников пока нет.</EmptyState>}
    {report.students.map((student) => {
      const tasks = byStudent.get(student.id) ?? [];
      const open = tasks.filter((task) => task.completed_at === null);
      const closed = tasks.filter((task) => task.completed_at !== null);
      return <section className={cn(styles.student, student.overdue > 0 && "border-destructive/40")} key={student.id}>
        <h2>{student.name}</h2>
        <dl className={styles.totals}>
          <div><dt>Просроченные задания</dt><dd className={student.overdue > 0 ? "text-destructive" : undefined}>{student.overdue}</dd></div>
          <div><dt>Открытые в сроке</dt><dd>{student.pending}</dd></div>
          <div><dt>Закрытые с опозданием за период</dt><dd>{student.late}</dd></div>
          <div><dt>Слова с пропущенным днём повторения</dt><dd className={student.review_overdue > 0 ? "text-warning-foreground" : undefined}>{student.review_overdue}</dd></div>
        </dl>
        {open.length > 0 && <details open={student.overdue > 0} className="group border-t pt-1">
          <summary className="list-none justify-between [&::-webkit-details-marker]:hidden">
            <span>Открытые задания ({open.length})</span>
            <ChevronDownIcon aria-hidden="true" className="size-4 text-muted-foreground transition-transform group-open:rotate-180" />
          </summary>
          <AssignmentList assignments={open} />
        </details>}
        {closed.length > 0 && <details className="group border-t pt-1">
          <summary className="list-none justify-between [&::-webkit-details-marker]:hidden">
            <span>Закрытые задания за период ({closed.length})</span>
            <ChevronDownIcon aria-hidden="true" className="size-4 text-muted-foreground transition-transform group-open:rotate-180" />
          </summary>
          <AssignmentList assignments={closed} />
        </details>}
      </section>;
    })}

    <section className={styles.student}>
      <h2>Родители для ручной связи</h2>
      {report.unlinked_students.length === 0
        ? <StatusText tone="success">У всех закреплённых учеников привязан родитель в Telegram.</StatusText>
        : <div className="flex flex-col gap-1.5">
          <StatusText tone="warning">Без привязанного Telegram</StatusText>
          <ul className="flex flex-wrap gap-x-4 gap-y-1 text-sm font-medium">
            {report.unlinked_students.map((student) => <li key={student.id}>{student.name}</li>)}
          </ul>
        </div>}
      {guardians.length > 0 && (
        <ul className="flex flex-col divide-y border-t">
          {guardians.map((guardian) => {
            const isLinked = guardian.linked && guardian.telegram;
            const isPending = !isLinked && Boolean(guardian.code_expires_at && new Date(guardian.code_expires_at).valueOf() > nowMs);
            const statusText = isLinked
              ? "Telegram подключён"
              : isPending && guardian.code_expires_at
                ? `Ожидает привязки до ${localTime.format(new Date(guardian.code_expires_at))}`
                : "Код истёк";
            const tone = isLinked ? "success" : isPending ? "warning" : "danger";
            return (
              <li key={`${guardian.student_id}-${guardian.guardian_id}`} className="flex flex-col gap-1 py-3 text-sm sm:flex-row sm:items-center sm:justify-between sm:gap-4">
                <div className="flex flex-col gap-0.5">
                  <strong className="font-semibold">{guardian.student_name}</strong>
                  <span className="text-muted-foreground">{guardian.name}{guardian.phone ? ` · ${guardian.phone}` : ""}</span>
                </div>
                <StatusText tone={tone}>{statusText}</StatusText>
              </li>
            );
          })}
        </ul>
      )}
      {report.students.length > 0 && (
        <div className="border-t pt-4">
          <GuardianLinkForm
            students={report.students.map((student) => ({ id: student.id, name: student.name }))}
            guardians={linkedGuardians}
          />
        </div>
      )}
    </section>

    <section className={styles.student}>
      <h2>История уведомлений родителям</h2>
      {report.notifications.length === 0
        ? <p className="text-sm text-muted-foreground">Уведомления родителям ещё не формировались.</p>
        : <ul className="flex flex-col divide-y border-t">{report.notifications.map((item) => {
          const tone = item.status === "sent" ? "success"
            : item.status === "failed_permanent" ? "danger"
              : item.status === "failed_retryable" ? "warning"
                : "neutral";
          return <li key={item.id} className="flex flex-col gap-1 py-3 text-sm sm:flex-row sm:items-start sm:justify-between sm:gap-4">
            <div className="flex flex-col gap-0.5">
              <strong className="font-medium">{item.guardian_name}{item.guardian_phone ? ` · ${item.guardian_phone}` : ""}</strong>
              <span className="text-muted-foreground tabular-nums">
                Отчёт за <time dateTime={item.report_date}>{calendarDate.format(new Date(item.report_date))}</time> · Попыток: {item.attempt_count}
                {item.sent_at && <> · Отправлено <time dateTime={item.sent_at}>{localTime.format(new Date(item.sent_at))}</time></>}
              </span>
              {item.last_error && <span className="text-destructive">Ошибка: {item.last_error}</span>}
            </div>
            <StatusText tone={tone}>{deliveryStatusLabels[item.status]}</StatusText>
          </li>;
        })}</ul>}
    </section>
  </Page>;
}
