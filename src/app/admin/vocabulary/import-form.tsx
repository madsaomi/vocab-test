"use client";

import { useActionState } from "react";
import { previewVocabulary, publishVocabulary } from "./actions";

function Publish({ id }: { id: string }) {
  const [state, publish, pending] = useActionState(publishVocabulary, {});
  if (state.changed !== undefined) return <p role="status">Импорт подтверждён. Добавлено версий: {state.changed}.</p>;
  return <form action={publish}>
    <input type="hidden" name="id" value={id} />
    {state.errors?.map((error) => <p role="alert" key={error}>{error}</p>)}
    <button disabled={pending}>{pending ? "Публикация…" : "Подтвердить импорт"}</button>
  </form>;
}

export function ImportForm() {
  const [state, preview, pending] = useActionState(previewVocabulary, {});
  const showCefr = state.rows?.some((row) => row.cefr);
  return <>
    <form action={preview}>
      <label>Файл словаря<input type="file" name="file" accept=".xlsx" required /></label>
      <button disabled={pending}>{pending ? "Проверка…" : "Предпросмотр"}</button>
    </form>
    {state.errors?.length ? <>
      <h2>Ошибки в файле</h2>
      <ul role="alert">{state.errors.map((error, index) => <li key={index}>{error}</li>)}</ul>
    </> : null}
    {state.rows?.length ? <>
      <h2>Предпросмотр</h2>
      <p>Строк без ошибок: {state.rows.length}.</p>
      <div className="import-preview">
        <table className="calendar-table">
          <thead><tr><th>Строка</th><th>Уровень</th><th>Юнит</th><th>День</th><th>Слово</th><th>Перевод</th>{showCefr && <th>CEFR</th>}</tr></thead>
          <tbody>{state.rows.map((row) => <tr key={row.line}>
            <td>{row.line}</td><td>{row.level}</td><td>{row.unit}</td>
            <td>{row.day}</td><td>{row.word}</td><td>{row.translation}</td>{showCefr && <td>{row.cefr ?? "—"}</td>}
          </tr>)}</tbody>
        </table>
      </div>
    </> : null}
    {state.changed !== undefined && <p role="status">Этот файл уже опубликован.</p>}
    {!pending && state.id && <Publish key={state.id} id={state.id} />}
  </>;
}
