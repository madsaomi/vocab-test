import React from 'react';
import { AbsoluteFill, Audio, interpolate, Sequence, staticFile } from 'remotion';
import { Brand, Chapter, Hero, Outro } from './opening';
import { Deck, Lang, Net, Result, Type, Voice } from './student';
import { Code, Debts, Excel, Group, Oral, Overview, Report, Telegram } from './staff';
import { bar, SFX, SHOTS, ShotId, TOTAL } from './timeline';

/** Component and extra words of every shot. Titles and times live in timeline.ts. */
export const PARTS: Record<ShotId, { component: React.FC<any>; extra?: Record<string, string> }> = {
  brand: { component: Brand },
  hero: { component: Hero, extra: { roles: 'Ученик|Учитель|Менеджер|Родитель|Администратор' } },
  ch1: { component: Chapter },
  deck: { component: Deck },
  lang: { component: Lang, extra: { names: 'O‘zbekcha|Qaraqalpaqsha|Русский' } },
  type: { component: Type },
  voice: { component: Voice, extra: { word: 'neighbour' } },
  net: { component: Net, extra: { sent: 'Ответ отправлен' } },
  result: { component: Result, extra: { steps: '2 часа|2 дня|7 дней|30 дней', miss: 'Ошибка — слово вернётся раньше' } },
  ch2: { component: Chapter },
  overview: { component: Overview },
  report: { component: Report },
  oral: { component: Oral },
  ch3: { component: Chapter },
  debts: { component: Debts },
  code: { component: Code },
  telegram: { component: Telegram, extra: { message: '📚 Stanford Vocabulary · 16.12.2026\n👤 Юлдуз Кутлымуратова\n⛔ Задание за 15.12.2026 не выполнено: 0 из 10 слов\n🔁 Повторение: 30 слов ждут повторения\n📞 Вопросы: телефон менеджера' } },
  ch4: { component: Chapter },
  group: { component: Group },
  excel: { component: Excel },
  outro: { component: Outro },
};
export const BGM_VOLUME = 0.5;
/** Music level: lower while the pupil types and speaks, faded out at the very end. */
const music = (f: number) =>
  BGM_VOLUME * interpolate(f, [bar(16), bar(16) + 12, bar(23), bar(23) + 12, TOTAL - 30, TOTAL], [1, 0.5, 0.5, 1, 1, 0], { extrapolateLeft: 'clamp', extrapolateRight: 'clamp' });

export const Film: React.FC<{ bgm: boolean }> = ({ bgm }) => (
  <AbsoluteFill style={{ background: '#111' }}>
    {SHOTS.map((s) => {
      const from = bar(s.bar), duration = bar(s.bar + s.bars) - from, { component: Shot, extra } = PARTS[s.id];
      return <Sequence key={s.id} name={s.label} from={from} durationInFrames={duration}><Shot id={s.id} title={s.title} sub={s.sub} duration={duration} {...extra} /></Sequence>;
    })}
    {bgm ? <Audio src={staticFile('audio/film-bgm.mp3')} volume={music} /> : null}
    {SFX.map((s, i) => <Sequence key={i} from={s.from} layout="none"><Audio src={staticFile(s.src)} volume={s.volume} /></Sequence>)}
  </AbsoluteFill>
);
