// Synthesised sound effects (no third-party samples): node scripts/sfx.cjs
const fs = require("fs"), path = require("path"), R = 48000;
let seed = 7; const rnd = () => ((seed = (seed * 16807) % 2147483647) / 2147483647) * 2 - 1;
const save = (name, sec, fn) => {
  const n = Math.round(sec * R), b = Buffer.alloc(44 + n * 2);
  b.write("RIFF", 0); b.writeUInt32LE(36 + n * 2, 4); b.write("WAVEfmt ", 8); b.writeUInt32LE(16, 16); b.writeUInt16LE(1, 20); b.writeUInt16LE(1, 22);
  b.writeUInt32LE(R, 24); b.writeUInt32LE(R * 2, 28); b.writeUInt16LE(2, 32); b.writeUInt16LE(16, 34); b.write("data", 36); b.writeUInt32LE(n * 2, 40);
  for (let i = 0; i < n; i++) b.writeInt16LE(Math.round(Math.max(-1, Math.min(1, fn(i / R, i / n))) * 32000), 44 + i * 2);
  fs.writeFileSync(path.join(__dirname, "../public/audio", name + ".wav"), b);
};
let lp = 0;
save("whoosh", 0.55, (t, u) => { lp += (rnd() - lp) * (0.02 + 0.16 * Math.sin(Math.PI * u)); return lp * Math.sin(Math.PI * u) ** 2 * 1.6; });
save("key", 0.05, (t) => (rnd() * 0.6 + Math.sin(2 * Math.PI * 1900 * t) * 0.25) * Math.exp(-t * 160));
save("tap", 0.12, (t) => Math.sin(2 * Math.PI * (150 + 260 * Math.exp(-t * 60)) * t) * Math.exp(-t * 38) * 0.9);
save("hit", 0.9, (t) => Math.sin(2 * Math.PI * (46 + 60 * Math.exp(-t * 22)) * t) * Math.exp(-t * 5) * 0.95 + rnd() * 0.15 * Math.exp(-t * 60));
