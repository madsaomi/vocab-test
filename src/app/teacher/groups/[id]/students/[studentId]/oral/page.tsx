import Link from "next/link";
import { notFound, redirect } from "next/navigation";
import { currentAccount, supabase } from "../../../../../../../server/supabase";
import { finishOralCheck, startOralCheck } from "./actions";
import styles from "./oral.module.css";

type CheckSummary = { id: string; started_at: string; finished_at: string | null; total: number; correct: number | null };
type CheckList = { group_name: string; student_name: string; checks: CheckSummary[] };
type Result = "correct" | "incorrect" | "skipped";
type Pronunciation = "clear" | "issue" | "not_checked";
type Spelling = "correct" | "incorrect" | "not_checked";
type Item = {
  position: number;
  prompt: string;
  expected: string;
  result: Result | null;
  pronunciation: Pronunciation | null;
  spelling: Spelling | null;
  note: string | null;
};
type Check = { group_id: string; student_id: string; id: string; finished_at: string | null; items: Item[] };

const resultLabels: Record<Result, string> = {
  correct: "Верно",
  incorrect: "Не засчитано",
  skipped: "Пропущено",
};
const pronunciationLabels: Record<Pronunciation, string> = {
  not_checked: "Не оценивалось",
  clear: "Разборчиво",
  issue: "Требуется коррекция",
};
const spellingLabels: Record<Spelling, string> = {
  not_checked: "Не проверялась",
  correct: "Верно",
  incorrect: "Есть ошибка",
};
const localTime = new Intl.DateTimeFormat("ru-RU", {
  dateStyle: "short", timeStyle: "short", timeZone: "Asia/Tashkent",
});
const uuid = /^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i;

function ItemHeading({ item }: { item: Item }) {
  return <><span>{item.prompt}</span>{" — "}<strong lang="en">{item.expected}</strong></>;
}

export default async function OralChecksPage({ params, searchParams }: {
  params: Promise<{ id: string; studentId: string }>;
  searchParams: Promise<{ check?: string; status?: string }>;
}) {
  const [{ id, studentId }, query] = await Promise.all([params, searchParams]);
  if (!uuid.test(id) || !uuid.test(studentId) || (query.check !== undefined && !uuid.test(query.check))) notFound();

  const client = await supabase(true);
  if (!(await currentAccount(client))) redirect("/");
  const lookup = await client.rpc("read_oral_checks", { target_group: id, target_student: studentId });
  if (lookup.error?.code === "42501") notFound();
  if (lookup.error) throw new Error("Oral check history lookup failed");
  const info = lookup.data as CheckList;
  const draft = info.checks.find((entry) => !entry.finished_at);
  let check: Check | null = null;
  if (query.check) {
    const detail = await client.rpc("read_oral_check", { target: query.check });
    if (detail.error?.code === "42501") notFound();
    if (detail.error) throw new Error("Oral check lookup failed");
    check = detail.data as Check;
    if (check.group_id !== id || check.student_id !== studentId) notFound();
  }
  const studentPath = `/teacher/groups/${id}/students/${studentId}`;
  const path = `${studentPath}/oral`;

  return <>
    <p><Link href={studentPath}>Карточка ученика</Link></p>
    <h1>Устные проверки</h1>
    <p>{info.student_name} · {info.group_name}</p>
    {query.status === "empty" && <p role="status">У ученика пока нет назначенных слов в этой группе.</p>}
    {query.status === "invalid" && <p role="alert">Проверьте, что отмечено каждое слово и комментарии не длиннее 300 символов.</p>}
    {query.status === "saved" && <p role="status">Результаты устной проверки сохранены.</p>}
    {draft
      ? draft.id !== check?.id && <p><Link href={`${path}?check=${draft.id}`}>Продолжить проверку</Link></p>
      : <form action={startOralCheck.bind(null, id, studentId)}><button>Сформировать набор слов</button></form>}

    {check && !check.finished_at && <>
      <h2>Проверка ученика</h2>
      <p>Назовите ученику русский перевод и отметьте результат по каждому слову.</p>
      <form action={finishOralCheck.bind(null, id, studentId, check.id, check.items.map(({ position }) => position))}>
        {check.items.map((item) => <fieldset className={styles.item} key={item.position}>
          <legend><ItemHeading item={item} /></legend>
          <div className={styles.fields}>
            <label>Результат
              <select name={`result-${item.position}`} defaultValue="" required>
                <option value="" disabled>Выберите результат</option>
                {Object.entries(resultLabels).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
              </select>
            </label>
            <label>Произношение
              <select name={`pronunciation-${item.position}`} defaultValue="not_checked">
                {Object.entries(pronunciationLabels).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
              </select>
            </label>
            <label>Орфография
              <select name={`spelling-${item.position}`} defaultValue="not_checked">
                {Object.entries(spellingLabels).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
              </select>
            </label>
            <label>Комментарий
              <textarea name={`note-${item.position}`} rows={2} maxLength={300} />
            </label>
          </div>
        </fieldset>)}
        <button>Сохранить результаты</button>
      </form>
    </>}

    {check?.finished_at && <section>
      <h2>Результат проверки</h2>
      <p>{check.items.filter((item) => item.result === "correct").length} из {check.items.length} верно</p>
      <ul className="group-list">
        {check.items.map((item) => <li key={item.position}>
          <div><ItemHeading item={item} /></div>
          {item.result && <span>{resultLabels[item.result]}</span>}
          {item.pronunciation && item.pronunciation !== "not_checked" && <span>Произношение · {pronunciationLabels[item.pronunciation]}</span>}
          {item.spelling && item.spelling !== "not_checked" && <span>Орфография · {spellingLabels[item.spelling]}</span>}
          {item.note && <p className={styles.note}>{item.note}</p>}
        </li>)}
      </ul>
    </section>}

    <section>
      <h2>История</h2>
      {info.checks.length === 0 ? <p>Проверок пока нет.</p> : <ul className="group-list">
        {info.checks.map((entry) => <li key={entry.id}>
          <Link href={`${path}?check=${entry.id}`} aria-current={entry.id === check?.id ? "page" : undefined}>
            {localTime.format(new Date(entry.finished_at ?? entry.started_at))}
          </Link>
          <span>{entry.finished_at ? `${entry.correct} из ${entry.total} верно` : `В процессе · ${entry.total} слов`}</span>
        </li>)}
      </ul>}
    </section>
  </>;
}
