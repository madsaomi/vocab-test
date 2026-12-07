import Link from "next/link";
import { startReview } from "./actions";

const intervalLabels = {
  "2h": "Первая ступень",
  "2d": "Вторая ступень",
  "7d": "Третья ступень",
  "30d": "Четвёртая ступень",
  "60d": "Длительное повторение",
};

const tashkentDateTime = new Intl.DateTimeFormat("ru-RU", {
  dateStyle: "medium", timeStyle: "short", timeZone: "Asia/Tashkent",
});

function formatDuration(minutes: number) {
  if (minutes % 1440 === 0) return `${minutes / 1440} дн.`;
  if (minutes % 60 === 0) return `${minutes / 60} ч`;
  return `${minutes} мин`;
}

export type ReviewOverview = {
  due_count: number;
  next_due_at: string | null;
  active_session_id: string | null;
  mastered_count: number;
  intervals: { interval: keyof typeof intervalLabels; minutes?: number; correct: number; total: number }[];
};

export function ReviewOverviewPanel({ data }: { data: ReviewOverview }) {
  return <section id="review">
    <h2>Повторение</h2>
    <p>{data.due_count > 0 ? `Слов к повторению сейчас — ${data.due_count}.` : "Сейчас слов к повторению нет."}</p>
    {data.next_due_at && <p>
      Ближайшее повторение — <time dateTime={data.next_due_at}>{tashkentDateTime.format(new Date(data.next_due_at))}</time> по Ташкенту.
    </p>}
    {data.active_session_id
      ? <Link href={`/account/review/${data.active_session_id}`} prefetch={false}>Продолжить повторение</Link>
      : data.due_count > 0 && <form action={startReview}><button>Повторить</button></form>}
    <p>Окончательно выучено слов — {data.mastered_count}.</p>
    <h3>Результаты повторения</h3>
    {data.intervals.length > 0 ? <table className="calendar-table">
      <thead><tr><th scope="col">Интервал</th><th scope="col">Верных ответов</th></tr></thead>
      <tbody>{data.intervals.map(({ interval, minutes, correct, total }) => <tr key={interval}>
        <th scope="row">{intervalLabels[interval]}{minutes ? ` (сейчас ${formatDuration(minutes)})` : ""}</th>
        <td>{total > 0 ? `${Math.round(correct * 100 / total)}% (${correct} из ${total})` : "Нет данных"}</td>
      </tr>)}</tbody>
    </table> : <p>Пока нет результатов.</p>}
  </section>;
}
