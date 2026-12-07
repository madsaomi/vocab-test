type Assignment = {
  id: string; date: string; day: number; group: string;
  word_count: number; assessment_started: boolean; assessment_finished: boolean;
  followup_state?: "correction" | "retake" | "pause" | "result" | null;
};

const followupLabels = {
  correction: "Продолжить разбор ошибок",
  retake: "Продолжить повторную проверку",
  pause: "Вернуться после перерыва",
  result: "Посмотреть результат повторной проверки",
};

export function DailyWork({ today, assignments }: { today: string; assignments: Assignment[] }) {
  const sections = [
    { title: "Новые слова сегодня", items: assignments.filter((item) => item.date === today), empty: "На сегодня новых слов нет." },
    { title: "Задолженность", items: assignments.filter((item) => item.date < today), empty: "Просроченных заданий нет." },
  ];
  return <>{sections.map(({ title, items, empty }) => <section key={title}>
    <h2>{title}</h2>
    {items.length === 0 && <p>{empty}</p>}
    {items.length > 0 && <ul className="group-list">
      {items.map((item) => {
        const path = `/account/assignments/${item.id}`;
        return <li key={item.id}>
          <span>{item.date.split("-").reverse().join(".")} · {item.group} · День {item.day} ({item.word_count})</span>
          {!item.assessment_started && <a href={`${path}/study`}>Изучить</a>}
          {item.assessment_finished
            ? <a href={`${path}/followup`}>{item.followup_state ? followupLabels[item.followup_state] : "Разобрать ошибки"}</a>
            : <a href={`${path}/check`}>{item.assessment_started ? "Продолжить проверку" : "Начать проверку"}</a>}
        </li>;
      })}
    </ul>}
  </section>)}</>;
}
