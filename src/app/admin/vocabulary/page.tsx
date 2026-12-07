import { redirect } from "next/navigation";
import { accountRoles, currentAccount, supabase } from "../../../server/supabase";
import { ImportForm } from "./import-form";

export default async function VocabularyPage() {
  const client = await supabase(true);
  const account = await currentAccount(client);
  if (!account) redirect("/");
  const roles = await accountRoles(client, account.id);
  if (roles.error) throw new Error("Role lookup failed");
  if (!roles.data.some(({ role }) => role === "admin")) redirect("/account");

  return <>
    <p><a href="/account">Кабинет</a></p>
    <h1>Импорт словаря</h1>
    <p><a href="/vocabulary-template.xlsx" download>Скачать шаблон XLSX</a></p>
    <p>Один лист, до 1 000 строк и 2 МБ. Для обновления записи сохраните её Word ID и Sense ID.</p>
    <p>При необходимости добавьте столбец CEFR (A1–C2), чтобы указать уровень отдельного слова.</p>
    <ImportForm />
  </>;
}
