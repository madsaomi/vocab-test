// The whole film in one list. Times are seconds inside the scene; boxes are CSS px of the captured page.
export type Box = [number, number, number, number];
export type Step = { at: number; title: string; sub: string; box?: Box; zoom?: number; img?: string };
export type PhoneStep = { at: number; img: string; zoom?: number; fy?: number; tap?: [number, number]; sound?: 'key' | 'tap' };
export type Scene =
  | { kind: 'intro' | 'roles' | 'repeat' | 'telegram' | 'outro'; sec: number }
  | { kind: 'chapter'; sec: number; n: number; title: string; sub: string }
  | { kind: 'phone'; sec: number; title: string; sub: string; note?: string; steps: PhoneStep[] }
  | { kind: 'desk'; sec: number; role: string; img: string; pageH: number; steps: Step[] };

export const SCENES: Scene[] = [
  { kind: 'intro', sec: 5.5 },
  { kind: 'roles', sec: 8 },

  { kind: 'chapter', sec: 3, n: 1, title: 'Ученик', sub: 'Учит слова с телефона' },
  { kind: 'phone', sec: 7, title: 'Каждый учебный день — новый урок', sub: 'Сразу видно, сколько слов выучить и до какого дня сдать.',
    steps: [{ at: 0, img: 'today' }, { at: 1.4, img: 'today', zoom: 1.75, fy: 400 }, { at: 5.6, img: 'today', zoom: 1.75, fy: 400, tap: [195, 541], sound: 'tap' }] },
  { kind: 'phone', sec: 9.5, title: 'Сначала — карточки', sub: 'Английское слово, перевод и пример в предложении.',
    steps: [{ at: 0, img: 'card1', zoom: 1.75, fy: 330 }, { at: 3.4, img: 'card2', zoom: 1.75, fy: 330, sound: 'tap' }, { at: 6.4, img: 'card3', zoom: 1.75, fy: 330, sound: 'tap' }] },
  { kind: 'phone', sec: 8, title: 'Потом — письменная проверка', sub: 'Сайт показывает перевод. Ученик сам пишет слово по-английски.',
    steps: [{ at: 0, img: 'q1-empty', zoom: 1.75, fy: 270 }, ...[1, 2, 3, 4, 5, 6].map((i) => ({ at: 1.9 + i * 0.36, img: `q1-t${i}`, zoom: 1.75, fy: 270, sound: 'key' as const })), { at: 5.4, img: 'q1-typed', zoom: 1.2, fy: 440 }, { at: 6.9, img: 'q1-typed', zoom: 1.2, fy: 440, tap: [195, 749], sound: 'tap' as const }] },
  { kind: 'phone', sec: 9, title: 'И то же слово — вслух', sub: 'Ученик нажимает на микрофон и произносит слово.', note: 'Нет микрофона? Урок можно продолжить без оценки произношения.',
    steps: [{ at: 0, img: 'q1-pron', zoom: 1.75, fy: 350 }, { at: 2.4, img: 'q1-rec', zoom: 1.75, fy: 350, sound: 'tap' }, { at: 5.6, img: 'q1-after', zoom: 1.75, fy: 350, sound: 'tap' }] },
  { kind: 'phone', sec: 6.5, title: 'Ошибка видна сразу', sub: 'Рядом — правильный ответ и то, что написал ученик.',
    steps: [{ at: 0, img: 'q3-after', zoom: 1.75, fy: 350 }] },
  { kind: 'phone', sec: 7.5, title: 'Зачёт — от 80%', sub: 'Здесь 8 верных ответов из 10. Слова с ошибками собраны отдельно.',
    steps: [{ at: 0, img: 'final', zoom: 1.75, fy: 320 }, { at: 5, img: 'home', zoom: 1.75, fy: 330, sound: 'tap' }] },
  { kind: 'repeat', sec: 10 },

  { kind: 'chapter', sec: 3, n: 2, title: 'Учитель', sub: 'Видит, кому нужна помощь' },
  { kind: 'desk', sec: 11, role: 'Учитель', img: 't-overview', pageH: 1500, steps: [
    { at: 0, title: 'Все группы на одном экране', sub: 'Сколько заданий выполнено и сколько просрочено', zoom: 1.5 },
    { at: 2.4, title: 'Все группы на одном экране', sub: 'Сколько заданий выполнено и сколько просрочено', box: [269, 161, 982, 128], zoom: 1.9 },
    { at: 6, title: 'Список «Кому нужно внимание»', sub: 'Имя, группа и причина: долги, низкая точность, прерывания', box: [269, 392, 982, 413], zoom: 1.9 }] },
  { kind: 'desk', sec: 8, role: 'Учитель', img: 't-student1', pageH: 1500, steps: [
    { at: 0, title: 'Отчёт по каждому ученику', sub: 'Выполнение, точность и время занятий', box: [268, 273, 984, 258], zoom: 1.9 },
    { at: 4, title: 'Каждый день — отдельной строкой', sub: 'Срок, время сдачи и результат проверки', box: [268, 647, 984, 455], zoom: 1.8 }] },
  { kind: 'desk', sec: 8, role: 'Учитель', img: 't-student2', pageH: 1500, steps: [
    { at: 0, title: 'Как меняется результат', sub: 'Точность и ответы по дням', box: [268, 222, 984, 290], zoom: 1.9 },
    { at: 4, title: 'Какие слова не даются', sub: 'Ошибки в ответах, написании и произношении', box: [268, 1000, 984, 350], zoom: 1.9 }] },
  { kind: 'desk', sec: 7, role: 'Учитель', img: 't-oral', pageH: 1500, steps: [
    { at: 0, title: 'Кого спросить устно', sub: 'Сайт советует тех, кто часто уходил со страницы', box: [268, 401, 984, 367], zoom: 1.9 }] },

  { kind: 'chapter', sec: 3, n: 3, title: 'Менеджер', sub: 'Следит за долгами и держит связь с родителями' },
  { kind: 'desk', sec: 10, role: 'Менеджер', img: 'm-debtors', pageH: 1221, steps: [
    { at: 0, title: 'Кто отстаёт прямо сейчас', sub: 'Просроченные задания и слова, которые ждут повторения', box: [269, 161, 982, 128], zoom: 1.9 },
    { at: 4.6, title: 'По каждому ученику — все долги', sub: 'И подключён ли родитель в Telegram', box: [269, 452, 982, 397], zoom: 1.9 }] },
  { kind: 'desk', sec: 7, role: 'Менеджер', img: 'm-parents', pageH: 1500, steps: [
    { at: 0, title: 'Родителя подключают по коду', sub: 'Менеджер создаёт код, родитель отправляет его боту', box: [268, 407, 984, 406], zoom: 1.9 }] },
  { kind: 'telegram', sec: 9.5 },

  { kind: 'chapter', sec: 3, n: 4, title: 'Администратор', sub: 'Настраивает группы и словарь' },
  { kind: 'desk', sec: 10, role: 'Администратор', img: 'a-group-ru', pageH: 1500, steps: [
    { at: 0, title: 'Группа настраивается в одной форме', sub: 'Уровень, дата старта, учитель, менеджер и состав', box: [268, 366, 984, 462], zoom: 1.8 },
    { at: 4, title: 'Подсказки на трёх языках', sub: 'Русский, узбекский или каракалпакский, если перевод есть в словаре', box: [289, 546, 942, 68], zoom: 2 },
    { at: 5.6, title: 'Подсказки на трёх языках', sub: 'Русский, узбекский или каракалпакский, если перевод есть в словаре', box: [289, 546, 942, 68], zoom: 2, img: 'a-group-uz' },
    { at: 7.4, title: 'Подсказки на трёх языках', sub: 'Русский, узбекский или каракалпакский, если перевод есть в словаре', box: [289, 546, 942, 68], zoom: 2, img: 'a-group-kaa' }] },
  { kind: 'desk', sec: 8.5, role: 'Администратор', img: 'a-vocabulary', pageH: 1247, steps: [
    { at: 0, title: 'Словарь загружается из Excel', sub: 'Скачать шаблон, заполнить, проверить и опубликовать', box: [268, 303, 576, 324], zoom: 2 },
    { at: 4.6, title: 'Слова разложены по дням курса', sub: 'Уровень, юнит, день и количество слов', box: [268, 861, 984, 330], zoom: 1.9 }] },
  { kind: 'outro', sec: 9 },
];
