import React from 'react';
import { AbsoluteFill, Img, staticFile } from 'remotion';
import { bezier, EASE, Grain, mix, ramp, SpeedBlur, velocity, Vignette } from './Polish';
import { Box, C, CAM, CARD, Crop, fill, light, PhoneCrop, Rise, ShotProps, useShot } from './kit';

const icon = staticFile('icon.svg');

// ── Brand (card opening/brand-ink-open) ──────────────────────────────────────
export const Brand: React.FC<ShotProps> = ({ title, sub, duration }) => {
  const { f } = useShot('brand');
  const cross = 1 - ramp(f, 24, 10, EASE.linear), out = ramp(f, duration - 7, 7, EASE.exit);
  const mark = ramp(f, 8, 12);
  return (
    <AbsoluteFill style={{ ...fill, background: light }}>
      <svg width={1920} height={1080} style={{ position: 'absolute', opacity: cross }}>
        <line x1={960} y1={0} x2={960} y2={1080} stroke={C.ink} strokeWidth={2} pathLength={1} strokeDasharray={1} strokeDashoffset={1 - ramp(f, 0, 9, EASE.smooth)} />
        <line x1={0} y1={500} x2={1920} y2={500} stroke={C.ink} strokeWidth={2} pathLength={1} strokeDasharray={1} strokeDashoffset={1 - ramp(f, 8, 10, EASE.smooth)} />
      </svg>
      <AbsoluteFill style={{ alignItems: 'center', justifyContent: 'center', opacity: 1 - out, transform: `translateY(${-40 * out}px) scale(${1 - 0.08 * out})` }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 40 }}>
          <Img src={icon} style={{ width: 176, borderRadius: 40, opacity: mark, transform: `scale(${1.6 - 0.6 * mark})`, filter: `blur(${6 * (1 - mark)}px)` }} />
          <div style={{ fontSize: 138, fontWeight: 800, letterSpacing: '-.04em', color: C.ink, whiteSpace: 'pre' }}>
            {[...title].map((ch, i) => {
              const t = ramp(f, 11 + i * 0.9, 12);
              return <span key={i} style={{ display: 'inline-block', opacity: t, transform: `scale(${1.6 - 0.6 * t})`, transformOrigin: '50% 90%', filter: t < 0.99 ? `blur(${6 * (1 - t)}px)` : undefined }}>{ch}</span>;
            })}
          </div>
        </div>
        <div style={{ fontSize: 48, color: C.gray, marginTop: 34, height: 64 }}>{sub.slice(0, Math.max(0, Math.floor((f - 28) / 0.7)))}</div>
      </AbsoluteFill>
    </AbsoluteFill>
  );
};

// ── Hero (card opening/spotlight-hero-card): one lesson card in a dark theatre ──
const HERO: Box = [16, 195, 358, 456];
export const Hero: React.FC<ShotProps & { roles: string }> = ({ title, sub, roles, duration }) => {
  const { f, b, r } = useShot('hero');
  const W = 620, k = W / 390, PX = 960 - W / 2, PY = 60;
  const lock = b(5), push = ramp(f, lock, 26, CAM);
  const lift = ramp(f, b(8), 12, bezier(0.2, 1.25, 0.3, 1)) - ramp(f, b(15), 18, bezier(0.4, 0, 0.3, 1.05));
  const on = f < 4 ? f / 4 : f < 7 ? 0.6 : 1;
  const stops: [number, number, number][] = [[0, 520, 260], [8, 1380, 420], [18, 800, 860], [32, 960, 580]];
  let lx = 520, ly = 260;
  for (const [from, x, y] of stops.slice(1)) { const t = ramp(f, from, 9, EASE.smooth); lx = mix(lx, x, t); ly = mix(ly, y, t); }
  const cx = PX + (HERO[0] + HERO[2] / 2) * k, cy = PY + (HERO[1] + HERO[3] / 2) * k;
  const shift = mix(0, 350, push), z = (110 + Math.sin(((f - b(8)) / 40) * Math.PI * 2) * 4) * lift;
  const cw = HERO[2] * k, ch = HERO[3] * k;
  const cam: React.CSSProperties = { position: 'absolute', inset: 0, transformStyle: 'preserve-3d', transformOrigin: `${cx}px ${cy}px`, transform: `translateX(${shift}px) scale(${mix(0.94, 1.18, push)}) rotateY(${mix(0, -22, push)}deg) rotateX(${mix(0, 5, push)}deg)` };
  const bye = ramp(f, duration - 8, 8, EASE.exit);
  return (
    <AbsoluteFill style={{ ...fill, background: '#0d0c0a' }}>
      <div style={{ position: 'absolute', inset: 0, perspective: 1600, perspectiveOrigin: '960px 540px' }}>
        <div style={cam}>
          <div style={{ position: 'absolute', left: PX, top: PY, width: W, height: W * (844 / 390), borderRadius: 70, overflow: 'hidden', background: C.bg, boxShadow: '0 0 0 14px #1d1b18' }}>
            <Img src={staticFile('film/phone/today.png')} style={{ width: '100%', display: 'block' }} />
            <div style={{ position: 'absolute', inset: 0, background: '#0d0c0a', opacity: 0.86 * push }} />
          </div>
          {push > 0 ? (
            <div style={{ position: 'absolute', left: cx - cw / 2, top: cy - ch / 2, width: cw, height: ch, transform: `translateZ(${2 + Math.max(0, z)}px)`, opacity: Math.min(1, push * 4) }}>
              <PhoneCrop img="today" box={HERO} w={cw} radius={21} style={{ boxShadow: `0 0 0 1.5px rgba(255,236,190,.55), ${-36 * lift}px ${20 + 60 * lift}px ${30 + 70 * lift}px rgba(0,0,0,.6), 0 0 ${70 * push}px rgba(255,200,90,.22)` }} />
              <svg width={cw} height={ch} style={{ position: 'absolute', overflow: 'visible' }}>
                {[[8.5, 18, 8, 1], [10.5, 26, 5, 0.6]].map(([s, d, w, o]) => {
                  const t = ramp(f, b(s), d, EASE.smooth);
                  return t > 0 && t < 1 ? <rect key={s} x={0} y={0} width={cw} height={ch} rx={34} fill="none" stroke="#ffd978" strokeWidth={w} pathLength={1} strokeDasharray="0.18 0.82" strokeDashoffset={-t} opacity={o * Math.sin(Math.PI * t)} style={{ filter: 'drop-shadow(0 0 10px #ffb703)' }} /> : null;
                })}
              </svg>
            </div>
          ) : null}
        </div>
      </div>
      <div style={{ position: 'absolute', inset: 0, mixBlendMode: 'multiply', background: `radial-gradient(circle ${mix(400, 1500, push)}px at ${lx + shift}px ${ly}px, #fff 0%, rgba(235,225,205,.9) 38%, rgba(70,62,50,.8) 66%, #100e0b 100%)` }} />
      <div style={{ position: 'absolute', inset: 0, opacity: 1 - on, background: '#000' }} />
      <svg width={1920} height={1080} style={{ position: 'absolute', opacity: mix(0.3, 0.14, push) * on, mixBlendMode: 'screen', filter: 'blur(26px)' }}>
        <defs><linearGradient id="beam" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stopColor="#ffe7b0" stopOpacity=".9" /><stop offset="1" stopColor="#ffe7b0" stopOpacity=".05" /></linearGradient></defs>
        <polygon points={`${lx + shift + 400},-300 ${lx + shift + 520},-300 ${lx + shift + 250},${ly} ${lx + shift - 250},${ly}`} fill="url(#beam)" />
      </svg>
      <div style={{ position: 'absolute', left: 120, top: 270, color: '#fff', fontSize: 124, fontWeight: 800, lineHeight: 1.12, letterSpacing: '-.035em' }}>
        <Rise t={r(8)} y={40}>{title}</Rise>
        <Rise t={r(12)} y={40} style={{ width: 'fit-content', position: 'relative' }}>
          <div style={{ position: 'absolute', left: -18, right: -18, top: 22, bottom: 4, background: C.yellow, borderRadius: 14, transform: `scaleX(${r(13, 12)})`, transformOrigin: '0 50%' }} />
          <span style={{ position: 'relative', color: f >= b(13) + 4 ? C.ink : '#fff' }}>{sub}</span>
        </Rise>
      </div>
      <div style={{ position: 'absolute', left: 120, top: 630, width: 760, display: 'flex', flexWrap: 'wrap', gap: 20 }}>
        {roles.split('|').map((n, i) => {
          const t = r(16 + i, 12, EASE.overshoot);
          return <div key={n} style={{ opacity: Math.min(1, t * 2), transform: `translateY(${(1 - t) * 30}px)`, border: `3px solid ${C.yellow}`, color: '#fff', borderRadius: 999, padding: '12px 34px 16px', fontSize: 46, fontWeight: 600 }}>{n}</div>;
        })}
      </div>
      <Vignette strength={0.5} />
      <Grain opacity={0.07} blend="soft-light" />
      <div style={{ position: 'absolute', inset: 0, background: C.yellow, transform: `translateY(${(1 - bye) * 100}%)` }} />
    </AbsoluteFill>
  );
};

// ── Chapter title (card typography/marker-underline-title) ───────────────────
export const Chapter: React.FC<ShotProps> = ({ id, title, sub }) => {
  const { f } = useShot(id);
  const draw = ramp(f, 16, 10, EASE.out), [head, key] = title.split('*');
  return (
    <AbsoluteFill style={{ ...fill, background: C.yellow, alignItems: 'center', justifyContent: 'center' }}>
      <div style={{ transform: `scale(${1 + 0.02 * ramp(f, 0, 56, EASE.smooth)})`, textAlign: 'center', color: C.ink }}>
        <Rise t={ramp(f, 0, 14)} style={{ fontSize: title.length > 22 ? 118 : 150, fontWeight: 800, letterSpacing: '-.04em', lineHeight: 1.1, whiteSpace: 'pre' }}>
          {head}
          <span style={{ position: 'relative', display: 'inline-block' }}>
            {key}
            <svg viewBox="0 0 400 40" preserveAspectRatio="none" style={{ position: 'absolute', left: -8, bottom: -14, width: 'calc(100% + 16px)', height: 34, clipPath: `inset(-20% ${(1 - draw) * 100}% -20% 0)` }}>
              <path d="M2 27C60 20 120 25 190 19S330 15 398 9C400 14 399 18 397 21C330 27 260 25 190 31S60 33 3 35C0 32 0 29 2 27Z" fill={C.ink} />
            </svg>
          </span>
        </Rise>
        <Rise t={ramp(f, 10, 14)} style={{ fontSize: 54, fontWeight: 500, marginTop: 48 }}>{sub}</Rise>
      </div>
    </AbsoluteFill>
  );
};

// ── Finale (card outro/outro-group-photo-launch) ─────────────────────────────
type Piece = { dir: 'phone' | 'desk'; img: string; box: Box; w: number; x: number; y: number; rot: number; dx: number; dy: number };
const PIECES: Piece[] = [
  { dir: 'desk', img: 't-overview', box: [269, 161, 982, 128], w: 760, x: 500, y: 96, rot: -2, dx: -200, dy: -420 },
  { dir: 'phone', img: 'lang-uz', box: CARD, w: 400, x: 250, y: 360, rot: -5, dx: -560, dy: 0 },
  { dir: 'phone', img: 'lang-kaa', box: CARD, w: 400, x: 1670, y: 350, rot: 5, dx: 560, dy: 0 },
  { dir: 'desk', img: 'a-preview', box: [268, 1058, 984, 232], w: 760, x: 1460, y: 900, rot: 2.5, dx: 420, dy: 360 },
  { dir: 'phone', img: 'final', box: [16, 89, 358, 434], w: 330, x: 220, y: 830, rot: 4, dx: -420, dy: 360 },
  { dir: 'desk', img: 'm-overview', box: [268, 352, 984, 235], w: 700, x: 790, y: 950, rot: -1.5, dx: 0, dy: 420 },
  { dir: 'desk', img: 'm-code', box: [268, 121, 984, 198], w: 700, x: 1370, y: 110, rot: 2, dx: 260, dy: -420 },
];
export const Outro: React.FC<ShotProps> = ({ id, title, sub, duration }) => {
  const { f, b, r } = useShot(id);
  const crane = ramp(f, 0, 40, bezier(0.3, 0, 0.2, 1)), back = r(4, 10), bye = ramp(f, duration - 16, 15, EASE.exit);
  return (
    <AbsoluteFill style={{ ...fill, background: '#0d0c0a' }}>
      <AbsoluteFill style={{ opacity: 1 - bye }}>
        <AbsoluteFill style={{ background: 'radial-gradient(1200px 760px at 50% 48%, #35301f, #12110e 72%)' }} />
        <AbsoluteFill style={{ transform: `perspective(1400px) rotateX(${4 * (1 - crane)}deg) scale(${1.06 - 0.06 * crane + 0.035 * ramp(f, 36, duration - 36, EASE.smooth)})`, transformOrigin: '50% 45%', opacity: 1 - 0.35 * back }}>
          {PIECES.map((p, i) => {
            const cue = i * 5, pos = (x: number) => 1 - ramp(x, cue, 14, bezier(0.34, 1.4, 0.44, 1)), a = pos(f), h = (p.box[3] / p.box[2]) * p.w;
            if (f < cue) return null;
            return (
              <SpeedBlur key={p.img} vx={velocity((x) => pos(x) * p.dx, f)} vy={velocity((x) => pos(x) * p.dy, f)} amount={0.3} max={22}>
                <div style={{ position: 'absolute', left: p.x - p.w / 2, top: p.y - h / 2, width: p.w, height: h, transform: `translate(${a * p.dx}px, ${a * p.dy}px) rotate(${p.rot * (1 + a)}deg) scale(${1 + 0.12 * a})` }}>
                  <Crop src={staticFile(`film/${p.dir}/${p.img}.png`)} css={p.dir === 'phone' ? 390 : 1280} box={p.box} w={p.w} radius={14} lift={30} />
                </div>
              </SpeedBlur>
            );
          })}
        </AbsoluteFill>
        <AbsoluteFill style={{ background: 'radial-gradient(900px 330px at 50% 49%, rgba(13,12,10,.94), rgba(13,12,10,.8) 55%, rgba(13,12,10,0) 100%)', opacity: back }} />
        <AbsoluteFill style={{ background: 'radial-gradient(760px 320px at 50% 44%, rgba(255,200,80,.3), rgba(255,200,80,0) 75%)', opacity: r(4, 12) * (1 - 0.45 * r(6, 20)) }} />
        <AbsoluteFill style={{ alignItems: 'center', justifyContent: 'center', color: '#fff' }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 34 }}>
            <Img src={icon} style={{ width: 150, borderRadius: 34, opacity: r(4, 8), transform: `scale(${1.35 - 0.35 * r(4, 10)})` }} />
            <div style={{ fontSize: 122, fontWeight: 800, letterSpacing: '-.035em', whiteSpace: 'pre' }}>
              {[...title].map((ch, i) => { const t = ramp(f, b(4) + 3 + i * 0.9, 8, EASE.out); return <span key={i} style={{ display: 'inline-block', opacity: t, transform: `translateY(${(1 - t) * 28}px) scale(${1.35 - 0.35 * t})` }}>{ch}</span>; })}
            </div>
          </div>
          <div style={{ width: 320, height: 8, borderRadius: 4, background: C.yellow, marginTop: 26, transform: `scaleX(${r(6, 14)})` }} />
          <Rise t={r(7)} style={{ fontSize: 60, fontWeight: 600, marginTop: 30 }}>{sub}</Rise>
        </AbsoluteFill>
        <Grain opacity={0.06} blend="soft-light" />
      </AbsoluteFill>
    </AbsoluteFill>
  );
};
