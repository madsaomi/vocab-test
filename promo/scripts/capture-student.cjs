// Student screens for the film: node scripts/capture-student.cjs <playwright path>
// Needs the filming stand on port 8021 (see DESIGN.md) with a lesson that contains the word neighbour.
const { chromium } = require(process.argv[2] || "playwright");
const path = require("path"), { execSync } = require("child_process");
const B = "http://localhost:8021", OUT = path.join(__dirname, "../public/film/phone");
const EN = { "одеяло": "blanket", "одалживать": "borrow", "потолок": "ceiling", "ящик": "drawer", "кухня": "kitchen", "зеркало": "mirror", "сосед": "neighbour", "тихий": "quiet", "лестница": "stairs", "окно": "window" };
const sql = (q) => execSync("docker exec -i vocab-film-db-1 psql -U vocab -d vocab_django -v ON_ERROR_STOP=1 -At", { input: q }).toString();
(async () => {
  require("fs").mkdirSync(OUT, { recursive: true });
  const br = await chromium.launch({ channel: "msedge", args: ["--use-fake-device-for-media-stream", "--use-fake-ui-for-media-stream"] });
  const open = async (who) => {
    const c = await br.newContext({ viewport: { width: 390, height: 844 }, deviceScaleFactor: 3, isMobile: true, hasTouch: true, permissions: ["microphone"], locale: "ru-RU", timezoneId: "Asia/Tashkent" });
    const p = await c.newPage(); p.setDefaultTimeout(9000);
    await p.goto(B + "/login/"); await p.fill("input[name=username]", who + "@example.test"); await p.fill("input[type=password]", "LocalVocabulary123!");
    await Promise.all([p.waitForNavigation(), p.press("input[type=password]", "Enter")]);
    return p;
  };
  const shot = async (p, n) => { await p.waitForTimeout(450); await p.screenshot({ path: path.join(OUT, n + ".png") }); };
  const card = async (p, word) => { // step through the cards until the word is on screen
    for (let i = 0; i < 12; i++) { if ((await p.innerText("main")).includes(word)) return; await p.locator("button:visible", { hasText: /Дальше/ }).first().click(); await p.waitForTimeout(350); }
    throw new Error("no card " + word);
  };
  const lang = async (code) => {
    sql(require("fs").readFileSync(process.argv[3], "utf8") + `update groups set prompt_language='${code}', prompt_language_enabled=true where name='Beginner А';`);
    const p = await open("student-a"); await p.click("a[href*='/study/']"); await p.waitForLoadState(); await card(p, "neighbour"); await shot(p, "lang-" + code); await p.context().close();
  };
  for (const l of ["uz", "kaa"]) await lang(l);

  if (process.argv[4] === "lang") return br.close();
  const p = await open("student-b"); await shot(p, "today");
  await p.click("a[href*='/study/']"); await p.waitForLoadState(); await shot(p, "card1");
  for (const n of [2, 3]) { await p.locator("button:visible", { hasText: /Дальше/ }).first().click(); await shot(p, "card" + n); }
  await card(p, "neighbour"); await shot(p, "lang-ru");
  const id = p.url().match(/[0-9a-f-]{36}/)[0];
  await p.goto(`${B}/assignments/${id}/check/`); await p.locator("button[value=start]").click(); await p.waitForSelector("#answer");
  let wrong = 0, offline = false;
  for (let n = 1; n <= 10; n++) {
    const ru = (await p.innerText(".prompt-word")).trim(), w = EN[ru], star = w === "neighbour";
    if (star) { await shot(p, "type-0"); for (let k = 1; k <= w.length; k++) { await p.fill("#answer", w.slice(0, k)); await shot(p, "type-" + k); } }
    const miss = !star && offline && wrong < 2; if (miss) wrong++;
    await p.fill("#answer", miss ? (wrong === 1 ? w.slice(0, 2) + w.slice(3) : "table") : w);
    if (!star && !offline) {
      offline = true; await shot(p, "net-0"); await p.context().setOffline(true); await p.waitForTimeout(400);
      await p.locator("button[value=write]").click(); await p.waitForTimeout(700); await shot(p, "net-1"); console.log("offline:", await p.locator("[data-draft-status]").innerText());
      await p.context().setOffline(false); await p.waitForTimeout(2500); await shot(p, "net-2"); console.log("online:", (await p.innerText("main")).replace(/\s+/g, " ").slice(0, 120));
    } else { await p.locator("button[value=write]").click(); await p.waitForLoadState(); }
    if (star) await shot(p, "voice-0");
    const mic = p.locator("[data-pronunciation-record]");
    if (await mic.count()) { await mic.click(); await p.waitForTimeout(1300); if (star) await shot(p, "voice-1"); await mic.click().catch(() => {}); await p.waitForTimeout(1800); }
    if (star) await shot(p, "voice-2");
    if (miss) await shot(p, "miss-" + wrong);
    console.log(n, ru, w, miss ? "miss" : "ok");
    // After the voice step the page shows the verdict; press on until the next word or the result.
    for (let k = 0; k < 5; k++) {
      const word = p.locator(".prompt-word");
      if (!(await word.count()) || (await word.innerText()).trim() !== ru) break;
      const b = p.locator("main button:visible").filter({ hasText: /Продолжить|Понятно|результат|Завершить/i }).first();
      await b.click(); await p.waitForLoadState(); await p.waitForTimeout(500);
      if (miss && (await p.innerText("main")).includes("Неверно")) await shot(p, "miss-" + wrong);
    }
  }
  await shot(p, "final"); await p.goto(B + "/"); await shot(p, "home");
  await br.close();
})().catch((e) => { console.error(e.message.slice(0, 900)); process.exit(1); });
