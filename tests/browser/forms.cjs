const assert = require("node:assert/strict");
const { before, after, test } = require("node:test");
const { readFileSync } = require("node:fs");
const { chromium } = require("playwright");

let browser;
before(async () => {
  browser = await chromium.launch({ channel: process.env.PLAYWRIGHT_CHANNEL });
});
after(() => browser.close());

async function openForm(t, body) {
  const page = await browser.newPage();
  t.after(() => page.close());
  page.setDefaultTimeout(3000);
  await page.route("**/*", route => route.fulfill({ contentType: "text/html; charset=utf-8",
    body: route.request().method() === "POST" ? "OK" : body }));
  await page.goto("http://localhost/demo");
  return page;
}

async function offlineQuestion(t, blocked = false) {
  const page = await openForm(t, `<form action="/answer" data-draft-form data-draft-kind="check"
    data-draft-session="00000000-0000-4000-8000-000000000001" data-draft-question="1">
    <input name="answer"><button type="submit" name="step" value="write">OK</button>
    <p data-draft-status hidden></p></form>`);
  if (blocked) {
    await page.evaluate(() => Object.defineProperty(window, "localStorage", {
      get() { throw new DOMException("Denied", "SecurityError"); }
    }));
  }
  await page.addScriptTag({ path: "static/drafts.js" });
  await page.context().setOffline(true);
  await page.fill("input", "apple");
  return page;
}

for (const failure of ["quota", "blocked"]) {
  test(`offline storage ${failure} keeps the answer available for online retry`, async t => {
    const page = await offlineQuestion(t, failure === "blocked");
    if (failure === "quota") {
      await page.evaluate(() => {
        Storage.prototype.setItem = () => { throw new DOMException("Full", "QuotaExceededError"); };
      });
    }
    await page.click("button");
    const message = await page.innerText("p");
    assert.match(message, /не закрывайте вкладку/i);
    assert.doesNotMatch(message, /ответ сохранён/i);
    assert.equal(await page.inputValue("input"), "apple");
    assert.equal(await page.evaluate(() => SvOfflineDrafts.listOfflineDrafts().length), 0);
    if (failure === "quota") {
      assert.deepEqual(await page.evaluate(() => Object.values(localStorage)), ["apple"]);
    }
    await page.context().setOffline(false);
    const request = page.waitForRequest(req => req.method() === "POST");
    await page.click("button");
    assert.equal(new URLSearchParams((await request).postData()).get("answer"), "apple");
    await page.waitForURL("**/answer");
    assert.equal(await page.evaluate(() => localStorage.length), 0);
  });
}

test("offline save transfers typing draft to the queue and syncs on reconnect", async t => {
  const page = await offlineQuestion(t);
  await page.click("button");
  assert.deepEqual(await page.evaluate(() => SvOfflineDrafts.listOfflineDrafts().map(d => d.answer)), ["apple"]);
  assert.equal(await page.evaluate(() => localStorage.length), 1);
  await page.context().setOffline(false);
  await page.waitForURL("**/answer");
  assert.equal(await page.evaluate(() => localStorage.length), 0);
});

for (const template of ["vocabulary", "students"]) {
  test(`${template} XLSX status wraps on narrow phones`, async t => {
    const source = readFileSync(`templates/admin/${template}.html`, "utf8");
    const form = source.match(/<form [^>]*multipart[^>]*>[\s\S]*?<\/form>/)[0];
    const page = await openForm(t, form.replace(/{%.*?%}/g, ""));
    await page.addStyleTag({ path: "static/app.css" });
    if (source.includes("file-status.js")) await page.addScriptTag({ path: "static/file-status.js" });
    const name = "Словарьдляучеников".repeat(6) + ".xlsx";
    for (const width of [320, 360]) {
      await page.setViewportSize({ width, height: 720 });
      await page.setInputFiles("input[type=file]", []);
      assert.match(await page.innerText("form"), /Файл не выбран/);
      await page.setInputFiles("input[type=file]", { name, mimeType: "application/octet-stream", buffer: Buffer.alloc(1) });
      assert.ok(await page.getByText(name, { exact: true }).isVisible());
      assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
    }
  });
}

test("a failed replacement never auto-submits the older answer from this tab", async t => {
  const page = await offlineQuestion(t);
  await page.click("button");
  await page.fill("input", "pear");
  await page.evaluate(() => {
    Storage.prototype.setItem = () => { throw new DOMException("Full", "QuotaExceededError"); };
  });
  await page.click("button");
  assert.deepEqual(await page.evaluate(() => SvOfflineDrafts.listOfflineDrafts().map(d => d.answer)), ["apple"]);
  await page.evaluate(() => Object.defineProperty(navigator, "onLine", { value: true }));
  const posted = await page.evaluate(async () => {
    const answers = [];
    await SvOfflineDrafts.syncOfflineDrafts(localStorage, async (url, options) => {
      answers.push(options.body.get("answer"));
      return new Response();
    });
    return answers;
  });
  assert.deepEqual(posted, []);
  assert.equal(await page.inputValue("input"), "pear");
});

test("staff rows keep linked tasks, reveal details and restore desktop columns", async t => {
  const rows = Array.from({length: 7}, (_, i) =>
    `<tr><td>Student ${i}</td><td data-extra>Time</td></tr>
     <tr class="row-detail"><td colspan="2">Tasks ${i}</td></tr>`).join("");
  const page = await openForm(t, `<div class="workbench"><div class="table-wrap">
    <table class="table" data-report><tbody>${rows}</tbody></table></div></div>`);
  await page.addStyleTag({path: "static/app.css"});
  await page.setViewportSize({width: 320, height: 700});
  const count = () => page.locator("tr:visible").count();
  assert.equal(await count(), 14);
  await page.addScriptTag({path: "static/reports.js"});
  assert.equal(await count(), 10);
  const cell = page.locator("[data-extra]").first();
  assert.equal(await cell.isVisible(), false);
  await page.locator(".report-toggle").first().click();
  assert.equal(await cell.isVisible(), true);
  await page.getByText(/Показать ещё/).click();
  assert.equal(await count(), 14);
  assert.match(await page.locator("tr:focus").innerText(), /Student 5/);
  await page.locator(".report-more").click();
  assert.equal(await count(), 10);
  assert.match(await page.locator("tr:focus").innerText(), /Student 0/);
  await page.setViewportSize({width: 1440, height: 900});
  assert.equal(await page.locator("[data-extra]:visible").count(), 7);
  assert.equal(await page.locator(".report-toggle:visible").count(), 0);
});

test("word list returns focus to the selected card and collapses", async t => {
  const page = await openForm(t, `<section data-deck>
    <article data-deck-card></article><article data-deck-card></article>
    </section><details open><summary>Список</summary>
    <a href="#word-2" data-deck-goto="2">tree</a></details>`);
  await page.addScriptTag({path: "static/student.js"});
  await page.locator("[data-deck-goto]").click();
  assert.equal(await page.locator("details").evaluate(el => el.open), false);
  assert.equal(await page.locator("[data-deck-card]").last().evaluate(el =>
    el.dataset.active === "1" && el === document.activeElement), true);
});

test("the reference word plays after a mistake, not after silence, and stops before recording", async t => {
  const page = await openForm(t, `<div data-pronunciation-step>
    <p data-pronunciation-status></p><button data-pronunciation-record>Mic</button>
    <div data-pronunciation-audio-wrap hidden><audio data-pronunciation-audio></audio></div></div>`);
  await page.evaluate(() => {
    window.calls = [];
    HTMLMediaElement.prototype.play = function () {
      calls.push("play " + this.src);
      return Promise.reject(new DOMException("Denied", "NotAllowedError"));
    };
    HTMLMediaElement.prototype.pause = () => calls.push("pause");
    Object.defineProperty(navigator, "mediaDevices", {
      value: { getUserMedia: async () => { calls.push("mic"); return { getTracks: () => [] }; } },
    });
    window.MediaRecorder = class {
      start() { this.state = "recording"; }
      stop() { this.state = "inactive"; this.ondataavailable({ data: new Blob(["x"]) }); this.onstop(); }
    };
    const answers = [{ unsure: true }, {}];
    window.fetch = async () => new Response(JSON.stringify({ finalized: false, attempts_used: 3 - answers.length,
      max_attempts: 4, reference_audio: "https://example.test/a.mp3", ...answers.shift() }));
  });
  await page.addScriptTag({ path: "static/session.js" });
  await page.addScriptTag({ path: "static/pronunciation.js" });
  const mic = page.locator("[data-pronunciation-record]");
  const attempt = async message => {
    await mic.click();
    await page.locator("[data-recording]").waitFor();
    await mic.click();
    await page.getByText(message).waitFor();
  };
  await attempt(/Не удалось разобрать слово/);
  assert.deepEqual(await page.evaluate(() => calls), ["pause", "mic"]);
  await attempt(/Послушайте образец/);
  assert.deepEqual(await page.evaluate(() => calls.slice(2)), ["pause", "mic", "play https://example.test/a.mp3"]);
  assert.ok(await page.locator("[data-pronunciation-audio-wrap]").evaluate(el => !el.hidden));
});
