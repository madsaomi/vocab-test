"use client";

import { Fragment, useMemo, useState } from "react";
import {
  AlertTriangleIcon,
  ChevronDownIcon,
  ClockIcon,
  SearchIcon,
  SendIcon,
} from "lucide-react";
import { EmptyState } from "@/components/app/page";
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
  const [expandedId, setExpandedId] = useState<string | null>(null);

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
      {/* Compact colour-coded KPI bar */}
      <dl className="grid grid-cols-1 gap-3 sm:grid-cols-3">
        <div className={cn("flex items-center gap-4 rounded-2xl border bg-card p-4", debtCount > 0 && "border-destructive/40 bg-destructive/5")}>
          <div className={cn("flex size-10 shrink-0 items-center justify-center rounded-xl", debtCount > 0 ? "bg-destructive/15 text-destructive" : "bg-muted text-muted-foreground")}>
            <AlertTriangleIcon className="size-5" aria-hidden="true" />
          </div>
          <div className="min-w-0">
            <dt className="text-xs font-medium text-muted-foreground">Учеников с долгами</dt>
            <dd className={cn("font-display text-3xl font-semibold tabular-nums leading-tight", debtCount > 0 && "text-destructive")}>
              {debtCount} <span className="font-sans text-xs font-normal text-muted-foreground">из {students.length}</span>
            </dd>
          </div>
        </div>
        <div className="flex items-center gap-4 rounded-2xl border bg-card p-4">
          <div className={cn("flex size-10 shrink-0 items-center justify-center rounded-xl", totalOverdue > 0 ? "bg-destructive/15 text-destructive" : "bg-muted text-muted-foreground")}>
            <ClockIcon className="size-5" aria-hidden="true" />
          </div>
          <div className="min-w-0">
            <dt className="text-xs font-medium text-muted-foreground">Просрочено заданий</dt>
            <dd className={cn("font-display text-3xl font-semibold tabular-nums leading-tight", totalOverdue > 0 && "text-destructive")}>
              {totalOverdue}
            </dd>
          </div>
        </div>
        <div className={cn("flex items-center gap-4 rounded-2xl border bg-card p-4", unlinkedCount > 0 && "border-warning/40 bg-warning/5")}>
          <div className={cn("flex size-10 shrink-0 items-center justify-center rounded-xl", unlinkedCount > 0 ? "bg-warning/20 text-warning-foreground" : "bg-success/15 text-success")}>
            <SendIcon className="size-5" aria-hidden="true" />
          </div>
          <div className="min-w-0">
            <dt className="text-xs font-medium text-muted-foreground">Без Telegram</dt>
            <dd className={cn("font-display text-3xl font-semibold tabular-nums leading-tight", unlinkedCount > 0 && "text-warning-foreground")}>
              {unlinkedCount}
            </dd>
          </div>
        </div>
      </dl>

      {/* Toolbar: filter tabs + search */}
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
                "inline-flex min-h-9 items-center rounded-xl border px-3 text-sm font-medium transition-colors",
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
            className="min-h-9 w-full rounded-xl border border-input bg-card pr-3 pl-9 text-sm text-foreground placeholder:text-muted-foreground"
          />
        </div>
      </div>

      {/* CRM Student Table */}
      {visible.length === 0 ? (
        <EmptyState>По выбранному фильтру учеников нет.</EmptyState>
      ) : (
        <div className="overflow-x-auto rounded-2xl border bg-card">
          <table className="w-full border-collapse text-left text-sm">
            <thead>
              <tr className="border-b bg-muted/50 text-xs font-semibold tracking-wider uppercase text-muted-foreground">
                <th className="px-3.5 py-3">Ученик</th>
                <th className="px-2 py-3 text-center whitespace-nowrap">Долги</th>
                <th className="px-2 py-3 text-center whitespace-nowrap">В сроке</th>
                <th className="px-2 py-3 text-center whitespace-nowrap">Повтор.</th>
                <th className="px-3 py-3 whitespace-nowrap">Telegram</th>
                <th className="px-3.5 py-3 text-right whitespace-nowrap">Действия</th>
              </tr>
            </thead>
            <tbody className="divide-y">
              {visible.map((student) => {
                const isExpanded = expandedId === student.id;
                const totalTasks = student.openAssignments.length + student.closedAssignments.length;
                return (
                  <Fragment key={student.id}>
                    <tr className={cn("transition-colors hover:bg-muted/35", isExpanded && "bg-muted/25")}>
                      <td className="px-3.5 py-3">
                        <div className="flex flex-col">
                          <span className="font-semibold text-foreground whitespace-nowrap">{student.name}</span>
                          {student.guardianSummary && (
                            <span className="text-xs text-muted-foreground">{student.guardianSummary}</span>
                          )}
                        </div>
                      </td>
                      <td className="px-2 py-3 text-center tabular-nums">
                        <span className={cn(
                          "inline-flex min-w-7 items-center justify-center rounded-lg px-2 py-0.5 text-xs font-semibold",
                          student.overdue > 0 ? "bg-destructive/15 text-destructive" : "text-muted-foreground",
                        )}>
                          {student.overdue}
                        </span>
                      </td>
                      <td className="px-2 py-3 text-center tabular-nums text-muted-foreground">
                        {student.pending}
                      </td>
                      <td className="px-2 py-3 text-center tabular-nums">
                        <span className={cn(
                          "inline-flex min-w-7 items-center justify-center rounded-lg px-2 py-0.5 text-xs font-semibold",
                          student.review_overdue > 0 ? "bg-warning/20 text-warning-foreground" : "text-muted-foreground",
                        )}>
                          {student.review_overdue}
                        </span>
                      </td>
                      <td className="px-3 py-3 whitespace-nowrap">
                        <span className={cn(
                          "inline-flex items-center gap-1.5 rounded-lg px-2 py-1 text-xs font-medium whitespace-nowrap",
                          student.telegramState === "linked"
                            ? "bg-success/12 text-success"
                            : "bg-warning/15 text-warning-foreground",
                        )}>
                          <span className={cn(
                            "size-1.5 shrink-0 rounded-full",
                            student.telegramState === "linked" ? "bg-success" : "bg-warning",
                          )} aria-hidden="true" />
                          {student.telegramLabel}
                        </span>
                      </td>
                      <td className="px-3.5 py-3 text-right whitespace-nowrap">
                        <div className="inline-flex items-center justify-end gap-1.5">
                          {student.telegramState !== "linked" && (
                            <Button
                              type="button"
                              variant="outline"
                              size="sm"
                              onClick={() => jumpToGuardianLink(student.id)}
                            >
                              Привязать
                            </Button>
                          )}
                          {totalTasks > 0 && (
                            <button
                              type="button"
                              data-slot="button"
                              aria-expanded={isExpanded}
                              onClick={() => setExpandedId(isExpanded ? null : student.id)}
                              className="inline-flex min-h-8 items-center gap-1 rounded-lg px-2 text-xs font-medium whitespace-nowrap text-primary hover:bg-primary/10"
                            >
                              <span>Задания ({totalTasks})</span>
                              <ChevronDownIcon
                                aria-hidden="true"
                                className={cn("size-3.5 shrink-0 transition-transform", isExpanded && "rotate-180")}
                              />
                            </button>
                          )}
                        </div>
                      </td>
                    </tr>
                    {isExpanded && (
                      <tr className="bg-muted/20">
                        <td colSpan={6} className="px-5 py-4">
                          <div className="grid gap-6 md:grid-cols-2">
                            <div>
                              <h3 className="mb-2 text-xs font-semibold tracking-wider uppercase text-muted-foreground">
                                Открытые задания ({student.openAssignments.length})
                              </h3>
                              {student.openAssignments.length > 0 ? (
                                <AssignmentList assignments={student.openAssignments} />
                              ) : (
                                <p className="text-sm text-muted-foreground">Открытых заданий нет.</p>
                              )}
                            </div>
                            <div>
                              <h3 className="mb-2 text-xs font-semibold tracking-wider uppercase text-muted-foreground">
                                Закрытые за период ({student.closedAssignments.length})
                              </h3>
                              {student.closedAssignments.length > 0 ? (
                                <AssignmentList assignments={student.closedAssignments} />
                              ) : (
                                <p className="text-sm text-muted-foreground">Закрытых заданий за период нет.</p>
                              )}
                            </div>
                          </div>
                        </td>
                      </tr>
                    )}
                  </Fragment>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
