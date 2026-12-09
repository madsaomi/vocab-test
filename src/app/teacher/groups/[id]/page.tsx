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
    {report.students.length === 0 && <EmptyState>За выбранный период нет данных по этому фильтру.</EmptyState>}
    <ul className={`${styles.cards} lg:grid-cols-2`}>
      {report.students.map((student) => <li className={cn(styles.card, student.overdue > 0 && "border-destructive/40")} key={student.id}>
        <h2>
          <Link
            href={`/teacher/groups/${id}/students/${student.id}?${linkQuery}`}
            prefetch={false}
            className="group flex items-center justify-between gap-2"
          >
            <span>{student.name}</span>
            <ChevronRightIcon aria-hidden="true" className="size-4 text-muted-foreground transition-transform group-hover:translate-x-0.5" />
          </Link>
        </h2>
        <h3>Дисциплина</h3>
        <dl className={styles.metrics}>
          <div><dt>Назначено</dt><dd>{student.assigned}</dd></div>
          <div><dt>Выполнено</dt><dd>{student.completed}</dd></div>
          <div><dt>Задолженность</dt><dd className={student.overdue > 0 ? "text-destructive" : undefined}>{student.overdue}</dd></div>
          <div><dt>Выполнено с опозданием</dt><dd>{student.late}</dd></div>
          <div><dt>Выполнение по заданиям с наступившим сроком</dt><dd>{ratio(student.completed_due, student.due)}</dd></div>
        </dl>
        <h3>Усвоение</h3>
        <dl className={styles.metrics}>
          <div><dt>Первая точность</dt><dd>{ratio(student.first_correct, student.first_total)}</dd></div>
          <div><dt>Итоговая точность</dt><dd>{ratio(student.final_correct, student.final_total)}</dd></div>
          <div><dt>Точность повторения</dt><dd>{ratio(student.review_correct, student.review_total)}</dd></div>
          <div><dt>Ошибки в написании</dt><dd>{student.spelling_errors}</dd></div>
          <div><dt>Замечания к произношению</dt><dd>{student.pronunciation_issues}</dd></div>
          <div><dt>Без оценки произношения</dt><dd>{student.pronunciation_unavailable}</dd></div>
          <div><dt>Активное время</dt><dd>{durationLabel(student.active_seconds)}</dd></div>
          <div><dt>Прерывания</dt><dd>{student.interruptions}{student.away_seconds > 0 ? ` (${durationLabel(student.away_seconds)})` : ""}</dd></div>
          {student.paste_attempts > 0 && <div><dt>Попытки вставки</dt><dd className="text-destructive">{student.paste_attempts}</dd></div>}
        </dl>
        {student.suggest_oral_check && <div className="border-t pt-3">
          <StatusText tone="warning">Рекомендуется устная проверка</StatusText>
        </div>}
      </li>)}
    </ul>
  </Page>;
}
