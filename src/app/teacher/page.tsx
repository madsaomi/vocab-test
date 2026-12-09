import Link from "next/link";
import { redirect } from "next/navigation";
import { ChevronRightIcon } from "lucide-react";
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
      ? <ul className="flex flex-col divide-y overflow-hidden rounded-2xl border bg-card">{groups.map((group) => <li key={group.id}>
        <Link
          href={`/teacher/groups/${group.id}`}
          prefetch={false}
          className="group flex items-center gap-4 px-5 py-4 transition-colors hover:bg-muted/60"
        >
          <span className="flex min-w-0 flex-1 flex-col gap-0.5">
            <span className="font-display text-xl font-semibold tracking-tight">{group.name}</span>
            <span className="text-sm text-muted-foreground">
              {group.level} · Старт <time dateTime={group.starts_on}>{dateLabel(group.starts_on)}</time>
            </span>
          </span>
          <ChevronRightIcon aria-hidden="true" className="size-4 text-muted-foreground transition-transform group-hover:translate-x-0.5" />
        </Link>
      </li>)}</ul>
      : <EmptyState>Группы пока не назначены.</EmptyState>}
  </Page>;
}
