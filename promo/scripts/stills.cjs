// Stills of the film at the given frames: node scripts/stills.cjs <outDir> f1 f2 ...  (one bundle, sounds not needed)
const path = require("path"), { bundle } = require("@remotion/bundler"), { renderStill, selectComposition } = require("@remotion/renderer");
const [out, ...frames] = process.argv.slice(2);
(async () => {
  const serveUrl = await bundle({ entryPoint: path.resolve("src/index.ts") });
  const opts = { serveUrl, inputProps: { bgm: false }, chromiumOptions: { gl: "angle" } };
  const composition = await selectComposition({ ...opts, id: "Film" });
  for (const f of frames) await renderStill({ ...opts, composition, frame: +f, output: path.join(out, f.padStart(4, "0") + ".png"), scale: 0.5 });
})();
