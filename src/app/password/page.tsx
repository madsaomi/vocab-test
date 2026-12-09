import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Notice, PageHeader } from "@/components/app/page";
import { changePassword } from "../actions";

export default async function Password({ searchParams }: { searchParams: Promise<{ status?: string }> }) {
  const { status } = await searchParams;
  return <div className="mx-auto flex w-full max-w-md flex-col gap-6">
    <PageHeader title="Новый пароль" back={{ href: "/account", label: "Кабинет" }} />
    {status === "invalid" && <Notice tone="error">Введите новый пароль и проверьте совпадение.</Notice>}
    {status === "revoke" && <Notice tone="error">Пароль обновлён. Завершите остальные сессии в кабинете.</Notice>}
    <Card className="py-6 shadow-sm">
      <CardContent className="px-6">
        <form action={changePassword} className="flex flex-col gap-4">
          <div className="flex flex-col gap-2">
            <Label htmlFor="new-password">Пароль</Label>
            <Input id="new-password" type="password" name="password" minLength={12} autoComplete="new-password" required aria-describedby="new-password-hint" />
            <p id="new-password-hint" className="text-sm text-muted-foreground">Минимум 12 символов.</p>
          </div>
          <div className="flex flex-col gap-2">
            <Label htmlFor="confirm-password">Повторите пароль</Label>
            <Input id="confirm-password" type="password" name="confirmation" minLength={12} autoComplete="new-password" required />
          </div>
          <Button className="mt-2 w-full">Сохранить пароль</Button>
        </form>
      </CardContent>
    </Card>
  </div>;
}
