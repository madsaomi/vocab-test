import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Notice } from "@/components/app/page";
import { resetPassword, signIn } from "./actions";

const messages = {
  login: { tone: "error", text: "Вход недоступен. Проверьте данные или обратитесь к администратору." },
  reset: { tone: "info", text: "Если аккаунт существует, придёт письмо со ссылкой для сброса." },
  changed: { tone: "success", text: "Пароль обновлён. Войдите с новым паролем." },
  link: { tone: "error", text: "Ссылка недействительна или срок её действия истёк." },
  rate_limited: { tone: "error", text: "Слишком много попыток входа. Подождите несколько минут и попробуйте снова." },
} as const;

export default async function Home({ searchParams }: { searchParams: Promise<{ status?: string }> }) {
  const { status } = await searchParams;
  const message = Object.entries(messages).find(([key]) => key === status)?.[1];
  return <div className="mx-auto grid w-full max-w-5xl items-center gap-10 lg:grid-cols-[1fr_26rem] lg:gap-16 lg:pt-8">
    {/* A dictionary entry as the brand moment: the product is words, so a word is the illustration. */}
    <div aria-hidden="true" className="hidden flex-col gap-4 lg:flex">
      <p className="font-display text-7xl leading-none font-semibold tracking-tight">vocabulary</p>
      <p className="text-lg text-muted-foreground"><span className="italic">noun</span> · [vəʊˈkæbjʊləri]</p>
      <p className="max-w-md border-l-2 border-primary pl-4 text-lg text-pretty">
        Слова, которые вы знаете и используете. Здесь их изучают, проверяют и повторяют вовремя.
      </p>
    </div>
    <div className="mx-auto flex w-full max-w-md flex-col gap-6 lg:max-w-none">
    <div className="flex flex-col gap-2">
      <h1 className="font-display text-4xl font-semibold tracking-tight">Вход в кабинет</h1>
      <p className="text-muted-foreground">Слова, проверки и повторение — в одном месте.</p>
    </div>
    {message && <Notice tone={message.tone} role="status">{message.text}</Notice>}
    <Card className="gap-6 rounded-2xl py-6 shadow-none ring-1 ring-border">
      <CardContent className="px-6">
        <form action={signIn} className="flex flex-col gap-4">
          <div className="flex flex-col gap-2">
            <Label htmlFor="login-email">Электронная почта</Label>
            <Input id="login-email" name="email" type="email" autoComplete="username" required />
          </div>
          <div className="flex flex-col gap-2">
            <Label htmlFor="login-password">Пароль</Label>
            <Input id="login-password" name="password" type="password" autoComplete="current-password" required />
          </div>
          <Button className="mt-2 w-full">Войти</Button>
        </form>
      </CardContent>
    </Card>
    <Card size="sm" className="rounded-2xl bg-transparent py-0 shadow-none ring-1 ring-border">
      <details className="group">
        <summary className="flex min-h-11 cursor-pointer list-none items-center justify-between px-4 font-medium [&::-webkit-details-marker]:hidden">
          Забыли пароль?
          <span aria-hidden="true" className="text-muted-foreground transition-transform group-open:rotate-45">+</span>
        </summary>
        <CardHeader className="px-4 pt-0">
          <CardTitle className="sr-only">Сброс пароля</CardTitle>
          <CardDescription>Пришлём ссылку для смены пароля на почту аккаунта.</CardDescription>
        </CardHeader>
        <CardContent className="px-4 pb-4">
          <form action={resetPassword} className="mt-3 flex flex-col gap-3">
            <div className="flex flex-col gap-2">
              <Label htmlFor="reset-email">Электронная почта</Label>
              <Input id="reset-email" name="email" type="email" autoComplete="email" required />
            </div>
            <Button variant="outline">Запросить ссылку</Button>
          </form>
        </CardContent>
      </details>
    </Card>
    </div>
  </div>;
}
