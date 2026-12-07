import Link from "next/link";
import { redirect } from "next/navigation";
import { currentAccount, supabase } from "../../../server/supabase";
import { saveReviewSettings } from "./actions";
import { reviewFields, type ReviewSettings } from "./settings";

const messages = {
  saved: "Настройки повторения сохранены.",
  invalid: "Введите целые числа в допустимых пределах. Каждый интервал в днях должен быть больше предыдущего.",
  error: "Сохранить настройки не удалось. Попробуйте ещё раз.",
};

export default async function ReviewSettingsPage({ searchParams }: { searchParams: Promise<{ status?: string }> }) {
  const client = await supabase(true);
  if (!(await currentAccount(client))) redirect("/");
  const { data, error } = await client.rpc("get_review_settings");
  if (error?.code === "42501") redirect("/account");
  if (error) throw new Error("Review settings lookup failed");
  const settings = data as ReviewSettings;
  const { status } = await searchParams;
  const message = Object.entries(messages).find(([key]) => key === status)?.[1];

  return <>
    <p><Link href="/account">Кабинет</Link></p>
    <h1>Настройки повторения</h1>
    {message && <p role={status === "saved" ? "status" : "alert"}>{message}</p>}
    <form action={saveReviewSettings}>
      {reviewFields.map(({ name, label, min, max }) => <label key={name}>
        {label}
        <input type="number" name={name} min={min} max={max} step={1} required defaultValue={settings[name]} />
      </label>)}
      <button>Сохранить настройки</button>
    </form>
  </>;
}
