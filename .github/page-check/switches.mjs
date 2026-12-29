// Every switch on every page should change what you see (user, Dec 25 2026: "All stocks" and SPY showed the same thing
// on the Market breadth tab). For each group of toggle buttons (sibling buttons where one is marked "on") and each
// drop-down, this clicks every option and compares what its tab shows (text, charts, drawings). Options that leave the
// tab exactly the same are listed as "NO CHANGE" in shots/switches.txt. On Stocks and Crypto it also opens the chart pop-up
// (SPY / BTC from the search bar) and tests the switches inside it (Trend / Indicators, 4H-Monthly, 1Y / 5Y...).
import { chromium } from "playwright";
import fs from "node:fs";
const SITE = process.env.PAGE_URL;
const pages = (process.env.PAGES || "|ovtlyr/|open/").split("|");
const out = []; const log = s => { console.log(s); out.push(s); };
const b = await chromium.launch();
let bad = 0;
for (const path of pages) {
  const p = await b.newPage({ viewport: { width: 1400, height: 900 } });
  await p.goto(SITE + path + "?t=" + Date.now(), { waitUntil: "networkidle" }).catch(e => log(`${path || "/"}: failed to load: ${e.message}`));
  await p.waitForTimeout(1500);
  const tag = (root, prefix) => p.evaluate(([root, prefix]) => {
    const R = root ? document.querySelector(root) : document;
    if (!R) return [];
    const gs = [];
    const seen = new Set();
    for (const bt of R.querySelectorAll("button")) {
      const par = bt.parentElement;
      if (!par || seen.has(par) || par.closest("nav.tabs") || par.closest("#nwc") || par.dataset.swid) continue;
      if (!root && par.closest("#cm")) continue;           // the chart pop-up is tested on its own, opened
      const bs = [...par.children].filter(c => c.tagName === "BUTTON");
      if (bs.length < 2 || !bs.some(x => /\b(on|active|sel)\b/.test(x.className) || x.getAttribute("aria-pressed") === "true")) continue;
      seen.add(par);
      const id = prefix + gs.length; par.dataset.swid = id;
      const tab = par.closest("section.tab");
      gs.push({ id, kind: "buttons", n: bs.length, labels: bs.map(x => x.innerText.trim().slice(0, 24)), tab: root ? "chart pop-up" : tab ? tab.id : "",
                first: Math.max(0, bs.findIndex(x => /\b(on|active|sel)\b/.test(x.className) || x.getAttribute("aria-pressed") === "true")),
                label: par.getAttribute("aria-label") || ((par.closest("section, div") || par).querySelector("h2, h3")?.innerText.trim().slice(0, 40) || "") });
    }
    for (const s of R.querySelectorAll("select")) {
      if (s.options.length < 2 || s.dataset.swid || (!root && s.closest("#cm"))) continue;
      const id = prefix + gs.length; s.dataset.swid = id;
      const tab = s.closest("section.tab");
      gs.push({ id, kind: "select", n: Math.min(s.options.length, 8), labels: [...s.options].slice(0, 8).map(o => o.text.trim().slice(0, 24)),
                tab: root ? "chart pop-up" : tab ? tab.id : "", first: s.selectedIndex, label: s.getAttribute("aria-label") || s.name || s.id || "" });
    }
    return gs.slice(0, 80);
  }, [root, prefix]);
  const groups = await tag(null, "sw");
  log(`${path || "/"}: ${groups.length} switches`);
  const snap = (id, rootSel) => p.evaluate(([id, rootSel]) => {
    const el = document.querySelector(`[data-swid="${id}"]`);
    const root = (rootSel && document.querySelector(rootSel)) || (el && (el.closest("section.tab") || el.closest("section"))) || document.body;
    let s = root.innerText;
    for (const c of root.querySelectorAll("canvas")) { try { s += c.toDataURL().length + ":" + c.toDataURL().slice(-200); } catch (e) {} }
    for (const v of root.querySelectorAll("svg")) s += v.innerHTML.length;
    for (const f of root.querySelectorAll("iframe")) s += f.src;
    let h = 0; for (let i = 0; i < s.length; i++) h = (h * 31 + s.charCodeAt(i)) | 0;
    return h;
  }, [id, rootSel]);
  const test = async (groups, rootSel, wait) => { for (const g of groups) {
    try {
      // bring up the tab the switch is in (Stocks/Crypto: showTabFor; OVTLYR/Open: their nav link for section p-<tab>)
      const shown = await p.evaluate(id => {
        const e = document.querySelector(`[data-swid="${id}"]`);
        if (!e) return false;
        const sec = e.closest("section.tab");
        if (sec && sec.hidden) {
          if (window.showTabFor) window.showTabFor(e);
          if (sec.hidden) { const k = sec.id.replace(/^(p|tab)-/, ""); const a = document.querySelector(`nav.tabs a[data-t="${k}"], nav.tabs a[data-tab="${k}"]`); if (a) a.click(); }
        }
        return true;
      }, g.id);
      await p.waitForTimeout(400);
      const vis = shown && await p.evaluate(id => { const e = document.querySelector(`[data-swid="${id}"]`); return !!(e && e.offsetParent !== null && e.getClientRects().length); }, g.id);
      if (!vis) { log(`skipped    ${path || "/"} ${g.tab || "(no tab)"} "${g.label}" [${g.labels.join(" | ")}]: not on screen (inside a closed pop-up or hidden tab)`); continue; }
      const run = async () => {
        const seen = new Map(), rows = new Map();
        for (let i = 0; i < g.n; i++) {
          if (g.kind === "buttons") await p.evaluate(([id, i]) => [...document.querySelector(`[data-swid="${id}"]`).children].filter(c => c.tagName === "BUTTON")[i].click(), [g.id, i]);
          else await p.evaluate(([id, i]) => { const s = document.querySelector(`[data-swid="${id}"]`); s.selectedIndex = i; s.dispatchEvent(new Event("input", { bubbles: true })); s.dispatchEvent(new Event("change", { bubbles: true })); }, [g.id, i]);
          await p.waitForTimeout(wait);
          const h = await snap(g.id, rootSel);
          if (!seen.has(h)) seen.set(h, []);
          seen.get(h).push(g.labels[i]);
          // rows the table beside the switch shows: filters that all show an empty table are fine (Dec 28: crypto had
          // no setups at all, so Setups, Super, Momentum... were all empty, and that was flagged as a dead switch)
          rows.set(h, await p.evaluate(id => {
            const w = document.querySelector(`[data-swid="${id}"]`), s = w?.closest("section");
            const t = s && [...s.querySelectorAll("table")].find(x => w.compareDocumentPosition(x) & Node.DOCUMENT_POSITION_FOLLOWING);
            return t ? [...t.querySelectorAll("tbody tr")].filter(r => r.offsetParent !== null).length : -1; }, g.id));
        }
        // and when the switch does change the view for other options, filters that land on the same 1-3 rows are the
        // data, not a dead switch (Dec 29: crypto's only setup was a Regular Momentum coin, so Setups = Regular = Momentum)
        return [...seen.entries()].filter(([h, v]) => v.length > 1 && rows.get(h) !== 0
          && !(seen.size > 1 && rows.get(h) > 0 && rows.get(h) <= 3)).map(([, v]) => v);
      };
      let same = await run(), widened = "";
      // a filter drop-down can look dead only because a narrower filter beside it (e.g. OVTLYR "Ready") leaves too few rows:
      // widen that filter to its "All ..." button and test again before calling it a bug
      if (same.length && g.kind === "select") {
        widened = await p.evaluate(id => {
          const el = document.querySelector(`[data-swid="${id}"]`), box = el && el.closest("section, div.mkt")?.parentElement;
          const all = box && [...box.querySelectorAll("button")].find(b => /^All\b/.test(b.innerText.trim()) && !b.classList.contains("on"));
          if (!all) return "";
          const on = [...all.parentElement.querySelectorAll("button.on")][0]; if (on) on.dataset.swprev = "1";
          all.click(); return all.innerText.trim();
        }, g.id);
        if (widened) { await p.waitForTimeout(wait); same = await run(); }
      }
      const where = `${path || "/"} ${g.tab || "(no tab)"} ${g.kind} "${g.label}" [${g.labels.join(" | ")}]`;
      if (same.length) { bad++; log(`NO CHANGE  ${where}: ${same.map(v => v.join(" = ")).join("; ")} show the same thing`); }
      else log(`ok         ${where}${widened ? ` (after widening to "${widened}")` : ""}`);
      // put the switch back the way it was, so the next one is tested from the normal view
      if (widened) await p.evaluate(() => { const b = document.querySelector('[data-swprev="1"]'); if (b) { delete b.dataset.swprev; b.click(); } });
      if (g.kind === "buttons") await p.evaluate(([id, i]) => [...document.querySelector(`[data-swid="${id}"]`).children].filter(c => c.tagName === "BUTTON")[i].click(), [g.id, g.first]);
      else await p.evaluate(([id, i]) => { const s = document.querySelector(`[data-swid="${id}"]`); s.selectedIndex = i; s.dispatchEvent(new Event("change", { bubbles: true })); }, [g.id, g.first]);
      await p.waitForTimeout(wait);
    } catch (e) { log(`ERROR      ${path || "/"} ${g.tab} "${g.label}": ${e.message.split("\n")[0]}`); }
  } };
  await test(groups, null, 500);
  // the chart pop-up: open the benchmark from the search bar, then test every switch inside it
  if (await p.$("#sq") && await p.$("#cm")) {
    const tk = /crypto\/?$/.test(path) ? "btc" : "spy";
    await p.fill("#sq", tk); await p.press("#sq", "Enter"); await p.waitForTimeout(3000);
    const pg = await tag("#cm", "cm");
    log(`${path || "/"}: chart pop-up for ${tk.toUpperCase()}: ${pg.length} switches`);
    await test(pg, "#cm", 2500);
    await p.click("#cm .x").catch(() => {});
  }
  await p.close();
}
await b.close();
log(`${bad} switch${bad === 1 ? "" : "es"} with options that change nothing`);
fs.mkdirSync("shots", { recursive: true }); fs.writeFileSync("shots/switches.txt", out.join("\n") + "\n");
