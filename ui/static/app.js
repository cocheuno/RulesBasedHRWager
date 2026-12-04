/* Race Day Desk front end: plain JS over the JSON API in ui/server.py. */
'use strict';

const S = { cards: [], card: null, data: null, race: null, tab: 'before', horse: null, screen: 'desk', scratches: {}, dirty: false, analysis: null, market: null, bestBets: null, filters: {} };
const $ = (sel, el = document) => el.querySelector(sel);
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const money = v => (v == null ? '' : '$' + Number(v).toFixed(2));

const UNIT_NAMES = [['WIN', 'win'], ['EXACTA', 'exacta'], ['TRIFECTA', 'trifecta'], ['SUPERFECTA', 'superfecta'], ['DOUBLE', 'double'], ['PICK3', 'Pick 3'], ['PICK4', 'Pick 4']];
function unitsText(u) { u = u || { WIN: 2, EXACTA: 1, TRIFECTA: 0.5, SUPERFECTA: 0.1, DOUBLE: 1, PICK3: 1, PICK4: 0.5 }; return UNIT_NAMES.filter(([k]) => u[k] != null).map(([k, n]) => money(u[k]) + ' ' + n).join(', '); }
const pct = v => (v == null ? '' : Math.round(v * 100) + '%');

function toast(msg, ms = 3500) { const t = $('#toast'); t.textContent = msg; t.classList.add('on'); clearTimeout(t._h); t._h = setTimeout(() => t.classList.remove('on'), ms); }
async function api(path, opts = {}) {
  const r = await fetch(path, Object.assign({ headers: { 'Content-Type': 'application/json' } }, opts));
  const j = await r.json().catch(() => ({ error: r.statusText }));
  if (!r.ok || j.error) throw new Error(j.error || r.statusText);
  return j;
}

// ------------------------------------------------------------------ scratches as race:program text <-> sets
// S.scratches: race -> Set of tokens.  A plain program number is a scratch; "+12" says AE/MTO #12 is officially
// in, "-12" that it stays out.  All three forms survive every round trip to the server (run, PUT, re-run).
function scratchText() { return Object.entries(S.scratches).flatMap(([r, set]) => [...set].map(p => `${r}:${p}`)).join(', '); }
function parseScratches(txt) {
  const out = {};
  (txt || '').split(/[\s,]+/).forEach(tok => { const m = tok.match(/^(\d+):([+-]?)(\d+[A-Za-z]?)$/); if (m) (out[m[1]] = out[m[1]] || new Set()).add(m[2] + m[3].toUpperCase()); });
  return out;
}
function statusOf(set, pgm) { const k = String(pgm).toUpperCase(); return set.has(k) ? 'scr' : set.has('+' + k) ? 'in' : set.has('-' + k) ? 'out' : ''; }

// ------------------------------------------------------------------ loading
async function checkStale() {
  try {
    const st = await api('/api/status');
    let b = $('#stale');
    if (st.code_changed) {
      if (!b) { b = document.createElement('div'); b.id = 'stale'; b.className = 'stale'; document.body.insertBefore(b, document.body.firstChild); }
      b.innerHTML = `<b>The app is running old code.</b> Files changed on disk since it started (${esc(st.changed_files.slice(0, 4).join(', '))}${st.changed_files.length > 4 ? ', …' : ''}). In PowerShell: <code>python ui.py stop</code> then <code>python ui.py start</code>, then reload this page. Picks run now would use the old rules and parser.`;
    } else if (b) b.remove();
  } catch (e) { /* older server without /api/status */ }
}
async function loadCards() {
  await checkStale();
  S.cards = await api('/api/cards');
  const sel = $('#cardSelect');
  sel.innerHTML = S.cards.map(c => `<option value="${esc(c.card)}">${esc(c.card)}${c.track ? ' · ' + esc(c.track) : ''}${c.date ? ' · ' + esc(c.date) : ''}</option>`).join('') || '<option value="">no cards: load PPs</option>';
  if (!S.card && S.cards.length) S.card = S.cards[0].card;
  sel.value = S.card || '';
}
async function loadCard(card) {
  S.card = card; S.data = null; S.dirty = false; S.horse = null; S.market = null;
  if (!card) return render();
  S.data = await api('/api/cards/' + encodeURIComponent(card));
  S.scratches = parseScratches(S.data.state.scratches);
  S.dirty = scratchesDiffer();
  loadBestBets();
  const races = S.data.roster.length ? S.data.roster : (S.data.picks ? S.data.picks.races : []);
  if (!S.race || !races.some(r => r.race_no === S.race)) S.race = races.length ? races[0].race_no : null;
  render();
}
function normScratches(txt) { return (txt || '').split(',').map(t => t.trim().toUpperCase()).filter(Boolean).sort().join(','); }
// re-run is needed only when the scratch set differs from the set the last run was made with; a tick followed by an untick is no change
function scratchesDiffer() { if (!S.data || S.data.last_run_scratches == null) return Object.keys(S.scratches).length > 0 && !(S.data && S.data.picks); return normScratches(scratchText()) !== normScratches(S.data.last_run_scratches); }
async function loadBestBets() {
  const d = S.data && S.data.meta && S.data.meta.date; if (!d) { S.bestBets = null; return; }
  try { S.bestBets = await api('/api/best-bets?date=' + encodeURIComponent(d)); } catch (e) { S.bestBets = null; }
  if (S.screen === 'desk') render();
}
async function runPicks() {
  if (!S.card) return toast('Load a card first');
  const b = $('#btnRun'); b.disabled = true; b.textContent = 'Running…';
  try { S.data = await api('/api/cards/' + encodeURIComponent(S.card) + '/run', { method: 'POST', body: JSON.stringify({ scratches: scratchText() }) }); S.dirty = false; toast('Picks ready: ' + S.data.state.runs.at(-1).notes.at(-1)); }
  catch (e) { toast('Run failed: ' + e.message, 7000); }
  b.disabled = false; render();
}
async function processResults() {
  if (!S.card) return;
  const b = $('#btnProcess'); b.disabled = true; b.textContent = 'Reading screenshots…';
  try { S.data = await api('/api/cards/' + encodeURIComponent(S.card) + '/process', { method: 'POST', body: '{}' }); const n = (S.data.results ? S.data.results.races : []).filter(r => r.ocr && r.ocr.warnings.length).length; toast('Results read' + (n ? ' — ' + n + ' race(s) need a check' : '') + '; back-test written to results/' + S.card + '.backtest.md', 6000); S.tab = 'after'; }
  catch (e) { toast('Process failed: ' + e.message, 8000); }
  b.disabled = false; b.textContent = 'Process results'; render();
}
async function ocrRace(rn, force) {
  try { S.data = await api('/api/cards/' + encodeURIComponent(S.card) + '/ocr', { method: 'POST', body: JSON.stringify({ race_no: rn, force: !!force }) }); toast('Screenshot r' + rn + '.png read'); }
  catch (e) { toast('OCR failed: ' + e.message, 8000); }
  render();
}

// ------------------------------------------------------------------ rendering
function render() {
  document.querySelectorAll('.tabs a').forEach(a => a.classList.toggle('on', a.dataset.screen === S.screen));
  renderChips();
  const btn = $('#btnRun'); btn.textContent = S.dirty ? 'Re-run with scratches' : (S.data && S.data.picks ? 'Re-run picks' : 'Run picks');
  $('#btnProcess').disabled = !(S.data && S.data.picks && (S.data.results || (S.data.files.pngs || []).length || (S.data.files.charts || []).length));
  const m = $('#screen');
  if (S.screen === 'load') return renderLoad(m);
  if (S.screen === 'analysis') return renderAnalysis(m);
  return renderDesk(m);
}
function renderChips() {
  const c = $('#chips'); if (!S.data) { c.innerHTML = ''; return; }
  const f = S.data.files, nScr = Object.values(S.scratches).reduce((n, s) => n + [...s].filter(t => !/^[+-]/.test(t)).length, 0), nRes = (S.data.results ? S.data.results.races.length : 0), nRaces = S.data.roster.length;
  const prof = S.data.picks ? S.data.picks.track_profile : '';
  c.innerHTML = [
    ['PPs', f.pp || f.card_json, 'good', 'bad'], ['Quick sheet', f.sheet, 'good', ''], [S.data.picks ? 'Picks · profile ' + prof : 'No run yet', !!S.data.picks, 'good', 'warn'],
    [nScr + ' scratches' + (S.dirty ? ' (re-run)' : ''), nScr > 0, 'warn', ''], ['Results ' + nRes + ' / ' + nRaces, nRes > 0, nRes >= nRaces && nRaces ? 'good' : 'warn', '']
  ].map(([t, on, a, b]) => `<span class="chip ${on ? a : b}">${esc(t)}</span>`).join('');
}

function renderDesk(m) {
  if (!S.data) { m.innerHTML = '<div class="card"><h2>No card selected</h2><p class="muted">Go to <a href="#load">Load</a> and drop the day\'s PPs, or copy them to data/pps/&lt;card&gt;.pdf.</p></div>'; return; }
  const d = S.data, picks = d.picks, byNo = {}; (picks ? picks.races : []).forEach(r => byNo[r.race_no] = r);
  const resBy = {}; (d.results ? d.results.races : []).forEach(r => resBy[r.race_no] = r);
  const roster = d.roster.length ? d.roster : (picks ? picks.races.map(r => ({ race_no: r.race_no, class_text: r.class_text, distance_text: r.distance_text, surface: r.surface, horses: r.sheets.map(s => ({ pgm: s.pgm, name: s.name, ml_odds: s.ml_odds, run_style: s.run_style, speed_pts: s.speed_pts })) })) : []);
  const list = roster.map(r => {
    const p = byNo[r.race_no], res = resBy[r.race_no];
    let chip = '';
    if (p && res && res.finish && res.finish.length) {
      const live = p.sheets.filter(s => !s.eliminated && !s.flags.length), w = res.finish[0];
      const rank = live.findIndex(s => s.pgm === w);
      chip = rank === 0 ? `<span class="pos">WIN · #${esc(w)}</span>` : rank > 0 && rank < 3 ? `<span style="color:var(--warn);font-weight:600">top 3 · #${esc(w)} won</span>` : `<span class="neg">miss · #${esc(w)} won</span>`;
    }
    return `<button type="button" class="racebtn ${r.race_no === S.race ? 'on' : ''}" data-race="${r.race_no}">
      <div class="row"><span><b>R${r.race_no}</b> <span class="muted">${esc(r.class_text || '')}</span></span>${p ? `<span class="badge ${p.confidence}">${p.confidence}</span>` : ''}</div>
      <div class="row sub"><span>${esc(r.distance_text || '')}${r.surface ? ' (' + r.surface + ')' : ''}</span>${chip}</div></button>`;
  }).join('');
  const r = roster.find(x => x.race_no === S.race), p = byNo[S.race], res = resBy[S.race];
  m.innerHTML = bestBetsStrip() + `<div class="layout"><nav class="racelist" aria-label="Races"><div class="small muted" style="padding:4px 8px">RACES</div>${list}</nav><section class="panel">${r ? racePanel(r, p, res) : '<div class="card muted">Run picks to see the races.</div>'}</section></div>`;
  m.querySelectorAll('.racebtn').forEach(b => b.onclick = () => { S.race = +b.dataset.race; S.horse = null; S.market = null; render(); });
  m.querySelectorAll('a[data-card]').forEach(a => a.onclick = async e => { e.preventDefault(); if (a.dataset.card !== S.card) { $('#cardSelect').value = a.dataset.card; await loadCard(a.dataset.card); } });
  m.querySelectorAll('.segtabs button').forEach(b => b.onclick = () => { S.tab = b.dataset.tab; render(); });
  m.querySelectorAll('input[data-scr]').forEach(cb => cb.onchange = () => { const [rn, pg] = cb.dataset.scr.split(':'); const set = S.scratches[rn] = S.scratches[rn] || new Set(); cb.checked ? set.add(pg) : set.delete(pg); if (!set.size) delete S.scratches[rn]; S.dirty = scratchesDiffer(); const txt = scratchText(); if (normScratches(txt) !== normScratches(S.data.state.scratches)) { api('/api/cards/' + encodeURIComponent(S.card) + '/scratches', { method: 'PUT', body: JSON.stringify({ scratches: txt }) }).then(j => { S.data.state.scratches = j.scratches; }).catch(e => toast(e.message)); } render(); });
  m.querySelectorAll('button[data-mkt]').forEach(b => b.onclick = async () => { b.disabled = true; try { S.market = await api('/api/cards/' + encodeURIComponent(S.card) + '/tote/history?race_no=' + b.dataset.mkt); } catch (e) { toast(e.message); } render(); });
  const wf = $('#weatherForm', m); if (wf) wf.onsubmit = async e => { e.preventDefault(); const t = $('#weatherText', m).value.trim(); if (!t) return; try { await api('/api/cards/' + encodeURIComponent(S.card) + '/weather', { method: 'POST', body: JSON.stringify({ text: t }) }); toast('Weather saved as a manual observation'); await loadCard(S.card); } catch (err) { toast('Could not save: ' + err.message, 7000); } };
  m.querySelectorAll('tr[data-horse]').forEach(tr => tr.onclick = ev => { if (ev.target.tagName === 'INPUT') return; S.horse = tr.dataset.horse; render(); });
  const form = $('#resultForm', m); if (form) form.onsubmit = submitResult;
  m.querySelectorAll('button[data-ocr]').forEach(b => b.onclick = () => ocrRace(+b.dataset.ocr, b.dataset.force === '1'));
  m.querySelectorAll('button[data-tote]').forEach(b => b.onclick = async () => { b.disabled = true; try { const j = await api('/api/cards/' + encodeURIComponent(S.card) + '/tote', { method: 'POST', body: JSON.stringify({}) }); if (j.status && j.status.feed !== 'ok') toast('Tote: ' + (j.status.reason || j.status.feed), 7000); await loadCard(S.card); } catch (e) { toast('Tote refresh failed: ' + e.message, 7000); } });
  m.querySelectorAll('button[data-dec]').forEach(b => b.onclick = async () => { const st = b.dataset.st; if (st === 'accepted' && !confirm('Record that you placed this wager elsewhere, at the quote shown now?')) return; try { await api('/api/cards/' + encodeURIComponent(S.card) + '/decisions', { method: 'POST', body: JSON.stringify({ decision_id: b.dataset.dec, status: st }) }); await loadCard(S.card); } catch (e) { toast('Could not record: ' + e.message, 7000); } });
}

function rdCell(h, s, r) {
  const rd = (s && s.racing_dudes) || null, roles = r.racing_dudes && r.racing_dudes.roles;
  const role = rd ? rd.role : (roles ? roles[h.pgm] : null);
  return role ? `<span class="${role === 'Win' ? 'pos' : ''}">${esc(role)}</span>` : '<span class="muted">–</span>';
}
function tfCell(h, s, r) {
  const t = (s && s.timeform) || null, rk = t ? t.rank : (r.timeform && r.timeform.rank ? r.timeform.rank[h.pgm] : null);
  if (!t && rk == null) return '<span class="muted">–</span>';
  return `${rk != null ? rk : '–'}/${t && t.top_fig != null ? t.top_fig : '–'}${t && t.style ? ' <span class="muted">' + esc(t.style) + '</span>' : ''}`;
}
function inputsLine(r, p) {
  // what the race was scored with besides the PPs: Equibase morning condition / off-turf / pools, weather, Timeform
  const inp = (p && p.inputs) || r.inputs || {}, sw = (p && p.surface_switch) || r.surface_switch, tf = (p && p.timeform) || r.timeform, wx = p && p.weather;
  const bits = [];
  if (sw) bits.push(`<span class="chip warn">off the turf · scored as ${esc(sw.to)}</span>`);
  if (inp.track_condition_morning) bits.push(`<span class="chip">morning ${esc(inp.track_condition_morning)}</span>`);
  if (inp.pools_not_offered && inp.pools_not_offered.length) bits.push(`<span class="chip">not offered: ${esc(inp.pools_not_offered.join(', '))}</span>`);
  if (inp.rail) bits.push(`<span class="chip">rail ${esc(inp.rail)}</span>`);
  if (wx) bits.push(`<span class="chip">weather ${esc([wx.condition, wx.wind_mph != null ? 'wind ' + (wx.wind_direction || '') + ' ' + Math.round(wx.wind_mph) + ' mph' : '', wx.temperature_f != null ? Math.round(wx.temperature_f) + '°F' : '', wx.humidity_pct != null ? wx.humidity_pct + '% rh' : ''].filter(Boolean).join(', '))} <span class="muted">(${esc(wx.provenance)})</span></span>`);
  if (tf && tf.power_picks && tf.power_picks.length) bits.push(`<span class="chip">Timeform picks #${esc(tf.power_picks.join(', #'))}</span>`);
  const rdx = (p && p.racing_dudes) || r.racing_dudes; if (rdx && rdx.order && rdx.order.length) bits.push(`<span class="chip" title="benchmark: no rule reads it">Racing Dudes #${esc(rdx.order.join(', #'))}${rdx.likely_winner ? ' · Likely Winner' : ''}${rdx.best_value ? ' · Best Value' : ''}</span>`);
  const lmx = p && p.llm; if (lmx && lmx.win) bits.push(`<span class="chip" title="LLM benchmark (${esc(lmx.model || '')}): no rule reads it">LLM #${esc(lmx.order.join(', #'))}${lmx.probs && lmx.probs[lmx.win] != null ? ' · ' + Math.round(lmx.probs[lmx.win] * 100) + '% to win' : ''}</span>`);
  const pol = p && p.policy; if (pol && pol.notes && pol.notes.length) pol.notes.forEach(n => bits.push(`<span class="chip warn" title="owner's decisions table (frozen-week review)">${esc(n.replace(/^POLICY: /, ''))}</span>`));
  const rv = p && p.research; if (rv) bits.push(`<span class="chip" title="research layer: heuristic probabilities, not a validated edge">model ${esc(rv.model_status)}${rv.q_live_market ? ' · live market' : rv.q_reason ? ' · ' + esc(rv.q_reason) : ''}</span>`);
  return bits.length ? `<div class="small" style="margin-top:6px;display:flex;gap:6px;flex-wrap:wrap">${bits.join('')}</div>` : '';
}
function toteBoard(rn) { const t = S.data && S.data.tote; return t && t.races ? t.races[String(rn)] : null; }
function toteChip(r) {
  const b = toteBoard(r.race_no), st = (S.data.tote || {}).status;
  const feed = st && st.feed && st.feed !== 'ok' ? `<span class="chip warn" title="${esc(st.reason || '')}">tote feed ${esc(st.feed)}</span>` : '';
  if (!b) return `<div class="small" style="margin-top:6px;display:flex;gap:6px;flex-wrap:wrap;align-items:center">${feed}<span class="chip">no tote board yet</span><button class="btn small" type="button" data-tote="${r.race_no}">Refresh tote</button></div>`;
  const fr = b.freshness || {}, age = fr.age_seconds != null ? `${fr.age_seconds}s old` : 'age unknown';
  const pool = b.win_pool_total != null ? ` · WIN pool ${money(b.win_pool_total)}` : '';
  const state = b.final ? 'official (final)' : b.status + (b.pools_open ? '' : ' · pools not open');
  return `<div class="small" style="margin-top:6px;display:flex;gap:6px;flex-wrap:wrap;align-items:center">${feed}<span class="chip ${fr.stale && !b.final ? 'warn' : 'good'}">tote ${esc(state)}${pool} · read ${esc(age)}${fr.stale && !b.final ? ' · STALE' : ''}</span>${(b.flags || []).length ? `<span class="chip warn" title="${esc(b.flags.join('; '))}">${b.flags.length} flag${b.flags.length > 1 ? 's' : ''}</span>` : ''}${b.closed ? '' : `<button class="btn small" type="button" data-tote="${r.race_no}">Refresh tote</button>`}<span class="muted">odds to 1, net, as the track shows them; ML is not a quote</span></div>`;
}
function toteCell(b, pgm) {
  if (!b) return '';
  const key = String(pgm).replace(/[A-Za-z]/g, ''), it = (b.interests || {})[key];
  if (!it) return '<span class="muted">–</span>';
  if (it.scratched) return '<span class="muted">SCR</span>';
  if (!b.pools_open || it.odds_to_1 == null) return `<span class="muted" title="pools not open: morning line only">ML ${esc(it.morning_line || '')}</span>`;
  const q = (b.allocation || {})[key];
  return `<b>${esc(it.odds_text)}</b>${q != null ? ` <span class="muted">${Math.round(q * 100)}%</span>` : ''}`;
}
function wagerRows(r, p) {
  const b = toteBoard(r.race_no), decs = (S.data.decisions || {});
  const ws = (p && p.wagers) || [];
  if (!ws.length) return '';
  const rows = ws.map(w => {
    const d = w.decision || {}, rec = decs[d.id];
    const single = w.legs.length === 1 && w.legs[0].length === 1, pgm = single ? w.legs[0][0] : null;
    const key = pgm ? String(pgm).replace(/[A-Za-z]/g, '') : null, it = b && key ? (b.interests || {})[key] : null;
    const quote = it ? (it.scratched ? 'SCR' : (b.pools_open && it.odds_to_1 != null ? it.odds_text : 'ML only')) : (single ? '–' : 'n/a');
    const meets = it && b.pools_open && it.odds_to_1 != null && w.min_odds != null ? (it.odds_to_1 >= w.min_odds ? '<span class="pos">meets price</span>' : '<span class="neg">below price</span>') : '';
    const mark = rec ? `<span class="chip ${rec.status === 'accepted' ? 'good' : ''}">${esc(rec.status === 'accepted' ? 'accepted (verified)' : rec.status)}${rec.quote && rec.quote.odds_text ? ' @ ' + esc(rec.quote.odds_text) : ''}</span>` : '<span class="muted">suggested</span>';
    const canMark = d.id && b && !b.closed && (S.data.tote.status || {}).decisions_enabled !== false;
    const btns = canMark ? `<button class="btn small" type="button" data-dec="${esc(d.id)}" data-st="paper">Paper</button> <button class="btn small" type="button" data-dec="${esc(d.id)}" data-st="accepted">Accepted (verified)</button>` : '';
    const rs = w.research || {}, rsTxt = rs.decision === 'CANDIDATE' ? 'candidate, unpriced' : rs.decision ? `${rs.decision}${rs.codes && rs.codes.length ? ' · ' + rs.codes.map(c => c.toLowerCase().replace(/_/g, ' ')).join(', ') : ''}` : '';
    const minp = w.min_odds != null ? w.min_odds + '-1' : (w.min_price_2 != null ? '$' + w.min_price_2.toFixed(2) + ' / $2' : '<span class="muted">–</span>');
    return `<tr><td>${esc(w.label || w.type)}</td><td>${minp}</td><td>${esc(quote)} ${meets}</td><td class="small muted" title="research layer (heuristic): the paper-bet gates">${esc(rsTxt)}</td><td>${mark}</td><td>${btns}</td></tr>`;
  }).join('');
  return `<div class="small muted" style="margin-top:10px;font-weight:600">LAST-MINUTE CHECK · minimum price beside the current quote</div><div class="scroll"><table><thead><tr><th>Wager</th><th>Min price</th><th>Quote now</th><th>Research</th><th>Decision</th><th></th></tr></thead><tbody>${rows}</tbody></table></div><div class="small muted">Paper = you intend it. Accepted (verified) = you placed it elsewhere and say so; that alone records an observed price. Both freeze the quote snapshot id.</div>`;
}
function weatherCard(r, p) {
  // the fetched forecast and the owner's typed weather side by side, so a disagreement is visible
  const wx = (S.data.state && S.data.state.weather) || [];
  const fetched = wx.filter(o => o.provenance === 'fetched' && (o.race_no == null || o.race_no === r.race_no)).at(-1);
  const manual = wx.filter(o => o.provenance === 'manual').at(-1);
  const show = o => o ? [o.condition, o.wind_mph != null || o.wind_direction ? 'wind ' + (o.wind_direction || '') + (o.wind_mph != null ? ' ' + Math.round(o.wind_mph) + ' mph' : '') : '', o.temperature_f != null ? Math.round(o.temperature_f) + '°F' : '', o.humidity_pct != null ? 'humidity ' + o.humidity_pct + '%' : ''].filter(Boolean).join(' · ') + ` <span class="muted">(${esc(o.provenance)}, ${esc((o.observed_at_utc || '').replace('T', ' ').replace('Z', ' UTC'))})</span>` : '<span class="muted">none</span>';
  const used = p && p.weather ? `${esc(p.weather.provenance)} observation at the run` : 'none at the run';
  return `<div class="card" style="margin-top:14px"><h2>Weather</h2><div class="small" style="margin-top:6px"><b>Fetched forecast:</b> ${show(fetched)}</div><div class="small" style="margin-top:4px"><b>Typed by you:</b> ${show(manual)}</div><div class="small muted" style="margin-top:4px">The run used: ${used}. Rules do not read weather.</div>
    <form id="weatherForm" style="margin-top:8px"><label class="small muted" for="weatherText">Type the weather as the track or Equibase page prints it (any line order, tabs or spaces):</label><textarea id="weatherText" rows="3" style="width:100%;margin-top:4px" placeholder="Light Rain&#10;Wind NW at 13 mph&#9;Temperature 44°F&#10;Humidity 82%"></textarea><button class="btn small" type="submit" style="margin-top:6px">Save as a manual observation</button></form></div>`;
}
function marketPanel(r, p) {
  const b = toteBoard(r.race_no), f = S.data.files || {}, st = S.data.tote && S.data.tote.status, decs = S.data.decisions || {};
  const rv = p && p.research, sheets = p ? p.sheets : [], sb = {}; sheets.forEach(s => sb[s.pgm] = s);
  const fr = b && b.freshness || {};
  const cover = [['Brisnet PPs', f.pp || f.card_json], ['Power Play sheet', f.sheet], ['TimeformUS', f.timeform], ['Equibase changes', f.changes], ['Results', f.results]].map(([n, on]) => `<span class="chip ${on ? 'good' : ''}">${n}: ${on ? 'loaded' : 'not loaded'}</span>`).join('');
  const toteLine = b ? `tote ${esc(b.final ? 'official (final)' : b.status)}${b.pools_open ? '' : ' · pools not open'} · WIN pool ${b.win_pool_total != null ? money(b.win_pool_total) : '–'} · provider read ${esc(b.provider_read_at_utc || '')} · ${fr.age_seconds != null ? fr.age_seconds + 's old' : 'age unknown'}${fr.stale && !b.final ? ' · <b class="neg">STALE</b>' : ''}${(b.flags || []).length ? ' · flags: ' + esc(b.flags.join('; ')) : ''}` : `<span class="muted">no tote board stored for this race</span>${st && st.feed && st.feed !== 'ok' ? ' · feed ' + esc(st.feed) + (st.reason ? ': ' + esc(st.reason) : '') : ''}`;
  const q = key => rv && rv.q_live_market ? rv.q_live_market[key] : null, pa = key => rv && rv.p_market_anchor ? rv.p_market_anchor[key] : null;
  const winWagers = ((p && p.wagers) || []).filter(w => w.type === 'WIN');
  const rows = r.horses.map(h => {
    const s = sb[h.pgm], key = String(h.pgm).replace(/[A-Za-z]/g, ''), it = b ? (b.interests || {})[key] : null;
    const rs = s && s.research || {};
    const ww = winWagers.find(w => w.legs[0].includes(h.pgm)), g = ww && ww.research;
    const nobet = g ? (g.decision === 'BET' ? 'paper BET' : (g.codes || []).map(c => c.toLowerCase().replace(/_/g, ' ')).join(', ')) : '<span class="muted">no win wager suggested</span>';
    const rec = ww && ww.decision ? decs[ww.decision.id] : null;
    const diag = g && g.diagnostics;
    const coupled = it && it.pgms && it.pgms.length > 1 ? ` <span class="chip">coupled ${esc(it.pgms.join('/'))}</span>` : '';
    const scr = it && it.scratched ? ' <span class="chip warn">scratched on the board</span>' : '';
    return `<tr class="${S.horse === String(h.pgm) ? 'sel' : ''}" data-horse="${esc(h.pgm)}"><td><b>${esc(h.pgm)}</b></td><td>${esc(h.name)}${h.entry_status ? ' <span class="chip warn">' + esc(h.entry_status === 'AE' ? 'also-eligible (AE)' : h.entry_status === 'MTO' ? 'main-track-only (MTO)' : h.entry_status) + '</span>' : ''}${coupled}${scr}</td>
      <td>${esc(h.ml_odds ?? '')}</td><td>${it && b.pools_open && it.odds_to_1 != null ? '<b>' + esc(it.odds_text) + '</b>' : '<span class="muted">–</span>'}</td><td>${it && it.win_pool != null ? money(it.win_pool) : ''}</td><td>${b && b.allocation && b.allocation[key] != null ? Math.round(b.allocation[key] * 100) + '%' : ''}</td>
      <td>${s ? (s.rank != null ? s.rank : '(' + s.conditional_rank + ')') : ''}</td><td>${rs.p_rule_heuristic != null ? Math.round(rs.p_rule_heuristic * 100) + '%' : ''}</td><td>${q(key) != null ? Math.round(q(key) * 100) + '%' : (pa(key) != null ? Math.round(pa(key) * 100) + '% <span class="muted">(' + esc(rv.anchor_source) + ')</span>' : '')}</td><td class="muted">none</td>
      <td>${rs.break_even_odds != null ? rs.break_even_odds + '-1 / ' + (rs.o_min != null ? rs.o_min + '-1' : '–') : ''}${diag && diag.ev_at_quote != null ? `<div class="small muted">EV at quote ${(diag.ev_at_quote * 100).toFixed(0)}%, after drift ${(diag.ev_after_drift * 100).toFixed(0)}%</div>` : ''}</td>
      <td class="small">${nobet}</td><td class="small">${rec ? esc(rec.status === 'accepted' ? 'accepted (verified)' : rec.status) + (rec.quote && rec.quote.odds_text ? ' @ ' + esc(rec.quote.odds_text) : '') + ' <span class="muted">' + esc((rec.at_utc || '').slice(0, 16)) + '</span>' : (ww ? 'suggested' : '')}</td></tr>`;
  }).join('');
  const hist = S.market && S.market.race_no === r.race_no ? S.market.reads : null;
  const keys = hist && hist.length ? Object.keys(hist[hist.length - 1].odds || {}).sort((a, b) => (+a) - (+b)) : [];
  const series = hist ? (hist.length ? `<div class="scroll"><table><thead><tr><th>Read (UTC)</th><th>Status</th><th>WIN pool</th>${keys.map(k => `<th>#${esc(k)}</th>`).join('')}</tr></thead><tbody>${hist.slice(-25).map(x => `<tr><td class="small">${esc((x.read_at || '').replace('T', ' ').slice(0, 19))} <span class="muted">${esc(x.kind || '')}</span></td><td>${esc(x.status || '')}${x.final ? ' final' : ''}</td><td>${x.win_pool_total != null ? money(x.win_pool_total) : ''}</td>${keys.map(k => `<td>${x.odds && x.odds[k] != null ? x.odds[k] : (x.scratched && x.scratched.includes(k) ? 'SCR' : '–')}</td>`).join('')}</tr>`).join('')}</tbody></table></div><div class="small muted">${hist.length} stored reads; odds to 1 per betting interest; a read is stored when the board changed (heartbeats every 5 minutes).</div>` : '<p class="muted">No stored reads for this race.</p>') : `<button class="btn small" type="button" data-mkt="${r.race_no}">Load the odds and pool history</button>`;
  return `<div class="card tight"><div class="head"><h2>Market · research view</h2><span class="small muted">heuristic probabilities, not a validated edge · model ${esc(rv ? rv.model_status : 'UNTRAINED')}${rv && rv.q_reason ? ' · live market: ' + esc(rv.q_reason) : ''}</span></div>
    <div class="small" style="margin:6px 0;display:flex;gap:6px;flex-wrap:wrap">${cover}</div><div class="small" style="margin-bottom:8px">${toteLine}</div>
    <div class="scroll"><table><thead><tr><th>#</th><th>Horse</th><th>Morning line (ML)</th><th>Tote odds</th><th>WIN pool $</th><th>Public share</th><th>Rule rank</th><th>Heuristic p</th><th>Market p</th><th>Model p</th><th>Break-even / minimum odds</th><th>Research gate</th><th>Decision record</th></tr></thead><tbody>${rows}</tbody></table></div>
    <div class="small muted" style="margin-top:6px">Stale and unavailable are shown as such, never as current. Click a horse for its rule-by-rule audit.</div></div>
    <div class="card" style="margin-top:14px"><h2>Odds and pool over time</h2>${series}</div>`;
}
function bestBetsStrip() {
  const bb = S.bestBets; if (!bb || !bb.bets || !bb.bets.length) return '';
  const rows = bb.bets.map(x => `<tr><td><a href="#desk" data-card="${esc(x.card)}"><b>${esc(x.track || x.card)}</b></a> R${x.race_no}</td><td>#${esc(x.pgm)} ${esc(x.name || '')}</td><td>${esc(x.ml_odds || '')}</td><td>${x.min_odds != null ? x.min_odds + '-1' : ''}</td><td>${x.win_prob != null ? Math.round(x.win_prob * 100) + '%' : ''}</td><td class="${x.ev_at_ml > 0 ? 'pos' : 'neg'}">${x.ev_at_ml != null ? (x.ev_at_ml > 0 ? '+' : '') + Math.round(x.ev_at_ml * 100) + '%' : ''}</td><td class="small muted">${esc(x.confidence || '')}${x.post_time ? ' · post ' + esc(x.post_time) : ''}</td></tr>`).join('');
  return `<details class="card" style="margin-bottom:12px"><summary><b>Best bets of the day</b> <span class="small muted">· labelled view, not a validated edge · ${bb.bets.length} win bets across the cards dated ${esc(bb.date || '')}${bb.record && bb.record.all && bb.record.all.bets ? ' · record so far ' + bb.record.all.won + ' of ' + bb.record.all.bets + ', ' + (bb.record.all.roi >= 0 ? '+' : '') + Math.round(bb.record.all.roi * 100) + '%' : ''}</span></summary><div class="small muted" style="margin:6px 0">${esc(bb.label)}</div><div class="scroll"><table><thead><tr><th>Card · race</th><th>Horse</th><th>Morning line (ML)</th><th>Minimum odds</th><th>Win chance</th><th>Heuristic EV at ML</th><th></th></tr></thead><tbody>${rows}</tbody></table></div></details>`;
}
function racePanel(r, p, res) {
  const sheets = p ? p.sheets : [], sb = {}; sheets.forEach(s => sb[s.pgm] = s);
  const tb = toteBoard(r.race_no);
  const leg = (p && p.leg) || {}, scr = S.scratches[r.race_no] || new Set();
  const tfOn = sheets.some(s => s.timeform) || !!(r.timeform && r.timeform.rank);
  const rdOn = sheets.some(s => s.racing_dudes) || !!(r.racing_dudes && r.racing_dudes.order);
  const head = `<div style="display:flex;flex-wrap:wrap;align-items:flex-end;gap:12px"><div><h1>Race ${r.race_no} · ${esc(r.class_text || '')}</h1><div class="muted">${esc(r.distance_text || '')}${r.surface ? ' (' + r.surface + ')' : ''} · field ${r.horses.length - scr.size}${p ? ' · pace ' + p.pace_shape + ' · confidence ' + p.confidence : ''}${r.post_time ? ' · post ' + esc(r.post_time) : ''}</div>${inputsLine(r, p)}${S.tab === 'before' ? toteChip(r) : ''}</div>
    <div class="segtabs"><button type="button" data-tab="before" class="${S.tab === 'before' ? 'on' : ''}">Before the race</button><button type="button" data-tab="after" class="${S.tab === 'after' ? 'on' : ''}">After the race</button><button type="button" data-tab="market" class="${S.tab === 'market' ? 'on' : ''}">Market</button></div></div>`;
  const rows = r.horses.map(h => {
    const s = sb[h.pgm], st = statusOf(scr, h.pgm), isScr = st === 'scr';
    const grade = s ? (s.eliminated ? 'ELIM' : s.flags && s.flags.length ? 'AE' : (leg.A || []).includes(s.pgm) ? 'A' : (leg.B || []).includes(s.pgm) ? 'B' : '–') : '';
    const why = s ? s.hits.filter(x => x.points && !x.value).sort((a, b) => Math.abs(b.points) - Math.abs(a.points)).slice(0, 3).map(x => `${x.note} (${x.rule}, ${x.points > 0 ? '+' : ''}${x.points.toFixed(1)})`).join('; ') : '';
    const prob = s ? (s.win_prob != null ? s.win_prob : (leg.probs && leg.probs[s.pgm] != null ? leg.probs[s.pgm] : s.implied_prob)) : null;
    const val = s && s.value ? (s.value.label === 'fair' || s.value.edge == null ? s.value.label : `${s.value.label} ${s.value.edge > 0 ? '+' : ''}${Math.round(s.value.edge * 100)}%`) : '';
    return `<tr data-horse="${esc(h.pgm)}" class="clickable ${isScr ? 'scr' : ''} ${S.horse === String(h.pgm) ? 'sel' : ''}"><td><input type="checkbox" data-scr="${r.race_no}:${esc(String(h.pgm).toUpperCase())}" ${isScr ? 'checked' : ''} aria-label="Scratch ${esc(h.name)}"></td><td><b>${esc(h.pgm)}</b></td><td class="muted">${esc(h.post ?? '')}</td><td><b>${esc(h.name)}</b>${h.entry_status ? ' <span class="chip warn">' + esc(h.entry_status === 'AE' ? 'also-eligible (AE)' : h.entry_status === 'MTO' ? 'main-track-only (MTO)' : h.entry_status) + '</span>' : ''}${st === 'in' ? ' <span class="chip good">officially in</span>' : st === 'out' ? ' <span class="chip">held out</span>' : ''}</td><td>${esc(h.ml_odds ?? '')}</td><td>${esc(h.run_style ?? '')}${h.speed_pts != null ? ' ' + h.speed_pts : ''}</td><td>${s && !isScr ? (s.rank != null ? s.rank : (s.conditional_rank != null ? '(' + s.conditional_rank + ')' : '')) : ''}</td>${tfOn ? `<td class="small">${tfCell(h, s, r)}</td>` : ''}${rdOn ? `<td class="small">${rdCell(h, s, r)}</td>` : ''}${tb ? `<td class="small">${toteCell(tb, h.pgm)}</td>` : ''}<td>${s && !isScr ? s.score.toFixed(1) : ''}</td><td>${s && !isScr && prob != null ? pct(prob) : ''}</td><td class="small ${val.startsWith('over') ? 'pos' : val.startsWith('under') ? 'neg' : 'muted'}">${s && !isScr ? esc(val) : ''}</td><td class="grade-${grade}">${isScr ? 'SCR' : grade}</td><td class="small muted reasons">${esc(why)}</td></tr>`;
  }).join('');
  const table = `<div class="card tight"><div class="head"><h2>Horses</h2><span class="small muted">tick a horse to mark it scratched, then re-run · click a row for its audit · (rank) = where an also-eligible or main-track-only (AE/MTO) horse would stand if it draws in</span>${S.dirty ? '<span class="chip warn" style="margin-left:auto">scratches changed — re-run picks</span>' : ''}</div><div class="scroll"><table class="horses"><thead><tr><th>Scr</th><th>Program</th><th>Post</th><th>Horse</th><th>Morning line (ML)</th><th>Style / speed points</th><th>Rank</th>${tfOn ? '<th title="TimeformUS rank by Top Fig / Top Fig">Timeform (TF) rank / Top Fig</th>' : ''}${rdOn ? '<th title="Racing Dudes pick (benchmark; no rule reads it)">Racing Dudes</th>' : ''}${tb ? '<th title="current tote win odds to 1 and share of the WIN pool">Tote</th>' : ''}<th>Score</th><th>Win %</th><th>Value</th><th>Grade</th><th>Top reasons</th></tr></thead><tbody>${rows}</tbody></table></div></div>`;
  let body = '';
  if (S.tab === 'market') {
    return head + marketPanel(r, p) + audit(p);
  }
  if (S.tab === 'before') {
    const names = {}; r.horses.forEach(h => names[h.pgm] = h.name);
    const play = p ? (p.picks.length ? p.picks.map(k => `#${k} ${names[k] || ''} (${sb[k] ? sb[k].ml_odds : ''})`).join(', ') : 'PASS') : '';
    const tickets = p ? multiTickets(r.race_no) : '';
    body = table + `<div class="grid2"><div class="card"><h2>Bets from pick.py</h2>${p ? `<div class="play" style="margin-top:10px"><div class="k">PRIMARY PLAY · confidence ${p.confidence}</div><div class="v">${esc(play)}</div><div class="muted">${esc(p.bet_structure)}</div></div><div class="small muted" style="margin-top:10px;font-weight:600">OTHER WAGERS</div><ul style="margin:6px 0 0;padding-left:18px">${(p.other_wagers || []).map(w => `<li>${esc(w)}</li>`).join('')}</ul>${wagerRows(r, p)}` : '<p class="muted">Run picks first.</p>'}</div>
      <div class="card"><h2>Multi-race tickets that include this race</h2>${tickets || '<p class="muted">None recommended through this race.</p>'}</div></div>` + weatherCard(r, p) + audit(p);
  } else {
    const hasPng = (S.data.files.pngs || []).includes(`r${r.race_no}.png`) || (S.data.files.charts || []).includes(`r${r.race_no}.pdf`);
    body = (res && res.finish && res.finish.length ? afterPanel(r, p, res) : (hasPng ? `<div class="card"><h2>Screenshot r${r.race_no}.png is loaded but not read yet</h2><p class="muted">Press <b>Process results</b> to read every screenshot, or read just this one.</p><button class="btn primary" type="button" data-ocr="${r.race_no}">Read this screenshot</button></div>` : resultForm(r, p))) + audit(p);
  }
  return head + body;
}
function multiTickets(rn) {
  const mr = S.data.picks && S.data.picks.multirace; if (!mr) return '';
  return ['pick3', 'pick4'].map(k => { const rec = mr[k] && mr[k].recommended; if (!rec || !rec.races.includes(rn)) return ''; return `<div class="soft" style="margin-top:10px"><b>${esc(rec.name)}</b> · ${money(rec.cost)} · hit probability est. ${pct(rec.hit_prob)} · <span class="muted">tracked, not counted as a bet</span><div class="small muted" style="margin-top:6px;line-height:1.6">${rec.tickets.map(t => `${esc(t.name)}: ${t.legs.map(l => l.join(',')).join(' / ')} — ${money(t.cost)}`).join('<br>')}</div></div>`; }).join('');
}
function audit(p) {
  if (!p) return '';
  const s = p.sheets.find(x => x.pgm === S.horse) || p.sheets[0]; if (!s) return '';
  return `<div class="card"><div style="display:flex;justify-content:space-between;flex-wrap:wrap;gap:8px"><h2>Rule-by-rule audit · #${esc(s.pgm)} ${esc(s.name)} · ${s.score.toFixed(1)}</h2><span class="small muted">every point traces to a rule id; the note says it in words, the rule id is the reference</span></div><div class="scroll" style="margin-top:8px"><table><thead><tr><th>What the engine saw</th><th>Points</th><th>Rule (reference)</th></tr></thead><tbody>${s.hits.map(h => `<tr><td class="small">${esc(h.note)}</td><td class="${h.points < 0 ? 'neg' : h.points > 0 ? 'pos' : 'muted'}">${h.points ? (h.points > 0 ? '+' : '') + h.points.toFixed(2) : ''}</td><td class="small muted"><b style="color:var(--accent)">${esc(h.rule)}</b> ${esc(h.name)}</td></tr>`).join('')}</tbody></table></div></div>`;
}
function afterPanel(r, p, res) {
  const names = {}; r.horses.forEach(h => names[h.pgm] = h.name);
  if (S.data.results_error) return `<div class="card"><h2>Results refused</h2><p class="neg">${esc(S.data.results_error)}</p><p class="muted">The results file in results/ is not this card's. Remove it or load the right charts, then Process results.</p></div>`;
  const places = ['1st', '2nd', '3rd', '4th', '5th'];
  const odds = res.final_odds || {}, runners = {}; (res.runners || []).forEach(x => runners[x.pgm] = x);
  const finish = `<div class="finish">${res.finish.slice(0, 6).map((pg, i) => `<div><span class="p">${places[i] || (i + 1) + 'th'}</span><span class="n">#${esc(pg)}</span><span class="h">${esc(names[pg] || (runners[pg] || {}).name || '')}</span>${odds[pg] != null ? `<span class="h">${odds[pg]}-1${runners[pg] && runners[pg].beaten ? ' · ' + runners[pg].beaten + 'L' : ''}</span>` : ''}</div>`).join('')}</div>`;
  const pay = [res.win != null ? ['WIN', '#' + res.finish[0], '$2', money(res.win)] : null].filter(Boolean)
    .concat(Object.entries(res.place || {}).map(([k, v]) => ['PLACE', '#' + k, '$2', money(v)]), Object.entries(res.show || {}).map(([k, v]) => ['SHOW', '#' + k, '$2', money(v)]),
      (res.exotics || []).map(e => [e.type, e.combo, money(e.base), money(e.payout)]));
  const png = (S.data.files.pngs || []).includes(`r${r.race_no}.png`) ? `<a href="/png/${encodeURIComponent(S.card)}/r${r.race_no}.png" target="_blank"><img class="shot" src="/png/${encodeURIComponent(S.card)}/r${r.race_no}.png" alt="Payout page race ${r.race_no}"></a>` : '<div class="drop">no screenshot r' + r.race_no + '.png loaded</div>';
  const ev = S.data.evaluation, rows = ev ? ev.rows.filter(x => x.races.includes(r.race_no) && !x.tracked_only) : [], tracked = ev ? ev.rows.filter(x => x.races.includes(r.race_no) && x.tracked_only) : [];
  const bt = S.data.backtest && S.data.backtest.races.find(x => x.race_no === r.race_no);
  const ocr = res.ocr || null;
  const check = ocr ? (ocr.source === 'chart' ? `<div class="small muted" style="margin-top:8px">read from the official chart${res.track_condition ? ' · track ' + esc(res.track_condition) : ''}${res.final_odds ? ' · final odds on file' : ''}</div>` : ocr.warnings.length ? `<div class="soft" style="margin-top:10px;background:var(--warn-bg);color:var(--warn)"><b>Check this result</b> — read from the screenshot with confidence ${ocr.confidence}: ${esc(ocr.warnings.join('; '))}. Correct it below if it is wrong.</div>` : `<div class="small muted" style="margin-top:8px">read from the screenshot (confidence ${ocr.confidence}; names ${esc((ocr.names || []).filter(Boolean).join(', '))})</div>`) : '';
  const reread = (S.data.files.pngs || []).includes(`r${r.race_no}.png`) ? `<button class="btn small" type="button" data-ocr="${r.race_no}" data-force="1" style="margin-left:8px">Re-read screenshot</button>` : '';
  return `<div class="grid2"><div class="card"><div style="display:flex;justify-content:space-between;align-items:center"><h2>Result</h2><span class="small muted">r${r.race_no}.png ${reread}</span></div>${check}<div style="margin-top:10px">${finish}</div><table style="margin-top:10px"><thead><tr><th>Pool</th><th>Combo</th><th>Base</th><th>Paid</th></tr></thead><tbody>${pay.map(x => `<tr><td>${esc(x[0])}</td><td><b>${esc(x[1])}</b></td><td class="muted">${x[2]}</td><td><b>${x[3]}</b></td></tr>`).join('')}</tbody></table><div style="margin-top:10px">${png}</div><details style="margin-top:10px"><summary class="small muted">Edit this result</summary>${resultForm(r, p, res)}</details></div>
    <div class="card"><h2>Bet results — what the suggested wagers returned</h2><div class="small muted">${S.data.latest_kind === 'as-run' ? '<b>As-run re-score</b> (retrospective: the field as the charts say it ran). ' : ''}${S.data.pre_race ? `Pre-race prediction (newest run without the result; clock ${(S.data.pre_race.timing || {}).before || 0} before / ${(S.data.pre_race.timing || {}).after || 0} after cutoff): ${S.data.pre_race.evaluation.totals.hits} of ${S.data.pre_race.evaluation.totals.bets} bets hit, staked ${money(S.data.pre_race.evaluation.totals.cost)}, returned ${money(S.data.pre_race.evaluation.totals.ret)} — that is the honest number. ` : 'No pre-race snapshot on file for this card. '}Unit stakes: ${esc(unitsText(S.data.evaluation && S.data.evaluation.units))}.</div><table style="margin-top:8px"><thead><tr><th>Wager</th><th>Unit</th><th>Cost</th><th>Result</th><th>Return</th></tr></thead><tbody>${rows.map(x => `<tr><td>${esc(x.label)}</td><td>${money(x.unit == null ? 1 : x.unit)}</td><td>${money(x.cost)}</td><td class="${x.placed === false ? 'muted' : x.hit ? 'hit' : x.known ? 'miss' : 'unknown'}">${x.placed === false ? (x.status || 'passed') : x.hit ? 'HIT' : x.known ? 'miss' : 'unknown'}${x.note ? '<div class="small muted">' + esc(x.note) + '</div>' : ''}</td><td><b>${x.ret == null ? (x.hit ? 'payout not on file' : '') : money(x.ret)}</b></td></tr>`).join('') || '<tr><td colspan="5" class="muted">no wagers evaluated (run picks first)</td></tr>'}</tbody></table>${tracked.length ? `<div class="small muted" style="margin-top:10px"><b>Pick 3 / 4 tickets through this race — tracked, not counted as bets:</b> ${tracked.map(x => `${esc(x.label)} ${money(x.cost)} ${x.hit ? 'HIT ' + money(x.ret) : x.known ? 'miss' : 'unknown'}`).join(' · ')}</div>` : ''}
    ${bt ? `<div class="soft" style="margin-top:10px;line-height:1.6"><b>Winner #${esc(bt.winner)}</b> ranked ${bt.winner_rank ?? '—'} by the engine${bt.winner_eliminated ? ' (had been eliminated)' : ''}; top pick #${esc(bt.top_pick)} ${bt.top_pick_won ? 'won' : bt.winner_in_top3 ? 'did not win but the winner was in the top 3' : 'missed'}.${bt.brisnet_pick ? ` Brisnet pick #${esc(bt.brisnet_pick)}${bt.brisnet_won ? ' won' : ''}.` : ''}</div>` : ''}</div></div>`;
}
function resultForm(r, p, res) {
  const ex = (res && res.exotics ? res.exotics : []).map(e => `${e.type} ${e.base} ${e.combo} ${e.payout}`).join('\n');
  const kv = o => Object.entries(o || {}).map(([k, v]) => `${k}:${v}`).join(', ');
  return `<form id="resultForm" class="card"><h2>Enter the result for race ${r.race_no}</h2><p class="small muted">Copy from the payout page (or its screenshot). Finish order and win payoff are enough for the back-test; exotics make the bet results complete. One exotic per line: <code>EXACTA 1 8/3 40.10</code> (type, base, combo, payout).</p>
    <p class="small muted">Normally the screenshot is read for you (Process results). This form is the fallback and the way to correct a misread.</p>
    <div class="form"><label>Finish order, program numbers<input type="text" name="finish" value="${esc((res && res.finish || []).join('/'))}" placeholder="8/3/1/4" required></label><label>Win payoff ($2)<input type="number" step="0.01" name="win" value="${res && res.win != null ? res.win : ''}" placeholder="9.40"></label>
    <label>Place ($2), program:amount<input type="text" name="place" value="${esc(kv(res && res.place))}" placeholder="8:5.40, 3:6.80"></label><label>Show ($2), program:amount<input type="text" name="show" value="${esc(kv(res && res.show))}" placeholder="8:3.00, 3:4.40, 1:2.60"></label>
    <label class="wide">Exotics<textarea name="exotics" placeholder="EXACTA 1 8/3 40.10&#10;TRIFECTA 0.5 8/3/1 79.20&#10;DOUBLE 2 6/8 29.80&#10;PICK3 0.5 1/6/8 19.55">${esc(ex)}</textarea></label></div>
    <div style="display:flex;gap:8px;margin-top:10px;align-items:center"><button class="btn primary" type="submit">Save result</button><span class="small muted">saved to results/${esc(S.card)}.results.json — commit that file</span></div></form>`;
}
async function submitResult(ev) {
  ev.preventDefault();
  const f = ev.target, kv = s => Object.fromEntries((s || '').split(/[,\s]+/).filter(Boolean).map(x => x.split(':')).filter(a => a.length === 2));
  const exotics = (f.exotics.value || '').split('\n').map(l => l.trim().split(/\s+/)).filter(a => a.length >= 4).map(a => ({ type: a[0], base: a[1], combo: a[2], payout: a[3] }));
  const body = { race_no: S.race, finish: f.finish.value.split('/'), win: f.win.value || null, place: kv(f.place.value), show: kv(f.show.value), exotics };
  try { S.data = await api('/api/cards/' + encodeURIComponent(S.card) + '/results', { method: 'POST', body: JSON.stringify(body) }); toast('Result saved for race ' + S.race); S.tab = 'after'; }
  catch (e) { toast('Save failed: ' + e.message, 7000); }
  render();
}

// ------------------------------------------------------------------ Load screen
function llmCard(d) {
  if (!d || !d.meta || !d.meta.date) return '';
  const l = d.llm;
  const chip = !l ? '<span class="chip">not sent</span>' : l.status === 'done' ? `<span class="chip good">answered · ${l.races} races</span>` : l.status === 'submitted' ? '<span class="chip warn">waiting for the batch</span>' : `<span class="chip warn">error</span>`;
  const line = !l ? 'Sends every card of this date that has a picks run, in one batch (half price; usually back within the hour).' :
    l.status === 'done' ? `${esc(l.model || '')} · effort ${esc(l.effort || '')} · answered ${esc((l.answered_at_utc || '').replace('T', ' ').slice(0, 16))} UTC` + (l.usage ? ` · ${l.usage.input_tokens} in / ${l.usage.output_tokens} out tokens` : '') + (l.warnings ? ` · ${l.warnings} corrections (see the record)` : '') :
    l.status === 'submitted' ? `batch ${esc(l.batch_id || '')}, sent ${esc((l.submitted_at_utc || '').replace('T', ' ').slice(0, 16))} UTC` : esc(l.error || '');
  return `<div class="card" style="margin-top:16px"><div style="display:flex;justify-content:space-between;align-items:center"><h2>5 · LLM picks (benchmark)</h2>${chip}</div>
    <div class="small muted" style="margin-top:6px">${line}<br>Blind: only the pre-race PPs, morning line, scratches and track condition, without horse names or dates, and no web access. No rule reads its picks; they are scored beside the engine and Racing Dudes.</div>
    <div style="display:flex;gap:8px;margin-top:10px"><button class="btn small" type="button" id="btnLlmSubmit" ${l && (l.status === 'submitted' || l.status === 'done') ? 'disabled' : ''}>Send this day's cards to the LLM</button><button class="btn small" type="button" id="btnLlmCollect">Collect answers</button></div></div>`;
}

function renderLoad(m) {
  const d = S.data, f = d ? d.files : {}, st = d ? d.state : { runs: [], activity: [] };
  const code = S.card || '';
  m.innerHTML = `<div style="display:flex;flex-wrap:wrap;align-items:flex-end;gap:12px"><div><h1>Load documents for a race day</h1><div class="muted">Card code = the PP file name (e.g. dmr1106y). Files go to data/ on this computer; nothing here is committed except the results file.</div></div>
    <label class="field" style="margin-left:auto">New card code <input type="text" id="newCard" placeholder="gpx1107y" value="${esc(code)}" style="width:160px"></label></div>
    <div class="grid3" style="margin-top:16px">
      <div class="card"><div style="display:flex;justify-content:space-between;align-items:center"><h2>1 · Ultimate PPs</h2><span class="chip ${f.pp ? 'good' : ''}">${f.pp ? 'loaded' : 'not loaded'}</span></div><label class="drop" style="margin-top:10px">Drop or choose &lt;card&gt;.pdf<input type="file" accept="application/pdf" data-kind="pp" hidden></label>${d && d.meta.track ? `<div class="small muted" style="margin-top:8px">${esc(d.meta.track)} (${esc(d.meta.track_code || '')}) · ${esc(d.meta.date || '')} · ${d.roster.length} races</div>` : ''}<label class="drop" style="margin-top:10px">Equibase changes: the day's <b>late-changes XML</b> (one file, every track; applied to every card of that date) or this track's <b>Today's Race Day Changes</b> page saved as HTML<br><span class="small">fills the scratch list; records track condition, rail, jockey changes, off-turf and pools not offered</span><input type="file" accept=".xml,text/xml,application/xml,.html,.htm,text/html" data-kind="changes" hidden></label>${f.changes && st.changes ? `<div class="small muted" style="margin-top:6px">changes: ${esc(st.changes.track || '')} · updated ${esc(st.changes.updated || '')} · ${esc(Object.entries(st.changes.conditions || {}).map(([k, v]) => k + ' ' + v).join(', '))}${st.changes.first_post ? ' · first post ' + esc(st.changes.first_post) : ''}</div>` : ''}${f.pp ? '<button class="btn small" type="button" id="btnReparse" style="margin-top:8px">Re-read PPs and re-run picks</button><div class="small muted" style="margin-top:4px">The PDF is re-read on its own when it is newer than the cached card or the parser has changed.</div>' : ''}</div>
      <div class="card"><div style="display:flex;justify-content:space-between;align-items:center"><h2>2 · Power Play quick sheet</h2><span class="chip ${f.sheet ? 'good' : ''}">${f.sheet ? 'loaded' : 'optional'}</span></div><label class="drop" style="margin-top:10px">Drop or choose &lt;card&gt;q.pdf<br><span class="small">turns on the key-race rule and the Brisnet benchmark</span><input type="file" accept="application/pdf" data-kind="sheet" hidden></label></div>
      <div class="card"><div style="display:flex;justify-content:space-between;align-items:center"><h2>3 · TimeformUS PPs</h2><span class="chip ${f.timeform ? 'good' : ''}">${f.timeform ? 'loaded' : 'optional'}</span></div><label class="drop" style="margin-top:10px">Drop or choose the TimeformUS PP PDF for this card<br><span class="small">read beside the Brisnet figures (TF rank / Top Fig column, Timeform picks); the rules do not use it; another track's or day's file is refused</span><input type="file" accept="application/pdf" data-kind="timeform" hidden></label></div>
      <div class="card"><div style="display:flex;justify-content:space-between;align-items:center"><h2>4 · Racing Dudes picks</h2><span class="chip ${f.racing_dudes ? 'good' : ''}">${f.racing_dudes ? 'loaded' : 'optional'}</span></div><label class="drop" style="margin-top:10px">Drop the saved <b>Racing Dudes</b> picks dashboard (one page, every track; Save as "Webpage, HTML only")<br><span class="small">applied to every loaded card of the dates on the page; shown beside the engine's rank and scored in the back-test; no rule reads it</span><input type="file" accept=".html,.htm,text/html" data-kind="racingdudes" hidden></label></div>
      <div class="card"><div style="display:flex;justify-content:space-between;align-items:center"><h2>3 · Results</h2><span class="chip ${((f.charts || []).length + (f.pngs || []).length) ? 'good' : ''}">${(f.charts || []).length} charts · ${(f.pngs || []).length} screenshots</span></div>
        <label class="drop" style="margin-top:10px"><b>Result charts (PDF)</b> — best: drop them as downloaded (20261106BELUSA1.pdf) or as r1.pdf …<br><span class="small">every finisher, final odds, condition, comments; no OCR needed</span><input type="file" accept="application/pdf" multiple data-kind="chart" hidden></label>
        <label class="drop" style="margin-top:8px">Payout-page screenshots named r1.png, r2.png …<br><span class="small">read by OCR; a chart for the same race wins</span><input type="file" accept="image/png" multiple data-kind="png" hidden></label>
        <div class="small muted" style="margin-top:8px">${(f.charts || []).concat(f.pngs || []).join(' · ')}</div>
        ${((f.charts || []).length || (f.pngs || []).length) ? '<button class="btn small" type="button" id="btnReread" style="margin-top:8px">Re-read all results files</button>' : ''}</div></div>
    ${llmCard(d)}
    <div class="card" style="margin-top:16px"><h2>Scratches</h2><div class="filters" style="margin-top:8px"><input type="text" id="scrText" style="flex:1 1 420px" value="${esc(scratchText())}" placeholder="2:10, 4:2, 4:11, 7:13" aria-label="Scratch list"><button class="btn primary" type="button" id="btnApply">Apply and re-run picks</button></div><div class="small muted" style="margin-top:8px">race:program pairs; also-eligibles draw in automatically; 4:+12 = AE/MTO #12 officially in, 4:-12 = held out; or tick horses on the Desk.</div></div>
    <div class="grid2" style="margin-top:16px"><div class="card"><h2>Runs kept for this card</h2><div class="small muted">Every run is frozen in data/out/snapshots; "pre-race" runs are the ones the analysis is scored on.</div><table style="margin-top:8px"><thead><tr><th>When</th><th>Kind</th><th>Races before / after cutoff</th><th>Scratches</th><th>Profile</th></tr></thead><tbody>${(st.runs || []).slice().reverse().map(r => `<tr><td class="muted">${esc(r.at)}</td><td>${esc(r.kind || '')}</td><td class="small">${esc(r.timing || '')}</td><td>${esc(r.scratches || '—')}</td><td>${esc(r.profile || '')}</td></tr>`).join('') || '<tr><td colspan="5" class="muted">none yet</td></tr>'}</tbody></table></div>
    <div class="card"><h2>Activity</h2><table style="margin-top:8px"><thead><tr><th>When</th><th>Step</th><th>Outcome</th></tr></thead><tbody>${(st.activity || []).slice().reverse().map(a => `<tr><td class="muted">${esc(a.at)}</td><td>${esc(a.step)}</td><td>${esc(a.outcome)}</td></tr>`).join('') || '<tr><td colspan="3" class="muted">nothing yet</td></tr>'}</tbody></table></div></div>`;
  m.querySelectorAll('input[type=file]').forEach(inp => inp.onchange = () => upload(inp.dataset.kind, inp.files));
  m.querySelectorAll('.drop').forEach(z => { z.ondragover = e => { e.preventDefault(); }; z.ondrop = e => { e.preventDefault(); upload($('input', z).dataset.kind, e.dataTransfer.files); }; });
  const ls = $('#btnLlmSubmit', m); if (ls) ls.onclick = async () => { ls.disabled = true; ls.textContent = 'Sending…'; try { const j = await api('/api/llm/submit', { method: 'POST', body: JSON.stringify({ card: S.card }) }); toast(j.batch_id ? `Sent ${j.submitted.join(', ')} (${j.date}) to the LLM - batch ${j.batch_id}. Collect the answers when it finishes (usually within the hour).` + (Object.keys(j.skipped).length ? ' Skipped: ' + Object.entries(j.skipped).map(([c, w]) => c + ' (' + w + ')').join('; ') : '') : 'Nothing sent: ' + Object.entries(j.skipped).map(([c, w]) => c + ' (' + w + ')').join('; '), 12000); } catch (e) { toast('LLM submit failed: ' + e.message, 10000); } await loadCard(S.card); };
  const lc = $('#btnLlmCollect', m); if (lc) lc.onclick = async () => { lc.disabled = true; lc.textContent = 'Collecting…'; try { const j = await api('/api/llm/collect', { method: 'POST', body: '{}' }); const pend = Object.values(j.pending || {}); toast((j.done.length ? 'LLM picks received: ' + j.done.join(', ') : 'No finished batches yet') + (Object.keys(j.errors).length ? ' · errors: ' + Object.entries(j.errors).map(([c, w]) => c + ' (' + w + ')').join('; ') : '') + (pend.length ? ' · still running: ' + pend.map(p => p.cards.join(', ') + ' (' + p.status + ')').join('; ') : ''), 12000); } catch (e) { toast('LLM collect failed: ' + e.message, 10000); } await loadCard(S.card); };
  const rr = $('#btnReread', m); if (rr) rr.onclick = async () => { rr.disabled = true; rr.textContent = 'Reading…'; try { S.data = await api('/api/cards/' + encodeURIComponent(S.card) + '/ocr', { method: 'POST', body: JSON.stringify({ force: true }) }); toast('All results files re-read'); } catch (e) { toast('Re-read failed: ' + e.message, 8000); } render(); };
  const rp = $('#btnReparse', m); if (rp) rp.onclick = async () => { rp.disabled = true; rp.textContent = 'Re-reading…'; try { S.data = await api('/api/cards/' + encodeURIComponent(S.card) + '/run', { method: 'POST', body: JSON.stringify({ scratches: scratchText(), reparse: true }) }); S.dirty = false; toast('PPs re-read: ' + S.data.state.runs.at(-1).notes.at(-1)); } catch (e) { toast('Re-read failed: ' + e.message, 8000); } render(); };
  $('#btnApply', m).onclick = async () => { S.scratches = parseScratches($('#scrText', m).value); await runPicks(); S.screen = 'desk'; location.hash = '#desk'; render(); };
}
async function upload(kind, files) {
  const card = ($('#newCard') && $('#newCard').value.trim()) || S.card;
  if (!card) return toast('Type a card code first (e.g. gpx1107y)');
  for (const file of files) {
    const fd = new FormData(); fd.append('card', card); fd.append('kind', kind); fd.append('file', file, file.name);
    try { const r = await fetch('/api/upload', { method: 'POST', body: fd }); const j = await r.json(); if (j.error) throw new Error(j.error); toast((j.saved.length ? 'Saved ' + j.saved.join(', ') : 'Nothing replaced') + (j.kept && j.kept.length ? ' · kept the page already loaded for ' + j.kept.map(k => k.date + ' (' + k.reason + ')').join('; ') : '') + (j.applied && j.applied.length ? (kind === 'racingdudes' ? ' · Racing Dudes picks for ' : ' · changes applied to ') + j.applied.map(a => a.card + (a.scratches ? ' (scratches ' + a.scratches + ')' : '') + (a.races ? ' (' + a.races + ' races)' : '')).join('; ') : (j.tracks && j.tracks.length ? ' · tracks in the file: ' + j.tracks.join(', ') + ' (no loaded card matches by date)' : '')), 9000); }
    catch (e) { toast('Upload failed: ' + e.message, 7000); }
  }
  await loadCards(); await loadCard(card);
}

// ------------------------------------------------------------------ Analysis screen
function sourcesPanel(C) {
  if (!C) return '';
  if (C.error) return `<div class="card" style="margin-top:14px"><h2>Picks sources against the engine</h2><p class="neg">${esc(C.error)}</p></div>`;
  const names = { racing_dudes: 'Racing Dudes', timeform: 'Timeform', llm: 'LLM' };
  const order = ['WIN', 'PLACE', 'SHOW', 'EXACTA', 'TRIFECTA', 'SUPERFECTA', 'DOUBLE', 'PICK3', 'PICK4'];
  const label = t => ({ PICK3: 'Pick 3 (tracked)', PICK4: 'Pick 4 (tracked)' }[t] || t.charAt(0) + t.slice(1).toLowerCase());
  const roi = d => d && d.roi != null ? `<span class="${d.roi >= 0 ? 'pos' : 'neg'}">${d.roi >= 0 ? '+' : ''}${Math.round(d.roi * 100)}%</span>` : '';
  const cells = d => d && d.bets ? `<td>${d.bets}</td><td>${d.won}</td><td>${money(d.cost)}</td><td>${money(d.ret)}</td><td>${roi(d)}</td>` : '<td class="muted">–</td><td></td><td></td><td></td><td></td>';
  const blocks = Object.entries(C.sources || {}).map(([k, s]) => {
    if (!s.races) return `<div style="margin-top:10px"><b>${names[k] || k}</b> <span class="small muted">· no races yet with its picks in the pre-race run and a result</span></div>`;
    const rows = order.filter(t => s.by_type[t] || s.engine_by_type[t]).map(t => `<tr><td>${label(t)}</td>${cells(s.by_type[t])}${cells(s.engine_by_type[t])}</tr>`).join('');
    return `<div style="margin-top:12px"><b>${names[k] || k}</b> <span class="small muted">· ${s.races} races on ${s.cards} cards</span><div class="scroll"><table><thead><tr><th>Bet</th><th colspan="5">${names[k] || k}: bets · won · cost · return · result</th><th colspan="5">Engine on the same races</th></tr></thead><tbody>${rows}<tr><td><b>Counted total</b></td>${cells(s.total)}${cells(s.engine_total)}</tr></tbody></table></div></div>`;
  }).join('');
  return `<div class="card" style="margin-top:14px"><h2>Picks sources against the engine, by bet type</h2><div class="small muted" style="margin-top:6px">${esc(C.note || '')}</div>${blocks}</div>`;
}
function bestBetsPanel(B) {
  if (!B) return '';
  if (B.error) return `<div class="card" style="margin-top:14px"><h2>Best bets of the day: record</h2><p class="neg">${esc(B.error)}</p></div>`;
  if (!B.all || !B.all.bets) return '';
  const roi = t => t.roi == null ? '' : `<span class="${t.roi >= 0 ? 'pos' : 'neg'}">${t.roi >= 0 ? '+' : ''}${Math.round(t.roi * 100)}%</span>`;
  const line = (k, t) => `<tr><td><b>${esc(k)}</b></td><td>${t.bets}</td><td>${t.won}</td><td>${t.itm}</td><td>${money(t.cost)}</td><td>${money(t.return)}</td><td>${roi(t)}</td></tr>`;
  const head = '<thead><tr><th></th><th>Bets</th><th>Won</th><th>In the money</th><th>Cost</th><th>Return</th><th>Result</th></tr></thead>';
  const recent = (B.rows || []).slice(-20).reverse().map(r => `<tr><td class="small">${esc(r.date || '')}</td><td><a href="#desk" data-card="${esc(r.card)}">${esc(r.track || r.card)}</a> R${r.race_no}</td><td>#${esc(r.pgm)} ${esc(r.name || '')}</td><td>${esc(r.ml_odds || '')}</td><td>${r.final_odds != null ? r.final_odds + '-1' : ''}${r.price_met === false ? ' <span class="muted">(under the minimum)</span>' : ''}</td><td>${r.won ? '<span class="pos">WON ' + money(r.win_payoff) + '</span>' : (r.itm ? 'in the money' : '<span class="muted">lost</span>')}</td></tr>`).join('');
  return `<div class="card" style="margin-top:14px"><div style="display:flex;flex-wrap:wrap;justify-content:space-between;gap:8px;align-items:center"><h2>Best bets of the day: record</h2><span class="small muted">${esc(B.label)} · ${B.cards} cards, ${esc(B.first_date || '')} to ${esc(B.last_date || '')}</span></div>
    <div class="small muted" style="margin-top:6px">Rule: ${esc(B.rule)}. Winners passed because they went off under the minimum price: ${B.passed_winners}.</div>
    <div class="grid2" style="margin-top:8px"><div><div class="scroll"><table>${head}<tbody>${line('All best bets', B.all)}${line('Final odds met the minimum', B.at_price)}${Object.entries(B.by_track).map(([k, t]) => line(k, t)).join('')}</tbody></table></div></div>
    <div><div class="scroll"><table>${head}<tbody>${Object.entries(B.by_date).reverse().map(([k, t]) => line(k, t)).join('')}</tbody></table></div></div></div>
    <div class="small muted" style="margin-top:10px;font-weight:600">LATEST BEST BETS</div><div class="scroll"><table><thead><tr><th>Date</th><th>Race</th><th>Horse</th><th>Morning line</th><th>Final odds</th><th>Result</th></tr></thead><tbody>${recent}</tbody></table></div></div>`;
}
function anglesPanel(G) {
  if (!G || G.error || !(G.rows || []).length) return G && G.error ? `<div class="card" style="margin-top:14px"><h2>Angles</h2><p class="neg">${esc(G.error)}</p></div>` : '';
  const r = G.races || {}, basis = Object.entries(r.basis || {}).map(([k, v]) => k + ' ' + v).join(', ');
  const rows = G.rows.map(d => `<tr><td class="small muted">${esc(d.kind)}</td><td>${esc(d.label)}</td><td>${d.fired}</td><td>${d.won}</td><td>${d.win_pct}%</td><td>${d.itm_pct}%</td><td class="${d.roi >= 0 ? 'pos' : 'neg'}">${d.roi != null ? (d.roi >= 0 ? '+' : '') + Math.round(d.roi * 100) + '%' : ''}</td></tr>`).join('');
  return `<div class="card" style="margin-top:14px"><div style="display:flex;flex-wrap:wrap;justify-content:space-between;gap:8px;align-items:center"><h2>Angles: track condition and race type</h2><span class="small muted">measured, no points · ${r.total || 0} races · ${r.off_condition || 0} on an off surface${basis ? ' (condition from ' + esc(basis) + ')' : ''}</span></div>
    <div class="scroll" style="margin-top:8px"><table><thead><tr><th>Kind</th><th>Angle</th><th>Horses</th><th>Won</th><th>Win %</th><th>In the money %</th><th>Flat $2 win</th></tr></thead><tbody>${rows}</tbody></table></div>
    <div class="small muted" style="margin-top:6px">${esc(G.note || '')}</div></div>`;
}
function evaluationPanel(E) {
  if (!E) return '';
  if (E.error) return `<div class="card" style="margin-top:14px"><h2>Calibration and data watch</h2><p class="neg">${esc(E.error)}</p></div>`;
  const w = E.data_watch || { gates: {} }, cmp = E.compare || {};
  const ci = c => c ? `${c[0]}–${c[1]}` : '';
  const rows = ['market', 'model', 'blend', 'final_market'].map(k => cmp[k]).filter(Boolean).map(m => `<tr><td>${esc(m.label)}</td><td>${m.races}</td><td><b>${m.log_loss}</b> <span class="small muted">${ci(m.ci && m.ci.log_loss_95)}</span></td><td>${m.brier}</td><td>${Math.round(m.top_prob_hit_rate * 100)}% (${m.top_prob_hits}) <span class="small muted">${ci(m.top_hit_wilson_95 && m.top_hit_wilson_95.map(x => Math.round(x * 100) + '%'))}</span></td><td>${m.uniform_log_loss}</td><td>${m.market_gap ? m.market_gap.mean_abs_gap : ''}</td></tr>`).join('');
  const gates = Object.entries(w.gates || {}).map(([k, g]) => `<tr><td><b>${esc(k)}</b><div class="small muted">${esc(g.capability || '')}</div></td><td>${g.threshold} <span class="small muted">${esc(g.unit || '')}</span></td><td><b>${g.have}</b></td><td>${g.short_by}</td><td><span class="chip ${g.status === 'GATE_MET_AWAITING_OWNER_REVIEW' ? 'good' : 'warn'}">${esc(g.status)}</span>${g.per_circuit ? '<div class="small muted" title="' + esc(g.basis || '') + '">circuits: ' + Object.entries(g.per_circuit).map(([c, v]) => c + ' ' + v.have + ' (' + Object.entries(v.tracks).map(([t, n]) => t + ' ' + n).join(', ') + ')').join(' · ') + '</div>' : (g.per_track ? '<div class="small muted">' + Object.entries(g.per_track).map(([t, v]) => t + ' ' + v.have).join(' · ') + '</div>' : '')}</td></tr>`).join('');
  const rel = (E.reliability && E.reliability.blend) || [];
  const relRows = rel.map(b => `<tr><td>${esc(b.bin)}</td><td>${b.horses}</td><td>${(b.mean_predicted * 100).toFixed(1)}%</td><td>${(b.observed * 100).toFixed(1)}%</td><td>${b.wins}</td></tr>`).join('');
  const bl = E.blends || {};
  const blRows = (bl.rows || []).map(r => `<tr><td>${r.ml_weight}</td><td>${r.early_log_loss}</td><td>${r.late_log_loss}</td></tr>`).join('');
  return `<div class="card" style="margin-top:14px"><div style="display:flex;flex-wrap:wrap;justify-content:space-between;gap:8px;align-items:center"><h2>Calibration and data watch</h2><span class="small muted">unit: races · pre-race predictions only · probability floor ${E.floor} · nothing fitted on the races it is scored on</span></div>
    <div class="small muted" style="margin-top:6px">${E.races} races on ${E.cards} cards (${esc(E.first_date || '')} to ${esc(E.last_date || '')}); ${(E.coverage || {}).races_before_cutoff || 0} predicted before the cutoff, ${(E.coverage || {}).races_after_cutoff || 0} after; ${(E.coverage || {}).races_with_final_odds || 0} with final odds on the chart.</div>
    <div class="scroll" style="margin-top:8px"><table><thead><tr><th>Vector</th><th>Races</th><th>Log loss (95% CI)</th><th>Brier</th><th>Top-prob hit rate</th><th>Uniform</th><th>Gap to final odds</th></tr></thead><tbody>${rows}</tbody></table></div>
    <div class="grid2" style="margin-top:12px"><div><div class="small muted" style="font-weight:600">RELIABILITY · engine blend, every horse binned by predicted win chance</div><div class="scroll"><table><thead><tr><th>Bin</th><th>Horses</th><th>Predicted</th><th>Observed</th><th>Wins</th></tr></thead><tbody>${relRows}</tbody></table></div></div>
    <div><div class="small muted" style="font-weight:600">CANDIDATE BLENDS · morning-line weight, chosen on the early half, reported on the late half</div>${blRows ? `<div class="scroll"><table><thead><tr><th>ML weight</th><th>Early log loss</th><th>Late log loss</th></tr></thead><tbody>${blRows}</tbody></table></div><div class="small muted">${esc(bl.note || '')} Chosen on early: ${bl.chosen_on_early} → late ${bl.reported_on_late}. Configured weight unchanged.</div>` : `<p class="muted">${esc(bl.note || 'not enough races')}</p>`}</div></div>
    <div class="small muted" style="margin-top:12px;font-weight:600">DATA WATCH · counts against the owner's thresholds (rules_config.json → data_watch)</div><div class="scroll"><table><thead><tr><th>Gate</th><th>Needs</th><th>Have</th><th>Short by</th><th>Status</th></tr></thead><tbody>${gates}</tbody></table></div>
    ${E.deferred ? `<div class="small muted" style="margin-top:8px">Deferred models: ${E.deferred.map(d => esc(d.model) + ' (' + esc(d.gate) + ': ' + d.have + '/' + d.threshold + ')').join(' · ')}</div>` : ''}
  </div>`;
}
async function renderAnalysis(m) {
  if (!S.analysis) { m.innerHTML = '<div class="card muted">Loading…</div>'; try { S.analysis = await api('/api/analysis'); } catch (e) { m.innerHTML = '<div class="card neg">' + esc(e.message) + '</div>'; return; } }
  const A = S.analysis, F = S.filters;
  if (!A.rollup) { m.innerHTML = '<div class="card"><h2>Wagering analysis</h2><p class="muted">No card has both a run and results yet. Run picks, enter results, then come back.</p></div>'; return; }
  const passedRows = A.rows.filter(x => x.placed === false).length;
  const rows = A.rows.filter(x => x.placed !== false && !x.tracked_only).filter(x => (!F.track || x.track === F.track) && (!F.type || x.type === F.type) && (!F.conf || x.confidence === F.conf) && (!F.from || (x.date || '') >= F.from) && (!F.to || (x.date || '') <= F.to));
  const agg = key => { const g = {}; rows.forEach(x => { const k = key(x); const d = g[k] = g[k] || { bets: 0, hits: 0, misses: 0, unknown: 0, cost: 0, ret: 0 }; d.bets++; if (!x.known) { d.unknown++; return; } x.hit ? d.hits++ : d.misses++; d.cost += x.cost; d.ret += x.ret || 0; }); return g; };
  const byTrack = agg(x => x.track || '?'), byType = agg(x => x.type), byConf = agg(x => x.confidence || '?');
  const all = Object.values(byTrack).reduce((a, d) => ({ bets: a.bets + d.bets, hits: a.hits + d.hits, misses: a.misses + d.misses, unknown: a.unknown + d.unknown, cost: a.cost + d.cost, ret: a.ret + d.ret }), { bets: 0, hits: 0, misses: 0, unknown: 0, cost: 0, ret: 0 });
  const roi = d => d.cost ? (d.ret - d.cost) / d.cost : null, roiCell = d => { const r = roi(d); return r == null ? '' : `<span class="${r >= 0 ? 'pos' : 'neg'}">${r >= 0 ? '+' : ''}${Math.round(r * 100)}%</span>`; };
  const series = Object.entries(byTrack).map(([t, d]) => ({ track: t, hits: d.hits, misses: d.misses })).concat([{ track: 'ALL', hits: all.hits, misses: all.misses }]);
  const max = Math.max(1, ...series.map(s => s.hits + s.misses));
  const tracks = [...new Set(A.rows.map(x => x.track).filter(Boolean))], types = [...new Set(A.rows.map(x => x.type))], confs = [...new Set(A.rows.map(x => x.confidence).filter(Boolean))];
  const opt = (list, cur) => '<option value="">All</option>' + list.map(v => `<option ${v === cur ? 'selected' : ''}>${esc(v)}</option>`).join('');
  const tbl = (g, label) => `<table><thead><tr><th>${label}</th><th>Bets</th><th>Hits</th><th>Misses</th><th>Unknown</th><th>Cost</th><th>Return</th><th>ROI</th></tr></thead><tbody>${Object.entries(g).map(([k, d]) => `<tr><td><b>${esc(k)}</b></td><td>${d.bets}</td><td>${d.hits}</td><td>${d.misses}</td><td>${d.unknown}</td><td>${money(d.cost)}</td><td>${money(d.ret)}</td><td>${roiCell(d)}</td></tr>`).join('')}</tbody></table>`;
  const cardsTbl = A.cards.map(c => `<tr><td><a href="#desk" data-card="${esc(c.card)}"><b>${esc(c.card)}</b></a></td><td>${esc(c.track || '')}</td><td class="small muted">${esc(c.basis || '')}</td><td>${c.races}</td><td>${c.top_pick_wins}</td><td>${c.winner_in_top3}</td><td>${c.hits} / ${c.bets}</td><td>${Object.entries(c.multirace).map(([k, v]) => k + (v ? ' hit' : ' miss')).join(' · ') || '—'}</td><td class="${c.ret - c.cost >= 0 ? 'pos' : 'neg'}">${money(c.ret - c.cost)}</td></tr>`).join('');
  const b = A.benchmark;
  m.innerHTML = `<div style="display:flex;flex-wrap:wrap;align-items:flex-end;gap:12px"><div><h1>Wagering analysis</h1><div class="muted">Every suggested wager at its unit stake (${esc(A.units_text || unitsText(A.units))}), other wagers counted as bets placed, across every card with results on file.</div></div>
    <div class="filters" style="margin-left:auto"><label class="field">From <input type="text" id="fFrom" value="${esc(F.from || '')}" placeholder="2026-11-01" style="width:120px"></label><label class="field">To <input type="text" id="fTo" value="${esc(F.to || '')}" placeholder="2026-11-30" style="width:120px"></label><label class="field">Track <select id="fTrack">${opt(tracks, F.track)}</select></label><label class="field">Bet <select id="fType">${opt(types, F.type)}</select></label><label class="field">Confidence <select id="fConf">${opt(confs, F.conf)}</select></label></div></div>
    <div class="kpis" style="margin-top:14px">${[['CARDS · RACES', A.cards.length + ' · ' + A.cards.reduce((n, c) => n + c.races, 0), ''], ['TOP PICK WON', A.cards.reduce((n, c) => n + c.top_pick_wins, 0) + ' / ' + A.cards.reduce((n, c) => n + c.races, 0), ''], ['WINNER IN TOP 3', A.cards.reduce((n, c) => n + c.winner_in_top3, 0) + ' / ' + A.cards.reduce((n, c) => n + c.races, 0), ''], ['BETS (FILTERED)', all.bets, all.hits + ' successful · ' + all.misses + ' unsuccessful' + (passedRows ? ' · ' + passedRows + ' win bets passed (price)' : '')], ['STAKED · RETURNED', money(all.cost) + ' · ' + money(all.ret), A.rollup.tracked_multirace && A.rollup.tracked_multirace.tickets ? 'Pick 3/4: ' + A.rollup.tracked_multirace.hits + ' of ' + A.rollup.tracked_multirace.tickets + ' tickets hit, tracked not counted' : ''], ['ROI', roi(all) == null ? '—' : (roi(all) >= 0 ? '+' : '') + Math.round(roi(all) * 100) + '%', A.cards.length < 5 ? 'few cards: not yet meaningful' : '']].map(([l, v, s]) => `<div class="card kpi"><div class="l">${l}</div><div class="v">${v}</div><div class="s">${s}</div></div>`).join('')}</div>
    ${evaluationPanel(A.evaluation)}
    ${bestBetsPanel(A.best_bets)}
    ${sourcesPanel(A.sources)}
    ${anglesPanel(A.angles)}
    <div class="card" style="margin-top:14px"><div style="display:flex;flex-wrap:wrap;justify-content:space-between;gap:8px;align-items:center"><h2>Bets won and lost, by track</h2><div class="legend" aria-label="Legend"><span><span class="sw" style="background:var(--hit)"></span>successful</span><span><span class="sw" style="background:var(--miss)"></span>unsuccessful</span></div></div>
      <div class="bars" style="margin-top:12px">${series.map(s => `<div class="bar"><div class="t">${esc(s.track)}</div><div class="seg" title="${esc(s.track)}: ${s.hits} successful, ${s.misses} unsuccessful"><div style="background:var(--hit);width:${(100 * s.hits / max).toFixed(1)}%"></div><div style="background:var(--miss);width:${(100 * s.misses / max).toFixed(1)}%"></div></div><div class="c">${s.hits} won · ${s.misses} lost · ${s.hits + s.misses} bets</div></div>`).join('')}</div><div class="small muted" style="margin-top:8px">scale 0 to ${max} bets; the By-track table is the same data</div></div>
    <div class="grid2" style="margin-top:14px"><div class="card"><h2>By bet type</h2>${tbl(byType, 'Bet')}</div><div class="card"><h2>By track and by confidence</h2>${tbl(byTrack, 'Track')}<div style="height:10px"></div>${tbl(byConf, 'Confidence')}${b.races ? `<div class="soft" style="margin-top:10px">Engine vs Brisnet Power Play over ${b.races} races with a sheet: engine top pick won ${b.engine_wins}, Brisnet top pick won ${b.brisnet_wins} (winner in its Top 3: ${b.brisnet_top3}), Best Bets ${b.best_bet_wins}/${b.best_bets}.</div>` + (b.rd_races ? `<div class="soft" style="margin-top:8px">Engine vs Racing Dudes over ${b.rd_races} races with their picks: engine top pick won ${b.rd_engine_wins}, their win pick won ${b.rd_wins} (winner in their four: ${b.rd_top4}), Likely Winner ${b.rd_likely_wins}/${b.rd_likely}.</div>` : '') : ''}</div></div>
    <div class="grid2" style="margin-top:14px"><div class="card"><h2>By rule — when the rule fired, how often that horse won</h2><div class="scroll"><table><thead><tr><th>Rule</th><th>Sign</th><th>Fired</th><th>Won</th><th>Win %</th><th>ITM %</th></tr></thead><tbody>${A.rules.map(r => `<tr style="${r.fired < 20 ? 'color:#8A8A94' : ''}"><td><b style="color:var(--accent)">${esc(r.rule)}</b></td><td>${esc(r.sign)}</td><td>${r.fired}</td><td>${r.won}</td><td><b>${r.win_pct}%</b></td><td>${r.itm_pct}%</td></tr>`).join('')}</tbody></table></div><div class="small muted" style="margin-top:6px">grey rows have under 20 firings</div></div>
    <div class="card"><h2>Cards</h2><div class="scroll"><table><thead><tr><th>Card</th><th>Track</th><th>Basis</th><th>Races</th><th>Top pick won</th><th>Top 3</th><th>Bets hit</th><th>Pick 3 / 4</th><th>Net</th></tr></thead><tbody>${cardsTbl}</tbody></table></div></div></div>`;
  ['fFrom', 'fTo', 'fTrack', 'fType', 'fConf'].forEach(id => { const el = $('#' + id, m); el.onchange = () => { S.filters = { from: $('#fFrom', m).value, to: $('#fTo', m).value, track: $('#fTrack', m).value, type: $('#fType', m).value, conf: $('#fConf', m).value }; renderAnalysis(m); }; });
  m.querySelectorAll('a[data-card]').forEach(a => a.onclick = async e => { e.preventDefault(); S.screen = 'desk'; location.hash = '#desk'; $('#cardSelect').value = a.dataset.card; await loadCard(a.dataset.card); });
}

// ------------------------------------------------------------------ boot
function route() { const h = (location.hash || '#desk').slice(1); S.screen = ['desk', 'load', 'analysis'].includes(h) ? h : 'desk'; if (S.screen === 'analysis') S.analysis = null; render(); }
window.addEventListener('hashchange', route);
$('#cardSelect').onchange = e => loadCard(e.target.value);
$('#btnRun').onclick = runPicks;
$('#btnProcess').onclick = processResults;
(async () => { try { await loadCards(); if (S.card) await loadCard(S.card); } catch (e) { toast(e.message, 8000); } route(); })();
