// Screens of the demo stand (port 8020) for the promo: node scripts/capture.cjs <path to playwright>
const { chromium } = require(process.argv[2] || "playwright");
const fs = require("fs"), path = require("path");
const B = "http://localhost:8020", OUT = path.join(__dirname, "../public/shots"), G = "/teacher/groups/5ca1e000-0000-4000-9000-000000000001/";
const layout = {};
(async () => {
  const br = await chromium.launch({ channel: "msedge", args: ["--lang=ru"] });
  const login = async (who) => {
    const c = await br.newContext({ viewport: { width: 1280, height: 900 }, deviceScaleFactor: 2.5, locale: "ru-RU", timezoneId: "Asia/Tashkent" });
    const p = await c.newPage();
    await p.goto(B + "/login/");
    await p.fill("input[name=username]", who + "@example.test");
    await p.fill("input[type=password]", "LocalVocabulary123!");
    await Promise.all([p.waitForNavigation(), p.press("input[type=password]", "Enter")]);
    return p;
  };
  const shot = async (p, name, y = 0, h = 1500) => {
    // Random demo phone numbers could belong to real people, so they never reach the video.
    const full = await p.evaluate(() => {
      const w = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
      while (w.nextNode()) w.currentNode.nodeValue = w.currentNode.nodeValue.replace(/\+998[ \d]{9,}/g, "+998 •• ••• •• ••");
      return document.documentElement.scrollHeight;
    });
    h = Math.min(h, full - y);
    await p.setViewportSize({ width: 1280, height: full });
    await p.waitForTimeout(400);
    await p.screenshot({ path: path.join(OUT, name + ".png"), clip: { x: 0, y, width: 1280, height: h } });
    layout[name] = { h, boxes: await p.evaluate(([y, h]) => [...document.querySelectorAll("h1,h2,h3,tr,section,article,li,.panel,label,select,button,a.btn,dl>div,[class*=stat],[class*=kpi]")].map((e) => { const r = e.getBoundingClientRect(); return { t: e.tagName + "." + String(e.className).split(" ")[0], s: e.innerText?.replace(/\s+/g, " ").slice(0, 60), x: Math.round(r.x), y: Math.round(r.y + scrollY - y), w: Math.round(r.width), h: Math.round(r.height) }; }).filter((b) => b.w > 40 && b.h > 14 && b.y >= 0 && b.y < h && b.x > 200), [y, h]) };
    await p.setViewportSize({ width: 1280, height: 900 });
  };
  const t = await login("teacher");
  await t.goto(B + "/teacher/"); await shot(t, "t-overview");
  await t.goto(B + G); await shot(t, "t-group");
  await t.goto(B + G + "students/5ca1e000-0000-4000-8000-000000000003/"); await shot(t, "t-student1"); await shot(t, "t-student2", 900);
  await t.goto(B + "/teacher/oral/"); await shot(t, "t-oral");
  const m = await login("manager");
  await m.goto(B + "/manager/debtors/"); await shot(m, "m-debtors");
  await m.goto(B + "/manager/parents/"); await shot(m, "m-parents");
  const a = await login("admin");
  await a.goto(B + "/admin/"); await shot(a, "a-overview");
  await a.goto(B + "/admin/vocabulary/"); await shot(a, "a-vocabulary");
  await a.goto(B + "/admin/groups/");
  const edit = await a.$$eval("a", (x) => x.filter((e) => /Изменить/.test(e.innerText)).map((e) => e.href));
  await a.goto(edit[1]);
  for (const l of ["ru", "uz", "kaa"]) { await a.selectOption("#group-prompt-language", l); await shot(a, "a-group-" + l); }
  fs.writeFileSync(path.join(__dirname, "layout.json"), JSON.stringify(layout, null, 1));
  await br.close();
})().catch((e) => { console.error(e.message.slice(0, 600)); process.exit(1); });
