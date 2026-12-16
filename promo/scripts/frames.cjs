// One frame per second mark: node scripts/frames.cjs video outDir t1 t2 ...
const { execFileSync } = require("child_process");
const [v, out, ...ts] = process.argv.slice(2);
for (const t of ts) execFileSync("npx", ["remotion", "ffmpeg", "-v", "error", "-y", "-ss", t, "-i", v, "-frames:v", "1", `${out}/${t.padStart(6, "0")}.png`], { shell: true });
