import { redirect } from "next/navigation";
import { currentAccount, supabase } from "../../server/supabase";
import { GuardianLinkForm } from "./guardian-link-form";
import { ManagerStudents, type ManagerAssignment, type ManagerStudent } from "./manager-students";
import styles from "./report.module.css";
import { Button } from "@/components/ui/button";
import { Notice, Page, PageHeader, StatusText } from "@/components/app/page";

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
  assignments: ManagerAssignment[];
  unlinked_students: { id: string; name: string }[];
  guardians?: GuardianRecord[];
  notifications: NotificationRecord[];
};

const calendarDate = new Intl.DateTimeFormat("ru-RU", { dateStyle: "medium", timeZone: "Asia/Tashkent" });
const localTime = new Intl.DateTimeFormat("ru-RU", {
  dateStyle: "medium", timeStyle: "short", timeZone: "Asia/Tashkent",
});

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
  const byStudent = new Map<string, ManagerAssignment[]>();
  for (const assignment of report.assignments) {
    const current = byStudent.get(assignment.student_id) ?? [];
    current.push(assignment);
    byStudent.set(assignment.student_id, current);
  }
  const guardiansByStudent = new Map<string, GuardianRecord[]>();
  for (const guardian of guardians) {
    const current = guardiansByStudent.get(guardian.student_id) ?? [];
    current.push(guardian);
    guardiansByStudent.set(guardian.student_id, current);
  }

  const studentCards: ManagerStudent[] = report.students.map((student) => {
    const tasks = byStudent.get(student.id) ?? [];
    const studentGuardians = guardiansByStudent.get(student.id) ?? [];
    const linked = studentGuardians.find((g) => g.linked && g.telegram);
    const pendingCode = !linked
      ? studentGuardians.find((g) => g.code_expires_at && new Date(g.code_expires_at).valueOf() > nowMs)
      : undefined;
    const primaryGuardian = linked ?? pendingCode ?? studentGuardians[0];
    return {
      ...student,
      telegramState: linked ? "linked" : pendingCode ? "pending" : "unlinked",
      telegramLabel: linked
        ? "Telegram подключён"
        : pendingCode?.code_expires_at
          ? `Код до ${localTime.format(new Date(pendingCode.code_expires_at))}`
          : "Нет Telegram",
      guardianSummary: primaryGuardian
        ? `Родитель: ${primaryGuardian.name}${primaryGuardian.phone ? ` · ${primaryGuardian.phone}` : ""}`
        : null,
      openAssignments: tasks.filter((task) => task.completed_at === null),
      closedAssignments: tasks.filter((task) => task.completed_at !== null),
    };
  });

  return <Page width="wide">
    <PageHeader
      title="Задолженность учеников"
      description={<>На <time dateTime={report.today}>{calendarDate.format(new Date(report.today))}</time> по Ташкенту.</>}
      back={{ href: "/account", label: "Кабинет" }}
    />
    {invalid && <Notice tone="error">Проверьте даты периода.</Notice>}
    <ManagerStudents students={studentCards} />
    <form className="flex flex-col gap-3 rounded-2xl border bg-card p-5 sm:flex-row sm:items-end sm:px-6">
      <fieldset className={`${styles.filters} flex-1 border-0 p-0`}>
        <legend className="mb-3 px-0 text-sm font-semibold">Период для закрытых заданий</legend>
        <label>С <input name="from" type="date" defaultValue={report.closed_from} required /></label>
        <label>По <input name="to" type="date" defaultValue={report.closed_to} required /></label>
      </fieldset>
      <Button>Показать</Button>
    </form>

    <section id="guardian-link" className={styles.student}>
      <h2>Привязка родителей в Telegram</h2>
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
