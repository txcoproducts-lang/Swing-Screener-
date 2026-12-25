// Every switch on every page should change what you see (user, Dec 25 2026: "All stocks" and SPY showed the same thing
// on the Market breadth tab). For each group of toggle buttons (sibling buttons where one is marked "on") and each
// drop-down, this clicks every option and compares what its tab shows (text, charts, drawings). Options that leave the
// tab exactly the same are listed as "NO CHANGE" in shots/switches.txt.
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
  // tag every switch: a group of 2+ sibling buttons with one "on", or a <select>
  const groups = await p.evaluate(() => {
    const gs = [];
    const seen = new Set();
    for (const bt of document.querySelectorAll("button")) {
      const par = bt.parentElement;
      if (!par || seen.has(par) || par.closest("nav.tabs") || par.closest("#nwc")) continue;
      const bs = [...par.children].filter(c => c.tagName === "BUTTON");
      if (bs.length < 2 || !bs.some(x => /\b(on|active|sel)\b/.test(x.className) || x.getAttribute("aria-pressed") === "true")) continue;
      seen.add(par);
      const id = "sw" + gs.length; par.dataset.swid = id;
      const tab = par.closest("section.tab");
      gs.push({ id, kind: "buttons", n: bs.length, labels: bs.map(x => x.innerText.trim().slice(0, 24)), tab: tab ? tab.id : "",
                label: par.getAttribute("aria-label") || ((par.closest("section, div") || par).querySelector("h2, h3")?.innerText.trim().slice(0, 40) || "") });
    }
    for (const s of document.querySelectorAll("select")) {
      if (s.options.length < 2) continue;
      const id = "sw" + gs.length; s.dataset.swid = id;
      const tab = s.closest("section.tab");
      gs.push({ id, kind: "select", n: Math.min(s.options.length, 8), labels: [...s.options].slice(0, 8).map(o => o.text.trim().slice(0, 24)),
                tab: tab ? tab.id : "", label: s.getAttribute("aria-label") || s.name || s.id || "" });
    }
    return gs.slice(0, 80);
  });
  log(`${path || "/"}: ${groups.length} switches`);
  const snap = id => p.evaluate(id => {
    const el = document.querySelector(`[data-swid="${id}"]`);
    const root = (el && (el.closest("section.tab") || el.closest("section"))) || document.body;
    let s = root.innerText;
    for (const c of root.querySelectorAll("canvas")) { try { s += c.toDataURL().length + ":" + c.toDataURL().slice(-200); } catch (e) {} }
    for (const v of root.querySelectorAll("svg")) s += v.innerHTML.length;
    let h = 0; for (let i = 0; i < s.length; i++) h = (h * 31 + s.charCodeAt(i)) | 0;
    return h;
  }, id);
  for (const g of groups) {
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
      const seen = new Map();
      for (let i = 0; i < g.n; i++) {
        if (g.kind === "buttons") await p.evaluate(([id, i]) => [...document.querySelector(`[data-swid="${id}"]`).children].filter(c => c.tagName === "BUTTON")[i].click(), [g.id, i]);
        else await p.evaluate(([id, i]) => { const s = document.querySelector(`[data-swid="${id}"]`); s.selectedIndex = i; s.dispatchEvent(new Event("input", { bubbles: true })); s.dispatchEvent(new Event("change", { bubbles: true })); }, [g.id, i]);
        await p.waitForTimeout(500);
        const h = await snap(g.id);
        if (!seen.has(h)) seen.set(h, []);
        seen.get(h).push(g.labels[i]);
      }
      const same = [...seen.values()].filter(v => v.length > 1);
      const where = `${path || "/"} ${g.tab || "(no tab)"} ${g.kind} "${g.label}" [${g.labels.join(" | ")}]`;
      if (same.length) { bad++; log(`NO CHANGE  ${where}: ${same.map(v => v.join(" = ")).join("; ")} show the same thing`); }
      else log(`ok         ${where}`);
    } catch (e) { log(`ERROR      ${path || "/"} ${g.tab} "${g.label}": ${e.message.split("\n")[0]}`); }
  }
  await p.close();
}
await b.close();
log(`${bad} switch${bad === 1 ? "" : "es"} with options that change nothing`);
fs.mkdirSync("shots", { recursive: true }); fs.writeFileSync("shots/switches.txt", out.join("\n") + "\n");
