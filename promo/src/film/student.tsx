import React from 'react';
import { AbsoluteFill } from 'remotion';
import { bezier, EASE, mix, ramp, SpeedBlur, velocity } from './Polish';
import { Box, C, CAM, CARD, Check, fill, light, Phone, PhoneCrop, Rise, Role, ShotProps, Side, Tap, useShot } from './kit';
import { beat, KEYS } from './timeline';

// ── Word cards land on a pile (card ui-entrance/list-stack-press) ────────────
export const Deck: React.FC<ShotProps> = ({ id, title, sub }) => {
  const { f, b, r } = useShot(id);
  const cards = [['card1', 1, -3], ['card2', 4, 2], ['card3', 7, -1]] as const;
  const press = cards.reduce((s, [, n]) => s + Math.max(0, Math.sin(Math.PI * ramp(f, b(n), 9, EASE.linear))), 0);
  return (
    <AbsoluteFill style={{ ...fill, background: light }}>
      <Side role="Ученик" title={title} sub={sub} t={r(0)} t2={r(1)} width={760} />
      <div style={{ position: 'absolute', left: 950, top: 190 + 7 * press }}>
        {cards.map(([img, n, rot], i) => {
          const s = b(n) - 14, pos = (x: number) => 900 * (1 - ramp(x, s, 14, bezier(0.45, 0.05, 0.25, 1.08)));
          if (f < s) return null;
          const air = Math.max(0, pos(f) / 900);
          return (
            <SpeedBlur key={img} vx={0} vy={velocity(pos, f)} amount={0.2} max={14}>
              <PhoneCrop img={img} box={CARD} w={830} radius={21} lift={6 + 50 * air} style={{ top: pos(f) - i * 16, left: i * 8, transform: `rotate(${rot * (1 + 3 * air)}deg)` }} />
            </SpeedBlur>
          );
        })}
      </div>
    </AbsoluteFill>
  );
};

// ── The same card in three languages ─────────────────────────────────────────
export const Lang: React.FC<ShotProps & { names: string }> = ({ id, title, sub, names }) => {
  const { f, b, r } = useShot(id);
  const open = r(4, 22, CAM), label = names.split('|');
  const items = [['lang-uz', -1, 5], ['lang-kaa', 1, 8], ['lang-ru', 0, 1]] as const;
  return (
    <AbsoluteFill style={{ ...fill, background: light }}>
      <Rise t={r(0)} style={{ position: 'absolute', left: 0, right: 0, top: 70, textAlign: 'center', fontSize: 96, fontWeight: 800, letterSpacing: '-.03em', color: C.ink }}>{title}</Rise>
      {items.map(([img, side, cue], i) => {
        const w = mix(760, 560, open), focus = Math.max(0, Math.sin(Math.PI * ramp(f, b(cue + 1), 26, EASE.linear)));
        return (
          <div key={img} style={{ position: 'absolute', left: 960 - w / 2 + side * 610 * open, top: mix(320, 400, open), opacity: side ? Math.min(1, open * 3) : r(0, 10), transform: `scale(${1 + 0.05 * focus})` }}>
            <PhoneCrop img={img} box={CARD} w={w} radius={21} lift={14 + 24 * focus} />
            <Rise t={r(cue, 14)} y={20} style={{ position: 'absolute', top: -92, width: w, textAlign: 'center' }}><Role>{label[i]}</Role></Rise>
          </div>
        );
      })}
      <Rise t={r(11)} style={{ position: 'absolute', left: 0, right: 0, bottom: 60, textAlign: 'center', fontSize: 56, fontWeight: 600, color: C.ink }}>{sub}</Rise>
    </AbsoluteFill>
  );
};

// ── Writing the word ─────────────────────────────────────────────────────────
export const Type: React.FC<ShotProps> = ({ id, title, sub }) => {
  const { f, b, r } = useShot(id);
  const n = KEYS.filter((k) => f >= b(k)).length, W = 760, k = W / 390, done = f >= b(11.5) + 5;
  const y = mix(20, -560, r(9.5, 20, CAM)) + (done ? 580 * r(11.9, 18, CAM) : 0);
  return (
    <AbsoluteFill style={{ ...fill, background: light }}>
      <Side role="Ученик" title={title} sub={sub} t={r(0)} t2={r(1.5)} />
      <Phone img={done ? 'voice-0' : `type-${n}`} w={W} x={1040} y={y + 700 * (1 - r(0, 18))}>
        <Tap p={ramp(f, b(11.5), 18, EASE.linear)} x={195 * k} y={745 * k} size={190} />
      </Phone>
    </AbsoluteFill>
  );
};

// ── Saying it (card interaction/voice-waveform-live) ─────────────────────────
const noise = (n: number) => { const x = Math.sin(n * 127.1 + 311.7) * 43758.5453; return x - Math.floor(x); };
export const Voice: React.FC<ShotProps & { word: string }> = ({ id, title, sub, word }) => {
  const { f, b, r } = useShot(id);
  const W = 620, k = W / 390, rec = f >= b(2), done = f >= b(11);
  const burst = (x: number, from: number, to: number) => Math.max(0, ramp(x, b(from), 6, EASE.out) - ramp(x, b(to), 8, EASE.smooth));
  const gone = r(10, 12, EASE.smooth), ok = r(11, 16, EASE.overshoot);
  return (
    <AbsoluteFill style={{ ...fill, background: `radial-gradient(1200px 800px at 30% 45%, #24221e, ${C.ink} 75%)` }}>
      <div style={{ position: 'absolute', left: 110, top: 130, width: 1000, color: '#fff' }}>
        <Rise t={r(0)}><Role>Ученик</Role></Rise>
        <Rise t={r(0)} style={{ fontSize: 100, fontWeight: 800, letterSpacing: '-.03em', marginTop: 30 }}>{title}</Rise>
      </div>
      <div style={{ position: 'absolute', left: 110, top: 470, width: 980, height: 220, borderRadius: 110, background: '#fff', opacity: r(1), display: 'flex', alignItems: 'center', justifyContent: 'center', gap: 7, overflow: 'hidden' }}>
        {Array.from({ length: 64 }, (_, i) => {
          const t = f - (63 - i) * 1.6, e = rec ? burst(t, 3.5, 6) + burst(t, 7, 9.2) : 0;
          const h = 170 * e * Math.pow(Math.sin((Math.PI * (i + 1)) / 65), 0.8) * (0.3 + 0.7 * noise(i * 7 + Math.round(t / 2)));
          return <div key={i} style={{ width: 7, height: Math.max(7, h * (1 - 0.94 * gone)), borderRadius: 4, background: e > 0.05 ? C.yellow : '#c9c9c3' }} />;
        })}
        <div style={{ position: 'absolute', inset: 0, background: C.green, color: '#fff', opacity: Math.min(1, ok * 1.6), display: 'flex', alignItems: 'center', justifyContent: 'center', gap: 36, fontSize: 96, fontWeight: 800 }}>
          <Check size={96} scale={ok} />{word}
        </div>
      </div>
      <Rise t={r(12)} style={{ position: 'absolute', left: 110, top: 770, fontSize: 46, color: '#cfcfc9' }}>{sub}</Rise>
      <Phone img={done ? 'voice-2' : rec ? 'voice-1' : 'voice-0'} w={W} x={1200} y={mix(1100, 30, r(0, 20))}>
        <Tap p={ramp(f, b(2), 18, EASE.linear)} x={195 * k} y={370 * k} size={190} />
        <Tap p={ramp(f, b(10), 18, EASE.linear)} x={195 * k} y={370 * k} size={190} />
      </Phone>
    </AbsoluteFill>
  );
};

// ── Connection lost and back: the music itself drops for the first bar ───────
export const Net: React.FC<ShotProps & { sent: string }> = ({ id, title, sub, sent }) => {
  const { f, b, r } = useShot(id);
  const back = r(8, 14), pop = r(2, 20) * (1 - r(8, 10, EASE.smooth)), online = f >= b(8);
  const note: Box = [39, 449, 312, 97];
  return (
    <AbsoluteFill style={{ ...fill, background: C.bg }}>
      <AbsoluteFill style={{ filter: back < 1 ? `grayscale(${0.95 * (1 - back)}) brightness(${mix(0.82, 1, back)})` : undefined, background: light }}>
        <Phone img={f < 8 ? 'net-0' : online ? 'net-2' : 'net-1'} w={700} x={1090} y={-10}>
          {online ? null : <div style={{ position: 'absolute', inset: 0, background: 'rgba(17,17,17,.28)', opacity: pop }} />}
        </Phone>
      </AbsoluteFill>
      {pop > 0.01 ? <PhoneCrop img="net-1" box={note} w={mix(560, 860, pop)} radius={16} lift={50} style={{ left: mix(1160, 960, pop), top: mix(800, 775, pop), opacity: Math.min(1, pop * 3) }} /> : null}
      <div style={{ position: 'absolute', left: 110, top: 190, width: 900, color: C.ink }}>
        <Rise t={r(0)}><Role>Ученик</Role></Rise>
        <Rise t={r(0)} style={{ fontSize: 100, fontWeight: 800, lineHeight: 1.06, letterSpacing: '-.03em', marginTop: 34 }}>{title}</Rise>
        <Rise t={r(4)} style={{ fontSize: 52, lineHeight: 1.3, marginTop: 30, width: 760 }}>{sub}</Rise>
        <Rise t={r(8.5)} style={{ marginTop: 44, display: 'inline-flex', alignItems: 'center', gap: 22, background: C.green, color: '#fff', borderRadius: 22, padding: '20px 36px 24px', fontSize: 48, fontWeight: 700 }}><Check size={48} />{sent}</Rise>
      </div>
    </AbsoluteFill>
  );
};

// ── Result and the days a word comes back (card data/timeline-travel) ────────
export const Result: React.FC<ShotProps & { steps: string; miss: string }> = ({ id, title, sub, steps, miss }) => {
  const { r } = useShot(id);
  const days = steps.split('|');
  return (
    <AbsoluteFill style={{ ...fill, background: light, color: C.ink }}>
      <PhoneCrop img="final" box={[16, 89, 358, 434]} w={660} radius={21} lift={30} style={{ left: 110, top: mix(1100, 140, r(0, 20)) }} />
      <div style={{ position: 'absolute', left: 870, top: 150, width: 960 }}>
        <Rise t={r(0.5)}><Role>Ученик</Role></Rise>
        <Rise t={r(0.5)} style={{ fontSize: 100, fontWeight: 800, letterSpacing: '-.03em', marginTop: 30, whiteSpace: 'nowrap' }}>{title}</Rise>
        <Rise t={r(4)} style={{ fontSize: 46, color: C.gray, marginTop: 18 }}>{sub}</Rise>
      </div>
      <div style={{ position: 'absolute', left: 880, top: 690, width: 900, height: 10, borderRadius: 5, background: C.line, opacity: r(5) }}>
        <div style={{ width: `${r(6, beat(6), EASE.smooth) * 100}%`, height: '100%', borderRadius: 5, background: C.ink }} />
      </div>
      {days.map((d, i) => {
        const t = r(6 + i * 1.8, 14, EASE.overshoot);
        return (
          <div key={d} style={{ position: 'absolute', left: 850 + i * 250, top: 695, width: 220, textAlign: 'center' }}>
            <div style={{ width: 84, height: 84, margin: '-42px auto 0', borderRadius: '50%', background: i === days.length - 1 ? C.ink : C.yellow, border: `8px solid ${C.bg}`, boxSizing: 'border-box', transform: `scale(${t})` }} />
            <div style={{ fontSize: 52, fontWeight: 800, marginTop: 20, opacity: Math.min(1, t), whiteSpace: 'nowrap' }}>{d}</div>
          </div>
        );
      })}
      <Rise t={r(12.5)} style={{ position: 'absolute', left: 880, top: 880, fontSize: 42, color: C.gray }}>{miss}</Rise>
    </AbsoluteFill>
  );
};
