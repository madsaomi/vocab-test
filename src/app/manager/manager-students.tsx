"use client";

import { useMemo, useState } from "react";
import { ChevronDownIcon, SearchIcon } from "lucide-react";
import { EmptyState, StatusText } from "@/components/app/page";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import styles from "./report.module.css";

export type ManagerAssignmentStatus = "overdue" | "pending" | "late" | "completed";

export type ManagerAssignment = {
  id: string;
  student_id: string;
  group_name: string;
  date: string;
  study_day: number;
  deadline_at: string;
  completed_at: string | null;
  status: ManagerAssignmentStatus;
  correct: number | null;
  total: number;
  assessment_state: "not_started" | "in_progress" | "graded";
};

export type ManagerStudent = {
  id: string;
  name: string;
  overdue: number;
  pending: number;
  late: number;
  review_overdue: number;
  telegramState: "linked" | "pending" | "unlinked";
  telegramLabel: string;
  guardianSummary: string | null;
  openAssignments: ManagerAssignment[];
  closedAssignments: ManagerAssignment[];
};

type FilterMode = "all" | "debt" | "unlinked";

const calendarDate = new Intl.DateTimeFormat("ru-RU", { dateStyle: "medium", timeZone: "Asia/Tashkent" });
const localTime = new Intl.DateTimeFormat("ru-RU", {
  dateStyle: "medium", timeStyle: "short", timeZone: "Asia/Tashkent",
});

const statusLabels: Record<ManagerAssignmentStatus, string> = {
  overdue: "Просрочено",
  pending: "В сроке",
  late: "Закрыто с опозданием",
  completed: "Закрыто в срок",
};

function AssignmentList({ assignments }: { assignments: ManagerAssignment[] }) {
  return (
    <ul className={styles.assignments}>
      {assignments.map((task) => (
        <li key={task.id}>
          <strong className={task.status === "overdue" ? styles.overdue : undefined}>
            {statusLabels[task.status]}
          </strong>
          <div>
            {task.group_name} · День {task.study_day} ·{" "}
            <time dateTime={task.date}>{calendarDate.format(new Date(task.date))}</time>
          </div>
          <div>
            Дедлайн <time dateTime={task.deadline_at}>{localTime.format(new Date(task.deadline_at))}</time>
          </div>
          {task.completed_at && (
            <div>
              Закрыто <time dateTime={task.completed_at}>{localTime.format(new Date(task.completed_at))}</time>
            </div>
          )}
          {task.correct !== null && <div>Последний результат — {task.correct} из {task.total}</div>}
          {!task.completed_at && task.assessment_state !== "graded" && (
            <div>{task.assessment_state === "in_progress" ? "Проверка в процессе" : "Проверка ещё не началась"}</div>
          )}
        </li>
      ))}
    </ul>
  );
}

export function ManagerStudents({ students }: { students: ManagerStudent[] }) {
  const [filter, setFilter] = useState<FilterMode>("all");
  const [query, setQuery] = useState("");

  const debtCount = useMemo(
    () => students.filter((s) => s.overdue > 0 || s.review_overdue > 0).length,
    [students],
  );
  const totalOverdue = useMemo(
    () => students.reduce((sum, s) => sum + s.overdue, 0),
    [students],
  );
  const unlinkedCount = useMemo(
    () => students.filter((s) => s.telegramState !== "linked").length,
    [students],
  );

  const visible = useMemo(() => {
    const q = query.trim().toLowerCase();
    return [...students]
      .filter((s) => {
        if (filter === "debt" && s.overdue === 0 && s.review_overdue === 0) return false;
        if (filter === "unlinked" && s.telegramState === "linked") return false;
        if (q && !s.name.toLowerCase().includes(q)) return false;
        return true;
      })
      .sort((a, b) => {
        if (b.overdue !== a.overdue) return b.overdue - a.overdue;
        if (b.review_overdue !== a.review_overdue) return b.review_overdue - a.review_overdue;
        return a.name.localeCompare(b.name, "ru");
      });
  }, [students, filter, query]);

  function jumpToGuardianLink(studentId: string) {
    window.dispatchEvent(new CustomEvent("manager:select-student", { detail: { studentId } }));
    document.getElementById("guardian-link")?.scrollIntoView({ behavior: "smooth", block: "start" });
  }

  if (students.length === 0) {
    return <EmptyState>Закреплённых учеников пока нет.</EmptyState>;
  }

  return (
    <div className="flex flex-col gap-5">
      {/* Summary KPI strip */}
      <dl className="grid grid-cols-1 gap-3 sm:grid-cols-3">
        <div className={cn("flex flex-col gap-1 rounded-2xl border bg-card p-5", debtCount > 0 && "border-destructive/40")}>
          <dt className="text-xs font-medium tracking-wider uppercase text-muted-foreground">Учеников с долгами</dt>
          <dd className={cn("font-display text-4xl font-semibold tabular-nums tracking-tight", debtCount > 0 && "text-destructive")}>
            {debtCount}
          </dd>
          <span className="text-xs text-muted-foreground">из {students.length} закреплённых</span>
        </div>
        <div className="flex flex-col gap-1 rounded-2xl border bg-card p-5">
          <dt className="text-xs font-medium tracking-wider uppercase text-muted-foreground">Просрочено заданий</dt>
          <dd className={cn("font-display text-4xl font-semibold tabular-nums tracking-tight", totalOverdue > 0 && "text-destructive")}>
            {totalOverdue}
          </dd>
          <span className="text-xs text-muted-foreground">требуют закрытия</span>
        </div>
        <div className="flex flex-col gap-1 rounded-2xl border bg-card p-5">
          <dt className="text-xs font-medium tracking-wider uppercase text-muted-foreground">Без Telegram</dt>
          <dd className={cn("font-display text-4xl font-semibold tabular-nums tracking-tight", unlinkedCount > 0 && "text-warning-foreground")}>
            {unlinkedCount}
          </dd>
          <span className="text-xs text-muted-foreground">нужна привязка родителя</span>
        </div>
      </dl>

      {/* Filter tabs + search */}
      <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <div role="tablist" aria-label="Фильтр учеников" className="flex flex-wrap gap-1.5">
          {(
            [
              { id: "all", label: `Все (${students.length})` },
              { id: "debt", label: `С долгами (${debtCount})` },
              { id: "unlinked", label: `Без Telegram (${unlinkedCount})` },
            ] as const
          ).map((tab) => (
            <button
              key={tab.id}
              type="button"
              role="tab"
              aria-selected={filter === tab.id}
              data-slot="button"
              onClick={() => setFilter(tab.id)}
              className={cn(
                "inline-flex min-h-10 items-center rounded-xl border px-3.5 text-sm font-medium transition-colors",
                filter === tab.id
                  ? "border-primary bg-primary text-primary-foreground"
                  : "border-border bg-card text-muted-foreground hover:bg-muted/70 hover:text-foreground",
              )}
            >
              {tab.label}
            </button>
          ))}
        </div>
        <div className="relative w-full sm:max-w-xs">
          <SearchIcon aria-hidden="true" className="pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2 text-muted-foreground" />
          <input
            type="search"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Поиск ученика…"
            aria-label="Поиск ученика по имени"
            data-slot="input"
            className="min-h-10 w-full rounded-xl border border-input bg-card pr-3 pl-9 text-sm text-foreground placeholder:text-muted-foreground"
          />
        </div>
      </div>

      {/* Student cards */}
      {visible.length === 0 ? (
        <EmptyState>По выбранному фильтру учеников нет.</EmptyState>
      ) : (
        <div className="flex flex-col gap-4">
          {visible.map((student) => (
            <section className={cn(styles.student, student.overdue > 0 && "border-destructive/40")} key={student.id}>
              <div className="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
                <div className="flex flex-col gap-0.5">
                  <h2 className="font-display text-2xl font-semibold tracking-tight">{student.name}</h2>
                  {student.guardianSummary && (
                    <span className="text-sm text-muted-foreground">{student.guardianSummary}</span>
                  )}
                </div>
                <div className="flex flex-wrap items-center gap-3">
                  <StatusText
                    tone={student.telegramState === "linked" ? "success" : "warning"}
                  >
                    {student.telegramLabel}
                  </StatusText>
                  {student.telegramState !== "linked" && (
                    <Button
                      type="button"
                      variant="outline"
                      size="sm"
                      onClick={() => jumpToGuardianLink(student.id)}
                    >
                      Привязать родителя
                    </Button>
                  )}
                </div>
              </div>
              <dl className={styles.totals}>
                <div>
                  <dt>Просроченные задания</dt>
                  <dd className={student.overdue > 0 ? "text-destructive" : undefined}>{student.overdue}</dd>
                </div>
                <div>
                  <dt>Открытые в сроке</dt>
                  <dd>{student.pending}</dd>
                </div>
                <div>
                  <dt>Закрытые с опозданием за период</dt>
                  <dd>{student.late}</dd>
                </div>
                <div>
                  <dt>Слова с пропущенным днём повторения</dt>
                  <dd className={student.review_overdue > 0 ? "text-warning-foreground" : undefined}>
                    {student.review_overdue}
                  </dd>
                </div>
              </dl>
              {student.openAssignments.length > 0 && (
                <details open={student.overdue > 0} className="group border-t pt-1">
                  <summary className="list-none justify-between [&::-webkit-details-marker]:hidden">
                    <span>Открытые задания ({student.openAssignments.length})</span>
                    <ChevronDownIcon aria-hidden="true" className="size-4 text-muted-foreground transition-transform group-open:rotate-180" />
                  </summary>
                  <AssignmentList assignments={student.openAssignments} />
                </details>
              )}
              {student.closedAssignments.length > 0 && (
                <details className="group border-t pt-1">
                  <summary className="list-none justify-between [&::-webkit-details-marker]:hidden">
                    <span>Закрытые задания за период ({student.closedAssignments.length})</span>
                    <ChevronDownIcon aria-hidden="true" className="size-4 text-muted-foreground transition-transform group-open:rotate-180" />
                  </summary>
                  <AssignmentList assignments={student.closedAssignments} />
                </details>
              )}
            </section>
          ))}
        </div>
      )}
    </div>
  );
}
