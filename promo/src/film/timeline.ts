// Single source of time: every cut is a bar of the music. cat-walk.mp3: 130.00 BPM, first beat at 0 s, 64 bars.
export const FPS = 30;
export const beat = (n: number) => Math.round((n * 60 * FPS) / 130);
export const bar = (n: number) => beat(n * 4);
export const BARS = 64;
export const TOTAL = bar(BARS);

export const SHOTS = [
  { id: 'brand', label: 'Заставка', bar: 0, bars: 2, title: 'Stanford Vocabulary', sub: 'Английские слова: от урока до результата' },
  { id: 'hero', label: 'Герой: урок', bar: 2, bars: 6, title: 'Один урок.', sub: 'Видят все.' },
  { id: 'ch1', label: 'Титр: ученик', bar: 8, bars: 1, title: 'Ученик *учит*', sub: 'Слова, письмо и голос — с телефона' },
  { id: 'deck', label: 'Карточки', bar: 9, bars: 3, title: '10 новых слов', sub: 'Слово, перевод и пример' },
  { id: 'lang', label: 'Три языка', bar: 12, bars: 4, title: 'Перевод на языке группы', sub: 'Ответ всегда пишут по-английски' },
  { id: 'type', label: 'Письмо', bar: 16, bars: 4, title: 'Видит перевод — пишет слово', sub: 'Сам, без вариантов ответа' },
  { id: 'voice', label: 'Голос', bar: 20, bars: 4, title: 'И говорит вслух', sub: 'Без микрофона урок тоже можно пройти' },
  { id: 'net', label: 'Обрыв связи', bar: 24, bars: 4, title: 'Связь пропала?', sub: 'Ответ сохранится и уйдёт сам' },
  { id: 'result', label: 'Итог и повторение', bar: 28, bars: 4, title: '8 из 10 — сдано', sub: 'Слова вернутся на повторение' },
  { id: 'ch2', label: 'Титр: учитель', bar: 32, bars: 1, title: 'Учитель *видит*', sub: 'Кто сдал, кто отстал и почему' },
  { id: 'overview', label: 'Обзор групп', bar: 33, bars: 4, title: 'Кому нужна помощь', sub: 'Долги и точность — в одном списке' },
  { id: 'report', label: 'Отчёт ученицы', bar: 37, bars: 3, title: 'Урок Малики уже в отчёте', sub: 'Сдан вовремя, 8 из 10' },
  { id: 'oral', label: 'Устная проверка', bar: 40, bars: 2, title: 'Кого спросить устно', sub: 'Сайт подскажет по уходам со страницы' },
  { id: 'ch3', label: 'Титр: менеджер', bar: 42, bars: 1, title: 'Менеджер *помогает*', sub: 'Следит за долгами, пишет родителям' },
  { id: 'debts', label: 'Должники', bar: 43, bars: 3, title: 'Кто отстаёт сейчас', sub: 'И подключён ли родитель' },
  { id: 'code', label: 'Код родителю', bar: 46, bars: 2, title: 'Родителю — одноразовый код', sub: 'Отправил боту — подключён' },
  { id: 'telegram', label: 'Telegram', bar: 48, bars: 3, title: 'Родитель в\u00a0курсе', sub: 'Сводка о долгах приходит в\u00a0Telegram' },
  { id: 'ch4', label: 'Титр: администратор', bar: 51, bars: 1, title: 'Администратор *настраивает*', sub: 'Группы, язык и словарь' },
  { id: 'group', label: 'Язык группы', bar: 52, bars: 4, title: 'Язык — одним списком', sub: 'Русский, узбекский, каракалпакский' },
  { id: 'excel', label: 'Словарь Excel', bar: 56, bars: 3, title: 'Словарь — из Excel', sub: 'Сайт проверит файл до публикации' },
  { id: 'outro', label: 'Финал', bar: 59, bars: 5, title: 'Stanford Vocabulary', sub: 'Один урок. Видят все.' },
] as const;
export type ShotId = (typeof SHOTS)[number]['id'];
export const start = (id: ShotId) => SHOTS.find((s) => s.id === id)!.bar;
/** Frame of a beat inside a shot, so sounds and pictures read the same number. */
export const at = (id: ShotId, b: number) => beat(start(id) * 4 + b) - beat(start(id) * 4);

// Freesound sounds (CC0, see FREESOUND-CREDITS.md): file, frame of the loudest moment, gain.
const SOUND: Record<string, [string, number, number]> = {
  whoosh: ['fs-812681', 5, 1], impact: ['impact', 14, 1], key: ['fs-378085', 3, 3], click: ['click', 3, 4], soft: ['fs-449645', 4, 0.8], ok: ['fs-878254', 1, 2],
  riser: ['riser', 59, 1], message: ['fs-740423', 5, 1], down: ['fs-159399', 1, 1], shine: ['fs-879797', 6, 1.6], pop: ['fs-878249', 3, 1.6], card: ['card', 7, 2.4],
};
// Cues: [shot, beat inside it, sound, volume]. The letters of the typed word are added below.
export const KEYS = Array.from('neighbour', (_, i) => 2.5 + i * 0.75);
const CUES: [ShotId, number, string, number][] = [
  ['brand', 0.6, 'soft', 0.3], ['hero', 0.3, 'key', 0.28], ['hero', 5, 'whoosh', 0.4], ['hero', 8, 'shine', 0.3], ['hero', 15, 'soft', 0.3], ['hero', 23.6, 'riser', 0.2],
  ['ch1', 0, 'whoosh', 0.4], ['deck', 1, 'card', 0.5], ['deck', 4, 'card', 0.45], ['deck', 7, 'card', 0.4],
  ['lang', 4, 'whoosh', 0.3], ['type', 11.5, 'click', 0.6], ['type', 12.5, 'ok', 0.3],
  ['voice', 2, 'click', 0.5], ['voice', 10, 'click', 0.5], ['voice', 11, 'ok', 0.4],
  ['net', 0, 'down', 0.45], ['net', 8, 'shine', 0.35], ['result', 0, 'ok', 0.35],
  ['ch2', 0, 'whoosh', 0.4], ['report', 4, 'card', 0.4], ['oral', 0, 'soft', 0.25],
  ['ch3', 0, 'whoosh', 0.4], ['debts', 6, 'pop', 0.4], ['code', 0, 'click', 0.5], ['code', 1, 'ok', 0.3],
  ['telegram', 0, 'message', 0.6], ['ch4', 0, 'whoosh', 0.4],
  ['group', 8, 'click', 0.45], ['group', 12, 'click', 0.45], ['excel', 2, 'click', 0.5], ['excel', 4, 'impact', 0.3],
  ['outro', 0, 'whoosh', 0.45], ['outro', 4, 'impact', 0.5], ['outro', 6, 'shine', 0.3],
];
export const SFX = [...CUES, ...KEYS.map((b, i) => ['type', b, 'key', 0.35 - (i % 2) * 0.1] as [ShotId, number, string, number])]
  .map(([id, b, name, volume]) => {
    const [file, peak, gain] = SOUND[name];
    return { name, from: beat(start(id) * 4 + b) - peak, src: `audio/sfx/${file}.mp3`, volume: volume * gain };
  });
