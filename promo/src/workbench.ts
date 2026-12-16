// Manifest for the video-shotcraft workbench (an editor in the browser). Everything comes from the film's own tables.
import { createElement } from 'react';
import { BGM_VOLUME, Film, PARTS } from './film/Film';
import { bar, FPS, SFX, SHOTS, ShotId, TOTAL } from './film/timeline';

const LABEL: Record<string, string> = { title: 'Заголовок', sub: 'Подпись', roles: 'Роли', names: 'Языки', word: 'Слово', sent: 'Плашка', steps: 'Сроки', miss: 'Примечание', message: 'Сообщение' };

/** The workbench passes only the editable texts, so each shot gets its own name and length here. */
const named = (id: ShotId, duration: number) => {
  const Shot = (props: Record<string, unknown>) => createElement(PARTS[id].component, { duration, ...props, id });
  Shot.displayName = id;
  return Shot;
};

export const WORKBENCH = {
  name: 'Stanford Vocabulary: один урок глазами всех ролей',
  fps: FPS, width: 1920, height: 1080, total: TOTAL, background: '#111111',
  shots: SHOTS.map((s) => {
    const text: Record<string, string> = { title: s.title, sub: s.sub, ...PARTS[s.id].extra };
    const duration = bar(s.bar + s.bars) - bar(s.bar);
    return {
      id: s.id, label: s.label, from: bar(s.bar), duration, component: named(s.id, duration), cardId: s.id,
      props: text, durationProp: 'duration',
      schema: Object.keys(text).map((key) => ({ type: 'textarea', key, label: LABEL[key], default: text[key] })),
    };
  }),
  transitions: [], captions: [], overlays: [],
  sfx: SFX.map((s) => ({ from: s.from, duration: 90, src: s.src, volume: s.volume, label: s.name })),
  bgm: [{ from: 0, duration: TOTAL, src: 'audio/film-bgm.mp3', volume: BGM_VOLUME }],
  original: Film,
};
