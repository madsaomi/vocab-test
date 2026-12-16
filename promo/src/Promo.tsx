import { AbsoluteFill, Audio, Easing, Img, Sequence, interpolate, staticFile, useCurrentFrame } from 'remotion';
import { SCENES, type PhoneStep, type Scene, type Step } from './script';

const FPS = 30;
const C = { black: '#111111', yellow: '#ffb703', soft: '#fff6cc', bg: '#f7f7f5', gray: '#5c5c57', line: '#d9d9d4' };
const FONT = '"Segoe UI", system-ui, Roboto, Arial, sans-serif';
const EASE = Easing.bezier(0.4, 0, 0.2, 1);
const OUT = Easing.bezier(0, 0, 0.2, 1);
const s2f = (s: number) => Math.round(s * FPS);
const ramp = (f: number, from: number, len: number, easing = OUT) =>
  interpolate(f, [from, from + len], [0, 1], { extrapolateLeft: 'clamp', extrapolateRight: 'clamp', easing });
const clamp = (v: number, a: number, b: number) => Math.min(Math.max(v, a), b);

const STARTS = SCENES.reduce<number[]>((a, s, i) => [...a, i ? a[i - 1] + s2f(SCENES[i - 1].sec) : 0], []);
export const TOTAL = STARTS[STARTS.length - 1] + s2f(SCENES[SCENES.length - 1].sec);

const Rise: React.FC<{ at: number; children: React.ReactNode; style?: React.CSSProperties }> = ({ at, children, style }) => {
  const t = ramp(useCurrentFrame(), at, 20);
  return <div style={{ opacity: t, transform: `translateY(${(1 - t) * 26}px)`, ...style }}>{children}</div>;
};

/** Index of the step active at this frame and the 0..1 progress of the move into it. */
const useStep = (steps: { at: number }[], move = 26) => {
  const f = useCurrentFrame();
  let i = 0;
  steps.forEach((s, k) => { if (f >= s2f(s.at)) i = k; });
  return { i, prev: Math.max(0, i - 1), t: i === 0 ? 1 : ramp(f, s2f(steps[i].at), move, EASE), f };
};

const Intro: React.FC = () => {
  const f = useCurrentFrame();
  const line = ramp(f, 34, 26, EASE);
  return (
    <AbsoluteFill style={{ background: C.black, alignItems: 'center', justifyContent: 'center', color: '#fff' }}>
      <Rise at={4}><Img src={staticFile('stanford.svg')} style={{ width: 760, display: 'block' }} /></Rise>
      <div style={{ width: 760 * line, height: 8, borderRadius: 4, background: C.yellow, margin: '26px 0 40px' }} />
      <Rise at={48} style={{ fontSize: 72, fontWeight: 800 }}>Английские слова каждый день</Rise>
      <Rise at={66} style={{ fontSize: 42, marginTop: 14, color: '#d9d9d4' }}>И понятно, кто их действительно выучил</Rise>
    </AbsoluteFill>
  );
};

const ROLES = [
  ['Ученик', 'учит и сдаёт слова'],
  ['Учитель', 'видит результаты'],
  ['Менеджер', 'следит за долгами'],
  ['Администратор', 'ведёт группы и словарь'],
];
const Roles: React.FC = () => (
  <AbsoluteFill style={{ background: C.bg, padding: '130px 110px', color: C.black }}>
    <Rise at={0} style={{ fontSize: 84, fontWeight: 800 }}>Один сайт — четыре кабинета</Rise>
    <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 36, marginTop: 70 }}>
      {ROLES.map(([name, what], i) => (
        <Rise key={name} at={26 + i * 22} style={{ background: C.black, borderRadius: 32, padding: '46px 48px', color: '#fff', display: 'flex', gap: 36, alignItems: 'center' }}>
          <div style={{ width: 108, height: 108, borderRadius: 28, background: C.yellow, color: C.black, fontSize: 64, fontWeight: 800, display: 'flex', alignItems: 'center', justifyContent: 'center', flexShrink: 0 }}>{i + 1}</div>
          <div>
            <div style={{ fontSize: 60, fontWeight: 800, lineHeight: 1.15 }}>{name}</div>
            <div style={{ fontSize: 40, color: C.line, marginTop: 6 }}>{what}</div>
          </div>
        </Rise>
      ))}
    </div>
  </AbsoluteFill>
);

const Chapter: React.FC<Extract<Scene, { kind: 'chapter' }>> = ({ n, title, sub }) => {
  const t = ramp(useCurrentFrame(), 0, 18, EASE);
  return (
    <AbsoluteFill style={{ background: C.yellow }}>
      <div style={{ position: 'absolute', inset: 0, background: C.black, clipPath: `inset(0 ${(1 - t) * 100}% 0 0)`, display: 'flex', alignItems: 'center', padding: '0 150px', gap: 80 }}>
        <div style={{ fontSize: 460, lineHeight: 1, fontWeight: 800, color: C.yellow }}>{n}</div>
        <div style={{ color: '#fff' }}>
          <Rise at={12} style={{ fontSize: 130, fontWeight: 800, lineHeight: 1.1 }}>{title}</Rise>
          <Rise at={20} style={{ fontSize: 50, color: C.line, marginTop: 14, maxWidth: 1150 }}>{sub}</Rise>
        </div>
      </div>
    </AbsoluteFill>
  );
};

const PW = 390, PH = 844;
const Phone: React.FC<Extract<Scene, { kind: 'phone' }>> = ({ title, sub, note, steps }) => {
  const { i, prev, t, f } = useStep(steps, 24);
  const cam = (s: PhoneStep) => ({ z: s.zoom ?? 1.12, y: s.fy ?? PH / 2 });
  const a = cam(steps[prev]), b = cam(steps[i]);
  const z = a.z + (b.z - a.z) * t, y = a.y + (b.y - a.y) * t;
  const s = steps[i];
  const tapT = s.tap ? ramp(f, s2f(s.at), 14) : 0;
  return (
    <AbsoluteFill style={{ background: C.bg, color: C.black }}>
      <div style={{ position: 'absolute', left: 110, top: 0, bottom: 0, width: 840, display: 'flex', flexDirection: 'column', justifyContent: 'center' }}>
        <div style={{ alignSelf: 'flex-start', background: C.yellow, borderRadius: 14, padding: '8px 22px', fontSize: 34, fontWeight: 700 }}>Ученик</div>
        <Rise at={4} style={{ fontSize: 84, fontWeight: 800, lineHeight: 1.1, marginTop: 30 }}>{title}</Rise>
        <Rise at={14} style={{ fontSize: 44, lineHeight: 1.35, marginTop: 30, color: C.gray }}>{sub}</Rise>
        {note ? <Rise at={80} style={{ fontSize: 36, lineHeight: 1.35, marginTop: 34, borderLeft: `8px solid ${C.yellow}`, paddingLeft: 26 }}>{note}</Rise> : null}
      </div>
      <div style={{ position: 'absolute', left: 1430 - (PW * z) / 2, top: 540 - y * z, width: PW * z, height: PH * z, borderRadius: 44 * z, border: `${10 * z}px solid ${C.black}`, boxSizing: 'content-box', margin: -10 * z, overflow: 'hidden', background: C.bg, boxShadow: '0 40px 90px rgba(17,17,17,.22)' }}>
        <Img src={staticFile(`phone/${steps[prev].img}.png`)} style={{ position: 'absolute', width: '100%', height: '100%' }} />
        <Img src={staticFile(`phone/${s.img}.png`)} style={{ position: 'absolute', width: '100%', height: '100%', opacity: steps[prev].img === s.img ? 1 : ramp(f, s2f(s.at), s.sound === 'key' ? 1 : 8) }} />
        {s.tap ? <div style={{ position: 'absolute', left: s.tap[0] * z, top: s.tap[1] * z, width: 64 * z, height: 64 * z, margin: -32 * z, borderRadius: '50%', background: 'rgba(17,17,17,.28)', transform: `scale(${0.4 + tapT * 0.7})`, opacity: 1 - tapT * 0.5 }} /> : null}
      </div>
    </AbsoluteFill>
  );
};

const VIEW_H = 840;
const Desk: React.FC<Extract<Scene, { kind: 'desk' }>> = ({ role, img, pageH, steps }) => {
  const { i, prev, t, f } = useStep(steps);
  const cam = (s: Step) => {
    const z = s.zoom ?? 1.5, hw = 960 / z, hh = VIEW_H / 2 / z;
    const [x, y, w, h] = s.box ?? [0, 0, 1280, VIEW_H / z];
    return { z, x: clamp(x + w / 2, hw, 1280 - hw), y: clamp(y + h / 2, hh, pageH - hh) };
  };
  const a = cam(steps[prev]), b = cam(steps[i]), s = steps[i];
  const m = (k: 'x' | 'y' | 'z') => a[k] + (b[k] - a[k]) * t;
  const z = m('z'), sameBox = String(steps[prev].box) === String(s.box) && i > 0;
  const on = s.box ? (sameBox ? 1 : ramp(f, s2f(s.at) + (i ? 18 : 14), 14)) : 0;
  const sameText = i > 0 && steps[prev].title === s.title;
  const txt = sameText ? 1 : ramp(f, s2f(s.at), 16);
  const src = (st: Step) => staticFile(`shots/${st.img ?? img}.png`);
  return (
    <AbsoluteFill style={{ background: C.black }}>
      <div style={{ position: 'absolute', left: 0, top: 0, width: 1920, height: VIEW_H, overflow: 'hidden', background: C.bg }}>
        <div style={{ position: 'absolute', width: 1280 * z, height: pageH * z, left: 960 - m('x') * z, top: VIEW_H / 2 - m('y') * z }}>
          <Img src={src(steps[prev])} style={{ position: 'absolute', width: '100%', height: '100%' }} />
          <Img src={src(s)} style={{ position: 'absolute', width: '100%', height: '100%', opacity: src(steps[prev]) === src(s) ? 1 : ramp(f, s2f(s.at), 10) }} />
          {s.box ? <div style={{ position: 'absolute', left: (s.box[0] - 5) * z, top: (s.box[1] - 5) * z, width: (s.box[2] + 10) * z, height: (s.box[3] + 10) * z, boxSizing: 'border-box', borderRadius: 16 * z, border: `7px solid ${C.yellow}`, boxShadow: '0 0 0 4000px rgba(17,17,17,.38)', opacity: on }} /> : null}
        </div>
      </div>
      <div style={{ position: 'absolute', left: 0, right: 0, top: VIEW_H, bottom: 0, background: C.black, borderTop: `8px solid ${C.yellow}`, display: 'flex', alignItems: 'center', padding: '0 80px', gap: 52 }}>
        <div style={{ background: C.yellow, color: C.black, borderRadius: 14, padding: '10px 24px', fontSize: 34, fontWeight: 700, flexShrink: 0 }}>{role}</div>
        <div style={{ opacity: txt, transform: `translateY(${(1 - txt) * 18}px)` }}>
          <div style={{ fontSize: 62, fontWeight: 800, color: '#fff', lineHeight: 1.15 }}>{s.title}</div>
          <div style={{ fontSize: 38, color: C.line, marginTop: 8 }}>{s.sub}</div>
        </div>
      </div>
    </AbsoluteFill>
  );
};

const STAGES = ['2 часа', '2 дня', '7 дней', '30 дней'];
const Repeat: React.FC = () => {
  const f = useCurrentFrame();
  const line = interpolate(f, [40, 160], [0, 1], { extrapolateLeft: 'clamp', extrapolateRight: 'clamp', easing: EASE });
  return (
    <AbsoluteFill style={{ background: C.bg, color: C.black, padding: '120px 110px' }}>
      <div style={{ alignSelf: 'flex-start', background: C.yellow, borderRadius: 14, padding: '8px 22px', fontSize: 34, fontWeight: 700 }}>Ученик</div>
      <Rise at={4} style={{ fontSize: 76, fontWeight: 800, marginTop: 26 }}>Слово возвращается, пока не запомнится</Rise>
      <Rise at={14} style={{ fontSize: 44, color: C.gray, marginTop: 14 }}>После верных ответов пауза между повторениями растёт.</Rise>
      <div style={{ position: 'absolute', left: 110, right: 110, top: 600, height: 10, borderRadius: 5, background: C.line }}>
        <div style={{ width: `${line * 100}%`, height: '100%', borderRadius: 5, background: C.black }} />
      </div>
      {STAGES.map((label, i) => {
        const t = ramp(f, 46 + i * 34, 16);
        return (
          <div key={label} style={{ position: 'absolute', left: 110 + 212 + i * 425, top: 605, transform: 'translate(-50%,-50%)', textAlign: 'center' }}>
            <div style={{ width: 130, height: 130, borderRadius: '50%', background: i === 3 ? C.black : C.yellow, color: i === 3 ? C.yellow : C.black, fontSize: 60, fontWeight: 800, display: 'flex', alignItems: 'center', justifyContent: 'center', transform: `scale(${t})`, margin: '0 auto', border: `10px solid ${C.bg}` }}>{i + 1}</div>
            <div style={{ position: 'absolute', top: 160, left: '50%', transform: 'translateX(-50%)', whiteSpace: 'nowrap', fontSize: 58, fontWeight: 800, opacity: t }}>{label}</div>
          </div>
        );
      })}
      <Rise at={190} style={{ position: 'absolute', left: 110, right: 110, bottom: 90, fontSize: 44, borderLeft: `10px solid ${C.yellow}`, paddingLeft: 30 }}>Ошибся — сайт снова спросит это слово уже через 2 часа.</Rise>
    </AbsoluteFill>
  );
};

const Telegram: React.FC = () => (
  <AbsoluteFill style={{ background: C.black, color: '#fff' }}>
    <div style={{ position: 'absolute', left: 110, top: 0, bottom: 0, width: 740, display: 'flex', flexDirection: 'column', justifyContent: 'center' }}>
      <div style={{ alignSelf: 'flex-start', background: C.yellow, color: C.black, borderRadius: 14, padding: '8px 22px', fontSize: 34, fontWeight: 700 }}>Родители</div>
      <Rise at={4} style={{ fontSize: 84, fontWeight: 800, lineHeight: 1.1, marginTop: 30 }}>Сводка приходит в Telegram</Rise>
      <Rise at={14} style={{ fontSize: 44, lineHeight: 1.35, marginTop: 30, color: C.line }}>Утром, если ребёнок не сдал задание или отстал с повторением.</Rise>
    </div>
    <Rise at={40} style={{ position: 'absolute', left: 930, top: 250, width: 880, background: '#fff', color: C.black, borderRadius: '40px 40px 40px 8px', padding: '50px 54px', fontSize: 40, lineHeight: 1.4 }}>
      <div style={{ fontWeight: 800 }}>📚 Stanford Vocabulary · 15.12.2026</div>
      <Rise at={66} style={{ marginTop: 36, fontWeight: 800 }}>👤 Юлдуз Кутлымуратова</Rise>
      <Rise at={88} style={{ marginTop: 10 }}>⛔ Задание за 14.12.2026 не выполнено: 0 из 10 слов</Rise>
      <Rise at={110} style={{ marginTop: 10 }}>🔁 Повторение: 33 слова ждут повторения</Rise>
      <Rise at={132} style={{ marginTop: 36, color: C.gray }}>📞 Вопросы: телефон менеджера</Rise>
    </Rise>
  </AbsoluteFill>
);

const Outro: React.FC = () => {
  const f = useCurrentFrame();
  const cards: [string, number, number, number][] = [['phone/card1.png', 70, 40, -6], ['shots/t-overview.png', 1450, 50, 5], ['shots/m-debtors.png', 1470, 720, -4], ['phone/final.png', 90, 600, 5]];
  return (
    <AbsoluteFill style={{ background: C.black, color: '#fff', alignItems: 'center', justifyContent: 'center' }}>
      {cards.map(([src, x, y, r], i) => {
        const t = ramp(f, 4 + i * 8, 26);
        const phone = src.startsWith('phone');
        return (
          <div key={src} style={{ position: 'absolute', left: x + (x < 900 ? -1 : 1) * (1 - t) * 700, top: y, width: phone ? 270 : 460, height: phone ? 430 : 320, overflow: 'hidden', borderRadius: 26, transform: `rotate(${r}deg)`, opacity: 0.55 * t }}>
            <Img src={staticFile(src)} style={{ width: '100%' }} />
          </div>
        );
      })}
      <Rise at={34}><Img src={staticFile('stanford.svg')} style={{ width: 680, display: 'block' }} /></Rise>
      <Rise at={56} style={{ fontSize: 60, fontWeight: 800, marginTop: 34, textAlign: 'center', lineHeight: 1.15 }}>Выучил. Проверил. Запомнил.</Rise>
      <Rise at={74} style={{ fontSize: 42, color: C.yellow, marginTop: 20, fontWeight: 700 }}>Stanford Vocabulary</Rise>
    </AbsoluteFill>
  );
};

const View: React.FC<{ s: Scene }> = ({ s }) => {
  switch (s.kind) {
    case 'intro': return <Intro />;
    case 'roles': return <Roles />;
    case 'chapter': return <Chapter {...s} />;
    case 'phone': return <Phone {...s} />;
    case 'desk': return <Desk {...s} />;
    case 'repeat': return <Repeat />;
    case 'telegram': return <Telegram />;
    case 'outro': return <Outro />;
  }
};

type Sfx = { at: number; src: string; v: number };
const SFX: Sfx[] = SCENES.flatMap((s, i): Sfx[] => {
  const o = STARTS[i];
  const cut: Sfx = s.kind === 'chapter' || s.kind === 'intro' || s.kind === 'outro' ? { at: o + 4, src: 'hit', v: 0.55 } : { at: Math.max(0, o - 6), src: 'whoosh', v: 0.3 };
  if (s.kind === 'phone') return [cut, ...s.steps.filter((x) => x.sound).map((x) => ({ at: o + s2f(x.at), src: x.sound!, v: x.sound === 'key' ? 0.5 : 0.45 }))];
  if (s.kind === 'desk') return [cut, ...s.steps.slice(1).map((x) => ({ at: o + s2f(x.at), src: x.img ? 'tap' : 'whoosh', v: x.img ? 0.45 : 0.18 }))];
  if (s.kind === 'repeat') return [cut, ...STAGES.map((_, k) => ({ at: o + 46 + k * 34, src: 'tap', v: 0.45 }))];
  return [cut];
});

// The track is 111 s: the second copy takes over with a 2-second crossfade.
const LOOP = s2f(107);
const Music: React.FC<{ from: number }> = ({ from }) => (
  <Sequence from={from} durationInFrames={Math.min(LOOP + 60, TOTAL - from)}>
    <Audio src={staticFile('audio/bgm.mp3')} volume={(f) => 0.26 * interpolate(f, [0, 60], [0, 1], { extrapolateRight: 'clamp' }) * interpolate(f, [LOOP, LOOP + 60], [1, 0], { extrapolateLeft: 'clamp', extrapolateRight: 'clamp' }) * interpolate(f + from, [TOTAL - 90, TOTAL - 5], [1, 0], { extrapolateLeft: 'clamp', extrapolateRight: 'clamp' })} />
  </Sequence>
);

export const Promo: React.FC<{ bgm: boolean }> = ({ bgm }) => (
  <AbsoluteFill style={{ fontFamily: FONT, background: C.black }}>
    {SCENES.map((s, i) => (
      <Sequence key={i} from={STARTS[i]} durationInFrames={s2f(s.sec)}><View s={s} /></Sequence>
    ))}
    {SFX.map((x, i) => <Sequence key={i} from={x.at} durationInFrames={30}><Audio src={staticFile(`audio/${x.src}.wav`)} volume={x.v} /></Sequence>)}
    {bgm ? <><Music from={0} /><Music from={LOOP} /></> : null}
  </AbsoluteFill>
);
