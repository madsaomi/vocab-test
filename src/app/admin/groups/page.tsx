import { randomUUID } from "node:crypto";
import { redirect } from "next/navigation";
import { accountRoles, currentAccount, supabase } from "../../../server/supabase";
import { saveGroup } from "./actions";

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

  return <>
    <p><a href="/account">Кабинет</a></p>
    <h1>Учебные группы</h1>
    {message && <p role={status === "saved" ? "status" : "alert"}>{message}</p>}
    {groups.data.length ? <ul className="group-list">
      {groups.data.map((item) => <li key={item.id}>
        <a href={`/admin/groups?edit=${item.id}`}>{item.name}</a>
        <span>{item.level} · <time dateTime={item.starts_on}>{item.starts_on.split("-").reverse().join(".")}</time></span>
        <a href={`/admin/groups/${item.id}/calendar`}>Календарь группы</a>
      </li>)}
    </ul> : <p>Групп пока нет.</p>}
    <h2>{group ? `Редактирование: ${group.name}` : "Новая группа"}</h2>
    {group && <a href="/admin/groups">Создать новую группу</a>}
    {(!teachers.length || !managers.length) && <p>Для сохранения группы нужны активные преподаватель и менеджер.</p>}
    <form key={group?.id ?? "new"} action={saveGroup}>
      <input type="hidden" name="id" value={group?.id ?? randomUUID()} />
      <input type="hidden" name="mode" value={group ? "update" : "create"} />
      <label>Название<input name="name" required maxLength={120} defaultValue={group?.name} /></label>
      <label>Уровень<input name="level" required maxLength={60} defaultValue={group?.level ?? "Beginner"} /></label>
      <label>Дата старта<input type="date" name="start" required defaultValue={group?.starts_on} /></label>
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
        {!students.length && <p>Активных учеников пока нет.</p>}
      </fieldset>
      <button disabled={!teachers.length || !managers.length}>Сохранить группу</button>
    </form>
  </>;
}
