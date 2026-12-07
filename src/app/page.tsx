import { resetPassword, signIn } from "./actions";

const messages = {
  login: "Вход недоступен. Проверьте данные или обратитесь к администратору.",
  reset: "Если аккаунт существует, придёт письмо со ссылкой для сброса.",
  changed: "Пароль обновлён. Войдите с новым паролем.",
  link: "Ссылка недействительна или срок её действия истёк.",
  rate_limited: "Слишком много попыток входа. Подождите несколько минут и попробуйте снова.",
};

export default async function Home({ searchParams }: { searchParams: Promise<{ status?: string }> }) {
  const { status } = await searchParams;
  const message = Object.entries(messages).find(([key]) => key === status)?.[1];
  return <>
    <h1>Вход в кабинет</h1>
    {message && <p role="status">{message}</p>}
    <form action={signIn}>
      <label>Электронная почта<input name="email" type="email" autoComplete="username" required /></label>
      <label>Пароль<input name="password" type="password" autoComplete="current-password" required /></label>
      <button>Войти</button>
    </form>
    <details>
      <summary>Забыли пароль?</summary>
      <form action={resetPassword}>
        <label>Электронная почта<input name="email" type="email" autoComplete="email" required /></label>
        <button>Запросить ссылку</button>
      </form>
    </details>
  </>;
}
