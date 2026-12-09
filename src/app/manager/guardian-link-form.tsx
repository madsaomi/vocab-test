"use client";

import { useActionState, useState } from "react";
import { createGuardianLink } from "./actions";
import styles from "./report.module.css";
import { Button } from "@/components/ui/button";
import { Notice } from "@/components/app/page";

type StudentOption = { id: string; name: string };
type GuardianOption = { id: string; name: string; phone: string | null };

export function GuardianLinkForm({
  students,
  guardians = [],
}: {
  students: StudentOption[];
  guardians?: GuardianOption[];
}) {
  const [state, action, pending] = useActionState(createGuardianLink, null);
  const [existingGuardian, setExistingGuardian] = useState("");
  const usingExisting = existingGuardian.length > 0;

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
      {guardians.length > 0 && (
        <label>
          Существующий родитель
          <select
            name="existing_guardian"
            value={existingGuardian}
            onChange={(event) => setExistingGuardian(event.target.value)}
          >
            <option value="">Новый родитель</option>
            {guardians.map((guardian) => (
              <option key={guardian.id} value={guardian.id}>
                {guardian.name}{guardian.phone ? ` (${guardian.phone})` : ""}
              </option>
            ))}
          </select>
        </label>
      )}
      {!usingExisting && (
        <>
          <label>
            Имя родителя
            <input name="guardian_name" maxLength={120} required placeholder="Например, Мама Алисы" />
          </label>
          <label>
            Телефон родителя (необязательно)
            <input name="guardian_phone" type="tel" maxLength={40} placeholder="+998 90 000 00 00" />
          </label>
        </>
      )}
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
