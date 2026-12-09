import { randomUUID } from "node:crypto";
import { redirect } from "next/navigation";
import { accountRoles, currentAccount, supabase } from "../../../server/supabase";
import { saveGroup } from "./actions";
import { Button, buttonVariants } from "@/components/ui/button";
import { EmptyState, formGrid, formStack, Notice, Page, PageHeader, Panel, SectionTitle } from "@/components/app/page";
import { cn } from "@/lib/utils";

const messages = {
  saved: "Группа сохранена.",
  invalid: "Проверьте дату, название, уровень и роли выбранных участников.",
  duplicate: "Эта форма уже была отправлена. Проверьте список групп.",
  error: "Сохранение не удалось. Откройте группу и попробуйте снова.",
};

export default async function GroupsPage({ searchParams }: { searchParams: Promise<{ edit?: string; status?: string }> }) {
  const client = await supabase(true);
  const account = await currentAccount(client);
  if (!account) redirect("/");
  const roles = await accountRoles(client, account.id);
  if (roles.error) throw new Error("Role lookup failed");
  if (!roles.data.some(({ role }) => role === "admin")) redirect("/account");

  const { edit, status } = await searchParams;
  const [groups, profiles, assignments] = await Promise.all([
    client.from("groups").select("id, name, level, starts_on, manager_id").order("starts_on").order("name"),
    client.from("profiles").select("id, display_name, user_roles(role)").eq("active", true).order("display_name"),
    client.from("teacher_groups").select("group_id, teacher_id"),
  ]);
  if (groups.error || profiles.error || assignments.error) throw new Error("Group data lookup failed");

  const group = groups.data.find(({ id }) => id === edit);
  const teachers = profiles.data.filter(({ user_roles }) => user_roles.some(({ role }) => role === "teacher"));
  const managers = profiles.data.filter(({ user_roles }) => user_roles.some(({ role }) => role === "manager"));
  const students = profiles.data.filter(({ user_roles }) => user_roles.some(({ role }) => role === "student"));
  const teacher = assignments.data.find(({ group_id }) => group_id === group?.id)?.teacher_id;
  const roster = group
    ? await client.from("enrollments").select("student_id").eq("group_id", group.id).is("withdrawn_at", null)
    : null;
  if (roster?.error) throw new Error("Group roster lookup failed");
  const enrolled = new Set(roster?.data?.map(({ student_id }) => student_id));
  const message = Object.entries(messages).find(([key]) => key === status)?.[1];

  return <Page width="wide">
    <PageHeader title="Учебные группы" back={{ href: "/account", label: "Кабинет" }} />
    {message && <Notice tone={status === "saved" ? "success" : "error"}>{message}</Notice>}
    <div className="grid items-start gap-6 lg:grid-cols-[minmax(0,1fr)_minmax(0,1.2fr)]">
    <section className="flex flex-col gap-3">
      <SectionTitle>Все группы</SectionTitle>
      {groups.data.length ? <ul className="flex flex-col divide-y overflow-hidden rounded-2xl border bg-card">
        {groups.data.map((item) => <li key={item.id} className={cn(
          "flex flex-col gap-2 border-l-4 border-l-transparent px-5 py-4",
          item.id === group?.id && "border-l-primary bg-muted/50",
        )}>
          <div className="flex flex-col">
            <span className="font-display text-lg font-semibold tracking-tight">{item.name}</span>
            <span className="text-sm text-muted-foreground">{item.level} · Старт <time dateTime={item.starts_on}>{item.starts_on.split("-").reverse().join(".")}</time></span>
          </div>
          <div className="flex flex-wrap gap-2">
            <a href={`/admin/groups?edit=${item.id}`} className={buttonVariants({ variant: "outline", size: "sm" })} aria-current={item.id === group?.id ? "page" : undefined}>Изменить</a>
            <a href={`/admin/groups/${item.id}/calendar`} className={buttonVariants({ variant: "ghost", size: "sm" })}>Календарь группы</a>
          </div>
        </li>)}
      </ul> : <EmptyState>Групп пока нет.</EmptyState>}
    </section>
    <Panel
      title={group ? `Редактирование: ${group.name}` : "Новая группа"}
      actions={group && <a href="/admin/groups" className={buttonVariants({ variant: "outline", size: "sm" })}>Создать новую группу</a>}
    >
    {(!teachers.length || !managers.length) && <Notice tone="info">Для сохранения группы нужны активные преподаватель и менеджер.</Notice>}
    <form key={group?.id ?? "new"} action={saveGroup} className={formStack}>
      <input type="hidden" name="id" value={group?.id ?? randomUUID()} />
      <input type="hidden" name="mode" value={group ? "update" : "create"} />
      <label>Название<input name="name" required maxLength={120} defaultValue={group?.name} /></label>
      <div className={formGrid}>
      <label>Уровень<input name="level" required maxLength={60} defaultValue={group?.level ?? "Beginner"} /></label>
      <label>Дата старта<input type="date" name="start" required defaultValue={group?.starts_on} /></label>
      </div>
      <label>Преподаватель<select name="teacher" required defaultValue={teacher ?? ""}>
        <option value="">Выберите преподавателя</option>
        {teachers.map(({ id, display_name }) => <option key={id} value={id}>{display_name}</option>)}
      </select></label>
      <label>Менеджер<select name="manager" required defaultValue={group?.manager_id ?? ""}>
        <option value="">Выберите менеджера</option>
        {managers.map(({ id, display_name }) => <option key={id} value={id}>{display_name}</option>)}
      </select></label>
      <fieldset>
        <legend>Ученики</legend>
        {students.map(({ id, display_name }) => <label className="roster-choice" key={id}>
          <input type="checkbox" name="students" value={id} defaultChecked={enrolled.has(id)} />
          {display_name}
        </label>)}
        {!students.length && <p className="text-sm text-muted-foreground">Активных учеников пока нет.</p>}
      </fieldset>
      <Button disabled={!teachers.length || !managers.length} className="w-full sm:w-fit">Сохранить группу</Button>
    </form>
    </Panel>
    </div>
  </Page>;
}
