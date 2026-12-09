"use client";

import { useActionState, useEffect, useState } from "react";
import { CheckIcon, CopyIcon } from "lucide-react";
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
  const [studentId, setStudentId] = useState(students[0]?.id ?? "");
  const [existingGuardian, setExistingGuardian] = useState("");
  const [copied, setCopied] = useState(false);
  const usingExisting = existingGuardian.length > 0;

  useEffect(() => {
    function onSelectStudent(event: Event) {
      const id = (event as CustomEvent<{ studentId?: string }>).detail?.studentId;
      if (id && students.some((s) => s.id === id)) {
        setStudentId(id);
      }
    }
    window.addEventListener("manager:select-student", onSelectStudent);
    return () => window.removeEventListener("manager:select-student", onSelectStudent);
  }, [students]);

  async function copyParentMessage(code: string) {
    const studentName = students.find((s) => s.id === studentId)?.name;
    const text = [
      `Здравствуйте! Это учебный центр Stanford.`,
      studentName
        ? `Чтобы получать уведомления о заданиях ученика (${studentName}) в Telegram, откройте наш бот и отправьте ему команду:`
        : `Чтобы получать уведомления о заданиях ребёнка в Telegram, откройте наш бот и отправьте ему команду:`,
      `/start ${code}`,
      `Код действует 72 часа.`,
    ].join("\n");
    try {
      await navigator.clipboard.writeText(text);
      setCopied(true);
      setTimeout(() => setCopied(false), 2500);
    } catch {
      // Clipboard API unavailable; code remains selectable on screen.
    }
  }

  return (
    <form action={action} className={styles.form}>
      <label>
        Ученик
        <select name="student_id" required value={studentId} onChange={(e) => setStudentId(e.target.value)}>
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
          <div className="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
            <span>
              Одноразовый код создан:{" "}
              <code className="rounded bg-card px-1.5 py-0.5 font-mono text-foreground select-all">/start {state.code}</code>{" "}
              (действует 72 часа).
            </span>
            <Button
              type="button"
              variant="outline"
              size="sm"
              className="w-full shrink-0 sm:w-fit"
              onClick={() => copyParentMessage(state.code!)}
            >
              {copied ? <CheckIcon data-icon="inline-start" aria-hidden="true" /> : <CopyIcon data-icon="inline-start" aria-hidden="true" />}
              {copied ? "Скопировано" : "Скопировать сообщение"}
            </Button>
          </div>
        </Notice>
      )}
    </form>
  );
}
