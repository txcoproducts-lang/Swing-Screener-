// Deep audit of the live site: every ticker's chart data, table numbers vs raw data, and every control.
import { chromium } from "playwright";
import fs from "node:fs";
const URL = process.env.PAGE_URL + "?t=" + Date.now();
const out = []; const log = s => { console.log(s); out.push(s); };
const b = await chromium.launch();
const p = await b.newPage({ viewport: { width: 1400, height: 900 } });
const errs = []; p.on("pageerror", e => errs.push(e.message));
await p.goto(URL, { waitUntil: "networkidle" }); await p.waitForTimeout(1000);
// the page shows one tab at a time: bring up the tab an element is in before clicking it
{ const click0 = p.click.bind(p);
  p.click = async (sel, o) => { await p.evaluate(s => { const e = document.querySelector(s); if (e && window.showTabFor) window.showTabFor(e); }, sel).catch(() => {}); return click0(sel, o); }; }

// ---- 1. data files for every clickable ticker
const res = await p.evaluate(async () => {
  const tks = [...new Set([...document.querySelectorAll(".tk")].map(e => e.dataset.tk))];
  const H = [...document.querySelectorAll("#t thead th")].map(h => h.textContent), CI = H.indexOf("Contract"), RI = H.indexOf("RSI"), CC = H.indexOf("CCI"), X = k => H.indexOf(k);
  const rows = Object.fromEntries([...document.querySelectorAll("#t tbody tr")].map(r => {
    const v = [...r.cells].map(c => c.dataset.v);
    return [v[0], { close: +v[X("Close")], open: +v[X("Open")], d1: +v[X("1D %")], d5: +v[X("5D %")], m1: +v[X("1M %")], bt: X("10y rules vs hold") < 0 ? "" : v[X("10y rules vs hold")], rsi: RI < 0 ? NaN : +v[RI], cci: CC < 0 ? NaN : +v[CC],
                    contract: (CI < 0 ? "" : r.cells[CI]?.textContent) || "" }];
  }));
  // RSI (14, Wilder) and CCI (20) recomputed from the chart data, as screener.py computes them
  const rsi14 = c => { let up = null, dn = null; const a = 1 / 14;
    for (let i = 1; i < c.length; i++) { const d = c[i] - c[i - 1], u = Math.max(d, 0), w = Math.max(-d, 0);
      if (up === null) { up = u; dn = w; } else { up = (1 - a) * up + a * u; dn = (1 - a) * dn + a * w; } }
    return dn ? 100 - 100 / (1 + up / dn) : NaN; };
  const cci20 = (h, l, c) => { const n = c.length, tp = []; for (let i = n - 20; i < n; i++) tp.push((h[i] + l[i] + c[i]) / 3);
    const m = tp.reduce((a, b) => a + b) / 20, md = tp.reduce((a, b) => a + Math.abs(b - m), 0) / 20; return (tp[19] - m) / (0.015 * md); };
  const issues = [], stats = { tickers: tks.length, missingFile: [], missingTf: {}, numMismatch: [], oscMismatch: [], oscChecked: 0 };
  for (const tk of tks) {
    let D; try { const r = await fetch("data/" + encodeURIComponent(tk) + ".json"); if (!r.ok) throw r.status; D = await r.json(); }
    catch (e) { stats.missingFile.push(tk); continue; }
    for (const tf of ["4H", "D", "W", "M"]) {
      const s = D[tf]; if (!s) { (stats.missingTf[tf] ||= []).push(tk); continue; }
      const n = s.t.length;
      for (const k of ["o", "h", "l", "c", "v", "e10", "e20", "e50", "m150", "tr"]) if (s[k].length !== n) issues.push(`${tk} ${tf} ${k} length ${s[k].length}!=${n}`);
      for (let i = 0; i < n; i++) {
        if (i && !(s.t[i] > s.t[i - 1])) { issues.push(`${tk} ${tf} time not increasing at ${s.t[i - 1]} -> ${s.t[i]}`); break; }
        if ([s.o[i], s.h[i], s.l[i], s.c[i]].some(x => x == null)) { issues.push(`${tk} ${tf} null OHLC at ${s.t[i]}`); break; }
        if (s.h[i] + 0.011 < Math.max(s.o[i], s.c[i]) || s.l[i] - 0.011 > Math.min(s.o[i], s.c[i])) { issues.push(`${tk} ${tf} bad high/low at ${s.t[i]}`); break; }
      }
      // trend state recomputed from the published lines
      for (let i = 0; i < n; i++) {
        if (s.m150[i] == null) continue;
        const up = s.e10[i] > s.e20[i] && s.c[i] > s.e50[i] && s.c[i] > s.m150[i];
        const dn = s.e10[i] < s.e20[i] && s.c[i] < s.e50[i] && s.c[i] < s.m150[i];
        const want = up ? 1 : dn ? -1 : 0;
        if (want !== s.tr[i] && ![s.e10[i] - s.e20[i], s.c[i] - s.e50[i], s.c[i] - s.m150[i]].some(x => Math.abs(x) < 0.02)) { issues.push(`${tk} ${tf} trend ${s.tr[i]} != ${want} at ${s.t[i]}`); break; }
      }
      // order blocks [start, end, top, bottom, side, fresh]: inside the window, and each box ends where price first came back
      const at = new Map(s.t.map((t, i) => [t, i]));
      for (const z of s.ob || []) {
        const a = at.get(z[0]), e = at.get(z[1]), back = i => z[4] > 0 ? s.l[i] <= z[2] + 0.011 : s.h[i] >= z[3] - 0.011,
          clearlyIn = i => z[4] > 0 ? s.l[i] < z[2] - 0.011 : s.h[i] > z[3] + 0.011;   // published prices are rounded to cents
        if (a == null || e == null || e < a || !(z[2] >= z[3]) || Math.abs(z[4]) !== 1) { issues.push(`${tk} ${tf} bad order block ${JSON.stringify(z)}`); break; }
        if (z[5] ? e !== n - 1 : !back(e)) { issues.push(`${tk} ${tf} order block ends wrong ${JSON.stringify(z)}`); break; }
        let early = -1; for (let i = a + 6; i < e; i++) if (clearlyIn(i)) { early = i; break; }
        if (early >= 0) { issues.push(`${tk} ${tf} order block touched at ${s.t[early]} before its end ${JSON.stringify(z)}`); break; }
        stats.ob = (stats.ob || 0) + 1; if (z[5]) stats.obFresh = (stats.obFresh || 0) + 1;
      }
      if (tf === "D") (stats.dailyBars ||= []).push(n);
    }
    const r = rows[tk], s = D.D;
    if (D.bt) {      // the 10-year backtest: its trades rebuild its return, and the table cell matches it
      const b = D.bt; stats.bt = (stats.bt || 0) + 1; (stats.btYears ||= []).push(b.years);
      const eq = b.trades.reduce((m, t) => m * t[3] / t[2], 1), bad = [];
      if (Math.abs(eq / (1 + b.rules / 100) - 1) > 0.005)     // trade prices are rounded to the cent bad.push(`rules ${b.rules}% vs trades ${((eq - 1) * 100).toFixed(1)}%`);
      if (b.trades.length !== b.n) bad.push(`${b.n} trades vs ${b.trades.length} listed`);
      if (b.trades.some((t, i) => t[0] > t[1] || i && t[0] < b.trades[i - 1][1] || t[0] < b.start)) bad.push("trades overlap or out of order");
      const i0 = s ? s.t.indexOf(b.start) : -1;      // holding: from the start close, when it is in the daily chart's 5 years
      if (i0 >= 0 && Math.abs((s.c[s.c.length - 1] / s.c[i0] - 1) * 100 - b.hold) > 0.5) bad.push(`hold ${b.hold}% vs chart ${((s.c[s.c.length - 1] / s.c[i0] - 1) * 100).toFixed(1)}%`);
      if (r && r.bt !== "" && Math.abs(+r.bt - (b.rules - b.hold)) > 0.15) bad.push(`table ${r.bt} vs ${(b.rules - b.hold).toFixed(1)} pts`);
      if (r && r.bt === "") bad.push("table cell empty");
      bad.forEach(x => issues.push(`${tk} backtest: ${x}`));
      if (b.rules > b.hold) stats.btBeat = (stats.btBeat || 0) + 1;
      const A = stats.btAgg ||= { inmkt: [], n: [], win: [], ret: [], why: {}, show: [] };
      A.inmkt.push(b.inmkt); A.n.push(b.n); if (b.win != null) A.win.push(b.win);
      b.trades.forEach(t => { A.ret.push((t[3] / t[2] - 1) * 100); A.why[t[4]] = (A.why[t[4]] || 0) + 1; });
      if (["SPY", "NVDA", "AAPL", "MSFT", "EMR", "XLK"].includes(tk)) A.show.push(`${tk} rules ${b.rules}% hold ${b.hold}% spy ${b.spy}% n ${b.n} win ${b.win}% in ${b.inmkt}%`);
    } else if (rows[tk]) (stats.btMissing ||= []).push(tk);
    if (r && s) {
      const n = s.c.length, pc = (a, b) => (a / b - 1) * 100;
      const chk = { close: [r.close, s.c[n - 1]], open: [r.open, s.o[n - 1]], d1: [r.d1, pc(s.c[n - 1], s.c[n - 2])], d5: [r.d5, pc(s.c[n - 1], s.c[n - 6])], m1: [r.m1, pc(s.c[n - 1], s.c[n - 22])] };
      for (const [k, [a, b2]] of Object.entries(chk)) { const tol = k === "close" || k === "open" ? 0.02 : 0.15; if (Math.abs(a - b2) > tol) stats.numMismatch.push(`${tk} ${k}: table ${a.toFixed(2)} vs data ${b2.toFixed(2)}`); }
      if (!isNaN(r.rsi) && !isNaN(r.cci) && n > 300) {
        const R = rsi14(s.c), C = cci20(s.h, s.l, s.c); stats.oscChecked++;
        if (Math.abs(R - r.rsi) > 1) stats.oscMismatch.push(`${tk} RSI: table ${r.rsi.toFixed(1)} vs data ${R.toFixed(1)}`);
        if (Math.abs(C - r.cci) > 5) stats.oscMismatch.push(`${tk} CCI: table ${r.cci.toFixed(0)} vs data ${C.toFixed(0)}`);
      }
    }
  }
  stats.withContract = Object.values(rows).filter(r => r.contract.trim()).length;
  stats.lastDates = Object.fromEntries(["D", "4H", "W", "M"].map(k => [k, null]));
  return { issues, stats };
});
log(`tickers with charts: ${res.stats.tickers}`);
log(`order block boxes: ${res.stats.ob || 0} (${res.stats.obFresh || 0} untouched)`);
{ const d = (res.stats.dailyBars || []).sort((a, b) => a - b); log(`daily bars per ticker: min ${d[0]}, median ${d[d.length >> 1]}, max ${d[d.length - 1]} (5 years is about 1,260)`); }
log(`missing data files: ${res.stats.missingFile.join(", ") || "none"}`);
for (const [tf, l] of Object.entries(res.stats.missingTf)) log(`missing ${tf}: ${l.length} (${l.slice(0, 15).join(", ")})`);
log(`data issues: ${res.issues.length}`); res.issues.slice(0, 40).forEach(i => log("  " + i));
log(`table vs data mismatches: ${res.stats.numMismatch.length}`); res.stats.numMismatch.slice(0, 40).forEach(i => log("  " + i));
log(`RSI / CCI vs data: ${res.stats.oscChecked} stocks checked, ${res.stats.oscMismatch.length} off`); res.stats.oscMismatch.slice(0, 20).forEach(i => log("  " + i));
log(`rows with an options contract: ${res.stats.withContract}`);
{ const y = (res.stats.btYears || []).sort((a, b) => a - b);
  log(`10-year backtests: ${res.stats.bt || 0} (years covered: min ${y[0]}, median ${y[y.length >> 1]}); rules beat holding on ${res.stats.btBeat || 0}; ` +
      `table stocks without one: ${(res.stats.btMissing || []).join(", ") || "none"}`);
  const A = res.stats.btAgg, med = a => a.slice().sort((x, z) => x - z)[a.length >> 1];
  if (A) { log(`  medians: in the market ${med(A.inmkt)}% of days, ${med(A.n)} trades, ${med(A.win)}% winners; ${A.ret.length} trades, average ${(A.ret.reduce((x, z) => x + z, 0) / A.ret.length).toFixed(2)}%, median ${med(A.ret).toFixed(2)}%; ended by ${JSON.stringify(A.why)}`);
           A.show.forEach(x => log("  " + x)); } }

// ---- 1b. top picks lists against the chart data
const pk = await p.evaluate(async () => {
  const out = { issues: [], counts: {}, calls: {}, misses: {}, none: {} };
  // the header's meta line now reads "Data as of Thu Dec 24, 2026", so take the ISO day from the page title ("Swing Screener 2026-12-24")
  const asof = (document.title.match(/(\d{4}-\d{2}-\d{2})/) || document.querySelector(".meta").textContent.match(/as of (\d{4}-\d{2}-\d{2})/) || [])[1];
  if (!asof) out.issues.push("could not read the page's data day from the title");
  const v = (r, i) => r.cells[i].dataset.v;
  for (const id of ["pk-nu", "pk-bo", "pk-ai"]) {
    const rows = [...document.querySelectorAll(`#${id} tbody tr`)];
    out.counts[id] = rows.length;
    const head = [...document.querySelectorAll(`#${id} thead th`)].map(t => t.textContent), ci = h => head.indexOf(h);
    const [vo, v5, cc, dl, pm, oi, ea] = ["Volume", "5-day volume", "Call 15-30d", "Δ", "Premium", "OI", "Earnings"].map(ci);
    if (rows.length && [vo, v5, cc, dl, pm, oi].some(i => i < 0)) out.issues.push(`${id}: missing a volume or call column (${head.join(", ")})`);
    const secs = {};
    for (const r of rows) {
      const tk = v(r, 0); let D;
      try { const x = await fetch("data/" + encodeURIComponent(tk) + ".json"); if (!x.ok) throw x.status; D = await x.json(); }
      catch (e) { out.issues.push(`${id} ${tk}: no chart data`); continue; }
      const s = D.D, n = s.c.length, last = s.c[n - 1];
      const near = i => [s.e10[i] - s.e20[i], s.c[i] - s.e50[i], s.c[i] - s.m150[i]].some(x => Math.abs(x) < 0.05);
      // volume (shares) against the chart data, and the call against the rules: 15-30 days, delta 0.50-0.80, OI over 500;
      // a grey call (class miss) is the closest one when none fits, with each rule it misses in red
      if (vo >= 0 && v5 >= 0) {
        const off = (a, b) => a === "" || Math.abs(+a - b) > 0.02 * Math.max(1, b);
        const vol1 = s.v[n - 1], vol5 = s.v.slice(n - 5).reduce((a, b) => a + b, 0);
        if (off(v(r, vo), vol1)) out.issues.push(`${id} ${tk}: volume ${v(r, vo)} vs data ${vol1}`);
        if (off(v(r, v5), vol5)) out.issues.push(`${id} ${tk}: 5-day volume ${v(r, v5)} vs data ${vol5}`);
      }
      if (cc >= 0 && dl >= 0 && pm >= 0 && oi >= 0) {
        const exp = v(r, cc);
        if (exp) {
          const miss = !!r.cells[cc].querySelector(".miss");
          (miss ? out.misses : out.calls)[id] = ((miss ? out.misses : out.calls)[id] || 0) + 1;
          const days = +(r.cells[cc].querySelector(".dte")?.textContent.match(/\d+/) || [NaN])[0];
          const k = +((r.cells[cc].querySelector("span")?.textContent || "").match(/\$([\d.]+)/) || [])[1], d = +v(r, dl), o = v(r, oi);
          const daysOk = days >= 15 && days <= 30, oiOk = o === "" || +o > 500;
          if (!miss && !daysOk) out.issues.push(`${id} ${tk}: call ${days} days out`);
          if (!miss && !oiOk) out.issues.push(`${id} ${tk}: call open interest ${o}`);
          if (miss && daysOk && oiOk) out.issues.push(`${id} ${tk}: grey call ${days} days, OI ${o} fits the rules`);
          if (miss && (!!r.cells[cc].querySelector(".dte .warn") !== !daysOk || !!r.cells[oi].querySelector(".warn") !== !oiOk))
            out.issues.push(`${id} ${tk}: grey call red marks wrong (${days} days, OI ${o})`);
          if (!(exp > asof)) out.issues.push(`${id} ${tk}: call expires ${exp}, list is as of ${asof}`);
          if (!(d >= 0.5 && d <= 0.8)) out.issues.push(`${id} ${tk}: call delta ${d}`);
          if (!(+v(r, pm) > 0)) out.issues.push(`${id} ${tk}: premium ${v(r, pm)}`);
          if (!(k > 0.5 * last && k < 1.15 * last)) out.issues.push(`${id} ${tk}: strike ${k} vs close ${last}`);
          if (ea >= 0 && v(r, ea) !== "") {
            const toExp = (Date.parse(exp) - Date.parse(asof)) / 864e5, toE = +v(r, ea), flag = !!r.cells[cc].querySelector(".ef");
            if (flag !== (toE <= toExp)) out.issues.push(`${id} ${tk}: earnings flag ${flag} (earnings in ${toE} days, expiry in ${toExp})`);
          }
        } else out.none[id] = [...(out.none[id] || []), `${tk} (${r.cells[cc].textContent}: ${r.cells[cc].querySelector("[title]")?.title || ""})`];
      }
      if (id === "pk-nu") {
        if (Math.abs(+v(r, 1) - last) > 0.02) out.issues.push(`${id} ${tk}: close ${v(r, 1)} vs data ${last}`);
        if (!(s.tr[n - 1] === 1 && s.tr[n - 2] !== 1) && !near(n - 1) && !near(n - 2)) out.issues.push(`${id} ${tk}: not a new uptrend in the data (${s.tr[n - 2]} -> ${s.tr[n - 1]})`);
      } else if (id === "pk-bo") {
        const lvl = +v(r, 2), below = +v(r, 3), base = +v(r, 4), hi = Math.max(...s.h.slice(n - 50));
        if (Math.abs(+v(r, 1) - last) > 0.02) out.issues.push(`${id} ${tk}: close ${v(r, 1)} vs data ${last}`);
        if (Math.abs(lvl - hi) > 0.02) out.issues.push(`${id} ${tk}: breakout level ${lvl} vs 50-day high ${hi}`);
        if (Math.abs(below - (last / lvl - 1) * 100) > 0.15 || below < -5.05 || below > 0) out.issues.push(`${id} ${tk}: "below it" ${below}`);
        if (!(base >= 5)) out.issues.push(`${id} ${tk}: base ${base} days`);
        if (s.tr[n - 1] !== 1 && !near(n - 1)) out.issues.push(`${id} ${tk}: not in an uptrend`);
      } else {
        const sec = r.querySelector(".sec").textContent; secs[sec] = (secs[sec] || 0) + 1;
        if (v(r, 4) !== "" && Math.abs(+v(r, 4) - last) > 0.02) out.issues.push(`${id} ${tk}: now ${v(r, 4)} vs data ${last}`);
        if (v(r, 2) === asof && Math.abs(+v(r, 3) - last) > 0.02) out.issues.push(`${id} ${tk}: picked today at ${v(r, 3)} but closed ${last}`);
        if (v(r, 2) > asof) out.issues.push(`${id} ${tk}: picked in the future (${v(r, 2)})`);
      }
    }
    if (id === "pk-ai") {
      if (rows.length > 10) out.issues.push(`AI picks: ${rows.length} rows (max 10)`);
      for (const [k, c] of Object.entries(secs)) if (k && c > 3) out.issues.push(`AI picks: ${c} in ${k} (max 3)`);
      const ranks = rows.map(r => +v(r, 1)).filter(x => x);
      if (ranks.some(x => x > 20)) out.issues.push(`AI picks: a rank above 20 (${ranks.join(",")})`);
    }
  }
  return out;
});
log(`top picks: ${pk.counts["pk-nu"] || 0} new uptrends, ${pk.counts["pk-bo"] || 0} breakout watch, ${pk.counts["pk-ai"] || 0} AI picks; issues: ${pk.issues.length}`);
pk.issues.slice(0, 40).forEach(i => log("  " + i));
for (const id of ["pk-nu", "pk-bo", "pk-ai"]) {
  const no = pk.none[id] || [];
  log(`${id} calls that fit: ${pk.calls[id] || 0} of ${pk.counts[id] || 0}, closest shown in grey: ${pk.misses[id] || 0}` +
      (no.length ? `; none for ${no.slice(0, 12).join(", ")}` : ""));
}
for (const k of ["nu", "bo", "ai"]) {
  await p.click(`.bar.pk button[data-pk="${k}"]`);
  const shown = await p.$$eval(".pkl", d => d.filter(x => !x.hidden).map(x => x.dataset.pk).join(","));
  if (shown !== k) log(`top picks tab ${k}: shows "${shown}"`);
}
await p.click('.bar.pk button[data-pk="nu"]');

// ---- 2. controls
const vis = () => p.$$eval("#t tbody tr", r => r.filter(x => x.style.display !== "none").length);
for (const f of ["setups", "Super", "Regular", "Momentum", "Pullback", "Overbought", "all"]) {
  if (!await p.$(`.bar:not(.tf):not(.iv):not(.pk) button[data-f="${f}"]`)) { log(`filter ${f}: no button`); continue; }
  await p.click(`.bar:not(.tf):not(.iv):not(.pk) button[data-f="${f}"]`);
  const n = await vis(); const bad = await p.$$eval("#t tbody tr", (r, f) => r.filter(x => x.style.display !== "none" && !(f === "all" || (f === "setups" ? ["Momentum", "Pullback"].includes(x.dataset.setup) : f === "Super" || f === "Regular" ? ["Momentum", "Pullback"].includes(x.dataset.setup) && x.dataset.tier === f : x.dataset.setup === f))).length, f);
  log(`filter ${f}: ${n} rows, ${bad} wrong`);
}
await p.click(`.bar:not(.tf):not(.iv):not(.pk) button[data-f="setups"]`);

// ---- the user's overbought rule (RSI / CCI dropped 2026-10-15, breadth only): OB / OS tags match the numbers, every Overbought
// row says why (sector breadth), nothing on New uptrends or Breakout watch is marked Overbought, and nothing at all while the market is over 75
const obr = await p.evaluate(() => {
  const out = [], H = [...document.querySelectorAll("#t thead th")].map(h => h.textContent), RI = H.indexOf("RSI"), CC = H.indexOf("CCI");
  if (RI < 0 || CC < 0) return { out: ["no RSI or CCI column"], n: {} };
  const n = { setups: 0, ob: 0, os: 0 }, label = {};
  const tag = (cell, v, hi, lo) => (cell.querySelector(".obt") ? "OB" : cell.querySelector(".ost") ? "OS" : "") === (v > hi ? "OB" : v < lo ? "OS" : "");
  for (const r of document.querySelectorAll("#t tbody tr")) {
    const st = r.dataset.setup, rs = +r.cells[RI].dataset.v, cc = +r.cells[CC].dataset.v, tk = r.cells[0].dataset.v;
    label[tk] = st;
    if (!tag(r.cells[RI], rs, 70, 30)) out.push(`${tk}: RSI ${rs.toFixed(1)} has the wrong tag`);
    if (!tag(r.cells[CC], cc, 100, -100)) out.push(`${tk}: CCI ${cc.toFixed(0)} has the wrong tag`);
    if (rs < 30 || cc < -100) n.os++;
    if (st === "Momentum" || st === "Pullback") n.setups++;
    if (st === "Overbought") {
      n.ob++; const why = r.cells[1].querySelector(".sec")?.textContent || "";
      if (!why) out.push(`${tk}: Overbought with no reason`);
      else if (!/breadth/.test(why)) out.push(`${tk}: Overbought (${why}), but only breadth counts now`);
    }
  }
  for (const id of ["pk-nu", "pk-bo"]) for (const r of document.querySelectorAll(`#${id} tbody tr`)) {
    const tk = r.cells[0].dataset.v; if (label[tk] === "Overbought") out.push(`${id} ${tk}: listed, but Overbought in the stock table`); }
  const spx = typeof HM !== "undefined" && HM ? HM.rows.find(R => R.n === "S&P 500") : null, mk = spx ? spx.r[spx.r.length - 1] : null;
  if (mk != null && mk > 75 && (n.setups || document.querySelectorAll("#pk-nu tbody tr, #pk-bo tbody tr").length))
    out.push(`market breadth ${mk} is over 75, but there are setups or Top picks`);
  return { out, n, mk };
});
log(`overbought rule: ${obr.n.setups} setups, ${obr.n.ob} marked Overbought, ${obr.n.os} oversold, market breadth ${obr.mk}; problems: ${obr.out.length || "none"}`);
obr.out.slice(0, 30).forEach(i => log("  " + i));
const secs = await p.$$eval("#s tbody tr", r => r.map(x => x.dataset.sector));
for (const s of secs) {
  await p.evaluate(s => document.querySelector(`#s tbody tr[data-sector="${s}"]`).click(), s);
  const wrong = await p.$$eval("#t tbody tr", (r, s) => r.filter(x => x.style.display !== "none" && x.dataset.sector !== s).length, s);
  const n = await vis(); if (wrong) log(`sector ${s}: ${wrong} rows from other sectors`); else log(`sector ${s}: ${n} rows ok`);
  await p.evaluate(s => document.querySelector(`#s tbody tr[data-sector="${s}"]`).click(), s);
}
const cols = await p.$$eval("#t thead th", t => t.length);
let sortBad = 0;
for (let i = 2; i <= 13; i++) {
  await p.click(`#t thead th:nth-child(${i})`);
  const v = await p.$$eval(`#t tbody tr td:nth-child(${i})`, c => c.map(x => parseFloat(x.dataset.v)).filter(x => !isNaN(x)));
  if (v.some((x, j) => j && x < v[j - 1])) { sortBad++; log(`sort col ${i} not ascending`); }
}
log(`sorted ${cols} columns checked 2-13, ${sortBad} bad`);
for (const tf of ["D", "W", "M"]) await p.click(`.bar.tf button[data-tf="${tf}"]`);

// ---- breadth view: the heatmap, the Sector breadth table, the S&P 500 card and the chart strips agree on tonight's numbers,
// and each says overbought (OB) over the user's 75 line, with no upswing then, and oversold (OS) under 30
await p.click('.bar.tf button[data-tf="D"]'); await p.waitForTimeout(300);
const bw = await p.evaluate(() => {
  if (typeof HM === "undefined" || !HM) return null;
  const pct = s => { const m = /(\d+)%/.exec(s || ""); return m ? +m[1] : null; };
  const out = [], last = {};
  const OB = typeof OBL === "undefined" ? 75 : OBL, OS = typeof OSL === "undefined" ? 30 : OSL;
  const zoneOk = (where, v, txt, ob = /\bOB\b|overbought/, os = /\bOS\b|oversold/) => {
    if (ob.test(txt) !== (v > OB)) out.push(`${where}: ${v}% but "${txt}" (overbought over ${OB})`);
    if (os.test(txt) !== (v < OS)) out.push(`${where}: ${v}% but "${txt}" (oversold under ${OS})`);
    if (v > OB && /▲|upswing/.test(txt)) out.push(`${where}: an upswing over the ${OB} line ("${txt}")`); };
  HM.rows.forEach((R, i) => { const v = R.r[R.r.length - 1]; last[R.n] = v;
    const txt = document.querySelectorAll("#hm .hmv")[i].textContent, shown = pct(txt);
    if (v == null || Math.round(v) !== shown) out.push(`heatmap ${R.n}: ${v} vs shown ${shown}`);
    if (v != null) zoneOk(`heatmap ${R.n}`, v, txt);
    const cells = document.querySelectorAll("#hm .hmc")[i].children;
    R.r.forEach((x, d) => { if (x == null) return; const c = cells[d].classList;
      if (c.contains("o") !== (x > OB) || c.contains("u") !== (x < OS)) out.push(`heatmap ${R.n} ${HM.t[d]}: ${x}% marked "${c}"`); }); });
  const head = [...document.querySelectorAll("#s thead th")].map(h => h.textContent), k = head.findIndex(h => h.startsWith("Rising"));
  document.querySelectorAll("#s tbody tr").forEach(tr => { const n = tr.dataset.sector; if (k < 0 || !(n in last)) return;
    const shown = pct(tr.cells[k].textContent); if (Math.round(last[n]) !== shown) out.push(`table ${n}: ${shown} vs heatmap ${last[n]}`);
    zoneOk(`table ${n}`, last[n], tr.cells[k].textContent); });
  const card = [...document.querySelectorAll(".card")].find(c => c.textContent.includes("stocks rising"));
  if (!card) out.push("no S&P 500 rising card");
  else {
    if (Math.round(last["S&P 500"]) !== pct(card.querySelector(".val").textContent)) out.push(`card ${card.querySelector(".val").textContent} vs heatmap ${last["S&P 500"]}`);
    zoneOk("S&P 500 card", last["S&P 500"], card.querySelector(".sub").textContent);
  }
  document.querySelectorAll(".ch").forEach(ch => { const n = ch.dataset.sector, bl = ch.querySelector(".bl"); if (!bl || !(n in last)) return;
    if (pct(bl.textContent) !== Math.round(last[n])) out.push(`strip ${n}: "${bl.textContent}" vs heatmap ${last[n]}`);
    zoneOk(`strip ${n}`, last[n], bl.textContent); });
  return { rows: HM.rows.length, days: HM.t.length, strips: document.querySelectorAll(".ch .bv canvas").length, out };
});
if (!bw) log("breadth view: not on the page");
else log(`breadth view: ${bw.rows} heatmap rows x ${bw.days} days, ${bw.strips} strip canvases, problems: ${bw.out.length ? bw.out.join("; ") : "none"}`);

// ---- breadth line: each group's legend shows its last day, which matches the heatmap; the above / below states follow
// the numbers (a tie keeps the day before's); tapping a heatmap row switches the line to that group
const bln = await p.evaluate(async () => {
  if (typeof BL === "undefined" || !BL) return null;
  const sel = document.getElementById("blg"), lg = document.getElementById("blk"), out = [], N = BL.t.length, i = N - 1;
  const wait = () => new Promise(r => setTimeout(r, 80)), nums = s => [...s.matchAll(/(\d+(?:\.\d)?)%/g)].map(m => +m[1]);
  const hm = {}; (typeof HM !== "undefined" && HM ? HM.rows : []).forEach(R => { hm[R.n] = R; });
  if (sel.options.length !== BL.g.length) out.push(`${sel.options.length} choices for ${BL.g.length} groups`);
  for (let j = 0; j < BL.g.length; j++) {
    const G = BL.g[j]; sel.value = String(j); sel.dispatchEvent(new Event("change")); await wait();
    const [r, a5, a10] = nums(lg.textContent);
    if (r !== G.r[i] || a5 !== G.a5[i] || a10 !== G.a10[i]) out.push(`${G.s}: legend "${lg.textContent}" vs ${G.r[i]} / ${G.a5[i]} / ${G.a10[i]}`);
    if (lg.textContent.includes("above its 5-day") !== (G.u5[i] === "1") || lg.textContent.includes("above its 10-day") !== (G.u10[i] === "1"))
      out.push(`${G.s}: legend says "${lg.textContent}" but the states are ${G.u5[i]} / ${G.u10[i]}`);
    const OB = typeof OBL === "undefined" ? 75 : OBL, OS = typeof OSL === "undefined" ? 30 : OSL;
    if (/overbought/.test(lg.textContent) !== (G.r[i] > OB) || /oversold/.test(lg.textContent) !== (G.r[i] < OS))
      out.push(`${G.s}: legend says "${lg.textContent}" for ${G.r[i]}% (lines ${OB} / ${OS})`);
    if (G.r[i] > OB && lg.querySelector(".li.up")) out.push(`${G.s}: a green upswing over the ${OB} line`);
    const R = hm[G.n], k = R ? R.r.length - 1 : -1;
    if (!R) out.push(`${G.s}: no heatmap row`);
    else {
      if (Math.abs(R.r[k] - G.r[i]) > 0.051 || Math.abs(R.a[k] - G.a10[i]) > 0.051) out.push(`${G.s}: line ${G.r[i]} / ${G.a10[i]} vs heatmap ${R.r[k]} / ${R.a[k]}`);
      if (R.s[k] !== +G.u10[i]) out.push(`${G.s}: 10-day state ${G.u10[i]} vs heatmap ${R.s[k]}`);
    }
    for (const [u, a, lbl] of [[G.u5, G.a5, "5-day"], [G.u10, G.a10, "10-day"]])
      for (let d = 1; d < N; d++) {
        if (G.r[d] == null || a[d] == null) continue;
        const want = G.r[d] > a[d] ? "1" : G.r[d] < a[d] ? "0" : u[d - 1];
        if (u[d] !== want) { out.push(`${G.s} ${BL.t[d]}: ${lbl} state ${u[d]} for ${G.r[d]} vs ${a[d]}`); break; }
      }
  }
  const row = document.querySelectorAll("#hm .hml")[1];
  if (row) { row.click(); await wait(); const want = BL.g.find(G => G.n === HM.rows[1].n);
    if (!want || sel.options[sel.selectedIndex].text !== want.s) out.push(`tapping the "${row.textContent}" row shows ${sel.options[sel.selectedIndex].text}`); }
  sel.value = "0"; sel.dispatchEvent(new Event("change")); await wait();
  return { groups: BL.g.length, days: N, from: BL.t[0], canvases: document.querySelectorAll("#bln canvas").length, out };
});
if (!bln) log("breadth line: not on the page");
else log(`breadth line: ${bln.groups} groups x ${bln.days} days from ${bln.from}, ${bln.canvases} canvases, problems: ${bln.out.length ? bln.out.join("; ") : "none"}`);

// ---- Plan M list: the summary's counts match the table, and "Plan M is on / off" in the Market box opens it
const pm = await p.evaluate(async () => {
  const d = document.getElementById("ovm"); if (!d) return null;
  const txt = d.querySelector("summary").textContent, m = /Plan M stocks:\s*(\d+|none)/.exec(txt), nm = /(\d+) new/.exec(txt);
  const was = d.open; d.open = false; document.querySelector("a.ovl").click(); await new Promise(r => setTimeout(r, 100));
  const res = { rows: document.querySelectorAll("#ov-m tbody tr").length, shown: m ? (m[1] === "none" ? 0 : +m[1]) : -1,
    news: document.querySelectorAll("#ov-m .new").length, newShown: nm ? +nm[1] : 0, opens: d.open, dropped: document.querySelectorAll(".ovd li").length };
  d.open = was; return res;
});
if (!pm) log("Plan M list: not on the page");
else log(`Plan M list: ${pm.rows} stocks (summary says ${pm.shown}), ${pm.news} new (summary says ${pm.newShown}), ${pm.dropped} dropped, `
  + `the Market box link opens it: ${pm.opens}` + (pm.rows !== pm.shown || pm.news !== pm.newShown || !pm.opens ? " -- PROBLEM" : ""));

// ---- 3. open every ticker's Trend chart on every timeframe
// with every US stock in the scan (2026-12-03) there are 1,300+ tickers: open the first 150 on the page (the lists and the
// top of the table) plus every 10th of the rest, so the audit stays near its old length
const allTks = await p.$$eval(".tk", e => [...new Set(e.map(x => x.dataset.tk))]);
const tks = allTks.filter((t, i) => i < 150 || i % 10 === 0);
log(`tickers on the page: ${allTks.length}; opening ${tks.length} of them`);
let opened = 0; const chartErr = [];
for (const tk of tks) {
  await p.evaluate(tk => document.querySelector(`.tk[data-tk="${tk}"]`).click(), tk);
  // a ticker with no trend data switches the pop-up to Indicators (no timeframe buttons): note it and go on
  await p.waitForTimeout(300);
  if (await p.$eval(".bar.src button.on", e => e.dataset.src !== "trend")) {
    chartErr.push(`${tk}: no trend data (${(await p.$eval("#cmlg", e => e.textContent)).slice(0, 60)})`);
    await p.keyboard.press("Escape"); await p.waitForTimeout(100);
    await p.evaluate(() => { cmSrc = "trend"; setOn(".bar.src", "trend", "src"); }); opened++; continue;
  }
  for (const iv of ["D", "D5Y", "240", "W", "M"]) {
    const before = errs.length;
    if (iv === "D5Y" && !await p.$('.bar.rng button[data-rng="5Y"]:visible')) { chartErr.push(`${tk}: no 1Y / 5Y buttons`); continue; }
    if (iv === "D5Y") await p.click('.bar.rng button[data-rng="5Y"]');
    else await p.click(`.bar.tfb button[data-iv="${iv}"]`);
    await p.waitForTimeout(250);
    if (iv === "D5Y") await p.click('.bar.rng button[data-rng="1Y"]');
    const lg = await p.$eval("#cmlg", e => e.textContent);
    if (!/trend|No trend/i.test(lg) || errs.length > before) chartErr.push(`${tk} ${iv}: "${lg.slice(0, 50)}" ${errs.slice(before).join(" | ")}`);
  }
  await p.keyboard.press("Escape"); opened++;
}
log(`opened ${opened} tickers x 4 timeframes (daily also at 5Y), problems: ${chartErr.length}`); chartErr.slice(0, 40).forEach(i => log("  " + i));
// ---- 4. paper trading: the accounts add up, every trade has its reasons, and the tiles and breakdown match the data
const paper = await p.evaluate(async () => {
  const SRC = "https://raw.githubusercontent.com/txcoproducts-lang/Swing-Screener-/paper-trading/paper/";
  const money = v => (v < 0 ? "-$" : "$") + Math.abs(v).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  const lines = [];
  for (const id of ["A", "C", "B", "D"]) {
    let a; try { a = await (await fetch(SRC + id + ".json?v=" + Date.now(), { cache: "no-store" })).json(); } catch (e) { lines.push(`${id}: could not load (${e})`); continue; }
    const bad = [], near = (x, y, tol = 0.05) => Math.abs(x - y) <= tol;
    const all = a.positions.concat(a.closed);
    const cash = a.start_cash - all.reduce((s, q) => s + q.buy.cost, 0) + a.closed.reduce((s, q) => s + q.sell.proceeds, 0);
    if (!near(cash, a.cash, 0.1)) bad.push(`cash ${a.cash} but the trades add up to ${cash.toFixed(2)}`);
    const v = a.cash + a.positions.reduce((s, q) => s + q.last.value, 0);
    if (a.mark && !near(v, a.mark.v)) bad.push(`value ${a.mark.v} but cash + positions = ${v.toFixed(2)}`);
    if (a.cash < -0.01) bad.push(`negative cash ${a.cash}`);
    for (const q of all) {
      if (!q.buy.why || !q.plan || !q.plan.text) bad.push(`${q.label}: no buy reason or plan`);
      if (q.kind === "call" && !(q.buy.dte >= 15 && q.buy.dte <= 30 && q.buy.delta >= (q.buy.t >= "2026-10-09" ? 0.15 : 0.5) && q.buy.delta <= 0.8 && q.buy.oi > 500)) bad.push(`${q.label}: bought outside your rules (${q.buy.dte}d, delta ${q.buy.delta}, OI ${q.buy.oi})`);
      if (!a.log.some(e => e.kind === "buy" && e.t === q.buy.t && e.text.includes(q.ticker))) bad.push(`${q.label}: no log line for the buy`);
    }
    for (const q of a.closed) {
      if (!q.sell.why) bad.push(`${q.label}: no sell reason`);
      if (!near(q.pnl, q.sell.proceeds - q.buy.cost, 0.011)) bad.push(`${q.label}: P&L ${q.pnl} != ${(q.sell.proceeds - q.buy.cost).toFixed(2)}`);
      if (!a.log.some(e => e.kind === "sell" && e.t === q.sell.t && e.text.includes(q.ticker))) bad.push(`${q.label}: no log line for the sale`);
    }
    if ((a.id === "A" || a.id === "C") && a.positions.length > 2) bad.push(`${a.positions.length} positions, more than 2`);
    if (a.id === "D") for (const q of all) {
      // from the Oct 15 restart Plan M may buy a call (the user's option rules); Plan ETF and SGOV stay shares
      if (!["M", "ETF", "SGOV"].includes(q.leg) || (q.kind !== "shares" && !(q.leg === "M" && q.kind === "call"))) bad.push(`${q.label}: not a Plan M, Plan ETF or SGOV trade`);
      const entry = q.kind === "call" ? q.buy.under : q.buy.price;   // a call's stop levels are on the stock
      if (q.leg === "M" && !(q.plan.emergency < q.plan.stop && q.plan.stop < entry)) bad.push(`${q.label}: stop levels out of order`);
    }
    if (a.id === "C") for (const q of all) if (q.buy.t.slice(11, 16) < "15:00") bad.push(`${q.label}: bought at ${q.buy.t.slice(11, 16)} ET, before 2 PM Central`);
    if (a.equity.length && a.equity[0].v !== a.start_cash) bad.push(`chart starts at ${a.equity[0].v}`);
    for (let i = 1; i < a.equity.length; i++) if (!(a.equity[i].d > a.equity[i - 1].d)) bad.push(`chart dates out of order at ${a.equity[i].d}`);
    const tile = document.querySelector(`.pp-tile[data-acct="${id}"] .pp-val`);
    const want = money(a.mark ? a.mark.v : a.cash);
    if (!tile) bad.push("no tile on the page"); else if (tile.textContent !== want) bad.push(`tile shows ${tile.textContent}, data says ${want}`);
    if (tile) {
      tile.closest(".pp-tile").click();
      await new Promise(r => setTimeout(r, 300));
      const m = document.getElementById("pm");
      const np = m.querySelectorAll(".pm-pos").length, nc = m.querySelectorAll(".pm-trade").length;
      if (np !== a.positions.length || nc !== a.closed.length) bad.push(`breakdown shows ${np} open / ${nc} closed, data has ${a.positions.length} / ${a.closed.length}`);
      m.querySelector(".pm-x").click();
    }
    lines.push(`${id} ${a.name}: ${money(a.mark ? a.mark.v : a.cash)} (updated ${a.updated || "never"}), cash ${money(a.cash)}, ${a.positions.length} open, ` +
               `${a.closed.length} closed, ${a.log.length} log lines, ${a.equity.length} closes; problems: ${bad.length ? bad.join("; ") : "none"}`);
  }
  return lines;
});
paper.forEach(l => log("paper " + l));
log(`page errors overall: ${errs.length ? errs.slice(0, 10).join(" | ") : "none"}`);
await b.close();
fs.mkdirSync("shots", { recursive: true }); fs.writeFileSync("shots/audit.txt", out.join("\n") + "\n");
