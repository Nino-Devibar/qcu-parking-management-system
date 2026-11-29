/*
  pages.js  |  the admin and guard screens (except the gate monitor, see gate.js)

  Dashboard, People, Vehicles, Parking records, Accounts, Activity logs,
  Plate images and Settings. Each page is an entry in PAGES with
  render() -> HTML, load() -> fetch from the server, and optional update()
  that redraws only its table so a search box keeps its focus.
*/
'use strict';

const pager = (d, act) => {
  if (!d || d.total <= d.page_size) return d && d.total ? `<div class="pager"><span class="info">${d.total} record${d.total === 1 ? '' : 's'}</span></div>` : '';
  const pages = Math.ceil(d.total / d.page_size), p = d.page;
  const nums = [...new Set([1, p - 1, p, p + 1, pages])].filter(n => n >= 1 && n <= pages).sort((a, b) => a - b);
  const btns = nums.map((n, i) => (i && n - nums[i - 1] > 1 ? '<span class="muted">…</span>' : '') + `<button data-act="${act}" data-n="${n}"${n === p ? ' aria-current="true"' : ''}>${n}</button>`).join('');
  return `<div class="pager"><span class="info">Showing ${(p - 1) * d.page_size + 1}–${(p - 1) * d.page_size + d.rows.length} of ${d.total}</span>
    <button data-act="${act}" data-n="${p - 1}"${p === 1 ? ' disabled' : ''} aria-label="Previous page">‹</button>${btns}<button data-act="${act}" data-n="${p + 1}"${p === pages ? ' disabled' : ''} aria-label="Next page">›</button></div>`;
};
const searchBox = (id, act, val, ph) => `<div class="iwrap">${ic('search')}<input class="input" id="${id}" data-input="${act}" placeholder="${esc(ph)}" aria-label="${esc(ph)}" value="${esc(val)}" autocomplete="off"></div>`;
const debounce = (fn, ms = 350) => { let t; return (...a) => { clearTimeout(t); t = setTimeout(() => fn(...a), ms); }; };
const setPart = (id, html) => { const el = $('#' + id); if (el) el.innerHTML = html; };
const emptyRow = (title, text) => `<div class="empty"><b>${esc(title)}</b><span>${esc(text)}</span></div>`;
const camPill = (status, enabled = true) => !enabled ? '<span class="pill"><span class="dot"></span>Off (Single-Camera Mode)</span>'
  : status === 'OK' ? '<span class="pill good"><span class="dot"></span>Connected</span>'
  : status === 'DISCONNECTED' ? '<span class="pill bad"><span class="dot"></span>Camera disconnected</span>'
  : '<span class="pill bad"><span class="dot"></span>Station offline</span>';

/* shared forms (also used by the gate monitor) */
function correctForm(ev, after) {
  openForm({
    title: 'Correct plate number', cta: 'Save correction',
    body: `${ev.image_path ? `<img class="capture" src="/api/captures/${esc(ev.image_path)}" alt="Captured plate">` : ''}
      <dl class="kv"><dt>Camera read</dt><dd class="mono">${esc(ev.ocr_plate || '—')}${ev.ocr_confidence != null ? ` (${Math.round(ev.ocr_confidence)}%)` : ''}</dd>
      <dt>Recorded as</dt><dd class="mono">${esc(ev.plate)}</dd></dl>`
      + fText('plate', 'Correct plate number', ev.plate, { mono: true, hint: 'The original camera reading is kept. No gate command is sent.' }),
    async onSubmit(v) {
      await api(`/api/gate/events/${ev.id}/correct`, 'POST', { plate: v.plate });
      toast('Plate corrected');
      after && after();
    },
  });
}
function visitorForm(sid, cur, after) {
  openForm({
    title: 'Visitor details', cta: 'Save details',
    body: `<p class="muted">Optional. The visitor has already been let in.</p>`
      + fText('visitor_name', 'Visitor name', cur.visitor_name || '')
      + fText('visitor_purpose', 'Purpose of visit', cur.visitor_purpose || '')
      + fText('visitor_visiting', 'Person or department visited', cur.visitor_visiting || ''),
    async onSubmit(v) {
      await api(`/api/sessions/${sid}/visitor`, 'PATCH', v);
      toast('Visitor details saved');
      after && after();
    },
  });
}

/* ================= dashboard ================= */
PAGES.dashboard = {
  title: 'Dashboard', icon: 'dashboard', every: 5000,
  load(quiet) { loadInto(this, '/api/dashboard', quiet); },
  render() {
    const d = this.data, now = new Date();
    const head = `<div class="phead"><div><h1>Dashboard</h1><p>${fmtDate(now)}.${d ? ` ${d.inside_total} vehicle${d.inside_total === 1 ? '' : 's'} on campus now.` : ''}</p></div>
      <div class="right"><button class="btn primary" data-act="nav" data-page="gate">${ic('camera')}Open gate monitor</button></div></div>`;
    if (!d) return head + `<section class="card">${loading(this)}</section>`;
    const tile = (icon, label, val) => `<div class="tile"><span class="ico">${ic(icon, 20)}</span><span class="lbl">${label}</span><span class="val">${val}</span></div>`;
    const hrs = Array.from({ length: 13 }, (_, i) => 6 + i), counts = hrs.map(h => d.hourly[h]), max = Math.max(1, ...counts);
    const lab = h => (h % 12 || 12) + (h < 12 ? 'a' : 'p');
    const rows = d.recent.map(e => `<tr><td>${timeCell(e.created_at)}</td><td>${plate(e.plate)}</td>
      <td>${e.direction === 'ENTRY' ? `<span class="pill info">${ic('entry', 13)}Entry</span>` : `<span class="pill">${ic('exit', 13)}Exit</span>`}</td>
      <td>${esc(e.category ? catLabel(e.category) : '—')}</td><td>${e.is_visitor ? 'Visitor' : 'Registered'}</td><td>${resultPill(e.result)}</td></tr>`).join('');
    const avail = (label, used, cap) => `<div class="parking-category"><div><span>${label}</span><div class="meter"><i style="width:${Math.min(100, used / cap * 100)}%"${used >= cap ? ' class="full"' : ''}></i></div></div><strong>${used} / ${cap}</strong></div>`;
    return head + `<div class="tiles t3">
      ${tile('car', 'Vehicles inside', d.inside_total)}${tile('user', 'Visitors inside', d.visitors_inside)}
      ${tile('entry', "Today's entries", d.today_entries)}${tile('exit', "Today's exits", d.today_exits)}
      ${tile('car', 'Registered vehicles', d.vehicles)}${tile('users', 'Registered people', d.people)}</div>
    <div class="grid2">
      <div class="stack">
        <section class="card"><header><h2>Recent activity</h2><button class="btn sm" style="margin-left:auto" data-act="nav" data-page="records">View all</button></header>
          <div class="body" style="padding:12px 0 0">${rows ? `<div class="tablewrap"><table><thead><tr><th>Time</th><th>Plate number</th><th>Action</th><th>Category</th><th>Type</th><th>Result</th></tr></thead><tbody>${rows}</tbody></table></div>` : emptyRow('No transactions yet', 'Entries and exits appear here as vehicles pass the gates.')}</div></section>
        <section class="card"><header><h2>Entries by hour, today</h2></header><div class="body">
          <div class="bars" role="img" aria-label="Entries per hour from 6 AM to 6 PM. Busiest hour has ${max} entries.">${counts.map((c, i) => `<div class="col"><div class="bar${c ? '' : ' zero'}" style="height:${c ? Math.max(6, c / max * 100) : 2}%" title="${lab(hrs[i])}: ${c} entr${c === 1 ? 'y' : 'ies'}"></div></div>`).join('')}</div>
          <div class="barlbl">${hrs.map((h, i) => `<span>${i % 2 === 0 ? lab(h) : ''}</span>`).join('')}</div></div></section>
      </div>
      <div class="stack">
        <section class="card"><header><h2>System status</h2></header><div class="body"><div class="status">
          <div class="row">${ic('camera')}<span class="t">Entry camera</span><span class="s">${camPill(d.cameras.ENTRY)}</span></div>
          <div class="row">${ic('camera')}<span class="t">Exit camera</span><span class="s">${camPill(d.cameras.EXIT, !d.single_camera_mode)}</span></div>
          <div class="row">${ic('db')}<span class="t">Database</span><span class="s pill good"><span class="dot"></span>Online</span></div>
          <div class="row">${ic('settings')}<span class="t">Single-Camera Mode</span><span class="s pill${d.single_camera_mode ? ' warn' : ''}">${d.single_camera_mode ? 'On' : 'Off'}</span></div>
        </div></div></section>
        <section class="card"><header><h2>Parking availability</h2></header><div class="body"><div class="parking-availability">
          ${avail('Motorcycles', d.motorcycles_inside, d.motorcycle_capacity)}
          ${avail('Four-wheel vehicles', d.fourwheel_inside, d.fourwheel_capacity)}
        </div></div></section>
      </div>
    </div>`;
  },
};

/* ================= people (admin) ================= */
PAGES.people = {
  title: 'People', icon: 'users', admin: true, q: '',
  load(quiet) { loadInto(this, '/api/people', quiet); },
  table() {
    if (!this.data) return loading(this);
    const q = this.q.trim().toLowerCase();
    const list = this.data.people.filter(p => !q || [p.id_number, p.name, p.role].some(x => x.toLowerCase().includes(q)));
    if (!list.length) return emptyRow(this.data.people.length ? 'No people match' : 'No people yet', this.data.people.length ? 'Search by ID number, name or role.' : 'Add the students, faculty and staff who register vehicles.');
    return `<div class="tablewrap"><table><thead><tr><th>ID number</th><th>Name</th><th>Role</th><th>Vehicles</th><th>Actions</th></tr></thead><tbody>${list.map(p => `<tr>
      <td class="mono">${esc(p.id_number)}</td><td>${esc(p.name)}</td><td>${esc(p.role)}</td><td class="num">${p.vehicles}</td>
      <td><div class="acts"><button class="btn sm" data-act="person-edit" data-id="${p.id}">${ic('edit', 15)}Edit</button>
      <button class="btn sm danger" data-act="person-del" data-id="${p.id}">Delete</button></div></td></tr>`).join('')}</tbody></table></div>`;
  },
  update() { setPart('ptable', this.table()); },
  render() {
    return `<div class="phead"><div><h1>People</h1><p>Students, faculty and staff who can register vehicles.</p></div><div class="right"><button class="btn primary" data-act="person-add">${ic('plus')}Add person</button></div></div>
    <section class="card"><div class="toolbar">${searchBox('pq', 'people-q', this.q, 'Search by ID number, name or role')}</div><div id="ptable">${this.table()}</div></section>`;
  },
};
function personForm(p) {
  openForm({
    title: p ? 'Edit person' : 'Add person', cta: 'Save',
    body: fText('id_number', 'ID number', p ? p.id_number : '', { mono: true, ph: 'e.g. 2024-10001' })
      + fText('name', 'Full name', p ? p.name : '', { ph: 'First and last name' })
      + fSelect('role', 'Role', [['Student', 'Student'], ['Faculty', 'Faculty'], ['Staff', 'Staff']], p ? p.role : 'Student'),
    async onSubmit(v) {
      if (p) await api('/api/people/' + p.id, 'PATCH', v); else await api('/api/people', 'POST', v);
      toast(p ? 'Person updated' : 'Person added');
      PAGES.people.load(true);
    },
  });
}
Object.assign(ACT, {
  'people-q': t => { PAGES.people.q = t.value; PAGES.people.update(); },
  'person-add': () => personForm(null),
  'person-edit': t => personForm(PAGES.people.data.people.find(p => p.id == t.dataset.id)),
  'person-del': t => {
    const p = PAGES.people.data.people.find(x => x.id == t.dataset.id);
    if (p.vehicles) return infoBox("Can't delete this person", `<p>${esc(p.name)} still has ${p.vehicles} registered vehicle${p.vehicles > 1 ? 's' : ''}. Transfer or remove ${p.vehicles > 1 ? 'them' : 'it'} first. Past parking records are kept either way.</p>`);
    confirmBox('Delete this person?', `${p.name} (${p.id_number}) will be removed. Their past parking records are kept.`, 'Delete person', async () => {
      await api('/api/people/' + p.id, 'DELETE'); toast('Person deleted'); PAGES.people.load(true);
    });
  },
});

/* ================= vehicles ================= */
PAGES.vehicles = {
  title: 'Vehicles', icon: 'car', q: '', cat: '',
  load(quiet) { loadInto(this, '/api/vehicles', quiet); },
  table() {
    if (!this.data) return loading(this);
    const q = this.q.trim().toLowerCase(), qk = q.toUpperCase().replace(/[^A-Z0-9]/g, '');
    const all = this.data.vehicles, admin = isAdmin();
    const list = all.filter(v => (!this.cat || (this.cat === 'Unclassified' ? !v.category : v.category === this.cat)) &&
      (!q || (qk && v.plate.replace(/[^A-Z0-9]/g, '').includes(qk)) || [v.owner_name, v.owner_id_number, catLabel(v.category)].some(x => x.toLowerCase().includes(q))));
    if (!list.length) return emptyRow(all.length ? 'No vehicles match' : 'No registered vehicles', all.length ? 'Try a different plate, owner, ID number or category.' : 'Registered vehicles are let in automatically at the entry gate.');
    return `<div class="tablewrap"><table><thead><tr><th>Plate number</th><th>Owner name</th><th>Owner role</th><th>Vehicle category</th>${admin ? '<th>Actions</th>' : ''}</tr></thead><tbody>${list.map(v => `<tr>
      <td>${plate(v.plate)}</td><td>${esc(v.owner_name)}<span class="sub">${esc(v.owner_id_number)}</span></td><td>${esc(v.owner_role)}</td>
      <td>${v.category ? esc(catLabel(v.category)) : '<span class="pill warn">Unclassified</span>'}</td>
      ${admin ? `<td><div class="acts"><button class="btn sm" data-act="vehicle-edit" data-id="${v.id}">${ic('edit', 15)}Edit</button>
        <button class="btn sm" data-act="vehicle-transfer" data-id="${v.id}">${ic('transfer', 15)}Transfer</button>
        <button class="btn sm danger" data-act="vehicle-del" data-id="${v.id}">Delete</button></div></td>` : ''}</tr>`).join('')}</tbody></table></div>`;
  },
  update() { setPart('vtable', this.table()); },
  render() {
    return `<div class="phead"><div><h1>Vehicles</h1><p>Registered vehicles are let in automatically. Other vehicles enter as visitors.</p></div>${isAdmin() ? `<div class="right"><button class="btn primary" data-act="vehicle-add">${ic('plus')}Add vehicle</button></div>` : ''}</div>
    <section class="card"><div class="toolbar">${searchBox('vq', 'vehicles-q', this.q, 'Search by plate, owner, ID number or category')}
      <select class="select" data-change="vehicles-cat" aria-label="Filter by category">${[['', 'All categories'], ...CAT_OPTS, ['Unclassified', 'Unclassified']].map(([v, l]) => `<option value="${v}"${this.cat === v ? ' selected' : ''}>${l}</option>`).join('')}</select></div>
    <div id="vtable">${this.table()}</div></section>`;
  },
};
const VEHICLE_CATS = [['', 'Unclassified'], ...CAT_OPTS];
async function peopleOptions() {
  const people = (await api('/api/people')).people;
  return people.map(p => [p.id, `${p.name} (${p.id_number})`]);
}
async function vehicleForm(v) {
  let owners = [];
  if (!v) {
    try { owners = await peopleOptions(); } catch (e) { return toast(e.message, true); }
    if (!owners.length) return infoBox('Add a person first', '<p>Every registered vehicle needs an owner. Add the owner on the People page, then register the vehicle.</p>');
  }
  openForm({
    title: v ? 'Edit vehicle' : 'Add vehicle', cta: 'Save vehicle',
    body: fText('plate', 'Plate number', v ? v.plate : '', { mono: true, ph: 'e.g. NAB 1234', extra: ' style="text-transform:uppercase"' })
      + (v ? `<div class="field"><label>Owner</label><div class="readonly">${esc(v.owner_name)} (${esc(v.owner_id_number)})</div><span class="hint">Use Transfer to change the owner.</span></div>`
        : fSelect('person_id', 'Owner', [['', 'Select owner'], ...owners], ''))
      + fSelect('category', 'Vehicle category', VEHICLE_CATS, v ? v.category || '' : ''),
    async onSubmit(f) {
      const body = { plate: f.plate, category: f.category || null };
      if (v) await api('/api/vehicles/' + v.id, 'PATCH', body);
      else { if (!f.person_id) throw new Error('Choose the vehicle owner.'); await api('/api/vehicles', 'POST', { ...body, person_id: +f.person_id }); }
      toast(v ? 'Vehicle updated' : 'Vehicle added');
      PAGES.vehicles.load(true);
    },
  });
}
Object.assign(ACT, {
  'vehicles-q': t => { PAGES.vehicles.q = t.value; PAGES.vehicles.update(); },
  'vehicles-cat': t => { PAGES.vehicles.cat = t.value; PAGES.vehicles.update(); },
  'vehicle-add': () => vehicleForm(null),
  'vehicle-edit': t => vehicleForm(PAGES.vehicles.data.vehicles.find(v => v.id == t.dataset.id)),
  'vehicle-transfer': async t => {
    const v = PAGES.vehicles.data.vehicles.find(x => x.id == t.dataset.id);
    let owners;
    try { owners = (await peopleOptions()).filter(([id]) => id !== v.person_id); } catch (e) { return toast(e.message, true); }
    if (!owners.length) return infoBox('No one to transfer to', '<p>Add the new owner on the People page first.</p>');
    openForm({
      title: 'Transfer ownership', cta: 'Transfer',
      body: `<dl class="kv"><dt>Plate</dt><dd>${plate(v.plate)}</dd><dt>Current owner</dt><dd>${esc(v.owner_name)} (${esc(v.owner_id_number)})</dd></dl>`
        + fSelect('person_id', 'New owner', [['', 'Select new owner'], ...owners], '', { hint: 'Past parking records keep the previous owner.' }),
      async onSubmit(f) {
        if (!f.person_id) throw new Error('Choose the new owner.');
        await api(`/api/vehicles/${v.id}/transfer`, 'POST', { person_id: +f.person_id });
        toast('Ownership transferred'); PAGES.vehicles.load(true);
      },
    });
  },
  'vehicle-del': t => {
    const v = PAGES.vehicles.data.vehicles.find(x => x.id == t.dataset.id);
    confirmBox('Delete this vehicle?', `${v.plate} will no longer be recognized as registered. Past parking records stay.`, 'Delete vehicle', async () => {
      await api('/api/vehicles/' + v.id, 'DELETE'); toast('Vehicle deleted'); PAGES.vehicles.load(true);
    });
  },
});

/* ================= parking records ================= */
const RECORD_TABS = [['entries', 'Entry records', 'entry'], ['exits', 'Exit records', 'exit'], ['completed', 'Completed records', 'check']];
PAGES.records = {
  title: 'Parking records', icon: 'records', every: 10000,
  f: { tab: 'entries', q: '', from: '', to: '', category: '', kind: '', page: 1 },
  query() { const { tab, ...rest } = this.f; return qs(rest); },
  /* remembers which tab the data belongs to, so a slow answer never fills the wrong table */
  async load(quiet) {
    const tab = this.f.tab;
    try { const d = await api(`/api/records/${tab}?${this.query()}`); if (tab !== this.f.tab) return; this.data = { ...d, tab }; this.error = ''; }
    catch (e) { if (e.status === 401) return; this.error = e.message; if (!quiet) toast(e.message, true); }
    if (PAGES[S.page] === this) this.update();
  },
  table() {
    const d = this.data, tab = this.f.tab;
    if (!d || d.tab !== tab) return loading(this);
    if (!d.rows.length) return emptyRow('No records found', 'Change the search, dates, category or type to see more.');
    const owner = r => `${esc(r.owner_name)}${r.owner_id_number ? `<span class="sub">${esc(r.owner_id_number)}</span>` : ''}`;
    const type = r => `${typePill(r.is_visitor, r.owner_role)}<span class="sub">${esc(r.category ? catLabel(r.category) : 'Category not set')}</span>`;
    const vis = (r, sid) => r.is_visitor && sid ? `<button class="btn sm" data-act="rec-visitor" data-id="${r.id}">Visitor details</button>` : '';
    let head, body;
    if (tab === 'completed') {
      head = '<th>Plate number</th><th>Owner name</th><th>Type</th><th>Entry</th><th>Exit</th><th>Duration</th><th>Status</th><th></th>';
      body = d.rows.map(r => `<tr><td>${plate(r.plate)}</td><td>${owner(r)}</td><td>${type(r)}</td><td>${timeCell(r.entered_at)}</td><td>${timeCell(r.exited_at)}</td>
        <td class="num">${durText(r.duration_seconds)}</td><td><span class="pill">Completed</span></td><td>${vis(r, r.id)}</td></tr>`).join('');
    } else {
      head = `<th>Plate number</th><th>Owner name</th><th>Type</th><th>${tab === 'entries' ? 'Entry' : 'Exit'}</th><th>Status</th><th></th>`;
      body = d.rows.map(r => `<tr><td>${plate(r.plate)}${r.source === 'MANUAL' ? '<span class="sub">Entered manually</span>' : ''}${r.corrected_plate ? `<span class="sub">Corrected from ${esc(r.ocr_plate || '?')}</span>` : ''}</td>
        <td>${owner(r)}</td><td>${type(r)}</td><td>${timeCell(r.time)}</td>
        <td>${resultPill(r.result)}${r.reason ? `<span class="sub">Reason: ${esc(r.reason)}</span>` : ''}${r.account_username ? `<span class="sub">By ${esc(r.account_username)}</span>` : ''}</td><td><div class="acts">${r.source === 'CAMERA' ? `<button class="btn sm" data-act="rec-correct" data-id="${r.id}">${ic('edit', 15)}Correct</button>` : ''}${vis(r, r.session_id)}</div></td></tr>`).join('');
    }
    return `<div class="tablewrap"><table style="min-width:760px"><thead><tr>${head}</tr></thead><tbody>${body}</tbody></table></div>${pager(d, 'rec-page')}`;
  },
  update() {
    setPart('rtable', this.table());
    for (const a of document.querySelectorAll('a[data-export]')) a.href = `/api/reports/${this.f.tab}.${a.dataset.export}?${this.query()}`;
  },
  render() {
    const f = this.f, admin = isAdmin(), q = this.query();
    return `<div class="phead"><div><h1>Parking records</h1><p>Every entry and exit, and each completed parking session.</p></div>
      ${admin ? `<div class="right"><a class="btn" data-export="csv" href="/api/reports/${f.tab}.csv?${q}" download>${ic('download')}Export CSV</a><a class="btn" data-export="pdf" href="/api/reports/${f.tab}.pdf?${q}" download>${ic('download')}Export PDF</a></div>` : ''}</div>
    <div class="seg tabs" role="tablist">${RECORD_TABS.map(([k, l, i]) => `<button role="tab" data-act="rec-tab" data-k="${k}" aria-pressed="${f.tab === k}" aria-selected="${f.tab === k}">${ic(i, 16)}${l}</button>`).join('')}</div>
    <section class="card"><div class="toolbar">
      ${searchBox('rq', 'rec-q', f.q, 'Plate, owner name or ID number')}
      <label class="sr" for="rfrom">From date</label><input class="input date" type="date" id="rfrom" data-change="rec-f" data-k="from" value="${f.from}" title="From date">
      <label class="sr" for="rto">To date</label><input class="input date" type="date" id="rto" data-change="rec-f" data-k="to" value="${f.to}" title="To date">
      <select class="select" data-change="rec-f" data-k="category" aria-label="Category">${[['', 'All categories'], ...CAT_OPTS].map(([v, l]) => `<option value="${v}"${f.category === v ? ' selected' : ''}>${l}</option>`).join('')}</select>
      <select class="select" data-change="rec-f" data-k="kind" aria-label="Registered or visitor">${[['', 'Registered and visitors'], ['registered', 'Registered only'], ['visitor', 'Visitors only']].map(([v, l]) => `<option value="${v}"${f.kind === v ? ' selected' : ''}>${l}</option>`).join('')}</select>
      ${f.q || f.from || f.to || f.category || f.kind ? '<button class="btn sm" data-act="rec-clear">Clear filters</button>' : ''}
    </div><div id="rtable">${this.table()}</div></section>`;
  },
};
const recReload = debounce(() => PAGES.records.load());
Object.assign(ACT, {
  'rec-tab': t => { const pg = PAGES.records; pg.f.tab = t.dataset.k; pg.f.page = 1; refreshView(true); pg.load(); },
  'rec-q': t => { const pg = PAGES.records; pg.f.q = t.value.trim(); pg.f.page = 1; recReload(); },
  'rec-f': t => { const pg = PAGES.records; pg.f[t.dataset.k] = t.value; pg.f.page = 1; refreshView(true); pg.load(); },
  'rec-clear': () => { const pg = PAGES.records; Object.assign(pg.f, { q: '', from: '', to: '', category: '', kind: '', page: 1 }); refreshView(true); pg.load(); },
  'rec-page': t => { const pg = PAGES.records, n = +t.dataset.n; if (n > 0) { pg.f.page = n; pg.load(); } },
  'rec-correct': t => { const pg = PAGES.records; correctForm(pg.data.rows.find(x => x.id == t.dataset.id), () => pg.load(true)); },
  'rec-visitor': t => {
    const pg = PAGES.records, r = pg.data.rows.find(x => x.id == t.dataset.id);
    visitorForm(pg.f.tab === 'completed' ? r.id : r.session_id, r, () => pg.load(true));
  },
});

/* ================= accounts (admin) ================= */
PAGES.accounts = {
  title: 'Accounts', icon: 'lock', admin: true,
  load(quiet) { loadInto(this, '/api/accounts', quiet); },
  render() {
    const head = `<div class="phead"><div><h1>Accounts</h1><p>Admin and guard logins. Guards run the gates and view records but cannot change data or settings.</p></div><div class="right"><button class="btn primary" data-act="acct-add">${ic('plus')}Add account</button></div></div>`;
    if (!this.data) return head + `<section class="card">${loading(this)}</section>`;
    const rows = this.data.accounts.map(a => {
      const self = a.id === S.me.id;
      return `<tr><td class="mono">${esc(a.username)}${self ? ' <span class="pill info">You</span>' : ''}</td><td>${esc(a.full_name || '—')}</td>
        <td>${a.role === 'admin' ? 'Admin' : 'Guard'}</td>
        <td>${a.active ? '<span class="pill good"><span class="dot"></span>Active</span>' : '<span class="pill">Deactivated</span>'}${a.must_change_password ? '<span class="sub">Must change password</span>' : ''}</td>
        <td><div class="acts"><button class="btn sm" data-act="acct-edit" data-id="${a.id}">${ic('edit', 15)}Edit</button>
        ${self ? '' : `<button class="btn sm" data-act="acct-reset" data-id="${a.id}">${ic('key', 15)}Reset password</button>
        <button class="btn sm" data-act="acct-active" data-id="${a.id}">${a.active ? 'Deactivate' : 'Reactivate'}</button>
        <button class="btn sm danger" data-act="acct-del" data-id="${a.id}">Delete</button>`}</div></td></tr>`;
    }).join('');
    return head + `<section class="card"><div class="tablewrap"><table><thead><tr><th>Username</th><th>Full name</th><th>Role</th><th>Status</th><th>Actions</th></tr></thead><tbody>${rows}</tbody></table></div></section>`;
  },
};
const ROLE_OPTS = [['guard', 'Guard'], ['admin', 'Admin']];
const acct = id => PAGES.accounts.data.accounts.find(a => a.id == id);
const acctReload = () => PAGES.accounts.load(true);
Object.assign(ACT, {
  'acct-add': () => openForm({
    title: 'Add account', cta: 'Create account',
    body: fText('username', 'Username', '', { mono: true, ph: 'e.g. guard.gate1', hint: '3–32 letters, numbers, dots, dashes or underscores.' })
      + fText('full_name', 'Full name', '', { ph: 'Optional' })
      + fSelect('role', 'Role', ROLE_OPTS, 'guard')
      + fText('password', 'Temporary password', '', { type: 'password', ph: 'At least 8 characters', extra: ' autocomplete="new-password"', hint: 'The new user must change it at first login.' }),
    async onSubmit(v) { await api('/api/accounts', 'POST', v); toast('Account created'); acctReload(); },
  }),
  'acct-edit': t => {
    const a = acct(t.dataset.id), self = a.id === S.me.id;
    openForm({
      title: 'Edit account', cta: 'Save account',
      body: fText('username', 'Username', a.username, { mono: true })
        + fText('full_name', 'Full name', a.full_name || '')
        + fSelect('role', 'Role', ROLE_OPTS, a.role, { dis: self, hint: self ? 'You cannot change your own role.' : '' }),
      async onSubmit(v) { await api('/api/accounts/' + a.id, 'PATCH', v); toast('Account updated'); acctReload(); if (self) S.me = (await api('/api/me')).me; },
    });
  },
  'acct-reset': t => {
    const a = acct(t.dataset.id);
    openForm({
      title: 'Reset password', cta: 'Reset password',
      body: `<p>Set a temporary password for <b>${esc(a.username)}</b>. They must change it at their next login, and any open session of theirs ends.</p>`
        + fText('password', 'Temporary password', '', { type: 'password', ph: 'At least 8 characters', extra: ' autocomplete="new-password"' }),
      async onSubmit(v) { await api(`/api/accounts/${a.id}/password`, 'POST', v); toast('Password reset'); acctReload(); },
    });
  },
  'acct-active': async t => {
    const a = acct(t.dataset.id);
    const run = async () => { await api('/api/accounts/' + a.id, 'PATCH', { active: !a.active }); toast(a.active ? 'Account deactivated' : 'Account reactivated'); acctReload(); };
    if (a.active) confirmBox('Deactivate this account?', `${a.username} will be logged out and cannot log in until reactivated.`, 'Deactivate', run);
    else run().catch(e => toast(e.message, true));
  },
  'acct-del': t => {
    const a = acct(t.dataset.id);
    confirmBox('Delete this account?', `${a.username} will be removed. To block access but keep the account, deactivate it instead. Their activity log entries are kept.`, 'Delete account', async () => {
      await api('/api/accounts/' + a.id, 'DELETE'); toast('Account deleted'); acctReload();
    });
  },
});

/* ================= activity logs (admin, read only) ================= */
const detailText = d => !d || typeof d !== 'object' ? esc(d ?? '') : Object.entries(d).map(([k, v]) =>
  `<span class="kvp"><b>${esc(k.replace(/_/g, ' '))}:</b> ${Array.isArray(v) && v.length === 2 ? `${esc(String(v[0]))} → ${esc(String(v[1]))}` : esc(typeof v === 'object' && v !== null ? JSON.stringify(v) : String(v))}</span>`).join(' ');
PAGES.logs = {
  title: 'Activity logs', icon: 'log', admin: true, every: 15000,
  f: { q: '', account: '', action: '', from: '', to: '', page: 1 },
  load(quiet) { loadInto(this, '/api/logs?' + qs(this.f), quiet); },
  table() {
    const d = this.data;
    if (!d) return loading(this);
    if (!d.rows.length) return emptyRow('No log entries found', 'Change the search or dates.');
    return `<div class="tablewrap"><table style="min-width:820px"><thead><tr><th>Date and time</th><th>Account</th><th>Action</th><th>Affected record</th><th>Details</th></tr></thead><tbody>${d.rows.map(r => `<tr>
      <td>${timeCell(r.created_at)}</td><td class="mono">${esc(r.account)}</td><td>${esc(r.action)}</td><td>${esc(r.target || '—')}</td><td class="details">${detailText(r.details)}</td></tr>`).join('')}</tbody></table></div>${pager(d, 'log-page')}`;
  },
  update() { setPart('ltable', this.table()); },
  render() {
    const f = this.f;
    return `<div class="phead"><div><h1>Activity logs</h1><p>Who did what, and when. Entries cannot be edited or deleted.</p></div></div>
    <section class="card"><div class="toolbar">
      ${searchBox('lq', 'log-q', f.q, 'Search account, action or record')}
      <input class="input" style="width:auto;min-width:140px" data-input="log-f" data-k="account" placeholder="Account" aria-label="Account" value="${esc(f.account)}">
      <input class="input" style="width:auto;min-width:160px" data-input="log-f" data-k="action" placeholder="Action" aria-label="Action" value="${esc(f.action)}">
      <input class="input date" type="date" data-change="log-d" data-k="from" value="${f.from}" title="From date" aria-label="From date">
      <input class="input date" type="date" data-change="log-d" data-k="to" value="${f.to}" title="To date" aria-label="To date">
    </div><div id="ltable">${this.table()}</div></section>`;
  },
};
const logReload = debounce(() => PAGES.logs.load());
Object.assign(ACT, {
  'log-q': t => { PAGES.logs.f.q = t.value.trim(); PAGES.logs.f.page = 1; logReload(); },
  'log-f': t => { PAGES.logs.f[t.dataset.k] = t.value.trim(); PAGES.logs.f.page = 1; logReload(); },
  'log-d': t => { PAGES.logs.f[t.dataset.k] = t.value; PAGES.logs.f.page = 1; PAGES.logs.load(); },
  'log-page': t => { const n = +t.dataset.n; if (n > 0) { PAGES.logs.f.page = n; PAGES.logs.load(); } },
});

/* ================= captured plate images (admin) ================= */
PAGES.images = {
  title: 'Plate images', icon: 'image', admin: true,
  f: { q: '', corrected: false, page: 1 },
  load(quiet) { loadInto(this, '/api/images?' + qs({ q: this.f.q, corrected: this.f.corrected ? 1 : '', page: this.f.page }), quiet); },
  table() {
    const d = this.data;
    if (!d) return loading(this);
    if (!d.rows.length) return emptyRow('No plate images', 'Images captured by the gate cameras appear here and are deleted automatically after the retention period.');
    return `<div class="tablewrap"><table style="min-width:900px"><thead><tr><th>Image</th><th>Recorded plate</th><th>Camera read</th><th>Gate</th><th>Result</th><th>Captured</th><th>Deleted after</th><th></th></tr></thead><tbody>${d.rows.map(r => `<tr>
      <td><button class="thumb" data-act="img-view" data-id="${r.id}" aria-label="View image for ${esc(r.plate)}"><img loading="lazy" src="/api/captures/${esc(r.image_path)}" alt=""></button></td>
      <td>${plate(r.plate)}${r.corrected_at ? `<span class="sub">Corrected by ${esc(r.corrected_by)}, ${fmtWhen(r.corrected_at)}</span>` : ''}</td>
      <td class="mono">${esc(r.ocr_plate || '—')}${r.ocr_confidence != null ? `<span class="sub">${Math.round(r.ocr_confidence)}% confidence</span>` : ''}</td>
      <td>${r.station === 'ENTRY' ? 'Entry' : 'Exit'}${r.source === 'MANUAL' ? '<span class="sub">Entered manually</span>' : ''}</td>
      <td>${resultPill(r.result)}</td><td>${timeCell(r.created_at)}</td><td>${fmtDate(r.delete_after)}</td>
      <td>${r.source === 'CAMERA' ? `<button class="btn sm" data-act="img-correct" data-id="${r.id}">${ic('edit', 15)}Correct</button>` : ''}</td></tr>`).join('')}</tbody></table></div>${pager(d, 'img-page')}`;
  },
  update() { setPart('itable', this.table()); },
  render() {
    const f = this.f;
    return `<div class="phead"><div><h1>Plate images</h1><p>Captured plate images with the original camera reading. Kept for the retention period set in Settings.</p></div></div>
    <section class="card"><div class="toolbar">${searchBox('iq', 'img-q', f.q, 'Search plate or camera reading')}
      <button class="chip" data-act="img-corrected" aria-pressed="${f.corrected}">Corrected only</button></div>
    <div id="itable">${this.table()}</div></section>`;
  },
};
const imgReload = debounce(() => PAGES.images.load());
const imgRow = id => PAGES.images.data.rows.find(r => r.id == id);
Object.assign(ACT, {
  'img-q': t => { PAGES.images.f.q = t.value.trim(); PAGES.images.f.page = 1; imgReload(); },
  'img-corrected': t => { const f = PAGES.images.f; f.corrected = !f.corrected; f.page = 1; t.setAttribute('aria-pressed', f.corrected); PAGES.images.load(); },
  'img-page': t => { const n = +t.dataset.n; if (n > 0) { PAGES.images.f.page = n; PAGES.images.load(); } },
  'img-view': t => { const r = imgRow(t.dataset.id); infoBox(`${r.plate} · ${r.station === 'ENTRY' ? 'Entry' : 'Exit'} gate`, `<img class="capture lg" src="/api/captures/${esc(r.image_path)}" alt="Captured plate"><dl class="kv"><dt>Camera read</dt><dd class="mono">${esc(r.ocr_plate || '—')}</dd><dt>Captured</dt><dd>${fmtWhen(r.created_at)}</dd></dl>`); },
  'img-correct': t => correctForm(imgRow(t.dataset.id), () => PAGES.images.load(true)),
});

/* ================= settings ================= */
const SETTING_FIELDS = [
  ['Cameras', [
    ['entry_camera', 'Entry camera', 'Camera number on the Entry station laptop (0 is usually the built-in camera).', 'camera'],
    ['exit_camera', 'Exit camera', 'Camera number on the Exit station laptop.', 'camera'],
    ['single_camera_mode', 'Single-Camera Mode', 'One camera (the Entry station) handles both directions. A vehicle inside is treated as exiting, any other vehicle as entering. One transaction at a time. Not turned on automatically when a camera fails.', 'switch'],
  ]],
  ['Parking capacity', [
    ['capacity_motorcycle', 'Motorcycle capacity', 'Entry is denied when this many motorcycles are inside.', 'number', 1, 2000],
    ['capacity_fourwheel', 'Four-wheel vehicle capacity', 'Entry is denied when this many four-wheel vehicles are inside.', 'number', 1, 2000],
  ]],
  ['Gate and recognition', [
    ['gate_open_seconds', 'Gate open duration (seconds)', 'How long the gate status stays Open after an allowed transaction. For future barrier hardware.', 'number', 3, 120],
    ['ocr_threshold', 'Minimum plate confidence', 'Readings below this ask the guard to type the plate.', 'range', 30, 99],
  ]],
  ['Plate images', [
    ['image_retention_days', 'Keep captured plate images for (days)', 'Older images are deleted automatically. Parking records are kept.', 'number', 1, 365],
  ]],
];
PAGES.settings = {
  title: 'Settings', icon: 'settings',
  async load(quiet) {
    try {
      const [s, b] = await Promise.all([api('/api/settings'), isAdmin() ? api('/api/backups') : Promise.resolve({ backups: [] })]);
      this.data = s.settings; this.backups = b.backups; this.error = '';
    } catch (e) { if (e.status === 401) return; this.error = e.message; if (!quiet) toast(e.message, true); }
    if (PAGES[S.page] === this) refreshView(true);
  },
  render() {
    const head = `<div class="phead"><div><h1>Settings</h1><p>${isAdmin() ? 'How the gates and cameras behave.' : 'Current system settings. Only an admin can change them.'}</p></div></div>`;
    const s = this.data;
    if (!s) return head + `<section class="card">${loading(this)}</section>`;
    const ro = !isAdmin(), dis = ro ? ' disabled' : '';
    const input = ([k, label, , type, min, max]) => type === 'switch'
      ? `<button type="button" class="switch" role="switch" id="s-${k}" aria-label="${label}" aria-checked="${s[k]}" data-act="toggle-switch"${dis}></button>`
      : type === 'camera'
        ? `<select class="select" id="s-${k}" style="width:auto"${dis}>${Array.from({ length: 10 }, (_, i) => `<option value="${i}"${s[k] === i ? ' selected' : ''}>Camera ${i}</option>`).join('')}</select>`
        : type === 'range'
          ? `<div style="display:flex;gap:12px;align-items:center"><input type="range" id="s-${k}" min="${min}" max="${max}" value="${s[k]}" data-input="range-val"${dis}><b class="num" id="s-${k}-v" style="width:42px">${s[k]}%</b></div>`
          : `<input class="input num" type="number" id="s-${k}" min="${min}" max="${max}" step="1" value="${s[k]}" style="width:110px"${dis}>`;
    const cards = SETTING_FIELDS.map(([title, rows]) => `<section class="card"><header><h2>${title}</h2></header><div class="body">${rows.map(r => `
      <div class="setrow"><div><div class="t"><label for="s-${r[0]}">${r[1]}</label></div><div class="d">${r[2]}</div></div>${input(r)}</div>`).join('')}</div></section>`).join('');
    const kb = n => n > 1048576 ? (n / 1048576).toFixed(1) + ' MB' : Math.max(1, Math.round(n / 1024)) + ' KB';
    const backups = ro ? '' : `<section class="card"><header><h2>Database backups</h2><button class="btn sm primary" style="margin-left:auto" data-act="backup-now">${ic('db', 15)}Create backup</button></header><div class="body">
      <p class="muted" style="margin-bottom:10px">A backup holds people, vehicles, accounts, parking sessions, entry and exit events, activity logs and settings.</p>
      ${this.backups.length ? `<div class="tablewrap"><table style="min-width:0"><thead><tr><th>Backup file</th><th>Size</th><th>Created</th><th></th></tr></thead><tbody>${this.backups.map(b => `<tr><td class="mono">${esc(b.name)}</td><td class="num">${kb(b.size)}</td><td>${fmtWhen(b.created_at)}</td><td><a class="btn sm" href="/api/backups/${encodeURIComponent(b.name)}" download>${ic('download', 15)}Download</a></td></tr>`).join('')}</tbody></table></div>` : '<p class="muted">No backups yet.</p>'}
      <div class="notice" style="margin-top:12px">${ic('info')}<span><b>Restoring a backup</b> replaces all current data. Stop the app, then on the server laptop run <code>python manage.py restore backups\\&lt;file&gt;</code>. It asks you to type the database name to confirm and saves the current data as a new backup first.</span></div>
    </div></section>`;
    return head + `<div class="set">${ro ? `<div class="notice">${ic('lock')}<span>You are viewing the settings as a guard. Only an admin can change them.</span></div>` : ''}${cards}
      ${ro ? '' : '<div><button class="btn primary" data-act="save-settings">Save changes</button></div>'}${backups}</div>`;
  },
};
Object.assign(ACT, {
  'toggle-switch': t => t.setAttribute('aria-checked', t.getAttribute('aria-checked') !== 'true'),
  'range-val': t => { $('#' + t.id + '-v').textContent = t.value + '%'; },
  'save-settings': async t => {
    const pg = PAGES.settings, cur = pg.data, change = {};
    for (const [, rows] of SETTING_FIELDS) for (const [k, label, , type] of rows) {
      const el = $('#s-' + k);
      let v = type === 'switch' ? el.getAttribute('aria-checked') === 'true' : Number(el.value);
      if (type !== 'switch' && (el.value.trim() === '' || !Number.isInteger(v))) return toast(`${label}: enter a whole number.`, true);
      if (v !== cur[k]) change[k] = v;
    }
    if (!Object.keys(change).length) return toast('No changes to save');
    t.disabled = true;
    try { pg.data = (await api('/api/settings', 'PUT', change)).settings; toast('Settings saved'); refreshView(true); }
    catch (e) { toast(e.message, true); t.disabled = false; }
  },
  'backup-now': async t => {
    t.disabled = true; t.textContent = 'Creating backup…';
    try { const b = (await api('/api/backups', 'POST')).backup; toast('Backup created: ' + b.name); }
    catch (e) { toast(e.message, true); }
    PAGES.settings.load(true);
  },
});
