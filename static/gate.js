/*
  gate.js  |  GATE MONITOR: Entry panel (left) and Exit panel (right)

  The page asks the server for both stations' state once a second
  (/api/stations). Each panel runs on its own: its own camera preview,
  pop-ups, 10-second transaction display, barrier controls and notifications.

  The camera stations (station.py) read plates and send them to the server;
  the server decides and records. This page only shows the result and lets
  the guard handle what needs a person: typing a plate the camera could not
  read, choosing a visitor's category, overrides, corrections and the
  manual Open / Close commands (software status only, no barrier hardware yet).
*/
'use strict';

const GATE_HOLD = 10;          // seconds a finished transaction stays on the panel
const OVERRIDE_SECONDS = 600;  // the server accepts an override for 10 minutes
const NOTE_LIMIT = 4;
const STATION_NAMES = { ENTRY: 'Entry gate', EXIT: 'Exit gate' };
const newPanel = () => ({ form: null, dismissed: 0, notes: [], seen: false, lastEvent: null, lastCam: null, lastPending: null });
const G = { data: null, offset: 0, panels: { ENTRY: newPanel(), EXIT: newPanel() } };

const isDenied = r => String(r).startsWith('DENIED');
const evAge = ev => (Date.now() + G.offset - new Date(ev.created_at)) / 1000;
const patch = (el, html) => { if (el && el._h !== html) { el.innerHTML = html; el._h = html; } };

/* what the panel says about a transaction */
function describe(ev) {
  const cat = ev.category ? catLabel(ev.category) : '';
  const who = ev.is_visitor ? 'Visitor' : ev.owner_name;
  const by = ev.account_username ? ` by ${ev.account_username}` : '';
  switch (ev.result) {
    case 'ALLOWED':
      if (ev.direction === 'EXIT') return ['good', 'check', 'Exit allowed', 'Parking session completed. Gate opened.', 'Exit allowed'];
      return ev.is_visitor ? ['good', 'check', 'Visitor entry', 'Visitor parking session started. Gate opened.', 'Visitor entry']
        : ['good', 'check', 'Entry allowed', `Registered vehicle of ${who}. Gate opened.`, 'Entry allowed'];
    case 'DENIED_DUPLICATE': return ['bad', 'alert', 'Duplicate entry', 'This vehicle is already inside. Gate stays closed.', 'Entry denied: already inside'];
    case 'DENIED_CAPACITY': return ['bad', 'alert', 'Parking full', `No ${cat ? cat.toLowerCase() : ''} spaces left. Gate stays closed.`, 'Entry denied: parking full'];
    case 'DENIED_NO_SESSION': return ['bad', 'alert', 'No Active Parking Session Found', 'This plate has no entry on record. Gate stays closed.', 'Exit denied: no active parking session'];
    case 'OVERRIDE_DUPLICATE': return ['warn', 'shield', 'Override: duplicate entry', `Allowed${by}. Reason: ${ev.reason || '—'}`, 'Duplicate entry overridden'];
    case 'OVERRIDE_CAPACITY': return ['warn', 'shield', 'Override: capacity', `Allowed${by}. Reason: ${ev.reason || '—'}`, 'Capacity overridden'];
    case 'OVERRIDE_NO_SESSION': return ['warn', 'shield', 'Override: no active session', `Exit allowed${by}. Reason: ${ev.reason || '—'}`, 'Invalid exit overridden'];
  }
  return ['idle', 'info', ev.result, '', ev.result];
}

/* ---------- notifications on the panel ---------- */
function note(name, kind, text) {
  const P = G.panels[name];
  P.notes.unshift({ kind, text, t: new Date() });
  P.notes.length = Math.min(P.notes.length, NOTE_LIMIT);
}
function watch(name, st) {
  const P = G.panels[name], ev = st.last_event, pend = st.pending;
  const camKey = st.enabled ? st.camera : 'OFF';
  if (P.seen) {
    if (ev && ev.id !== (P.lastEvent && P.lastEvent.id)) {
      const [kind, , , , msg] = describe(ev);
      note(name, kind, `${msg}: ${ev.plate}${ev.source === 'MANUAL' ? ' (manual entry)' : ''}`);
    }
    if (camKey !== P.lastCam) {
      if (camKey === 'OK') note(name, 'good', P.lastCam === 'OFF' ? 'Camera on' : 'Camera connected');
      else if (camKey === 'DISCONNECTED') note(name, 'bad', 'Camera disconnected. Manual operation: use Manual entry.');
      else if (camKey === 'OFFLINE') note(name, 'bad', 'Station offline. Manual operation: use Manual entry.');
    }
    const pk = pend ? pend.type + pend.since : null;
    if (pk && pk !== P.lastPending) note(name, 'warn', pend.type === 'MANUAL_PLATE' ? 'Manual plate entry required' : `Choose the vehicle category for ${pend.plate}`);
    P.lastPending = pk;
  } else {
    if (camKey === 'DISCONNECTED' || camKey === 'OFFLINE') note(name, 'bad', `${camKey === 'OFFLINE' ? 'Station offline' : 'Camera disconnected'}. Manual operation: use Manual entry.`);
    P.lastPending = pend ? pend.type + pend.since : null;
  }
  P.seen = true; P.lastEvent = ev; P.lastCam = camKey;
}
OFFLINE_HOOKS.push(off => {
  if (S.page !== 'gate') return;
  for (const n of Object.keys(G.panels)) note(n, off ? 'bad' : 'good', off ? 'Backend/network disconnected' : 'Connection restored');
  paint();
});

/* ---------- page ---------- */
PAGES.gate = {
  title: 'Gate monitor', icon: 'camera', every: 1000, modalPoll: true,
  async load() {
    try {
      const d = await api('/api/stations');
      G.offset = new Date(d.server_time) - Date.now();
      G.data = d;
      for (const n of Object.keys(G.panels)) if (d.stations[n]) watch(n, d.stations[n]);
    } catch (e) { if (e.status === 401) return; }
    if (S.page === 'gate') paint();
  },
  leave() {
    $$('.gcam img').forEach(i => i.removeAttribute('src'));  // stop the camera streams
  },
  render() {
    const panel = n => `<section class="card gpanel" id="gp-${n}" aria-labelledby="gh-${n}">
      <header class="ghead"><h2 id="gh-${n}">${ic(n === 'ENTRY' ? 'entry' : 'exit')}<span data-p="title">${STATION_NAMES[n]}</span></h2><span class="gpills" data-p="pills"></span></header>
      <div class="gcam"><img data-p="preview" alt="Live camera, ${STATION_NAMES[n]}" hidden><div class="gcam-msg" data-p="cammsg"></div></div>
      <div class="gbody" data-p="info"></div>
      <div class="gacts" data-p="action"></div>
      <div class="gbar" data-p="barrier"></div>
      <div class="gnotes" data-p="notes" aria-live="polite"></div>
      <div data-p="pop"></div>
    </section>`;
    return `<div class="phead"><div><h1>Gate monitor</h1><p>Entry and exit gates. Each panel works on its own.</p></div><div class="right" id="gmode"></div></div>
    <div class="gates">${panel('ENTRY')}<div class="gdivider" aria-hidden="true"></div>${panel('EXIT')}</div>`;
  },
  mounted() {
    for (const img of $$('.gcam img')) img.onerror = () => { img.hidden = true; img.dataset.failed = img.getAttribute('src') || ''; paint(); };
    for (const P of Object.values(G.panels)) P.form = null;
    $$('[data-p]').forEach(el => { el._h = null; });
    paint();
  },
};

function paint() {
  if (S.page !== 'gate' || !$('.gates')) return;
  const d = G.data;
  patch($('#gmode'), d && d.single_camera_mode ? `<span class="pill warn" style="min-height:34px;padding:0 14px">${ic('camera', 15)}Single-Camera Mode is on</span>` : '');
  for (const n of Object.keys(G.panels)) paintPanel(n);
}

function paintPanel(name) {
  const root = $('#gp-' + name), P = G.panels[name], d = G.data;
  const part = p => $(`[data-p="${p}"]`, root);
  if (!d) { patch(part('info'), '<div class="empty"><span>Connecting…</span></div>'); return; }
  const st = d.stations[name], off = S.offline, enabled = st.enabled;
  const scm = d.single_camera_mode;
  patch(part('title'), name === 'ENTRY' && scm ? 'Entry and exit (Single-Camera Mode)' : STATION_NAMES[name]);
  root.classList.toggle('disabled', !enabled);

  /* status pills */
  patch(part('pills'), (off ? '<span class="pill bad"><span class="dot"></span>Backend disconnected</span>' : camPill(st.camera, enabled))
    + `<span class="pill ${st.barrier === 'OPEN' ? 'warn' : ''}">${ic('barrier', 14)}${st.barrier === 'OPEN' ? 'Open' : 'Closed'}</span>`);

  /* camera preview (MJPEG from the station laptop) */
  const img = part('preview'), url = st.preview_url;
  const live = enabled && !off && st.camera === 'OK' && url && img.dataset.failed !== url;
  if (live) { if (img.getAttribute('src') !== url) img.src = url; img.hidden = false; }
  else { if (img.getAttribute('src')) img.removeAttribute('src'); img.hidden = true; }
  const camMsg = !enabled ? `${ic('camera', 22)}<b>Off</b><span>Single-Camera Mode is on. The Entry camera handles both directions.</span>`
    : off ? `${ic('wifioff', 22)}<b>Backend disconnected</b><span>Transactions cannot be recorded. Use the paper procedure until the connection returns.</span>`
    : st.camera === 'OFFLINE' ? `${ic('alert', 22)}<b>Station offline</b><span>Manual operation: use Manual entry below${st.last_seen ? `. Last seen ${fmtWhen(st.last_seen)}` : ''}.</span>`
    : st.camera === 'DISCONNECTED' ? `${ic('alert', 22)}<b>Camera disconnected</b><span>Manual operation: use Manual entry below.${st.camera_error ? ' ' + esc(st.camera_error) : ''}</span>`
    : !url || img.dataset.failed === url ? `${ic('camera', 22)}<b>Camera connected</b><span>Live preview is not available on this computer.</span>` : '';
  patch(part('cammsg'), live ? '' : camMsg);

  /* current transaction (shown for 10 seconds; a denial stays until handled or dismissed) */
  const ev = st.last_event, age = ev ? evAge(ev) : 1e9;
  const formEv = P.form && P.form.ev;
  const overridable = ev && isDenied(ev.result) && age < OVERRIDE_SECONDS && ev.id !== P.dismissed;
  const held = ev && (age < GATE_HOLD || overridable || (formEv && formEv.id === ev.id));
  let info;
  if (held) {
    const [tone, icon, title, text] = describe(ev);
    const left = Math.max(0, Math.ceil(GATE_HOLD - age));
    info = `<div class="gread">
        ${ev.image_path ? `<img class="gcap" src="/api/captures/${esc(ev.image_path)}" alt="Captured plate">` : ''}
        <span class="plate lg">${esc(ev.plate)}</span></div>
      <div class="banner ${tone}" role="status">${ic(icon)}<div><b>${esc(title)}</b><span>${esc(text)}</span></div></div>
      <dl class="kv">
        <dt>Owner</dt><dd>${esc(ev.is_visitor ? 'Visitor' : ev.owner_name)}</dd>
        <dt>Type</dt><dd>${ev.is_visitor ? 'Visitor' : 'Registered' + (ev.owner_role ? ' · ' + esc(ev.owner_role) : '')}</dd>
        <dt>Category</dt><dd>${esc(ev.category ? catLabel(ev.category) : 'Unclassified')}</dd>
        ${scm ? `<dt>Direction</dt><dd>${ev.direction === 'ENTRY' ? 'Entry' : 'Exit'}</dd>` : ''}
        <dt>Read by</dt><dd>${ev.source === 'MANUAL' ? 'Manual entry' + (ev.account_username ? ' · ' + esc(ev.account_username) : '') : `Camera${ev.ocr_confidence != null ? ` · ${Math.round(ev.ocr_confidence)}%` : ''}`}</dd>
        ${ev.corrected_plate ? `<dt>Camera read</dt><dd class="mono">${esc(ev.ocr_plate || '—')} (corrected)</dd>` : ''}
        <dt>Time</dt><dd class="num">${fmtTime(ev.created_at)}</dd>
      </dl>
      ${!isDenied(ev.result) && !(formEv && formEv.id === ev.id) ? `<p class="gtimer">Clears in ${left} s</p>` : ''}`;
  } else {
    info = `<dl class="kv idle"><dt>Vehicle</dt><dd>—</dd><dt>Status</dt><dd>—</dd><dt>Barrier</dt><dd>${st.barrier === 'OPEN' ? 'Open' : 'Closed'}</dd></dl>
      ${ev ? `<p class="glast">Last transaction: ${plate(ev.plate)} ${resultPill(ev.result)} <span class="muted">${fmtWhen(ev.created_at)}</span>${ev.source === 'CAMERA' && !off ? ` <button class="linkbtn" data-act="g-correct" data-st="${name}">Correct plate</button>` : ''}</p>` : ''}`;
  }
  patch(part('info'), info);

  /* actions */
  const dis = off ? ' disabled' : '';
  const acts = [];
  if (held && overridable) acts.push(`<button class="btn primary" data-act="g-override" data-st="${name}"${dis}>${ic('shield', 16)}Override</button>`, `<button class="btn" data-act="g-dismiss" data-st="${name}">Dismiss</button>`);
  if (held && ev.source === 'CAMERA') acts.push(`<button class="btn" data-act="g-correct" data-st="${name}"${dis}>${ic('edit', 16)}Correct plate</button>`);
  if (held && ev.is_visitor && ev.session_id && ev.direction === 'ENTRY' && !isDenied(ev.result)) acts.push(`<button class="btn" data-act="g-visitor" data-st="${name}"${dis}>${ic('user', 16)}Visitor details</button>`);
  acts.push(`<button class="btn" data-act="g-manual" data-st="${name}"${!enabled || off ? ' disabled' : ''}>${ic('edit', 16)}Manual entry</button>`);
  patch(part('action'), acts.join(''));

  patch(part('barrier'), `<span class="gstate">${ic('barrier')}<span>Barrier: <b>${st.barrier === 'OPEN' ? 'Open' : 'Closed'}</b></span></span>
    <span class="grow"></span>
    <button class="btn sm good" data-act="g-barrier" data-st="${name}" data-a="open"${dis}>Open</button>
    <button class="btn sm" data-act="g-barrier" data-st="${name}" data-a="close"${dis}>Close</button>
    <span class="hint">Software gate status only. No barrier hardware is connected yet.</span>`);

  patch(part('notes'), P.notes.map(n => `<div class="gnote ${n.kind}"><span class="tm">${fmtTime(n.t)}</span><span>${esc(n.text)}</span></div>`).join(''));

  /* pop-up on this panel: a server-side pending action first, then the guard's own form */
  const pend = st.pending;
  let pop = '';
  if (pend && pend.type === 'MANUAL_PLATE') {
    if (P.form && P.form.type === 'manual') P.form = null;
    pop = popup(name, 'Plate not read', `<form data-submit="g-submit" data-st="${name}" data-kind="manual" novalidate>
      <p>The camera could not read a usable plate. Type the plate number to continue.</p>
      ${pend.image_path ? `<img class="gcap wide" src="/api/captures/${esc(pend.image_path)}" alt="Captured image">` : ''}
      ${pend.ocr_plate ? `<p class="muted">Camera read: <span class="mono">${esc(pend.ocr_plate)}</span>${pend.ocr_confidence != null ? ` (${Math.round(pend.ocr_confidence)}%)` : ''}</p>` : ''}
      ${suggestions(name, pend, dis)}
      ${manualFields(name, pend.ocr_plate || '')}
      <div class="gerr ferr" hidden></div>
      <div class="foot"><button type="button" class="btn" data-act="g-cancel" data-st="${name}">Cancel</button><button class="btn primary" type="submit">Continue</button></div></form>`, pend.since);
  } else if (pend && pend.type === 'CATEGORY') {
    pop = popup(name, 'Choose the vehicle category', `<p>${plate(pend.plate)} ${pend.is_visitor ? 'is a visitor vehicle.' : 'is registered but not yet classified.'} Choose its category to continue.</p>
      ${suggestions(name, pend, dis)}
      <div class="catbtns">${CAT_OPTS.map(([v, l]) => `<button class="btn primary" data-act="g-cat" data-st="${name}" data-c="${v}"${dis}>${l}</button>`).join('')}</div>
      <div class="gerr ferr" hidden></div>
      <div class="foot"><button class="btn" data-act="g-cancel" data-st="${name}">Cancel</button></div>`, pend.since);
  } else if (P.form && P.form.type === 'manual') {
    pop = popup(name, 'Manual entry', `<form data-submit="g-submit" data-st="${name}" data-kind="manual" novalidate>
      <p>${scm && name === 'ENTRY' ? 'The system decides entry or exit from the parking status.' : `Records ${name === 'ENTRY' ? 'an entry' : 'an exit'} through the normal checks, marked as manual.`}</p>
      ${manualFields(name, '')}
      <div class="gerr ferr" hidden></div>
      <div class="foot"><button type="button" class="btn" data-act="g-close" data-st="${name}">Cancel</button><button class="btn primary" type="submit">Submit</button></div></form>`, 'm');
  } else if (P.form && P.form.type === 'override') {
    const e = P.form.ev;
    pop = popup(name, 'Override', `<form data-submit="g-submit" data-st="${name}" data-kind="override" novalidate>
      <p>${plate(e.plate)} ${esc(describe(e)[4])}. An override opens the gate and is recorded with your account and reason.</p>
      <div class="field"><label for="g-reason-${name}">Reason</label><textarea class="input area" id="g-reason-${name}" name="reason" rows="3" maxlength="300" placeholder="Why this vehicle is allowed"></textarea></div>
      ${P.form.needCat ? `<div class="field"><label for="g-ocat-${name}">Vehicle category</label><select class="select" id="g-ocat-${name}" name="category"><option value="">Select category</option>${CAT_OPTS.map(([v, l]) => `<option value="${v}">${l}</option>`).join('')}</select></div>` : ''}
      <div class="gerr ferr" hidden></div>
      <div class="foot"><button type="button" class="btn" data-act="g-close" data-st="${name}">Cancel</button><button class="btn primary" type="submit">Override and open</button></div></form>`, 'o' + e.id + (P.form.needCat ? 'c' : ''));
  }
  const popEl = part('pop'), was = popEl._h;
  patch(popEl, pop);
  if (pop && popEl._h !== was) { const f = $('input:not([type=hidden]), textarea, .catbtns .btn', popEl); f && f.focus(); }
}
const manualFields = (name, val) => `<div class="field"><label for="g-plate-${name}">Plate number</label><input class="input mono" id="g-plate-${name}" name="plate" value="${esc(val)}" autocomplete="off" placeholder="e.g. NAB 1234" style="text-transform:uppercase"></div>
  <div class="field"><label for="g-cat-${name}">Vehicle category</label><select class="select" id="g-cat-${name}" name="category"><option value="">Not needed for registered vehicles</option>${CAT_OPTS.map(([v, l]) => `<option value="${v}">${l}</option>`).join('')}</select><span class="hint">Needed for visitors and unclassified vehicles${name === 'EXIT' ? ' (entry only)' : ''}.</span></div>`;
/* registered / parked plates that look like the camera read (the reader mixes up Q/O, Y/V, ...): the guard may pick one */
const suggestions = (name, pend, dis) => (pend.suggestions || []).length ? `<div class="gsugg"><span class="muted">Did the camera mean one of these? Choosing one records it as a manual entry.</span>
  ${pend.suggestions.map(s => `<button type="button" class="btn sm" data-act="g-sugg" data-st="${name}" data-p="${esc(s.plate)}"${dis}><span class="mono">${esc(s.plate)}</span>${s.owner_name ? ` · ${esc(s.owner_name)}` : ''}${s.inside ? ' · parked inside' : ''}</button>`).join('')}</div>` : '';
const popup = (name, title, body, key) => `<div class="gpop" role="dialog" aria-label="${esc(title)}, ${STATION_NAMES[name]}" data-k="${esc(key)}"><div class="gpop-card"><h3>${esc(title)}</h3>${body}</div></div>`;

/* ---------- actions ---------- */
const stOf = t => t.dataset.st;
const evOf = name => G.data.stations[name].last_event;
function popError(name, msg) {
  const box = $(`#gp-${name} .gerr`);
  if (box) { box.hidden = false; box.textContent = msg; } else toast(msg, true);
}
async function gateCall(name, url, body) {
  try { const r = await api(url, 'POST', body); await PAGES.gate.load(); return r; }
  catch (e) { popError(name, e.message); throw e; }
}
Object.assign(ACT, {
  'g-manual': t => { G.panels[stOf(t)].form = { type: 'manual' }; paint(); },
  'g-close': t => { G.panels[stOf(t)].form = null; paint(); },
  'g-dismiss': t => { const n = stOf(t), P = G.panels[n]; P.dismissed = evOf(n).id; P.form = null; paint(); },
  'g-override': t => { const n = stOf(t); G.panels[n].form = { type: 'override', ev: evOf(n) }; paint(); },
  'g-correct': t => { const n = stOf(t); correctForm(evOf(n), () => PAGES.gate.load()); },
  'g-visitor': t => { const e = evOf(stOf(t)); visitorForm(e.session_id, {}, () => PAGES.gate.load()); },
  'g-cancel': t => { const n = stOf(t); gateCall(n, `/api/stations/${n}/cancel`).catch(() => {}); },
  'g-sugg': async t => {
    const n = stOf(t);
    $$(`#gp-${n} .gsugg .btn`).forEach(b => { b.disabled = true; });
    try { await gateCall(n, `/api/stations/${n}/manual`, { plate: t.dataset.p, category: null }); G.panels[n].form = null; paint(); }
    catch (e) { $$(`#gp-${n} .gsugg .btn`).forEach(b => { b.disabled = false; }); }
  },
  'g-cat': async t => {
    const n = stOf(t);
    $$(`#gp-${n} .catbtns .btn`).forEach(b => { b.disabled = true; });
    try { await gateCall(n, `/api/stations/${n}/classify`, { category: t.dataset.c }); }
    catch (e) { $$(`#gp-${n} .catbtns .btn`).forEach(b => { b.disabled = false; }); }
  },
  'g-barrier': async t => {
    const n = stOf(t), a = t.dataset.a;
    try { await gateCall(n, `/api/stations/${n}/barrier`, { action: a }); note(n, 'warn', `Manual operation: gate ${a === 'open' ? 'opened' : 'closed'} by ${S.me.username}`); paint(); }
    catch (e) { /* shown */ }
  },
  'g-submit': async f => {
    const n = f.dataset.st, P = G.panels[n], v = Object.fromEntries(new FormData(f)), btn = $('button[type=submit]', f);
    btn.disabled = true;
    try {
      if (f.dataset.kind === 'manual') {
        if (!v.plate.trim()) throw Object.assign(new Error('Type the plate number.'), { local: true });
        await gateCall(n, `/api/stations/${n}/manual`, { plate: v.plate, category: v.category || null });
      } else {
        if (v.reason.trim().length < 3) throw Object.assign(new Error('Enter the reason for the override (at least 3 characters).'), { local: true });
        if (P.form.needCat && !v.category) throw Object.assign(new Error('Choose the vehicle category.'), { local: true });
        try { await gateCall(n, `/api/gate/events/${P.form.ev.id}/override`, { reason: v.reason, category: v.category || null }); }
        catch (e) {
          if (e.data && e.data.needs_category) { P.form.needCat = true; paint(); $(`#g-reason-${n}`).value = v.reason; popError(n, e.message); }
          throw Object.assign(e, { shown: true });
        }
      }
      P.form = null; paint();
    } catch (e) {
      if (e.local) popError(n, e.message);
      btn.disabled = false;
    }
  },
});
