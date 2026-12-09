import Link from "next/link";
import { redirect } from "next/navigation";
import { ChevronRightIcon, UsersIcon } from "lucide-react";
import { EmptyState, Page, PageHeader } from "@/components/app/page";
import { currentAccount, supabase } from "../../server/supabase";
import { dateLabel } from "./report";

type Group = { id: string; name: string; level: string; starts_on: string };

export default async function TeacherPage() {
  const client = await supabase(true);
  if (!(await currentAccount(client))) redirect("/");
  const { data, error } = await client.rpc("list_teacher_groups");
  if (error?.code === "42501") redirect("/account");
  if (error) throw new Error("Teacher groups lookup failed");
  const groups = data as Group[];

  return <Page width="wide">
    <PageHeader title="Мои группы" back={{ href: "/account", label: "Кабинет" }} />
    {groups.length > 0
      ? <ul className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">{groups.map((group) => <li key={group.id}>
        <Link
          href={`/teacher/groups/${group.id}`}
          prefetch={false}
          className="group flex h-full items-center gap-3 rounded-xl border bg-card p-4 transition-colors hover:border-primary/30 hover:bg-secondary/40"
        >
          <span aria-hidden="true" className="grid size-11 shrink-0 place-items-center rounded-lg bg-secondary text-secondary-foreground">
            <UsersIcon className="size-5" />
          </span>
          <span className="flex min-w-0 flex-1 flex-col">
            <span className="font-semibold">{group.name}</span>
            <span className="text-sm text-muted-foreground">
              {group.level} · Старт <time dateTime={group.starts_on}>{dateLabel(group.starts_on)}</time>
            </span>
          </span>
          <ChevronRightIcon aria-hidden="true" className="size-4 text-muted-foreground" />
        </Link>
      </li>)}</ul>
      : <EmptyState>Группы пока не назначены.</EmptyState>}
  </Page>;
}
