import { notFound, redirect } from "next/navigation";
import { currentAccount, supabase } from "../../../../../server/supabase";
import Link from "next/link";
import { buttonVariants } from "@/components/ui/button";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { Notice, Page, PageHeader, SectionTitle } from "@/components/app/page";

type StudyWord = {
  position: number;
  word: string;
  translation: string;
  part_of_speech: string | null;
  definition: string | null;
  example_1: string | null;
  example_2: string | null;
  image: string | null;
  audio: string | null;
};

type StudyAssignment = {
  id: string;
  day: number;
  group: string;
  words: StudyWord[];
};

export default async function StudyPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  if (!/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(id)) notFound();

  const client = await supabase(true);
  if (!await currentAccount(client)) redirect("/");
  const { data, error } = await client.rpc("my_assignment_study", { target: id });
  const check = `/account/assignments/${id}/check`;
  // SPEC §5/§12: these words wait for an oral answer in another check, retake or review session.
  if (error?.code === "55000" && error.message === "Words are being assessed elsewhere") {
    return <Page>
      <PageHeader title="Слова для изучения" back={{ href: "/account", label: "Кабинет" }} />
      <Notice tone="info">Сейчас эти слова проверяются в другом задании или в повторении. Карточки откроются,
        когда вы ответите на них устно.</Notice>
    </Page>;
  }
  if (error?.code === "55000") redirect(check);
  if (error?.code === "42501") notFound();
  if (error) throw new Error("Study assignment lookup failed");
  if (!data) notFound();
  const assignment: StudyAssignment = data;

  return <Page>
    <PageHeader
      title="Слова для изучения"
      eyebrow={`${assignment.group} · День ${assignment.day}`}
      back={{ href: "/account", label: "Кабинет" }}
      actions={<Link href={check} prefetch={false} className={buttonVariants()}>Перейти к проверке</Link>}
    />
    <section aria-labelledby="word-list-title" className="flex flex-col gap-3">
      <SectionTitle><span id="word-list-title">Список слов</span></SectionTitle>
      <div className="overflow-hidden rounded-2xl border bg-card">
        <Table className="table-fixed">
          <TableHeader>
            <TableRow>
              <TableHead scope="col" className="px-4">Слово</TableHead>
              <TableHead scope="col" className="px-4">Перевод</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>{assignment.words.map((item) => <TableRow key={item.position}>
            <TableCell lang="en" className="px-4 py-3 whitespace-normal break-words">
              <a href={`#word-${item.position}`} className="font-display text-lg font-semibold text-primary underline-offset-4 hover:underline">{item.word}</a>
            </TableCell>
            <TableCell className="px-4 py-3 whitespace-normal break-words">{item.translation}</TableCell>
          </TableRow>)}</TableBody>
        </Table>
      </div>
    </section>
    <section aria-labelledby="cards-title" className="flex flex-col gap-3">
      <SectionTitle><span id="cards-title">Карточки</span></SectionTitle>
      <div className="flex flex-col gap-4">
        {assignment.words.map((item) => <article id={`word-${item.position}`} key={item.position} className="flex flex-col gap-4 rounded-2xl border bg-card p-5 sm:p-6">
            {/* Set like a dictionary entry: headword, part of speech in italics, then the translation. */}
            <div className="flex min-w-0 flex-col gap-1">
              <h3 lang="en" className="flex flex-wrap items-baseline gap-x-3 break-words">
                <span className="font-display text-3xl font-semibold tracking-tight">{item.word}</span>
                {item.part_of_speech && <span className="text-base font-normal text-muted-foreground italic">
                  <span className="sr-only">Часть речи: </span>{item.part_of_speech}
                </span>}
              </h3>
              <p className="text-lg">{item.translation}</p>
            </div>
            {item.definition && <p lang="en" className="text-pretty">{item.definition}</p>}
            {(item.example_1 || item.example_2) && <ul lang="en" className="flex flex-col gap-2 border-l-2 border-accent-foreground/30 pl-4 text-muted-foreground italic">
              {item.example_1 && <li>{item.example_1}</li>}
              {item.example_2 && <li>{item.example_2}</li>}
            </ul>}
            {item.image && <img
              src={item.image}
              alt={`Иллюстрация к слову «${item.word}»`}
              loading="lazy"
              referrerPolicy="no-referrer"
              className="max-h-72 w-full rounded-lg bg-muted object-contain"
            />}
            {item.audio && <audio aria-label={`Произношение слова «${item.word}»`} src={item.audio} controls preload="none" className="w-full" />}
        </article>)}
      </div>
    </section>
    <Link href={check} prefetch={false} className={buttonVariants({ size: "lg", className: "w-full sm:w-fit sm:self-end" })}>Перейти к проверке</Link>
  </Page>;
}
