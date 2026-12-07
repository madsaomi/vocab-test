import { changePassword } from "../actions";

export default async function Password({ searchParams }: { searchParams: Promise<{ status?: string }> }) {
  const { status } = await searchParams;
  return <>
    <h1>Новый пароль</h1>
    {status === "invalid" && <p role="alert">Введите новый пароль и проверьте совпадение.</p>}
    {status === "revoke" && <p role="alert">Пароль обновлён. Завершите остальные сессии в кабинете.</p>}
    <form action={changePassword}>
      <label>Пароль, минимум 12 символов<input type="password" name="password" minLength={12} autoComplete="new-password" required /></label>
      <label>Повторите пароль<input type="password" name="confirmation" minLength={12} autoComplete="new-password" required /></label>
      <button>Сохранить пароль</button>
    </form>
  </>;
}
