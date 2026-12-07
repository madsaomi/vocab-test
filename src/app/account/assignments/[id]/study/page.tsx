import { notFound, redirect } from "next/navigation";
import { currentAccount, supabase } from "../../../../../server/supabase";
import styles from "./study.module.css";

type StudyWord = {
  position: number;
  word: string;
  translation: string;
  part_of_speech: string | null;
  definition: string | null;
  example_1: string | null;
  example_2: string | null;
  image: string | null;
  audio: string | null;
};

type StudyAssignment = {
  id: string;
  day: number;
  group: string;
  words: StudyWord[];
};

export default async function StudyPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  if (!/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(id)) notFound();

  const client = await supabase(true);
  if (!await currentAccount(client)) redirect("/");
  const { data, error } = await client.rpc("my_assignment_study", { target: id });
  const check = `/account/assignments/${id}/check`;
  // SPEC §5/§12: these words wait for an oral answer in another check, retake or review session.
  if (error?.code === "55000" && error.message === "Words are being assessed elsewhere") {
    return <>
      <p><a href="/account">Кабинет ученика</a></p>
      <h1>Слова для изучения</h1>
      <p role="status">Сейчас эти слова проверяются в другом задании или в повторении. Карточки откроются,
        когда вы ответите на них устно.</p>
    </>;
  }
  if (error?.code === "55000") redirect(check);
  if (error?.code === "42501") notFound();
  if (error) throw new Error("Study assignment lookup failed");
  if (!data) notFound();
  const assignment: StudyAssignment = data;

  return <>
    <p><a href="/account">Кабинет ученика</a></p>
    <h1>Слова для изучения</h1>
    <p>{assignment.group} · День {assignment.day}</p>
    <table className={`calendar-table ${styles.wordTable}`}>
      <thead><tr><th scope="col">Слово</th><th scope="col">Перевод</th></tr></thead>
      <tbody>{assignment.words.map((item) => <tr key={item.position}>
        <td lang="en"><a href={`#word-${item.position}`}>{item.word}</a></td>
        <td>{item.translation}</td>
      </tr>)}</tbody>
    </table>
    <h2>Карточки</h2>
    {assignment.words.map((item) => <article className={styles.card} id={`word-${item.position}`} key={item.position}>
      <h3 lang="en">{item.word}</h3>
      <p>{item.translation}</p>
      {item.part_of_speech && <p><span>Часть речи</span> <span lang="en">{item.part_of_speech}</span></p>}
      {item.definition && <p lang="en">{item.definition}</p>}
      {(item.example_1 || item.example_2) && <ul lang="en">
        {item.example_1 && <li>{item.example_1}</li>}
        {item.example_2 && <li>{item.example_2}</li>}
      </ul>}
      {item.image && <img src={item.image} alt={`Иллюстрация к слову «${item.word}»`} loading="lazy" referrerPolicy="no-referrer" />}
      {item.audio && <audio aria-label={`Произношение слова «${item.word}»`} src={item.audio} controls preload="none" />}
    </article>)}
    <p><a href={check}>Перейти к проверке</a></p>
  </>;
}
