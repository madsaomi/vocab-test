import Link from "next/link";
import { notFound, redirect } from "next/navigation";
import { currentAccount, supabase } from "../../../../../../server/supabase";
import {
  assignmentStatuses, dateLabel, durationLabel, ratio, reportFilters, reportSearch, timeLabel, uuid, type ReportQuery,
} from "../../../../report";
import styles from "../../../../report.module.css";

const sourceLabels = {
  initial: "Первая проверка",
  retake: "Повторная проверка",
  review: "Интервальное повторение",
};

const verdictLabels = {
  correct: "Верно",
  spelling: "Засчитано с опечаткой",
  incorrect: "Неверно",
};

const pronunciationLabels: Record<string, string> = {
  unavailable: "Без оценки произношения",
  issue: "Замечание к произношению",
  correct: "Произношение принято",
};

const focusSignalLabels: Record<string, string> = {
  visibility_hidden: "Вкладка скрыта",
  window_blur: "Потеря фокуса окна",
  pagehide: "Уход со страницы",
  paste_attempt: "Попытка вставки",
};

const sessionKindLabels: Record<string, string> = {
  check: "Первая проверка",
  followup: "Разбор и повторная проверка",
  review: "Интервальное повторение",
};

type StudentReport = {
  group: { id: string; name: string };
  student: { id: string; name: string };
  assignments: {
    id: string; date: string; study_day: number; deadline_at: string; completed_at: string | null;
    status: keyof typeof assignmentStatuses;
    first_correct: number; first_total: number; final_correct: number; final_total: number; attempts: number;
  }[];
  problem_words: {
    sense_id: string; word: string; translation: string; incorrect: number; spelling: number; pronunciation_issues: number;
  }[];
  future_reviews: { word: string; translation: string; due_at: string }[];
  attempts: {
    id: string; date: string; source: keyof typeof sourceLabels; word: string; translation: string;
    answer: string | null; verdict: keyof typeof verdictLabels | null; pronunciation_status: string | null;
  }[];
  focus_summary: {
    active_seconds: number;
    away_seconds: number;
    interruptions: number;
    paste_attempts: number;
    suggest_oral_check: boolean;
  };
  focus_events: {
    id: string;
    started_at: string;
    duration_ms: number;
    signal: string;
    session_kind: string;
    question: number;
    phase: string;
  }[];
};

export default async function TeacherStudentPage({ params, searchParams }: {
  params: Promise<{ id: string; studentId: string }>;
  searchParams: Promise<ReportQuery>;
}) {
  const { id, studentId } = await params;
  if (!uuid.test(id) || !uuid.test(studentId)) notFound();

  const client = await supabase(true);
  if (!(await currentAccount(client))) redirect("/");
  const filters = reportFilters(await searchParams);
  const { data, error } = await client.rpc("teacher_student_report", {
    target: id,
    learner: studentId,
    from_day: filters.from,
    to_day: filters.to,
    unit_name: filters.unit,
    assignment_status: filters.status,
  });
  if (error?.code === "42501" || error?.code === "P0002") notFound();
  if (error) throw new Error("Teacher student report lookup failed");
  const report = data as StudentReport;
  const groupPath = `/teacher/groups/${id}`;

  return <>
    <p><Link href={`${groupPath}?${reportSearch(filters)}`} prefetch={false}>{report.group.name}</Link></p>
    <h1>{report.student.name}</h1>
    <p className={styles.subtitle}>Отчёт за {dateLabel(filters.from)} — {dateLabel(filters.to)} по Ташкенту.</p>
    {filters.invalidPeriod && <p role="alert">Проверьте даты. Показан отчёт за последние 30 дней.</p>}
    {filters.unit && <p>Юнит — {filters.unit}</p>}
    <p><Link href={`${groupPath}/students/${studentId}/oral`} prefetch={false}>Устные проверки</Link></p>

    <section>
      <h2>Календарь заданий</h2>
      {filters.status && <p>Статус задания — {assignmentStatuses[filters.status]}</p>}
      {report.assignments.length === 0 && <p>Заданий по выбранным фильтрам нет.</p>}
      <ul className={styles.cards}>{report.assignments.map((assignment) => <li className={styles.card} key={assignment.id}>
        <h3>День {assignment.study_day} · <time dateTime={assignment.date}>{dateLabel(assignment.date)}</time></h3>
        <p className={styles.subtitle}>{assignmentStatuses[assignment.status]}</p>
        <dl className={styles.metrics}>
          <div><dt>Срок</dt><dd><time dateTime={assignment.deadline_at}>{timeLabel(assignment.deadline_at)}</time></dd></div>
          {assignment.completed_at && <div>
            <dt>Выполнено</dt><dd><time dateTime={assignment.completed_at}>{timeLabel(assignment.completed_at)}</time></dd>
          </div>}
          <div><dt>Первая точность</dt><dd>{ratio(assignment.first_correct, assignment.first_total)}</dd></div>
          <div><dt>Итоговая точность</dt><dd>{ratio(assignment.final_correct, assignment.final_total)}</dd></div>
          <div><dt>Проверок</dt><dd>{assignment.attempts}</dd></div>
        </dl>
      </li>)}</ul>
    </section>

    <section>
      <h2>Проблемные слова</h2>
      {report.problem_words.length === 0 && <p>Нет данных об ошибках за выбранный период.</p>}
      <ul className={styles.cards}>{report.problem_words.map((word) => <li className={styles.card} key={word.sense_id}>
        <h3><span lang="en">{word.word}</span> — {word.translation}</h3>
        <dl className={styles.metrics}>
          <div><dt>Неверных ответов</dt><dd>{word.incorrect}</dd></div>
          <div><dt>Ошибок в написании</dt><dd>{word.spelling}</dd></div>
          <div><dt>Замечаний к произношению</dt><dd>{word.pronunciation_issues}</dd></div>
        </dl>
      </li>)}</ul>
    </section>

    <section>
      <h2>Ближайшие повторения</h2>
      {report.future_reviews.length > 0
        ? <table className={`calendar-table ${styles.table}`}>
          <thead><tr><th scope="col">Слово</th><th scope="col">Запланировано</th></tr></thead>
          <tbody>{report.future_reviews.map((review, index) => <tr key={`${review.word}-${review.due_at}-${index}`}>
            <td><span lang="en">{review.word}</span> — {review.translation}</td>
            <td><time dateTime={review.due_at}>{timeLabel(review.due_at)}</time></td>
          </tr>)}</tbody>
        </table>
        : <p>Нет запланированных повторений.</p>}
    </section>

    <section>
      <h2>Активность и прерывания</h2>
      <dl className={styles.metrics}>
        <div><dt>Активное время</dt><dd>{durationLabel(report.focus_summary.active_seconds)}</dd></div>
        <div><dt>Прерывания</dt><dd>{report.focus_summary.interruptions}</dd></div>
        <div><dt>Время отсутствия</dt><dd>{durationLabel(report.focus_summary.away_seconds)}</dd></div>
        <div><dt>Попытки вставки</dt><dd>{report.focus_summary.paste_attempts}</dd></div>
      </dl>
      {report.focus_summary.suggest_oral_check && <p>Рекомендуется устная проверка</p>}
      {report.focus_events.length > 0
        ? <details>
          <summary>Зафиксированные события ({report.focus_events.length})</summary>
          <ul className={styles.cards}>{report.focus_events.map((event) => <li className={styles.card} key={event.id}>
            <p><time dateTime={event.started_at}>{timeLabel(event.started_at)}</time> · {sessionKindLabels[event.session_kind] ?? event.session_kind}</p>
            <p>{focusSignalLabels[event.signal] ?? event.signal} · Слово {event.question}</p>
            {event.duration_ms > 0 && <p>Длительность — {durationLabel(Math.round(event.duration_ms / 1000))}</p>}
          </li>)}</ul>
        </details>
        : <p>За выбранный период прерываний не зафиксировано.</p>}
    </section>

    <section>
      <h2>История попыток</h2>
      {report.attempts.length > 0
        ? <details>
          <summary>Последние ответы за период ({report.attempts.length})</summary>
          <ul className={styles.cards}>{report.attempts.map((attempt) => <li className={styles.card} key={attempt.id}>
            <p><time dateTime={attempt.date}>{timeLabel(attempt.date)}</time> · {sourceLabels[attempt.source]}</p>
            <h3><span lang="en">{attempt.word}</span> — {attempt.translation}</h3>
            <p>Ответ ученика — <span lang="en">{attempt.answer || "—"}</span></p>
            <p>{attempt.verdict ? verdictLabels[attempt.verdict] : "Нет результата"}{
              attempt.pronunciation_status && pronunciationLabels[attempt.pronunciation_status]
                ? ` · ${pronunciationLabels[attempt.pronunciation_status]}` : ""
            }</p>
          </li>)}</ul>
        </details>
        : <p>За выбранный период ответов нет.</p>}
    </section>
  </>;
}
