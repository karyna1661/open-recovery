// Browser check for variants/workspace.html (Linear and Notion looks).
// The page comes from the real server; /api/sessions is always intercepted,
// so this can never open a real session. Usage: node tests/workspace_check.cjs [linear-v1|linear-v2]
const fs = require("node:fs"), net = require("node:net"), path = require("node:path");
const { spawn } = require("node:child_process");
const { chromium } = require("./browser.cjs");
const ROOT = path.resolve(__dirname, ".."), OUT = path.join(__dirname, "workspace-out");
fs.mkdirSync(OUT, { recursive: true });
const PAGE = process.argv[2] || "linear-v2", LOOKS = PAGE === "workspace" ? ["linear", "notion"] : [PAGE];
let bad = 0;
const check = (n, ok, d) => { if (!ok) bad++; console.log(`${ok ? "PASS" : "FAIL"}  ${n}${ok ? "" : "  " + (d ?? "")}`); };
const now = Date.now() / 1000;
const s = (i, title, group, state, mins, source = "claude", folder = "C:\\Users\\you\\shop-app") =>
  ({ source, id: `${source}-${i}`, title, group, state, last_active: now - mins * 60, folder });
const STOPPED = { at: now - 3660, commands: ["Create the separate worktree", "Read the tests", "<img src=x onerror=window.__cut=1>"] };
const DATA = { unexpected: true, boot: now - 3600, problems: [], sessions: [
  s(1, "Live session", "open", "mid_task", 1),
  { ...s(2, "Section 26 meeting ownership contract", "before_shutdown", "mid_task", 63), stopped: STOPPED },
  s(3, "<img src=x onerror=window.__xss=1>", "before_shutdown", "error", 72, "opencode", "C:\\Users\\you\\Downloads\\evals"),
  s(5, "Execution integrity audit", "earlier", "finished", 284, "opencode", "C:\\Users\\you\\Notes App"),
  s(6, "A_very_long_generated_title_without_any_spaces_".repeat(4), "earlier", "finished", 960)] };
const CONTRAST = () => {
  const px = (c) => { const m = c.match(/[\d.]+/g).map(Number); return [m[0], m[1], m[2], m[3] ?? 1]; };
  const lum = (c) => { const [r, g, b] = c.map((v) => { v /= 255; return v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4; }); return 0.2126 * r + 0.7152 * g + 0.0722 * b; };
  const bg = (e) => { for (; e; e = e.parentElement) { const c = px(getComputedStyle(e).backgroundColor); if (c[3] > 0.99) return c; } return [255, 255, 255, 1]; };
  const out = new Set();
  for (const e of document.querySelectorAll("body *")) {
    if (![...e.childNodes].some((n) => n.nodeType === 3 && n.textContent.trim()) || !e.checkVisibility({ opacityProperty: true }) || ["SCRIPT", "STYLE", "OPTION"].includes(e.tagName)) continue;
    const a = lum(px(getComputedStyle(e).color)), b = lum(bg(e)), r = (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05);
    if (r < 4.5) out.add(`${e.className || e.tagName} ${r.toFixed(2)}`);
  }
  return [...out];
};
(async () => {
  const port = await new Promise((r) => { const v = net.createServer().listen(0, "127.0.0.1", () => { const p = v.address().port; v.close(() => r(p)); }); });
  const base = `http://127.0.0.1:${port}`;
  const srv = spawn("python", ["open_recovery.py", "serve", "--port", String(port)], { cwd: require("fs").existsSync(path.join(ROOT, "staged")) ? path.join(ROOT, "staged") : ROOT, stdio: "ignore" });
  let browser;
  try {
    for (let i = 0; i < 75; i++) { try { await fetch(base + "/api/ping"); break; } catch { await new Promise((r) => setTimeout(r, 200)); } }
    browser = await chromium.launch({ executablePath: "C:/Program Files (x86)/Google/Chrome/Application/chrome.exe" });
    for (const look of LOOKS) {
      const page = await browser.newPage({ viewport: { width: 1440, height: 900 } });
      page.setDefaultTimeout(4000);
      let posts = [], get = DATA, reply = () => [200, { ok: true }];
      const errors = [];
      page.on("pageerror", (e) => errors.push(e.message));
      await page.route("**/api/**", (r) => {
        const q = r.request();
        if (q.method() !== "POST") return get ? r.fulfill({ json: get }) : r.abort();
        posts.push([q.url().replace(base, ""), q.postDataJSON()]);
        const [status, json] = reply(q.postDataJSON());
        return r.fulfill({ status, json });
      });
      const T = (n, ok, d) => check(`${look}: ${n}`, ok, d);
      // Parts run side by side: node tests/workspace_check.cjs linear-v2 1of3. Without a part, everything runs.
      const PARTS = { "fits every width": 2, "running when the PC stopped": 2, "one Restore": 2, "size and changes of state": 3, "closing the details": 3, "behaviour rules": 3 }, part = +(process.argv[3] || "0")[0];
      const step = async (n, f) => { if (part && (PARTS[n] || 1) !== part) return; try { await f(); } catch (e) { T(n, false, e.message.split("\n")[0]); } };
      const open = () => page.goto(`${base}/variants/${PAGE}.html?look=${look}`);
      const wide = () => page.evaluate(() => document.documentElement.scrollWidth - innerWidth);
      const rows = () => page.locator("[data-row]").count();
      const restore = page.locator('[data-restore="claude|claude-2"]:visible').first();
      await step("loads", async () => {
        await open(); await page.waitForSelector("[data-row]");
        T("shows every session", (await rows()) === 5, await rows());
        T("Inter is loaded", await page.evaluate(async () => { await document.fonts.ready; return [...document.fonts].some((f) => /Inter/.test(f.family) && f.status === "loaded"); }));
        T("a title cannot run code", !(await page.evaluate(() => window.__xss)) && (await page.locator("[data-row] img").count()) === 0);
        T("the crashed sessions come first", (await page.locator("[data-row]").first().getAttribute("data-row")) === "claude|claude-2");
        T("a running session has no restore", (await page.locator('[data-row="claude|claude-1"] [data-restore]').count()) === 0);
        T("no sideways scroll at 1440", (await wide()) <= 0, await wide());
        const x = await page.evaluate(() => { const l = (e) => Math.round(e.getBoundingClientRect().left), r = document.querySelector("[data-row]"), h = document.querySelector(".thead"); return { t: l(r.querySelector(".title")), s: l(r.querySelector(".status")), ht: h && l(h.children[0]), hs: h && l(h.children[1]), gh: parseFloat(getComputedStyle(document.querySelector(".ghead")).fontSize) }; });
        T("columns sit under their headers", look !== "notion" || (x.t === x.ht && x.s === x.hs), JSON.stringify(x));
        T("group headings stay quiet", x.gh <= 16, x.gh);
        T("status never claims the session finished", !(await page.locator("[data-row] .status b").allTextContents()).includes("Finished"));
        const c = await page.evaluate(CONTRAST); T("text contrast is 4.5 or more", !c.length, c.join("; "));
        await page.screenshot({ path: path.join(OUT, `${look}-1440.png`) });
      });
      await step("filters", async () => {
        await page.locator("#q").fill("integrity"); T("search narrows the list", (await rows()) === 1, await rows());
        await page.locator("#q").fill("zzzz"); T("no match says so", /No sessions match/.test(await page.locator("body").innerText()));
        await page.locator("[data-clear]").first().click(); T("clear brings all back", (await rows()) === 5, await rows());
        await page.locator("#tool").selectOption("opencode"); T("tool filter works", (await rows()) === 2, await rows());
        await page.locator("#tool").selectOption("");
      });
      await step("detail and keyboard", async () => {
        await page.locator('[data-row="opencode|opencode-5"] [data-select]').click();
        T("detail shows the full folder", (await page.locator("#detail").innerText()).includes("C:\\Users\\you\\Notes App"));
        const c = await page.evaluate(CONTRAST); T("detail contrast is 4.5 or more", !c.length, c.join("; "));
        await page.screenshot({ path: path.join(OUT, `${look}-detail.png`) });
        await page.keyboard.press("Escape");
        await page.locator("[data-select]").first().focus(); await page.keyboard.press("j");
        T("J moves to the next session", (await page.evaluate(() => document.activeElement.closest("[data-row]")?.dataset.row)) === "opencode|opencode-3");
        T("keyboard alone never restores", posts.length === 0, JSON.stringify(posts));
      });
      await step("restore", async () => {
        await open(); await restore.click();
        await page.waitForFunction(() => /Opening in a terminal/.test(document.body.innerText));
        T("one click restores the right session", posts.length === 1 && posts[0][0] === "/api/sessions/claude/claude-2/restore" && !posts[0][1].confirm, JSON.stringify(posts));
        posts = []; reply = (b) => (b.confirm ? [200, { ok: true }] : [409, { needs_confirm: true, error: "Shared project warning." }]);
        await open(); await restore.click(); await page.waitForSelector("dialog[open]");
        T("the warning is shown", (await page.locator("dialog").innerText()).includes("Shared project warning."));
        await page.screenshot({ path: path.join(OUT, `${look}-confirm.png`) });
        await page.locator("#cancel").click();
        T("cancel sends nothing and frees the button", posts.length === 1 && (await restore.isEnabled()));
        await restore.click(); await page.locator("#confirm").click();
        await page.waitForFunction(() => /Opening in a terminal/.test(document.body.innerText));
        T("open anyway sends confirm", posts.length === 3 && posts[2][1].confirm === true, JSON.stringify(posts));
        reply = () => [410, { error: "The folder it ran in is gone: X" }];
        await open(); await restore.click(); await page.waitForFunction(() => /folder it ran in is gone/.test(document.body.innerText));
        await page.waitForTimeout(1600);
        T("a failure stays readable after the list reloads", /folder it ran in is gone/.test(await page.locator("body").innerText()));
      });
      await step("other states", async () => {
        get = { ...DATA, sessions: DATA.sessions.slice(0, 2), problems: [{ source: "OpenCode", error: "disk image is malformed" }] };
        await open(); await page.waitForSelector("[data-row]"); T("an unreadable tool is named", /OpenCode could not be read/.test(await page.locator("body").innerText()));
        if (PAGE !== "workspace" && PAGE !== "linear-v1") { get = { ...DATA, problems: [{ source: "Claude Code", error: "1 session file is damaged", damaged: 1 }] }; await open(); await page.waitForSelector("[data-row]"); const w = await page.locator(".problem").innerText(); T("a damaged file is not blamed on the whole tool", w === "Claude Code: 1 session file is damaged, so it is not shown here." && (await rows()) === 5, w); }
        get = { ...DATA, unexpected: false, sessions: [DATA.sessions[0], DATA.sessions[3]] };
        await open(); await page.waitForSelector("[data-row]");
        if (look !== "notion") T("starts on a session that can be restored", /Execution integrity/.test(await page.locator("#detail h2").innerText()));
        get = { sessions: [], problems: [], unexpected: false, boot: null };
        await open(); await page.waitForFunction(() => /No sessions found/.test(document.body.innerText)); T("empty is explained", true);
        get = null; await open(); await page.waitForFunction(() => /not reachable/.test(document.body.innerText)); T("a stopped server is explained", true);
        get = DATA;
      });
      await step("phone", async () => {
        await page.setViewportSize({ width: 390, height: 844 }); await open(); await page.waitForSelector("[data-row]");
        T("no sideways scroll at 390", (await wide()) <= 0, await wide());
        const small = await page.evaluate(() => [...document.querySelectorAll("button,select,input,a")].filter((e) => e.checkVisibility()).map((e) => [e, e.getBoundingClientRect()]).filter(([e, r]) => r.width && !e.matches("[data-select]") && r.height < 44).map(([e, r]) => (e.id || e.className || e.textContent) + " " + r.height));
        T("tap targets are 44px or more", !small.length, small.join("; "));
        const thin = await page.evaluate(() => [...document.querySelectorAll("select")].filter((e) => e.checkVisibility() && e.getBoundingClientRect().width < 140).map((e) => e.id));
        T("filter menus are wide enough to read", !thin.length, thin.join());
        const hit = await page.evaluate(() => [...document.querySelectorAll("[data-row]")].filter((r) => { const a = r.querySelector(".title").getBoundingClientRect(), b = [...r.querySelectorAll(".status svg, .status b")].find((e) => e.checkVisibility()).getBoundingClientRect(); return a.left < b.right && b.left < a.right && a.top < b.bottom && b.top < a.bottom; }).length);
        T("title and status never overlap", hit === 0, hit);
        await page.screenshot({ path: path.join(OUT, `${look}-390.png`) });
        await page.locator('[data-row="claude|claude-2"] [data-select]').click();
        T("detail opens with its restore button in view", await page.locator("#detail [data-restore]").isVisible());
        await page.screenshot({ path: path.join(OUT, `${look}-390-detail.png`) });
        await page.locator("#close").click();
        T("focus returns to the session", (await page.evaluate(() => document.activeElement.closest("[data-row]")?.dataset.row)) === "claude|claude-2");
      });
      // Family rules from the slop attack on linear-v1. The older two-look page is not held to them.
      if (PAGE !== "workspace") await step("family rules", async () => {
        const R = (n, ok, d) => T("rule: " + n, ok, d);
        const cut = () => page.evaluate(() => [...document.querySelectorAll(".title")].filter((e) => !/^A_very/.test(e.title)).filter((e) => { const r = document.createRange(); r.selectNodeContents(e.firstChild); return r.getBoundingClientRect().width > e.getBoundingClientRect().width + 1; }).map((e) => e.title));
        for (const w of [1440, 1280, 960, 700, 390]) { await page.setViewportSize({ width: w, height: 900 }); await open(); await page.waitForSelector("[data-row]"); const qw = await page.evaluate(() => document.querySelector("#q").offsetWidth); R(`search is wide enough to use at ${w}`, qw >= 144, qw); const x = await cut(); R(`ordinary titles are whole at ${w}`, !x.length, x.join("; ")); }
        R("phone rows say when it was last active", await page.locator(".row .time").first().isVisible());
        await page.locator('[data-row="claude|claude-2"] [data-select]').click();
        const small = await page.evaluate(() => [...document.querySelectorAll("#detail button")].filter((e) => e.checkVisibility() && e.getBoundingClientRect().height < 44).map((e) => e.innerText));
        R("phone detail buttons are 44px", !small.length, small.join());
        await page.setViewportSize({ width: 1440, height: 900 }); await open(); await page.waitForSelector("[data-row]");
        const m = await page.evaluate(() => {
          const lum = (e) => { const v = getComputedStyle(e).backgroundColor.match(/[\d.]+/g).slice(0, 3).map((x) => ((x /= 255) <= 0.03928 ? x / 12.92 : ((x + 0.055) / 1.055) ** 2.4)); return 0.2126 * v[0] + 0.7152 * v[1] + 0.0722 * v[2] + 0.05; };
          const left = (e) => { const r = document.createRange(); r.selectNodeContents(e); return Math.round(r.getBoundingClientRect().left); };
          const text = [...document.querySelectorAll(".app *")].filter((e) => [...e.childNodes].some((n) => n.nodeType === 3 && n.data.trim()) && e.checkVisibility() && !e.closest(".sr,option"));
          const idle = getComputedStyle(document.querySelector(".row .status svg.finished")).color.match(/\d+/g).map(Number);
          return { sel: lum(document.querySelector(".row.sel")) / lum(document.querySelector(".main")), nav: [...new Set([...document.querySelectorAll(".nav span:first-of-type")].map(left))], cut: [...document.querySelectorAll(".nav span:first-of-type")].filter((e) => e.scrollWidth > e.clientWidth).map((e) => e.innerText), sizes: [...new Set(text.map((e) => getComputedStyle(e).fontSize))], idle: Math.max(...idle) - Math.min(...idle), banner: left(document.querySelector(".crash b")) - left(document.querySelector(".row .status b")) };
        });
        R("the selected row stands out", m.sel >= 1.15, m.sel.toFixed(2));
        R("sidebar labels share one left edge", m.nav.length === 1, m.nav.join()); R("sidebar labels are whole", !m.cut.length, m.cut.join());
        R("no more than three text sizes", m.sizes.length <= 3, m.sizes.join());
        R("idle is not shown as verified green", m.idle < 40, m.idle);
        R("banner and status words share an edge", m.banner === 0, m.banner);
        R("the selected session has one Restore", (await page.locator('[data-restore="claude|claude-2"]:visible').count()) === 1);
        reply = () => [409, { needs_confirm: true, error: "Shared." }];
        await restore.click(); await page.waitForSelector("dialog[open]");
        R("nothing says Opening while it waits for you", !/Opening|Restoring/.test(await page.locator(".app").innerText()));
        await page.locator("#cancel").click(); await open(); await restore.focus(); await page.keyboard.press("Enter"); await page.waitForSelector("dialog[open]"); await page.keyboard.press("Escape"); await page.waitForTimeout(100);
        R("focus returns to Restore after the warning", (await page.evaluate(() => document.activeElement.dataset.restore)) === "claude|claude-2");
        get = null; await open(); await page.waitForFunction(() => /not reachable/.test(document.body.innerText));
        const heading = await page.locator(".empty h2").innerText();
        R("the stopped message names the product", /^Open Recovery is not reachable$/.test(heading), heading);
        R("no counts when nothing was read", !/\d/.test(await page.locator("#view-m").textContent()));
        get = DATA;
      });
      if (PAGE !== "workspace") await step("one Restore", async () => {
        const R = (n, ok, d) => T("rule: " + n, ok, d);
        for (const w of [1600, 1440, 1280, 800, 390]) {
          await page.setViewportSize({ width: w, height: 900 }); await open(); await page.waitForSelector("[data-row]");
          const inRows = await page.locator("[data-row] [data-restore]").count(), shown = await page.locator("[data-restore]:visible").count();
          R(`no Restore in the list at ${w}`, inRows === 0, inRows); R(`one Restore at most at ${w}`, shown === (w >= 960 ? 1 : 0), shown);
        }
        reply = () => [410, { error: "The folder it ran in is gone: X" }];
        for (const w of [1440, 800, 390]) {
          await page.setViewportSize({ width: w, height: 900 }); await open(); await page.waitForSelector("[data-row]");
          await page.locator('[data-row="claude|claude-2"] [data-select]').click(); await restore.click(); await page.waitForTimeout(300);
          const told = await page.locator(".app").getByText("The folder it ran in is gone").filter({ visible: true }).count(); R(`a result is said once at ${w}`, told === 1, told);
          if (w === 390) R("full-screen details are announced as covering the page", (await page.locator("#detail").getAttribute("aria-modal")) === "true");
          if (w < 960) { await page.keyboard.press("Escape"); await page.waitForTimeout(300); R(`the result stays on its row after closing at ${w}`, (await page.locator(".row .msg.bad:visible").count()) === 1); }
        }
        reply = () => [200, { ok: true }];
        await page.setViewportSize({ width: 1440, height: 900 }); await open(); await page.waitForSelector("[data-row]");
        await page.locator('[data-row="opencode|opencode-5"] [data-select]').focus(); await page.keyboard.press("Enter"); await page.keyboard.press("Enter");
        R("Enter picks a session, Enter again goes to its Restore", (await page.evaluate(() => document.activeElement.dataset.restore)) === "opencode|opencode-5");
      });
      if (PAGE !== "workspace") await step("size and changes of state", async () => {
        const R = (n, ok, d) => T("rule: " + n, ok, d);
        await page.setViewportSize({ width: 1280, height: 720 }); await open(); await page.waitForSelector("[data-row]");
        const tiny = await page.evaluate(() => [...document.querySelectorAll(".app *")].filter((e) => e.checkVisibility() && [...e.childNodes].some((n) => n.nodeType === 3 && n.data.trim()) && parseFloat(getComputedStyle(e).fontSize) < 11).map((e) => e.className || e.tagName));
        R("no words smaller than 11", !tiny.length, [...new Set(tiny)].join());
        const low = await page.evaluate(() => [...document.querySelectorAll("button:not(.title),select,input,a")].filter((e) => e.checkVisibility() && e.getBoundingClientRect().height < 28).map((e) => e.className || e.id));
        R("every control is 28 or taller", !low.length, [...new Set(low)].join());
        const spill = await page.evaluate(() => { const b = document.querySelector(".bar"); return b.scrollWidth - b.clientWidth; }); R("the toolbar fits a 1280 screen", spill <= 0, spill);
        const body = await page.evaluate(() => parseFloat(getComputedStyle(document.querySelector(".row .title")).fontSize)); R("session titles are 12", body === 12, body);
        for (const w of [1280, 390]) for (const sel of [".side", "#list", "#detail"]) { if (w === 390 && sel === ".side") continue; // no scroll bar, and it still scrolls
          await page.setViewportSize({ width: w, height: 420 }); await open(); await page.waitForSelector("[data-row]");
          if (sel === "#detail") { await page.locator('[data-row="claude|claude-2"] [data-select]').click(); await page.waitForTimeout(300); }
          const box = page.locator(sel), bar = await box.evaluate((e) => [getComputedStyle(e).scrollbarWidth, e.scrollHeight - e.clientHeight]); R(`${sel} shows no scroll bar at ${w}`, bar[0] === "none", bar.join());
          if (bar[1] > 20) { await box.hover({ position: { x: 20, y: 100 } }); await page.mouse.wheel(0, 200); await page.waitForTimeout(250); R(`${sel} still scrolls at ${w}`, (await box.evaluate((e) => e.scrollTop)) > 0); }
        }
        await page.setViewportSize({ width: 1280, height: 720 }); await open(); await page.waitForSelector("[data-row]");
        await page.locator('[data-view="error"]').click(); R("the sidebar filters by status", (await rows()) === 1, await rows());
        await page.locator(".nav", { hasText: "Notes App" }).click(); R("the sidebar filters by project", (await rows()) === 1 && /Execution integrity/.test(await page.locator("#list").innerText()));
        R("the sidebar links the other pages once", (await page.locator('.side a[href^="/"]:not([href^="/#"]):visible').count()) === 3);
        for (const w of [390]) { // the phone has no sidebar, so its menu does the same job
          await page.setViewportSize({ width: w, height: 720 }); await open(); await page.waitForSelector("[data-row]"); const menu = page.locator("#view-m");
          R(`the view menu is shown at ${w}`, await menu.isVisible()); if (!(await menu.isVisible())) continue;
          await menu.selectOption("error"); R(`it filters by status at ${w}`, (await rows()) === 1, await rows());
          await menu.selectOption({ label: "Notes App (1)" }); R(`it filters by project at ${w}`, (await rows()) === 1 && /Execution integrity/.test(await page.locator("#list").innerText())); await menu.selectOption("all");
          R(`the other pages are still linked at ${w}`, (await page.evaluate(() => [".side a[href='/usage']", "#view-m"].filter((s) => document.querySelector(s).offsetParent).length)) === 1);
        }
        await page.setViewportSize({ width: 1280, height: 720 }); await open(); await page.waitForSelector("[data-row]");
        // Refresh: at rest, busy, done. It cannot fire twice.
        let reads = 0; await page.route("**/api/sessions", async (r) => { reads++; await new Promise((x) => setTimeout(x, 900)); await r.fulfill({ json: DATA }); });
        const rf = page.locator("#refresh"), wide0 = (await rf.boundingBox()).width; await rf.click(); await page.waitForTimeout(500);
        R("Refresh says it is working", (await rf.innerText()) === "Refreshing…", await rf.innerText()); R("Refresh keeps its size while working", Math.abs((await rf.boundingBox()).width - wide0) < 1);
        const at = await rf.boundingBox(); await page.mouse.click(at.x + 20, at.y + 20); await page.waitForTimeout(700); R("Refresh then says it is done", (await rf.innerText()) === "Updated", await rf.innerText()); R("Refresh cannot fire twice", reads === 1, reads);
        await page.unroute("**/api/sessions");
        // Restore: the keyboard keeps its place through every change.
        const place = () => page.evaluate(() => { const e = document.activeElement; return e === document.body ? "lost" : e.dataset.restore ? "restore" : e.id || e.className; });
        reply = () => [200, { ok: true }]; await open(); await restore.focus(); await page.keyboard.press("Enter"); await page.waitForFunction(() => /Opening in a terminal/.test(document.querySelector("#detail").innerText));
        R("after a restore the keyboard is on the result", (await place()) === "result", await place());
        reply = () => [410, { error: "The folder it ran in is gone: X" }]; await open(); await restore.focus(); await page.keyboard.press("Enter"); await page.waitForFunction(() => /folder it ran in is gone/.test(document.querySelector("#detail").innerText));
        R("after a failure the keyboard is back on Restore", (await place()) === "restore", await place());
        reply = () => [200, { ok: true }];
      });
      if (PAGE !== "workspace") await step("closing the details", async () => {
        const R = (n, ok, d) => T("rule: " + n, ok, d), pane = page.locator("#detail"), row = page.locator('[data-row="claude|claude-2"] [data-select]');
        for (const w of [1600, 1280, 800, 390]) for (const how of ["Close", "Escape"]) {
          await page.setViewportSize({ width: w, height: 800 }); await open(); await page.waitForSelector("[data-row]"); await row.click();
          const before = (await page.locator(".scroll").boundingBox()).width, there = await page.locator("#close").isVisible();
          if (how === "Close") R(`details have a Close button at ${w}`, there);
          if (how === "Escape") await page.keyboard.press("Escape"); else if (there) await page.locator("#close").click();
          await page.waitForTimeout(350);
          R(`${how} closes the details at ${w}`, await pane.isHidden()); R(`${how} returns the keyboard to the session at ${w}`, await row.evaluate((e) => e === document.activeElement));
          if (w >= 960) R(`${how} gives the list the space at ${w}`, (await page.locator(".scroll").boundingBox()).width > before + 250);
          await page.locator("#refresh").click(); await page.waitForTimeout(300); R(`closed details stay closed after Refresh at ${w} (${how})`, await pane.isHidden());
          await row.click(); await page.waitForTimeout(300); R(`picking a session opens them again at ${w} (${how})`, await page.locator("#detail [data-restore]").isVisible());
        }
        await page.setViewportSize({ width: 1440, height: 900 }); await open(); await page.waitForSelector("[data-row]"); await page.locator("#q").fill("zzzz");
        R("empty details have a Close button too", await page.locator("#close").isVisible());
      });
      if (PAGE !== "workspace") await step("fits every width", async () => {
        const R = (n, ok, d) => T("rule: " + n, ok, d);
        for (const w of [1920, 1280, 1040, 960, 959, 800, 720, 700, 600, 599, 390]) {
          await page.setViewportSize({ width: w, height: 720 }); await open(); await page.waitForSelector("[data-row]");
          const m = await page.evaluate(() => { const b = document.querySelector(".bar"), v = (id) => { const x = document.getElementById(id).getBoundingClientRect(); return x.width > 0 && x.right <= innerWidth + 1 && x.left >= 0; }; return { wide: document.documentElement.scrollWidth - innerWidth, bar: b.scrollWidth - b.clientWidth, tools: v("refresh") && v("q"), cut: [...document.querySelectorAll(".nav span:first-of-type, .row b, .row .time, .row .tool")].filter((e) => e.checkVisibility() && e.scrollWidth > e.clientWidth).map((e) => e.innerText), size: getComputedStyle(document.querySelector(".row .title")).fontSize }; });
          R(`nothing spills or is lost at ${w}`, m.wide <= 0 && m.bar <= 0 && m.tools && !m.cut.length, JSON.stringify(m)); R(`one text size for this width at ${w}`, m.size === (w < 600 ? "16px" : "12px"), m.size);
        }
        R("there are no zoom buttons", (await page.locator("#smaller, #larger, .zoom").count()) === 0);
      });
      if (PAGE !== "workspace") await step("running when the PC stopped", async () => {
        const R = (n, ok, d) => T("rule: " + n, ok, d), card = page.locator("#detail .cut");
        for (const w of [1280, 800, 390]) {
          await page.setViewportSize({ width: w, height: 800 }); await open(); await page.waitForSelector("[data-row]"); await page.locator('[data-row="claude|claude-2"] [data-select]').click(); await page.waitForTimeout(300);
          const said = (await card.count()) ? await card.innerText() : "";
          R(`the card names each command at ${w}`, /No result before the PC stopped/.test(said) && /Create the separate worktree/.test(said) && /Read the tests/.test(said), said);
          R(`it does not claim a result at ${w}`, /may or may not have finished/.test(said) && !/safe|failed|not applied|running/i.test(said), said);
          const at = said && await page.evaluate(() => { const r = (s) => document.querySelector(s).getBoundingClientRect(); return { above: r("#detail .cut").bottom <= r("#detail [data-restore]").top, seen: r("#detail [data-restore]").bottom <= innerHeight, wide: document.querySelector("#detail").scrollWidth - document.querySelector("#detail").clientWidth, code: !!document.querySelector("#detail .cut img") || !!window.__cut }; });
          R(`it sits above Restore, which stays in view at ${w}`, at && at.above && at.seen && at.wide <= 0, JSON.stringify(at)); R(`a command name cannot run code at ${w}`, at && !at.code);
          await page.keyboard.press("Escape"); await page.waitForTimeout(250); await page.locator('[data-row="opencode|opencode-3"] [data-select]').click(); R(`other sessions stay quiet at ${w}`, (await card.count()) === 0);
        }
        await page.setViewportSize({ width: 1280, height: 800 }); posts = [];
        for (const [told, want] of [[true, /note about what was cut off was passed to it/], [false, /note could not be passed/], [undefined, /^Opening in a terminal…$/]]) {
          reply = () => [200, { ok: true, told }]; await open(); await page.waitForSelector("[data-row]"); await page.locator('[data-row="claude|claude-2"] [data-select]').click();
          if (told) R("it says a note will be tried, before you press", /will try to pass it a note/.test(await page.locator("#detail .go").innerText()));
          await restore.click(); await page.waitForFunction(() => document.querySelector("#result")); const said = await page.locator("#result").innerText(); R(`the result is honest when told is ${told}`, want.test(said), said);
        }
        reply = () => [200, { ok: true }];
        for (const w of [1280, 390]) {
          await page.setViewportSize({ width: w, height: 800 }); await open(); await page.waitForSelector("[data-row]"); await page.locator('[data-row="claude|claude-2"] [data-select]').click(); await page.waitForTimeout(300);
          const x = await page.locator("#close").evaluate((e) => { const c = getComputedStyle(e), r = e.getBoundingClientRect(), s = e.querySelector("svg")?.getBoundingClientRect(), card = document.querySelector("#detail .cut").getBoundingClientRect(); return { words: e.innerText, name: e.getAttribute("aria-label"), box: c.borderColor === "rgba(0, 0, 0, 0)" && c.backgroundColor === "rgba(0, 0, 0, 0)", w: r.width, h: r.height, off: s ? Math.abs(s.right - card.right) : 99 }; });
          R(`Close is a quiet x at ${w}`, x.words === "" && x.name === "Close details" && x.box && x.w === x.h && x.h === (w < 600 ? 44 : 28) && x.off <= 2, JSON.stringify(x));
        }
        await page.setViewportSize({ width: 1280, height: 800 }); await open(); await page.waitForSelector("[data-row]");
        R("one Restore, with the same name", (await page.locator("[data-restore]:visible").allInnerTexts()).join() === "Restore");
      });
      // Behaviour rules from the consistency audit: the same act answers the same way everywhere.
      if (PAGE !== "workspace") await step("behaviour rules", async () => {
        const R = (n, ok, d) => T("rule: " + n, ok, d);
        for (const w of [1440, 390]) {
          await page.setViewportSize({ width: w, height: 900 }); await open(); await page.waitForSelector("[data-row]");
          const before = await page.locator("#refresh").boundingBox(); await page.locator("#refresh").click(); await page.waitForTimeout(150);
          const after = await page.locator("#refresh").boundingBox();
          R(`Refresh says it worked at ${w}`, (await page.locator("#refresh").innerText()) === "Updated", await page.locator("#refresh").innerText());
          R(`Refresh keeps its size at ${w}`, Math.abs(before.width - after.width) < 1 && Math.abs(before.x - after.x) < 1, `${before.width} ${after.width}`);
        }
        await page.setViewportSize({ width: 1440, height: 900 }); await open(); await page.waitForSelector("[data-row]");
        await page.locator("#group").selectOption("status");
        const names = await page.evaluate(() => { const own = (e) => e.firstChild.data.trim(); const side = [...document.querySelectorAll("#view-m option")].map((e) => e.textContent.replace(/ \(\d+\)$/, "")); return [...document.querySelectorAll(".ghead")].map(own).filter((n) => n !== "Idle" && !side.includes(n)); });
        R("a status has one name in the list and the view menu", !names.length, names.join());
        await page.locator("#group").selectOption("time");
        const both = await page.evaluate(() => [document.querySelector(".ghead").firstChild.data.trim(), (document.querySelector('#view-m option[value=restart]')?.textContent || "").replace(/ \(\d+\)$/, "")]);
        R("the restart group has one name", both[0] === both[1], both.join(" / "));
        await page.route("**/restore", () => {}); // never answers, so the button stays busy
        await restore.click(); await page.mouse.move(5, 5); const p = page.locator("#detail .btn.primary"), fill = () => p.evaluate((e) => getComputedStyle(e).backgroundColor);
        const rest = await fill(); await p.hover(); R("a busy button ignores the pointer", rest === (await fill()), await fill());
        R("a busy button names the act", (await p.innerText()) === "Restoring…", await p.innerText());
        await page.unroute("**/restore");
        await page.setViewportSize({ width: 800, height: 800 }); await open(); await page.waitForSelector("[data-row]");
        const t = page.locator('[data-row="claude|claude-2"] [data-select]'); await t.click(); await page.keyboard.press("Escape");
        const during = await page.locator("#detail").innerText(); await page.waitForTimeout(350);
        R("closing details do not change their words on the way out", !/No session selected/.test(during), during.slice(0, 40));
        R("Escape closes the details and returns focus", (await page.locator("#detail").isHidden()) && (await t.evaluate((e) => e === document.activeElement)));
      });
      T("no script errors", !errors.length, errors.join("; "));
      await page.close();
    }
  } finally { await browser?.close(); srv.kill(); }
  console.log(bad ? `\n${bad} FAILED` : "\nall checks passed");
  process.exit(bad ? 1 : 0);
})();
