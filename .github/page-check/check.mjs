// Opens the live Pages site in Chromium, clicks through the charts and saves screenshots + a report.
import { chromium } from "playwright";
import fs from "node:fs";
const URL = process.env.PAGE_URL + "?t=" + Date.now();
const out = "shots"; fs.mkdirSync(out, { recursive: true });
const report = [];
const log = (...a) => { const s = a.join(" "); console.log(s); report.push(s); };
const b = await chromium.launch();
for (const [name, vp] of [["desktop", { width: 1400, height: 900 }], ["phone", { width: 390, height: 844 }]]) {
  const p = await b.newPage({ viewport: vp, colorScheme: name === "desktop" ? "dark" : "light" });
  const errs = [];
  p.on("pageerror", e => errs.push("pageerror: " + e.message));
  p.on("console", m => m.type() === "error" && errs.push("console: " + m.text()));
  p.on("requestfailed", r => errs.push("failed: " + r.url().slice(0, 120) + " " + (r.failure()?.errorText || "")));
  await p.goto(URL, { waitUntil: "networkidle" });
  await p.waitForTimeout(1500);
  log(`[${name}] title=${await p.title()} rows=${await p.$$eval("#t tbody tr", r => r.length)} sectorCharts=${await p.$$eval(".ch canvas", c => c.length)}`);
  await p.screenshot({ path: `${out}/${name}-1-top.png` });
  // the page shows one tab at a time: bring up the tab an element is in before looking at or clicking it
  const showFor = sel => p.evaluate(s => { const e = document.querySelector(s); if (e && window.showTabFor) window.showTabFor(e); }, sel).catch(() => {});
  const click0 = p.click.bind(p);
  p.click = async (sel, o) => { await showFor(sel); return click0(sel, o); };
  for (const id of await p.$$eval("nav.tabs a", as => as.map(a => a.dataset.tab))) {
    await click0(`nav.tabs a[data-tab="${id}"]`); await p.waitForTimeout(id === "news" ? 7000 : 700);
    if (id === "news") log(`[${name}] news: ${await p.$eval("#nwh", e => e.innerText).catch(() => "no header")}, iframes=${await p.$$eval("#nwc iframe", f => f.length)}`);
    await p.screenshot({ path: `${out}/${name}-tab-${id}.png` });
  }
  if (await p.$('nav.tabs a[data-tab="news"]')) {     // a sector's news, then one of its strongest stocks
    await click0('.bar.nw button:nth-child(2)'); await p.waitForTimeout(6000);
    log(`[${name}] sector news: ${await p.$eval("#nwh", e => e.innerText)}, iframes=${await p.$$eval("#nwc iframe", f => f.length)}`);
    await p.screenshot({ path: `${out}/${name}-tab-news-sector.png` });
    if (await p.$("#nwl button")) {
      await click0("#nwl button"); await p.waitForTimeout(6000);
      log(`[${name}] stock news: ${await p.$eval("#nwh", e => e.innerText)}, iframes=${await p.$$eval("#nwc iframe", f => f.length)}`);
      await p.screenshot({ path: `${out}/${name}-tab-news-stock.png` });
    }
  }
  if (await p.$('nav.tabs a[data-tab="backtests"]')) {     // the Backtests tab: whole page, then the 10-year switch
    await click0('nav.tabs a[data-tab="backtests"]');
    await p.waitForFunction(() => !/Loading/.test(document.querySelector("#btx .bx-kps")?.innerText || "Loading"), null, { timeout: 15000 }).catch(() => {});
    await p.waitForTimeout(800);
    log(`[${name}] backtests: ${(await p.$eval("#btx .bx-kps", e => e.innerText.replace(/\n/g, " | ")).catch(() => "no summary"))}; ` +
        `plan cards=${await p.$$eval("#btx .bx-pg > .bx-card", c => c.length)}, charts=${await p.$$eval("#btx svg.bx-svg", c => c.length)}, ` +
        `research=${await p.$$eval("#btx .bx-acc", c => c.length)}`);
    await p.screenshot({ path: `${out}/${name}-6-backtests.png`, fullPage: true });
    await click0('#btx .bx-seg button[data-m="bt"]'); await p.waitForTimeout(500);
    log(`[${name}] backtests, 10-year view: ${await p.$eval("#btx .bx-card .bx-num", e => e.innerText).catch(() => "?")}`);
    await p.screenshot({ path: `${out}/${name}-6-backtests-10y.png` });
  }
  if (await p.$('nav.tabs a[data-tab="signals"]')) {      // buy signals gained and lost, last 20 closes (stocks)
    await click0('nav.tabs a[data-tab="signals"]'); await p.waitForTimeout(400);
    log(`[${name}] signal changes: ${await p.$$eval("#tab-signals tr.sgr", r => r.length)} closes; ` +
        `${await p.$eval("#tab-signals .sgbox", e => e.innerText.replace(/\n/g, " | ").slice(0, 300)).catch(() => "no boxes")}; ` +
        `width ${await p.evaluate(() => document.documentElement.scrollWidth)}`);
    await p.screenshot({ path: `${out}/${name}-8-signals.png`, fullPage: true });
  }
  if (await p.$(".b20t")) {                                // sector breadth, last 20 closes (Sectors tab)
    await click0('nav.tabs a[data-tab="sectors"]'); await p.waitForTimeout(400);
    await p.evaluate(() => { const e = document.querySelector(".b20t"); window.scrollTo(0, e.getBoundingClientRect().top + window.scrollY - 160); });
    log(`[${name}] sector breadth 20 closes: ${await p.$$eval(".b20t tbody tr", r => r.length)} rows, ${await p.$$eval(".b20t thead th.c", r => r.length)} closes`);
    await p.screenshot({ path: `${out}/${name}-8-breadth20.png` });
  }
  if (await p.$("nav.tabs")) { await click0('nav.tabs a[data-tab="today"]'); await p.waitForTimeout(300); }
  // paper trading tiles and each account's breakdown
  await p.waitForSelector(".pp-tile", { timeout: 15000 }).catch(() => {});
  await showFor("#pp");
  await p.evaluate(() => { const e = document.getElementById("pp"); if (e) window.scrollTo(0, e.getBoundingClientRect().top + window.scrollY - 60); });
  log(`[${name}] paper tiles: ${(await p.$$eval(".pp-tile", ts => ts.map(t => t.innerText.replace(/\n/g, " | ")))).join(" || ") || "none: " + (await p.$eval("#pp", e => e.textContent).catch(() => "no section"))}`);
  await p.screenshot({ path: `${out}/${name}-0-paper.png` });
  for (const id of ["A", "C", "B", "D"]) {
    if (!(await p.$(`.pp-tile[data-acct="${id}"]`))) continue;
    await p.click(`.pp-tile[data-acct="${id}"]`); await p.waitForTimeout(400);
    log(`[${name}] paper ${id}: ${await p.$$eval("#pm .pm-cards .card", cs => cs.map(c => c.innerText.replace(/\n/g, " ")).join(" | "))}`);
    await p.screenshot({ path: `${out}/${name}-0-paper-${id}.png` });
    await p.$eval("#pm .pm-body", b => { const h = [...b.querySelectorAll("h3")][2]; if (h) b.scrollTop = h.offsetTop - 10; });
    await p.waitForTimeout(150);
    await p.screenshot({ path: `${out}/${name}-0-paper-${id}-log.png` });
    await p.keyboard.press("Escape"); await p.waitForTimeout(150);
  }
  for (const k of ["nu", "bo", "ai"]) {
    await p.click(`.bar.pk button[data-pk="${k}"]`); await p.waitForTimeout(300);
    await showFor(".bar.pk");
    await p.evaluate(() => { const e = document.querySelector(".bar.pk"); window.scrollTo(0, e.getBoundingClientRect().top + window.scrollY - 40); });
    log(`[${name}] top picks ${k}: ${await p.$$eval(`.pkl[data-pk="${k}"] tbody tr`, r => r.length)} rows`);
    await p.screenshot({ path: `${out}/${name}-1-picks-${k}.png` });
  }
  // the OVTLYR plan's Plan M list (opened), the breadth heatmap, and the sector charts with their breadth strips
  const at = sel => p.evaluate(s => { const e = document.querySelector(s); if (e && window.showTabFor) window.showTabFor(e); if (e) window.scrollTo(0, e.getBoundingClientRect().top + window.scrollY - 40); return !!e; }, sel);
  if (await at("#ssh")) {          // strongest sector, strongest stock: each score is its three parts, highest first
    await p.waitForTimeout(200);
    const ss = await p.$$eval("#ss tbody tr", rs => rs.map(r => [...r.cells].map(c => c.dataset.v)));
    const bad = ss.filter((r, i) => Math.abs(+r[2] - (+r[3] + +r[4] + +r[5])) > 0.15 || (i && +r[2] > +ss[i - 1][2] + 1e-9)).map(r => r[1]);
    log(`[${name}] strongest sector list: ${ss.length} rows, ${ss.filter(r => r[8] === "1").length} setups, top ${ss.slice(0, 5).map(r => r[1] + " " + r[2]).join(", ")}; problems: ${bad.length ? bad.join(", ") : "none"}`);
    await p.screenshot({ path: `${out}/${name}-1-strongest.png` });
    await at("#ss"); await p.screenshot({ path: `${out}/${name}-1-strongest-list.png` });
  }
  if (await p.$("#ovm")) {
    await p.evaluate(() => { document.getElementById("ovm").open = true; }); await at("#ovm"); await p.waitForTimeout(300);
    log(`[${name}] Plan M list: ${await p.$eval("#ovm summary", e => e.innerText.replace(/\n/g, " "))}`);
    await p.screenshot({ path: `${out}/${name}-1-planm.png` });
  }
  if (await p.$(".ovseg")) {                           // the OVTLYR screener behind the Plan | Screener switch
    await p.click('.ovseg [data-ov="scr"]'); await at(".ovseg"); await p.evaluate(() => window.scrollBy(0, -80)); await p.waitForTimeout(300);
    log(`[${name}] OVTLYR screener: ${await p.$eval(".ovf", e => e.innerText.replace(/\n/g, " | "))}, rows shown=${await p.$$eval("#ov-s tbody tr", r => r.length)}`);
    await p.screenshot({ path: `${out}/${name}-1-ov-screener.png` });
    await click0('.ovseg [data-ov="plan"]');
  }
  if (await at("#hm")) {
    await p.waitForTimeout(200);
    log(`[${name}] heatmap: ${await p.$$eval("#hm .hmr", rs => rs.map(r => r.innerText.replace(/\n/g, " ").trim()).filter(Boolean).join(" | "))}`);
    await p.screenshot({ path: `${out}/${name}-1-breadth.png` });
  }
  if (await at("#bln")) {
    await p.waitForTimeout(300);
    const line = async () => `${await p.$eval("#blg", e => e.options[e.selectedIndex].text)}: ${await p.$eval("#blk", e => e.innerText.replace(/\n/g, " | "))}`;
    log(`[${name}] breadth line: ${await line()}`);
    await p.screenshot({ path: `${out}/${name}-1-breadth-line.png` });
    const tech = await p.$$eval("#blg option", o => (o.find(x => x.text === "Technology") || {}).value);
    if (tech != null) {
      await p.selectOption("#blg", tech); await p.waitForTimeout(400);
      log(`[${name}] breadth line: ${await line()}`);
      await p.screenshot({ path: `${out}/${name}-1-breadth-line-tech.png` });
      await p.selectOption("#blg", "0"); await p.waitForTimeout(200);
    }
  }
  if (await at("#sp")) {     // sector performance table: rows, sort by Month
    log(`[${name}] sector performance: ${await p.$$eval("#sp tbody tr", r => r.map(x => x.cells[0].innerText.replace(/\s+/g, " ") + " " + x.cells[3].innerText.split("\n")[0] + " rising " + x.cells[7].innerText.split("\n")[0]).join(" | "))}`);
    await p.evaluate(() => { const h = [...document.querySelectorAll("h2")].find(x => x.textContent === "Sector performance"), t = document.querySelector("header.top"); window.scrollTo(0, h.getBoundingClientRect().top + window.scrollY - (t ? t.offsetHeight : 0) - 8); });
    await p.waitForTimeout(300); await p.screenshot({ path: `${out}/${name}-1-sector-perf.png` });
    await p.click("#sp thead th:nth-child(4)"); await p.click("#sp thead th:nth-child(4)"); await p.waitForTimeout(200);
    await p.screenshot({ path: `${out}/${name}-1-sector-perf-month.png` });
  }
  if (await at(".charts")) {
    await p.waitForTimeout(500);
    log(`[${name}] strips: ${await p.$$eval(".ch .bl", bs => bs.map(b => b.closest(".ch").dataset.sector + ": " + b.innerText).join(" | "))}`);
    await p.screenshot({ path: `${out}/${name}-1-sector-charts.png` });
  }
  await p.click('.bar.pk button[data-pk="nu"]');
  await showFor("#t"); await (await p.$("#t")).scrollIntoViewIfNeeded();
  await p.screenshot({ path: `${out}/${name}-2-table.png` });
  const obf = await p.$('.bar button[data-f="Overbought"]');
  if (obf) {                         // the user's overbought rule: the stocks it kept from being setups, with why
    await obf.click(); await p.waitForTimeout(200);
    await showFor("#t"); await (await p.$("#t")).scrollIntoViewIfNeeded();
    await p.screenshot({ path: `${out}/${name}-2-table-overbought.png` });
    await p.click('.bar button[data-f="setups"]'); await p.waitForTimeout(200);
  }
  // no setups at all (the market over the 75 line): open a ticker from the full uptrend list instead
  if (!await p.$("#t tbody tr:not([style*='none']) .tk")) await p.click('.bar button[data-f="all"]');
  let tk;
  if (await p.$("#t tbody tr:not([style*='none']) .tk")) {
    tk = await p.$eval("#t tbody tr:not([style*='none']) .tk", e => e.dataset.tk);
    await p.click("#t tbody tr:not([style*='none']) .tk");
  } else {                           // nothing in an uptrend at all (the table is empty): open the benchmark from the search bar
    tk = /crypto\/?$/.test(process.env.PAGE_URL) ? "BTC" : "SPY";
    log(`[${name}] the table is empty (nothing in an uptrend); opening ${tk} from the search bar instead`);
    await p.fill("#sq", tk.toLowerCase()); await p.press("#sq", "Enter");
  }
  await p.waitForTimeout(2500);
  log(`[${name}] opened ${tk}: legend="${(await p.$eval("#cmlg", e => e.textContent)).slice(0, 60)}"`);
  await p.screenshot({ path: `${out}/${name}-3-trend-daily.png` });
  log(`[${name}] info line: "${await p.$eval("#cmi", e => e.hidden ? "(hidden)" : e.textContent).catch(() => "(missing)")}"`);
  log(`[${name}] backtest: "${(await p.$eval("#cmbt", e => e.hidden ? "(hidden)" : e.textContent)).slice(0, 200)}"`);
  if (await p.$("#cmbt:not([hidden]) summary")) {
    await p.click("#cmbt summary"); await p.waitForTimeout(300);
    await p.screenshot({ path: `${out}/${name}-3-backtest-trades.png` });
    await p.click("#cmbt summary"); await p.waitForTimeout(200);
  }
  await p.click('.bar.rng button[data-rng="5Y"]'); await p.waitForTimeout(1500);
  log(`[${name}] daily 5Y: legend="${(await p.$eval("#cmlg", e => e.textContent)).slice(0, 60)}"`);
  await p.screenshot({ path: `${out}/${name}-3-trend-daily-5y.png` });
  await p.click('.bar.rng button[data-rng="1Y"]'); await p.waitForTimeout(800);
  for (const iv of ["240", "W", "M"]) {
    await p.click(`.bar.tfb button[data-iv="${iv}"]`); await p.waitForTimeout(1500);
    log(`[${name}] ${iv}: legend="${(await p.$eval("#cmlg", e => e.textContent)).slice(0, 60)}"`);
    await p.screenshot({ path: `${out}/${name}-4-trend-${iv}.png` });
  }
  await p.click('.bar.src button[data-src="tv"]'); await p.waitForTimeout(8000);
  log(`[${name}] tradingview iframe=${await p.$$eval("#cmc iframe", f => f.length)}`);
  await p.screenshot({ path: `${out}/${name}-5-indicators.png` });
  // the search bar: a ticker, a sector by name, the market, and a ticker the screener doesn't scan
  await p.click("#cm .x").catch(() => {});
  const crypto = /crypto\/?$/.test(process.env.PAGE_URL);
  if (await p.$("#sqd")) {                 // the type-ahead list narrows letter by letter
    await p.click("#sq"); let typed = "";
    for (const k of crypto ? ["e", "t", "h"] : ["s", "p", "y"]) { await p.keyboard.type(k); typed += k; await p.waitForTimeout(200);
      log(`[${name}] type-ahead "${typed}": ${await p.$$eval("#sqd [data-i]", x => x.length + " - " + x.slice(0, 6).map(e => e.querySelector("b").textContent).join(" "))}`);
      if (typed.length === 2) await p.screenshot({ path: `${out}/${name}-8-typeahead.png` }); }
    await p.fill("#sq", "");
  }
  if (await p.$("#sq")) for (const [i, q] of [tk.toLowerCase(), crypto ? "layer 1" : "technology", crypto ? "btc" : "spy", "zzqx"].entries()) {
    await p.fill("#sq", q); await p.press("#sq", "Enter"); await p.waitForTimeout(3000);
    log(`[${name}] search "${q}": opened ${await p.textContent("#cmt")}, ${await p.$$eval("#cms .sc", x => x.length)} cards, ` +
        `${await p.$$eval("#cms .sr", x => x.length)} signals: "${(await p.$eval("#cms > summary", e => e.textContent).catch(() => "(none)")).slice(0, 160)}"`);
    await p.screenshot({ path: `${out}/${name}-8-search-${i}.png` });
    if (i === 0) { await p.evaluate(() => { const b = document.querySelector("#cm .box"); b.scrollTop = b.scrollHeight; }); await p.waitForTimeout(400);
      await p.screenshot({ path: `${out}/${name}-8-search-0-chart.png` }); }
    await p.click("#cm .x");
  }
  log(`[${name}] errors: ${errs.length ? "\n  " + errs.join("\n  ") : "none"}`);
  await p.close();
}
// the OVTLYR screener page (ovtlyr/): every tab, and the stock filters work (stock site only; the crypto check runs this file on crypto/)
if (!/crypto\/?$/.test(process.env.PAGE_URL)) for (const [name, vp] of [["desktop", { width: 1400, height: 900 }], ["phone", { width: 390, height: 844 }]]) {
  const p = await b.newPage({ viewport: vp });
  const errs = [];
  p.on("pageerror", e => errs.push("pageerror: " + e.message));
  await p.goto(process.env.PAGE_URL + "ovtlyr/?t=" + Date.now(), { waitUntil: "networkidle" });
  for (const t of ["today", "market", "mbreadth", "sectors", "heat", "stocks", "etf", "rules"]) {
    if (!await p.$(`nav.tabs a[data-t="${t}"]`)) continue;
    await p.click(`nav.tabs a[data-t="${t}"]`); await p.waitForTimeout(t === "mbreadth" ? 1200 : 200);
    await p.screenshot({ path: `${out}/${name}-7-ovtlyr-${t}.png`, fullPage: t !== "heat" && t !== "stocks" });
  }
  await p.click('nav.tabs a[data-t="stocks"]'); await p.click('#stk .chip[data-f="99"]');
  const shown = await p.$$eval("#stk tbody tr:not([hidden])", x => x.length);
  // tapping a ticker opens the Stocks page's chart pop-up (not TradingView); closing it comes back to the OVTLYR page
  await p.click('nav.tabs a[data-t="stocks"]');
  const tick = await p.$eval("#stk tbody tr:not([hidden]) a.tk", a => a.textContent);
  await Promise.all([p.waitForNavigation({ waitUntil: "networkidle" }), p.click("#stk tbody tr:not([hidden]) a.tk")]);
  await p.waitForTimeout(1500);
  const pop = await p.evaluate(() => { const cm = document.getElementById("cm"); return { open: !!cm && !cm.hidden, t: (document.getElementById("cmt") || {}).textContent || "", sig: !!document.querySelector("#cms") }; });
  await p.screenshot({ path: `${out}/${name}-7-ovtlyr-tap-${tick}.png` });
  await Promise.all([p.waitForNavigation({ waitUntil: "networkidle" }).catch(() => {}), p.click("#cm .x, #cmx, #cm button[aria-label=Close]").catch(() => p.keyboard.press("Escape"))]);
  await p.waitForTimeout(500);
  log(`[${name}] OVTLYR tap ${tick}: pop-up ${pop.open ? "open" : "NOT OPEN"} (${pop.t.trim().slice(0, 40)}), signals panel ${pop.sig ? "yes" : "no"}; ` +
      `after close: ${/\/ovtlyr\/(\?[^#]*)?(#.*)?$/.test(p.url()) ? "back on OVTLYR page" : "NOT back: " + p.url()}`);
  if (!pop.open) errs.push("OVTLYR ticker tap did not open the pop-up");
  await p.goto(process.env.PAGE_URL + "ovtlyr/?t=" + Date.now(), { waitUntil: "networkidle" });
  log(`[${name}] OVTLYR page: ${shown} stocks, ${await p.$$eval(".tile", x => x.length)} sector tiles, ` +
      `width ${await p.evaluate(() => document.documentElement.scrollWidth)}, errors: ${errs.length ? errs.join("; ") : "none"}`);
  await p.close();
}
// the Open page (open/): every tab (stock site only)
if (!/crypto\/?$/.test(process.env.PAGE_URL)) for (const [name, vp] of [["desktop", { width: 1400, height: 900 }], ["phone", { width: 390, height: 844 }]]) {
  const p = await b.newPage({ viewport: vp });
  const errs = [];
  p.on("pageerror", e => errs.push("pageerror: " + e.message));
  const r = await p.goto(process.env.PAGE_URL + "open/?t=" + Date.now(), { waitUntil: "networkidle" });
  if (!r || !r.ok()) { log(`[${name}] Open page: not there (${r && r.status()})`); await p.close(); continue; }
  for (const t of await p.$$eval("nav.tabs a", as => as.map(a => a.dataset.t))) {
    await p.click(`nav.tabs a[data-t="${t}"]`); await p.waitForTimeout(200);
    await p.screenshot({ path: `${out}/${name}-9-open-${t}.png`, fullPage: true });
  }
  await p.click('nav.tabs a[data-t="summary"]');
  const box = async sel => p.$eval(sel, e => [...e.querySelectorAll(".lbig")].map(x => x.innerText).join(" / ")).catch(() => "MISSING");
  log(`[${name}] Open page boxes: new buy signals ${await box(".card.newc")}; lost buy signals ${await box(".card.lost")}; ` +
      `new-signal causes shown: ${await p.$$eval(".card.newc .gtag", x => x.length)}`);
  if (!(await p.$(".card.newc")) || !(await p.$(".card.lost"))) errs.push("Open page: new or lost buy-signal box missing");
  log(`[${name}] Open page: ${await p.$eval(".asof", e => e.innerText)}; ${await p.$$eval(".step .big", x => x.map(e => e.innerText).join(" | "))}; ` +
      `width ${await p.evaluate(() => document.documentElement.scrollWidth)}, errors: ${errs.length ? errs.join("; ") : "none"}`);
  await p.close();
}
await b.close();
fs.writeFileSync(`${out}/report.txt`, report.join("\n") + "\n");
