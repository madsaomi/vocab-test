import React from 'react';
import { AbsoluteFill, Img, staticFile, useCurrentFrame } from 'remotion';
import { bezier, EASE, mix, ramp, softShadow } from './Polish';
import { at, ShotId } from './timeline';

export const C = { ink: '#111111', yellow: '#ffb703', bg: '#f7f7f5', gray: '#5f5f5a', line: '#d9d9d3', red: '#c81e1e', green: '#116d34' };
export const FONT = '"Segoe UI", system-ui, sans-serif';
export type Box = [number, number, number, number];
export type ShotProps = { id: ShotId; title: string; sub: string; duration: number };
export const fill: React.CSSProperties = { fontFamily: FONT, overflow: 'hidden' };
export const light = `radial-gradient(1300px 900px at 68% 30%, #ffffff, ${C.bg} 70%)`;
/** The word card on the phone page. */
export const CARD: Box = [16, 173, 358, 290];
export const CAM = bezier(0.55, 0, 0.18, 1);
const phone = (n: string) => staticFile(`film/phone/${n}.png`), desk = (n: string) => staticFile(`film/desk/${n}.png`);

/** Frame counter plus "progress from this beat" for one shot. */
export const useShot = (id: ShotId) => {
  const f = useCurrentFrame();
  return { f, b: (n: number) => at(id, n), r: (n: number, dur = 16, ease = EASE.snappy) => ramp(f, at(id, n), dur, ease) };
};

/** A piece of a real screenshot. `css` is the page width it was taken at. */
export const Crop: React.FC<{ src: string; css: number; box: Box; w: number; radius?: number; lift?: number; style?: React.CSSProperties; children?: React.ReactNode }> = ({ src, css, box, w, radius = 0, lift = 0, style, children }) => {
  const k = w / box[2];
  return (
    <div style={{ position: 'absolute', width: w, height: box[3] * k, borderRadius: radius * k, overflow: 'hidden', boxShadow: lift ? softShadow(lift) : undefined, ...style }}>
      <Img src={src} style={{ position: 'absolute', width: css * k, left: -box[0] * k, top: -box[1] * k }} />
      {children}
    </div>
  );
};
export const PhoneCrop = (p: Omit<React.ComponentProps<typeof Crop>, 'css' | 'src'> & { img: string }) => <Crop {...p} src={phone(p.img)} css={390} />;
export const DeskCrop = (p: Omit<React.ComponentProps<typeof Crop>, 'css' | 'src'> & { img: string }) => <Crop {...p} src={desk(p.img)} css={1280} />;

/** Phone body with the screen showing `img`. */
export const Phone: React.FC<{ img: string; w: number; x: number; y: number; style?: React.CSSProperties; children?: React.ReactNode }> = ({ img, w, x, y, style, children }) => (
  <div style={{ position: 'absolute', left: x, top: y, width: w, height: (w * 844) / 390, borderRadius: w * 0.11, background: C.ink, padding: w * 0.024, boxSizing: 'content-box', boxShadow: softShadow(40, { strength: 1.3 }), ...style }}>
    <div style={{ position: 'relative', width: w, height: (w * 844) / 390, borderRadius: w * 0.088, overflow: 'hidden', background: C.bg }}>
      <Img src={phone(img)} style={{ width: '100%', display: 'block' }} />
      {children}
    </div>
  </div>
);

export const Tap: React.FC<{ p: number; x: number; y: number; size?: number }> = ({ p, x, y, size = 120 }) =>
  p > 0 && p < 1 ? (
    <>
      {[0, 0.18].map((d) => {
        const t = Math.max(0, Math.min(1, (p - d) / (1 - d)));
        return <div key={d} style={{ position: 'absolute', left: x - size / 2, top: y - size / 2, width: size, height: size, borderRadius: '50%', border: `6px solid ${C.yellow}`, background: 'rgba(255,183,3,.22)', boxSizing: 'border-box', transform: `scale(${0.3 + t * 1.1})`, opacity: 1 - t }} />;
      })}
    </>
  ) : null;

const rise = (t: number, y = 34): React.CSSProperties => ({ opacity: Math.min(1, t * 1.4), transform: `translateY(${(1 - t) * y}px)`, filter: t < 0.995 ? `blur(${((1 - t) * 8).toFixed(2)}px)` : undefined });
export const Rise: React.FC<{ t: number; y?: number; style?: React.CSSProperties; children: React.ReactNode }> = ({ t, y, style, children }) => <div style={{ ...style, ...rise(t, y) }}>{children}</div>;

export const Check: React.FC<{ size: number; scale?: number }> = ({ size, scale = 1 }) => (
  <svg width={size} height={size} viewBox="0 0 24 24" style={{ transform: `scale(${scale})` }}><path d="M4 12.5l5.2 5.2L20 7" fill="none" stroke="#fff" strokeWidth={3.3} strokeLinecap="round" strokeLinejoin="round" /></svg>
);

export const Role: React.FC<{ children: React.ReactNode }> = ({ children }) => <span style={{ display: 'inline-block', background: C.yellow, color: C.ink, borderRadius: 14, padding: '8px 24px 10px', fontSize: 36, fontWeight: 700, whiteSpace: 'nowrap' }}>{children}</span>;

/** Left column text for phone shots. */
export const Side: React.FC<{ role: string; title: string; sub: string; t: number; t2: number; dark?: boolean; width?: number }> = ({ role, title, sub, t, t2, dark, width = 860 }) => (
  <div style={{ position: 'absolute', left: 110, top: 0, bottom: 0, width, display: 'flex', flexDirection: 'column', justifyContent: 'center', alignItems: 'flex-start', color: dark ? '#fff' : C.ink }}>
    <Rise t={t}><Role>{role}</Role></Rise>
    <Rise t={t} style={{ fontSize: 100, fontWeight: 800, lineHeight: 1.06, letterSpacing: '-.03em', marginTop: 34 }}>{title}</Rise>
    <Rise t={t2} style={{ fontSize: 46, lineHeight: 1.3, marginTop: 30, color: dark ? '#cfcfc9' : C.gray }}>{sub}</Rise>
  </div>
);

export const Cursor: React.FC<{ x: number; y: number; press: number }> = ({ x, y, press }) => (
  <svg width={64} height={64} viewBox="0 0 24 24" style={{ position: 'absolute', left: x - 10, top: y - 6, transform: `scale(${1 - 0.18 * press})`, transformOrigin: '10px 6px', filter: 'drop-shadow(0 6px 8px rgba(0,0,0,.35))' }}>
    <path d="M4 2l15 11.5-6.8.9L8.6 21z" fill={C.ink} stroke="#fff" strokeWidth={1.6} strokeLinejoin="round" />
  </svg>
);

export type Cam = { b: number; x: number; y: number; z: number };
export type Desk = {
  img: string; pageH: number; cams: Cam[];
  swaps?: { b: number; img: string }[];
  marks?: { b: number; to?: number; box: Box }[];
  cursor?: { b: number; x: number; y: number; click?: boolean }[];
  rows?: { b: number; box: Box }[]; // rows that fall into their own place in the page
  settled?: boolean; // the caption is already on screen (second page of one shot)
};
const FOCUS = 415; // the middle of the space above the caption

/** A staff page under a camera. Page coordinates are CSS px of the 1280-wide screenshot. */
export const DeskShot: React.FC<ShotProps & { role: string } & Desk> = ({ id, title, sub, role, img, pageH, cams, swaps = [], marks = [], cursor = [], rows = [], settled }) => {
  const { f, b, r } = useShot(id);
  let cam = cams[0];
  for (const c of cams.slice(1)) { const t = r(c.b, 24, CAM); cam = { b: 0, x: mix(cam.x, c.x, t), y: mix(cam.y, c.y, t), z: mix(cam.z, c.z, t) }; }
  const z = cam.z * (settled ? 1 : mix(0.94, 1, r(0, 22))) * (1 + 0.012 * ramp(f, 0, 240, EASE.linear));
  const left = Math.min(0, Math.max(1920 - 1280 * z, 960 - cam.x * z)), top = Math.min(0, FOCUS - cam.y * z);
  const X = (x: number) => left + x * z, Y = (y: number) => top + y * z;
  const shown = [{ b: -1, img }, ...swaps].filter((s) => s.b < 0 || f >= b(s.b));
  const cur = shown[shown.length - 1].img;
  let cx = 1500, cy = 900, press = 0;
  for (const c of cursor) {
    const t = ramp(f, b(c.b) - 20, 16, EASE.swift);
    cx = mix(cx, X(c.x), t); cy = mix(cy, Y(c.y), t);
    if (c.click) press = Math.max(press, ramp(f, b(c.b) - 2, 3, EASE.linear) - ramp(f, b(c.b) + 2, 6, EASE.linear));
  }
  return (
    <AbsoluteFill style={{ background: C.bg, fontFamily: FONT, overflow: 'hidden' }}>
      <div style={{ position: 'absolute', left, top, width: 1280 * z, height: pageH * z }}>
        {shown.slice(-2).map((s) => <Img key={s.img + s.b} src={desk(s.img)} style={{ position: 'absolute', width: '100%' }} />)}
        {rows.map((o) => {
          const land = b(o.b), t = ramp(f, land - 12, 12, bezier(0.5, 0, 0.8, 0.75)), air = 1 - t, [x, y, w, h] = o.box;
          if (f >= land + 10) return null;
          const seam = f >= land ? ramp(f, land, 5, EASE.out) : 0;
          return (
            <React.Fragment key={o.b}>
              {f < land ? <div style={{ position: 'absolute', left: (x + 1) * z, top: y * z, width: (w - 2) * z, height: (h - 1) * z, background: '#fff', borderBottom: `1px solid ${C.line}` }} /> : null}
              {f < land && t > 0 ? <DeskCrop img={cur} box={o.box} w={w * z} lift={4 + 50 * air} style={{ left: x * z, top: y * z, opacity: Math.min(1, t * 4 + 0.2), transform: `perspective(1400px) translateY(${-150 * air}px) rotateX(${16 * air}deg) scale(${1 + 0.06 * air})` }} /> : null}
              {seam ? <div style={{ position: 'absolute', left: (x + (w * (1 - seam)) / 2) * z, top: (y + h) * z - 4, width: w * seam * z, height: 5, background: C.yellow, opacity: 1 - ramp(f, land + 3, 7, EASE.linear) }} /> : null}
            </React.Fragment>
          );
        })}
        {marks.map((m) => {
          const t = r(m.b, 16), out = m.to === undefined ? 0 : r(m.to, 8), w = (m.box[2] + 12) * z, h = (m.box[3] + 12) * z;
          return t > 0 && out < 1 ? (
            <svg key={m.b} width={w} height={h} style={{ position: 'absolute', left: (m.box[0] - 6) * z, top: (m.box[1] - 6) * z, opacity: 1 - out, overflow: 'visible' }}>
              <rect x={0} y={0} width={w} height={h} rx={22} fill={C.yellow} fillOpacity={0.1 * t} stroke={C.yellow} strokeWidth={8} pathLength={1} strokeDasharray={1} strokeDashoffset={1 - t} />
            </svg>
          ) : null;
        })}
      </div>
      {cursor.map((c) => (c.click ? <Tap key={c.b} p={ramp(f, b(c.b), 18, EASE.linear)} x={X(c.x)} y={Y(c.y)} /> : null))}
      {cursor.length ? <Cursor x={cx} y={cy} press={press} /> : null}
      <div style={{ position: 'absolute', left: 0, right: 0, bottom: 0, height: 420, background: 'linear-gradient(180deg, rgba(247,247,245,0), rgba(247,247,245,.96) 62%)' }} />
      <Rise t={settled ? 1 : r(0.5, 18)} y={60} style={{ position: 'absolute', left: 60, right: 60, bottom: 52, height: 188, background: C.ink, borderRadius: 34, display: 'flex', alignItems: 'center', gap: 44, padding: '0 54px', boxShadow: softShadow(30) }}>
        <Role>{role}</Role>
        <div style={{ color: '#fff' }}>
          <div style={{ fontSize: 68, fontWeight: 800, lineHeight: 1.1, letterSpacing: '-.02em' }}>{title}</div>
          <Rise t={settled ? 1 : r(1.5, 16)} y={14} style={{ fontSize: 40, color: '#d6d6d0', marginTop: 8 }}>{sub}</Rise>
        </div>
      </Rise>
    </AbsoluteFill>
  );
};
