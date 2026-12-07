import Link from "next/link";
import { redirect } from "next/navigation";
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

  return <>
    <p><Link href="/account">Кабинет</Link></p>
    <h1>Мои группы</h1>
    {groups.length > 0
      ? <ul className="group-list">{groups.map((group) => <li key={group.id}>
        <Link href={`/teacher/groups/${group.id}`} prefetch={false}>{group.name}</Link>
        <span>{group.level} · Старт <time dateTime={group.starts_on}>{dateLabel(group.starts_on)}</time></span>
      </li>)}</ul>
      : <p>Группы пока не назначены.</p>}
  </>;
}
