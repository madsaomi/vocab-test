"use client";

import { useActionState } from "react";
import { createGuardianLink } from "./actions";
import styles from "./report.module.css";
import { Button } from "@/components/ui/button";
import { Notice } from "@/components/app/page";

type StudentOption = { id: string; name: string };

export function GuardianLinkForm({ students }: { students: StudentOption[] }) {
  const [state, action, pending] = useActionState(createGuardianLink, null);

  return (
    <form action={action} className={styles.form}>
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
      <Button disabled={pending} className="w-full sm:w-fit">
        {pending ? "Создаём код..." : "Создать код привязки"}
      </Button>
      {state?.error && <Notice tone="error">{state.error}</Notice>}
      {state?.code && (
        <Notice tone="success">
          Одноразовый код создан: <code className="rounded bg-card px-1.5 py-0.5 font-mono text-foreground select-all">/start {state.code}</code> (действует 72 часа).
        </Notice>
      )}
    </form>
  );
}
