"use client";

import { useActionState } from "react";
import { Button } from "@/components/ui/button";
import { Notice, SectionTitle } from "@/components/app/page";
import { previewVocabulary, publishVocabulary } from "./actions";

function Publish({ id }: { id: string }) {
  const [state, publish, pending] = useActionState(publishVocabulary, {});
  if (state.changed !== undefined) return <Notice tone="success">Импорт подтверждён. Добавлено версий: {state.changed}.</Notice>;
  return <form action={publish} className="flex flex-col gap-3">
    <input type="hidden" name="id" value={id} />
    {state.errors?.map((error) => <Notice tone="error" key={error}>{error}</Notice>)}
    <Button disabled={pending} size="lg" className="w-full sm:w-fit">{pending ? "Публикация…" : "Подтвердить импорт"}</Button>
  </form>;
}

export function ImportForm() {
  const [state, preview, pending] = useActionState(previewVocabulary, {});
  const showCefr = state.rows?.some((row) => row.cefr);
  return <div className="flex flex-col gap-5">
    <form action={preview} className="flex flex-col gap-3 sm:flex-row sm:items-end">
      <label className="flex-1">Файл словаря<input type="file" name="file" accept=".xlsx" required /></label>
      <Button disabled={pending} variant="outline">{pending ? "Проверка…" : "Предпросмотр"}</Button>
    </form>
    {state.errors?.length ? <section className="flex flex-col gap-2">
      <SectionTitle as="h2">Ошибки в файле</SectionTitle>
      <ul role="alert" className="flex flex-col gap-1 rounded-lg border border-destructive/30 bg-destructive/5 px-4 py-3 text-sm text-destructive">
        {state.errors.map((error, index) => <li key={index}>{error}</li>)}
      </ul>
    </section> : null}
    {state.rows?.length ? <section className="flex flex-col gap-2">
      <SectionTitle as="h2" description={`Строк без ошибок: ${state.rows.length}.`}>Предпросмотр</SectionTitle>
      <div className="import-preview">
        <table className="calendar-table">
          <thead><tr><th>Строка</th><th>Уровень</th><th>Юнит</th><th>День</th><th>Слово</th><th>Перевод</th>{showCefr && <th>CEFR</th>}</tr></thead>
          <tbody>{state.rows.map((row) => <tr key={row.line}>
            <td className="tabular-nums">{row.line}</td><td>{row.level}</td><td>{row.unit}</td>
            <td className="tabular-nums">{row.day}</td><td lang="en" className="font-medium">{row.word}</td><td>{row.translation}</td>{showCefr && <td>{row.cefr ?? "—"}</td>}
          </tr>)}</tbody>
        </table>
      </div>
    </section> : null}
    {state.changed !== undefined && <Notice tone="info">Этот файл уже опубликован.</Notice>}
    {!pending && state.id && <Publish key={state.id} id={state.id} />}
  </div>;
}
