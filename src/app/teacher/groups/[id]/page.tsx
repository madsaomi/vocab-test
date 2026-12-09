import Link from "next/link";
import { notFound, redirect } from "next/navigation";
import { ChevronRightIcon } from "lucide-react";
import { currentAccount, supabase } from "../../../../server/supabase";
import {
  assignmentStatuses, dateLabel, durationLabel, ratio, reportFilters, reportSearch, uuid, type ReportQuery,
} from "../../report";
import styles from "../../report.module.css";
import { Button } from "@/components/ui/button";
import { EmptyState, Notice, Page, PageHeader, StatusText } from "@/components/app/page";
import { cn } from "@/lib/utils";

type Learner = { id: string; name: string };
type StudentMetrics = Learner & {
  assigned: number;
  due: number;
  completed: number;
  completed_due: number;
  overdue: number;
  late: number;
  first_correct: number;
  first_total: number;
  final_correct: number;
  final_total: number;
  review_correct: number;
  review_total: number;
  spelling_errors: number;
  pronunciation_issues: number;
  pronunciation_unavailable: number;
  active_seconds: number;
  away_seconds: number;
  interruptions: number;
  paste_attempts: number;
  suggest_oral_check: boolean;
};
type GroupReport = {
  group: { id: string; name: string; level: string };
  from_day: string;
  to_day: string;
  units: string[];
  roster: Learner[];
  students: StudentMetrics[];
};

export default async function TeacherGroupPage({ params, searchParams }: {
  params: Promise<{ id: string }>;
  searchParams: Promise<ReportQuery>;
}) {
  const { id } = await params;
  if (!uuid.test(id)) notFound();
  const client = await supabase(true);
  if (!(await currentAccount(client))) redirect("/");

  const filters = reportFilters(await searchParams);
  const { data, error } = await client.rpc("teacher_group_report", {
    target: id,
    from_day: filters.from,
    to_day: filters.to,
    learner: filters.learner,
    unit_name: filters.unit,
    assignment_status: filters.status,
  });
  if (error?.code === "42501" || error?.code === "P0002") notFound();
  if (error) throw new Error("Teacher group report lookup failed");
  const report = data as GroupReport;
  const units = filters.unit && !report.units.includes(filters.unit) ? [...report.units, filters.unit] : report.units;
  const linkQuery = reportSearch(filters);

  return <Page width="wide">
    <PageHeader title={report.group.name} eyebrow={report.group.level} back={{ href: "/teacher", label: "Мои группы" }} />
    {filters.invalidPeriod && <Notice tone="error">Проверьте даты. Показан отчёт за последние 30 дней.</Notice>}
    <form method="get" action={`/teacher/groups/${id}`} aria-label="Фильтры отчёта" className={styles.filters}>
      <div className={styles.dates}>
        <label>Период с <input type="date" name="from" defaultValue={filters.from} required /></label>
        <label>По <input type="date" name="to" defaultValue={filters.to} required /></label>
      </div>
      <label>Ученик <select name="learner" defaultValue={filters.learner ?? ""}>
        <option value="">Все ученики</option>
        {report.roster.map((student) => <option key={student.id} value={student.id}>{student.name}</option>)}
      </select></label>
      <label>Юнит <select name="unit" defaultValue={filters.unit ?? ""}>
        <option value="">Все юниты</option>
        {units.map((unit) => <option key={unit} value={unit}>{unit}</option>)}
      </select></label>
      <label>Статус задания <select name="status" defaultValue={filters.status ?? ""}>
        <option value="">Все статусы</option>
        {Object.entries(assignmentStatuses).map(([status, label]) => <option key={status} value={status}>{label}</option>)}
      </select><small>Применяется к заданиям и их проверкам.</small></label>
      <Button>Показать отчёт</Button>
    </form>
    <p className="text-sm text-muted-foreground">Отчёт за {dateLabel(report.from_day)} — {dateLabel(report.to_day)} по Ташкенту.</p>
    {report.students.length === 0 ? (
      <EmptyState>За выбранный период нет данных по этому фильтру.</EmptyState>
    ) : (
      <div className="overflow-x-auto rounded-2xl border bg-card">
        <table className="w-full border-collapse text-left text-sm">
          <thead>
            <tr className="border-b bg-muted/50 text-xs font-semibold tracking-wider uppercase text-muted-foreground">
              <th className="px-4 py-3">Ученик</th>
              <th className="px-3 py-3 text-center">Выполнено</th>
              <th className="px-3 py-3 text-center">Долги</th>
              <th className="px-3 py-3 text-center">1-я точность</th>
              <th className="px-3 py-3 text-center">Итоговая</th>
              <th className="px-3 py-3 text-center">Повторение</th>
              <th className="px-4 py-3">Фокус и заметки</th>
              <th className="px-4 py-3 text-right">Карточка</th>
            </tr>
          </thead>
          <tbody className="divide-y">
            {report.students.map((student) => {
              const firstPct = student.first_total > 0 ? Math.round((student.first_correct * 100) / student.first_total) : null;
              const finalPct = student.final_total > 0 ? Math.round((student.final_correct * 100) / student.final_total) : null;
              return (
                <tr key={student.id} className="transition-colors hover:bg-muted/35">
                  <td className="px-4 py-3.5">
                    <Link
                      href={`/teacher/groups/${id}/students/${student.id}?${linkQuery}`}
                      prefetch={false}
                      className="font-semibold text-foreground hover:text-primary hover:underline"
                    >
                      {student.name}
                    </Link>
                    <div className="text-xs text-muted-foreground tabular-nums">
                      Активно: {durationLabel(student.active_seconds)}
                    </div>
                  </td>
                  <td className="px-3 py-3.5 text-center tabular-nums">
                    <span className="font-medium">{student.completed}</span>
                    <span className="text-muted-foreground"> / {student.assigned}</span>
                  </td>
                  <td className="px-3 py-3.5 text-center tabular-nums">
                    <span className={cn(
                      "inline-flex min-w-7 items-center justify-center rounded-lg px-2 py-0.5 text-xs font-semibold",
                      student.overdue > 0 ? "bg-destructive/15 text-destructive" : "text-muted-foreground",
                    )}>
                      {student.overdue}
                    </span>
                  </td>
                  <td className="px-3 py-3.5 text-center tabular-nums">
                    <span className={cn(
                      "inline-flex rounded-lg px-2 py-0.5 text-xs font-semibold",
                      firstPct === null ? "text-muted-foreground"
                        : firstPct >= 80 ? "bg-success/12 text-success"
                          : firstPct >= 50 ? "bg-warning/15 text-warning-foreground"
                            : "bg-destructive/15 text-destructive",
                    )}>
                      {ratio(student.first_correct, student.first_total)}
                    </span>
                  </td>
                  <td className="px-3 py-3.5 text-center tabular-nums">
                    <span className={cn(
                      "inline-flex rounded-lg px-2 py-0.5 text-xs font-semibold",
                      finalPct === null ? "text-muted-foreground"
                        : finalPct >= 80 ? "bg-success/12 text-success"
                          : finalPct >= 50 ? "bg-warning/15 text-warning-foreground"
                            : "bg-destructive/15 text-destructive",
                    )}>
                      {ratio(student.final_correct, student.final_total)}
                    </span>
                  </td>
                  <td className="px-3 py-3.5 text-center tabular-nums text-muted-foreground">
                    {ratio(student.review_correct, student.review_total)}
                  </td>
                  <td className="px-4 py-3.5">
                    <div className="flex flex-col gap-1 text-xs">
                      {student.suggest_oral_check && (
                        <StatusText tone="warning">Устная проверка</StatusText>
                      )}
                      {student.paste_attempts > 0 && (
                        <span className="font-medium text-destructive">Вставки: {student.paste_attempts}</span>
                      )}
                      {student.interruptions > 0 && (
                        <span className="text-muted-foreground">
                          Прерываний: {student.interruptions}{student.away_seconds > 0 ? ` (${durationLabel(student.away_seconds)})` : ""}
                        </span>
                      )}
                      {!student.suggest_oral_check && student.paste_attempts === 0 && student.interruptions === 0 && (
                        <span className="text-muted-foreground">Без замечаний</span>
                      )}
                    </div>
                  </td>
                  <td className="px-4 py-3.5 text-right">
                    <Link
                      href={`/teacher/groups/${id}/students/${student.id}?${linkQuery}`}
                      prefetch={false}
                      className="inline-flex min-h-8 items-center gap-1 rounded-lg px-2.5 text-xs font-medium text-primary hover:bg-primary/10"
                    >
                      <span>Открыть</span>
                      <ChevronRightIcon aria-hidden="true" className="size-3.5" />
                    </Link>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    )}
  </Page>;
}
