"use client";

import { useActionState } from "react";
import { createGuardianLink } from "./actions";

type StudentOption = { id: string; name: string };

export function GuardianLinkForm({ students }: { students: StudentOption[] }) {
  const [state, action, pending] = useActionState(createGuardianLink, null);

  return (
    <form action={action}>
      <label>
        Ученик
        <select name="student_id" required defaultValue={students[0]?.id ?? ""}>
          {students.map((student) => (
            <option key={student.id} value={student.id}>{student.name}</option>
          ))}
        </select>
      </label>
      <label>
        Имя родителя
        <input name="guardian_name" maxLength={120} required placeholder="Например, Мама Алисы" />
      </label>
      <label>
        Телефон родителя (необязательно)
        <input name="guardian_phone" type="tel" maxLength={40} placeholder="+998 90 000 00 00" />
      </label>
      <button type="submit" disabled={pending}>
        {pending ? "Создаём код..." : "Создать код привязки"}
      </button>
      {state?.error && <p role="alert">{state.error}</p>}
      {state?.code && (
        <p role="status">
          Одноразовый код создан: <code>/start {state.code}</code> (действует 72 часа).
        </p>
      )}
    </form>
  );
}
