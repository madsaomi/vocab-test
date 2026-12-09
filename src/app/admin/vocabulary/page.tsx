import { redirect } from "next/navigation";
import { DownloadIcon } from "lucide-react";
import { buttonVariants } from "@/components/ui/button";
import { Page, PageHeader, Panel } from "@/components/app/page";
import { accountRoles, currentAccount, supabase } from "../../../server/supabase";
import { ImportForm } from "./import-form";

export default async function VocabularyPage() {
  const client = await supabase(true);
  const account = await currentAccount(client);
  if (!account) redirect("/");
  const roles = await accountRoles(client, account.id);
  if (roles.error) throw new Error("Role lookup failed");
  if (!roles.data.some(({ role }) => role === "admin")) redirect("/account");

  return <Page width="wide">
    <PageHeader
      title="Импорт словаря"
      back={{ href: "/account", label: "Кабинет" }}
      actions={<a href="/vocabulary-template.xlsx" download className={buttonVariants({ variant: "outline" })}>
        <DownloadIcon data-icon="inline-start" aria-hidden="true" />Скачать шаблон XLSX
      </a>}
    />
    <Panel>
      <ul className="flex list-disc flex-col gap-1 pl-5 text-sm text-muted-foreground">
        <li>Один лист, до 1 000 строк и 2 МБ. Для обновления записи сохраните её Word ID и Sense ID.</li>
        <li>При необходимости добавьте столбец CEFR (A1–C2), чтобы указать уровень отдельного слова.</li>
      </ul>
      <ImportForm />
    </Panel>
  </Page>;
}
