// Staff screens for the film: node scripts/capture-staff.cjs <playwright path>
const { chromium } = require(process.argv[2] || "playwright");
const fs = require("fs"), path = require("path");
const B = "http://localhost:8021", OUT = path.join(__dirname, "../public/film/desk"), BG = "10000000-0000-4000-8000-000000000002", ST = "00000000-0000-4000-8000-000000000002";
const layout = {};
(async () => {
  fs.mkdirSync(OUT, { recursive: true });
  const br = await chromium.launch({ channel: "msedge", args: ["--lang=ru"] });
  const login = async (who) => {
    const c = await br.newContext({ viewport: { width: 1280, height: 900 }, deviceScaleFactor: 2.5, locale: "ru-RU", timezoneId: "Asia/Tashkent" });
    const p = await c.newPage(); p.setDefaultTimeout(9000);
    await p.goto(B + "/login/"); await p.fill("input[name=username]", who + "@example.test"); await p.fill("input[type=password]", "LocalVocabulary123!");
    await Promise.all([p.waitForNavigation(), p.press("input[type=password]", "Enter")]);
    return p;
  };
  const shot = async (p, name, max = 1600) => {
    // Random demo phone numbers could belong to real people, so they never reach the video.
    const full = await p.evaluate(() => {
      const w = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
      while (w.nextNode()) w.currentNode.nodeValue = w.currentNode.nodeValue.replace(/\+998[ \d]{9,}/g, "+998 •• ••• •• ••");
      return document.documentElement.scrollHeight;
    });
    const h = Math.min(max, full);
    await p.setViewportSize({ width: 1280, height: full }); await p.evaluate(() => scrollTo(0, 0)); await p.waitForTimeout(400);
    await p.screenshot({ path: path.join(OUT, name + ".png"), clip: { x: 0, y: 0, width: 1280, height: h } });
    layout[name] = { h, boxes: await p.evaluate((h) => [...document.querySelectorAll("h1,h2,h3,tr,section,article,li,.panel,label,select,button,a.btn,td a,dl>div,input,[class*=stat],[class*=kpi],[class*=notice]")].map((e) => { const r = e.getBoundingClientRect(); return { t: e.tagName + "." + String(e.className).split(" ")[0], s: (e.innerText || "").replace(/\s+/g, " ").slice(0, 60), b: [r.x, r.y + scrollY, r.width, r.height].map(Math.round) }; }).filter((b) => b.b[2] > 30 && b.b[3] > 14 && b.b[1] < h && b.b[0] > 200), h) };
    await p.setViewportSize({ width: 1280, height: 900 });
  };
  if (process.argv[3]) { // second pass: a parent code and the check of an Excel file
    Object.assign(layout, JSON.parse(fs.readFileSync(path.join(__dirname, "film-layout.json"), "utf8")));
    const m = await login("manager"); await m.goto(B + "/manager/parents/");
    const id = await m.$eval("#guardian-student", (x) => [...x.options].find((o) => /Малика Каримова/.test(o.text)).value);
    await m.selectOption("#guardian-student", id); await m.fill("#guardian-name", "Гулназ Каримова");
    await m.locator("button", { hasText: "Создать код" }).last().click(); await m.waitForSelector("text=/start"); await shot(m, "m-code");
    const a = await login("admin"); await a.goto(B + "/admin/vocabulary/");
    await a.setInputFiles("input[type=file]", process.argv[3]); await shot(a, "a-file");
    await a.locator("button", { hasText: "Предпросмотр" }).click(); await a.waitForLoadState(); await shot(a, "a-preview");
    fs.writeFileSync(path.join(__dirname, "film-layout.json"), JSON.stringify(layout, null, 1));
    return br.close();
  }
  const t = await login("teacher");
  await t.goto(B + "/teacher/"); await shot(t, "t-overview");
  await t.goto(`${B}/teacher/groups/${BG}/`); await shot(t, "t-group");
  await t.goto(`${B}/teacher/groups/${BG}/students/${ST}/`); await shot(t, "t-malika");
  await t.goto(B + "/teacher/groups/5ca1e000-0000-4000-9000-000000000001/"); await shot(t, "t-group-b");
  const good = await t.$$eval("table a[href*='/students/']", (a) => a.map((e) => [e.innerText.trim(), e.href]));
  const gid = good.find(([n]) => /Парахат Ахмедов/.test(n)) || good[good.length - 1];
  await t.goto(gid[1]); await shot(t, "t-student", 2400); console.log("student:", gid[0]);
  await t.goto(B + "/teacher/oral/"); await shot(t, "t-oral");
  const m = await login("manager");
  await m.goto(B + "/manager/"); await shot(m, "m-overview");
  await m.goto(B + "/manager/debtors/"); await shot(m, "m-debtors");
  console.log("debtors:", (await m.innerText("main")).replace(/\s+/g, " ").slice(600, 1500));
  await m.goto(B + "/manager/parents/"); await shot(m, "m-parents");
  const a = await login("admin");
  await a.goto(B + "/admin/"); await shot(a, "a-overview");
  await a.goto(B + "/admin/groups/");
  const edit = await a.$$eval("a", (x) => x.filter((e) => /Изменить/.test(e.innerText)).map((e) => e.href));
  await a.goto(edit[2]);
  for (const l of ["ru", "uz", "kaa"]) { await a.selectOption("#group-prompt-language", l); await shot(a, "a-group-" + l); }
  await a.goto(B + "/admin/vocabulary/"); await shot(a, "a-vocabulary");
  fs.writeFileSync(path.join(__dirname, "film-layout.json"), JSON.stringify(layout, null, 1));
  await br.close();
})().catch((e) => { console.error(e.message.slice(0, 900)); process.exit(1); });
