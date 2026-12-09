import Link from "next/link";
import { redirect } from "next/navigation";
import { currentAccount, supabase } from "../../../server/supabase";
import { saveLevelMapping, saveReviewSettings } from "./actions";
import { Button } from "@/components/ui/button";
import { formGrid, formStack, Notice, Page, PageHeader, Panel } from "@/components/app/page";
import { blankMappingRows, cefrLevels, levelMaxLength, reviewFields, type LevelMapping, type ReviewSettings } from "./settings";

const messages = {
  saved: "Настройки повторения сохранены.",
  invalid: "Введите целые числа в допустимых пределах. Каждый интервал в днях должен быть больше предыдущего.",
  error: "Сохранить настройки не удалось. Попробуйте ещё раз.",
  mapping_saved: "Соответствие уровней сохранено.",
  mapping_invalid: "Укажите уровень длиной до 60 символов и CEFR от A1 до C2. Каждый уровень можно указать только один раз.",
};

export default async function ReviewSettingsPage({ searchParams }: { searchParams: Promise<{ status?: string }> }) {
  const client = await supabase(true);
  if (!(await currentAccount(client))) redirect("/");
  const [{ data, error }, { data: mappingData, error: mappingError }] = await Promise.all([
    client.rpc("get_review_settings"),
    client.rpc("get_review_level_mapping"),
  ]);
  if (error?.code === "42501" || mappingError?.code === "42501") redirect("/account");
  if (error) throw new Error("Review settings lookup failed");
  if (mappingError) throw new Error("Level mapping lookup failed");
  const settings = data as ReviewSettings;
  const mapping = mappingData as LevelMapping;
  const rows = [...mapping, ...Array.from({ length: blankMappingRows }, () => ({ level: "", cefr: "" }))];
  const { status } = await searchParams;
  const message = Object.entries(messages).find(([key]) => key === status)?.[1];

  return <Page width="wide">
    <PageHeader title="Настройки повторения" back={{ href: "/account", label: "Кабинет" }} />
    {message && <Notice tone={status === "saved" || status === "mapping_saved" ? "success" : "error"}>{message}</Notice>}
    <div className="grid items-start gap-6 lg:grid-cols-2">
    <Panel title="Интервалы и сессии">
      <form action={saveReviewSettings} className={formStack}>
        <div className={formGrid}>
          {reviewFields.map(({ name, label, min, max }) => <label key={name}>
            {label}
            <input type="number" name={name} min={min} max={max} step={1} required defaultValue={settings[name]} />
          </label>)}
        </div>
        <Button className="w-full sm:w-fit">Сохранить настройки</Button>
      </form>
    </Panel>
    <Panel
      title="Соответствие уровней CEFR"
      description="Слова A1–B1 переходят в «Выучено» после месячной проверки. Если у слова нет CEFR, уровень берётся из столбца Level по этому списку. Пока соответствие не задано, такие слова повторяются каждые 60 дней. CEFR, указанный у слова, важнее списка. Чтобы удалить строку, оставьте CEFR пустым."
    >
      {/* Keyed by the saved mapping so the uncontrolled inputs remount after a save. */}
      <form key={JSON.stringify(mapping)} action={saveLevelMapping} className={formStack}>
        {rows.map((row, index) => <fieldset key={index} className="grid grid-cols-[minmax(0,1fr)_8rem] gap-3 border-0 p-0">
          <legend className="sr-only">Строка соответствия {index + 1}</legend>
          <label>
            Уровень курса
            <input name="level" maxLength={levelMaxLength} defaultValue={row.level} />
          </label>
          <label>
            CEFR
            <select name="cefr" defaultValue={row.cefr}>
              <option value="">Не задан</option>
              {cefrLevels.map((value) => <option key={value} value={value}>{value}</option>)}
            </select>
          </label>
        </fieldset>)}
        <Button className="w-full sm:w-fit">Сохранить соответствие</Button>
      </form>
    </Panel>
    </div>
  </Page>;
}
