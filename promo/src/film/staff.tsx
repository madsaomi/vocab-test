import React from 'react';
import { AbsoluteFill } from 'remotion';
import { EASE, softShadow } from './Polish';
import { Box, C, DeskShot, fill, Rise, ShotProps, Side, useShot } from './kit';

/** n table rows of height h that land one after another. */
const rows = (n: number, first: number, every: number, y: number, h: number) =>
  Array.from({ length: n }, (_, i) => ({ b: first + i * every, box: [269, y + h * i, 982, h] as Box }));

export const Overview: React.FC<ShotProps> = (p) => (
  <DeskShot {...p} role="Учитель" img="t-overview" pageH={1600}
    cams={[{ b: 0, x: 640, y: 270, z: 1.5 }, { b: 2, x: 760, y: 235, z: 1.88 }, { b: 6, x: 760, y: 600, z: 1.88 }, { b: 12, x: 760, y: 820, z: 1.88 }]}
    marks={[{ b: 2.5, to: 6, box: [924, 161, 327, 128] }, { b: 7.5, to: 12, box: [269, 451, 982, 64] }]}
    cursor={[{ b: 3.5, x: 1120, y: 235 }, { b: 9, x: 400, y: 483 }]} />
);

export const Report: React.FC<ShotProps> = (p) => (
  <DeskShot {...p} role="Учитель" img="t-malika" pageH={1600}
    cams={[{ b: 0, x: 760, y: 320, z: 1.88 }, { b: 3, x: 760, y: 765, z: 1.88 }]}
    marks={[{ b: 1, to: 3, box: [268, 273, 984, 128] }, { b: 5.5, box: [269, 688, 982, 68] }]} rows={[{ b: 4, box: [269, 688, 982, 68] }]} />
);

export const Oral: React.FC<ShotProps> = (p) => (
  <DeskShot {...p} role="Учитель" img="t-oral" pageH={1600}
    cams={[{ b: 0, x: 760, y: 340, z: 1.8 }, { b: 1, x: 760, y: 612, z: 1.88 }]} marks={[{ b: 2, box: [269, 461, 982, 154] }]} />
);

export const Debts: React.FC<ShotProps> = (p) => (
  <DeskShot {...p} role="Менеджер" img="m-overview" pageH={1600}
    cams={[{ b: 0, x: 760, y: 330, z: 1.88 }, { b: 2, x: 760, y: 515, z: 1.88 }]}
    rows={rows(5, 1.5, 0.75, 393, 64.8)} marks={[{ b: 6, box: [269, 393, 982, 64] }]} />
);

export const Code: React.FC<ShotProps> = (p) => (
  <DeskShot {...p} role="Менеджер" img="m-code" pageH={1600}
    cams={[{ b: 0, x: 760, y: 270, z: 1.8 }, { b: 1, x: 760, y: 225, z: 1.88 }]} marks={[{ b: 2.5, box: [330, 240, 142, 12] }]} />
);

export const Group: React.FC<ShotProps> = (p) => (
  <DeskShot {...p} role="Администратор" img="a-group-ru" pageH={1600}
    cams={[{ b: 0, x: 760, y: 420, z: 1.7 }, { b: 2, x: 760, y: 572, z: 1.88 }]}
    swaps={[{ b: 8, img: 'a-group-uz' }, { b: 12, img: 'a-group-kaa' }]}
    marks={[{ b: 3, box: [289, 571, 942, 40] }]}
    cursor={[{ b: 4, x: 1205, y: 592 }, { b: 8, x: 1206, y: 592, click: true }, { b: 12, x: 1205, y: 593, click: true }]} />
);

export const Excel: React.FC<ShotProps> = (p) => {
  const { f, b } = useShot(p.id);
  return f >= b(4)
    ? <DeskShot {...p} role="Администратор" img="a-preview" pageH={1600} settled cams={[{ b: 0, x: 760, y: 1270, z: 1.88 }]}
        rows={rows(8, 4.8, 0.5, 1099, 48)} marks={[{ b: 9.2, box: [804, 1066, 331, 368] }]} />
    : <DeskShot {...p} role="Администратор" img="a-file" pageH={1247} cams={[{ b: 0, x: 760, y: 490, z: 1.88 }]} cursor={[{ b: 2, x: 372, y: 589, click: true }]} />;
};

// The text is what build_daily_parent_notifications produced for this pupil; only the phone is replaced.
export const Telegram: React.FC<ShotProps & { message: string }> = ({ id, title, sub, message }) => {
  const { r } = useShot(id), lines = message.split('\n'), pop = r(0, 18, EASE.overshoot);
  return (
    <AbsoluteFill style={{ ...fill, background: `radial-gradient(1300px 900px at 72% 45%, #2a2822, ${C.ink} 72%)` }}>
      <Side role="Родитель" title={title} sub={sub} t={r(0)} t2={r(1.5)} dark width={700} />
      <div style={{ position: 'absolute', left: 880, top: 200, width: 930, background: '#fff', color: C.ink, borderRadius: '44px 44px 44px 10px', padding: '46px 54px 54px', boxSizing: 'border-box', fontSize: 43, lineHeight: 1.35, boxShadow: softShadow(60, { color: '#000000' }), opacity: Math.min(1, pop * 2), transform: `translateY(${(1 - pop) * 160}px) scale(${0.92 + 0.08 * pop})`, transformOrigin: '0 100%' }}>
        {lines.map((l, i) => <Rise key={i} t={r(0.5 + i * 0.9, 12)} y={16} style={{ fontWeight: i < 2 ? 800 : 500, marginTop: i === 1 || i === lines.length - 1 ? 30 : 8 }}>{l}</Rise>)}
      </div>
    </AbsoluteFill>
  );
};
