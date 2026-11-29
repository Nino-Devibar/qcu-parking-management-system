/*
  app.js  |  CORE of the front end

  What this file does:
  Shared helpers, the connection to the backend (/api/...), the login and
  change-password screens, the sidebar shell, pop-up forms, and page switching.
  The pages themselves are in pages.js (dashboard, people, vehicles, records,
  accounts, activity logs, plate images, settings) and gate.js (gate monitor).

  Every permission is checked by the server. Hiding a button here is only for
  convenience; a guard who calls an admin URL directly gets "permission denied".
*/
'use strict';

const LOGO = 'assets/logo.jpg';

/* ================= helpers ================= */
const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => [...r.querySelectorAll(s)];
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const pad = n => String(n).padStart(2, '0');
const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
const toDate = v => (v instanceof Date ? v : v ? new Date(v) : null);
const fmtTime = v => { const d = toDate(v); if (!d) return '—'; let h = d.getHours(); const ap = h >= 12 ? 'PM' : 'AM'; h = h % 12 || 12; return pad(h) + ':' + pad(d.getMinutes()) + ' ' + ap; };
const fmtDate = v => { const d = toDate(v); return d ? MONTHS[d.getMonth()] + ' ' + d.getDate() + ', ' + d.getFullYear() : '—'; };
const sameDay = (a, b) => a.toDateString() === b.toDateString();
const fmtWhen = v => { const d = toDate(v); return d ? (sameDay(d, new Date()) ? 'Today' : fmtDate(d)) + ', ' + fmtTime(d) : '—'; };
const timeCell = v => { const d = toDate(v); return d ? `<span class="num">${fmtTime(d)}</span><span class="sub">${sameDay(d, new Date()) ? 'Today' : fmtDate(d)}</span>` : '<span class="muted">—</span>'; };
const durText = sec => { if (sec == null) return '—'; const m = Math.max(0, Math.round(sec / 60)), h = Math.floor(m / 60); return h ? h + 'h ' + (m % 60) + 'm' : m + 'm'; };
const qs = o => new URLSearchParams(Object.entries(o).filter(([, v]) => v !== '' && v != null && v !== false)).toString();

const CATEGORY = { Motorcycle: 'Motorcycle', FourWheel: 'Four-wheel vehicle' };
const catLabel = c => CATEGORY[c] || 'Unclassified';
const RESULT = {
  ALLOWED: ['good', 'Allowed'],
  DENIED_DUPLICATE: ['bad', 'Denied: already inside'],
  DENIED_CAPACITY: ['bad', 'Denied: parking full'],
  DENIED_NO_SESSION: ['bad', 'Denied: no active parking session'],
  OVERRIDE_DUPLICATE: ['warn', 'Override: duplicate entry'],
  OVERRIDE_CAPACITY: ['warn', 'Override: capacity'],
  OVERRIDE_NO_SESSION: ['warn', 'Override: no active session'],
};
const resultPill = r => { const [t, l] = RESULT[r] || ['', r || '—']; return `<span class="pill ${t}">${esc(l)}</span>`; };
const plate = p => `<span class="plate">${esc(p)}</span>`;
const typePill = (isVisitor, role) => isVisitor ? '<span class="pill warn">Visitor</span>' : `<span class="pill info">${esc(role || 'Registered')}</span>`;

const ICONS = {
  dashboard: '<rect x="3" y="3" width="7" height="9" rx="1.5"/><rect x="14" y="3" width="7" height="5" rx="1.5"/><rect x="14" y="12" width="7" height="9" rx="1.5"/><rect x="3" y="16" width="7" height="5" rx="1.5"/>',
  camera: '<path d="M4 8h3l2-3h6l2 3h3a1 1 0 0 1 1 1v9a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1V9a1 1 0 0 1 1-1z"/><circle cx="12" cy="13" r="3.5"/>',
  car: '<path d="M4 15l1.5-5a2 2 0 0 1 1.9-1.4h9.2a2 2 0 0 1 1.9 1.4L20 15"/><rect x="3" y="15" width="18" height="4" rx="1.5"/><path d="M7 19v1.5M17 19v1.5"/>',
  records: '<rect x="5" y="3" width="14" height="18" rx="2"/><path d="M9 8h6M9 12h6M9 16h4"/>',
  users: '<circle cx="9" cy="8" r="3.5"/><path d="M2.5 20c0-3.6 2.9-6 6.5-6s6.5 2.4 6.5 6"/><path d="M16 4.6a3.5 3.5 0 0 1 0 6.8M18 14.4c2 .8 3.5 2.7 3.5 5.6"/>',
  settings: '<path d="M4 6h10M18 6h2M4 12h2M10 12h10M4 18h12M20 18h0"/><circle cx="16" cy="6" r="2"/><circle cx="8" cy="12" r="2"/><circle cx="18" cy="18" r="2"/>',
  logout: '<path d="M10 4H6a2 2 0 0 0-2 2v12a2 2 0 0 0 2 2h4"/><path d="M15 8l4 4-4 4M19 12H9"/>',
  plus: '<path d="M12 5v14M5 12h14"/>',
  search: '<circle cx="11" cy="11" r="6.5"/><path d="M16 16l4.5 4.5"/>',
  edit: '<path d="M4 20h4L19 9a2.1 2.1 0 0 0-4-4L4 16v4z"/>',
  trash: '<path d="M4 7h16M9 7V4h6v3M6 7l1 13h10l1-13"/>',
  eye: '<path d="M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7S2 12 2 12z"/><circle cx="12" cy="12" r="3"/>',
  eyeoff: '<path d="M3 3l18 18M10.6 5.1A9.7 9.7 0 0 1 12 5c6.5 0 10 7 10 7a17 17 0 0 1-3.2 4M6.5 6.8C3.8 8.5 2 12 2 12s3.5 7 10 7c1.7 0 3.2-.4 4.5-1"/>',
  user: '<circle cx="12" cy="8" r="4"/><path d="M4 21c0-4.4 3.6-7 8-7s8 2.6 8 7"/>',
  lock: '<rect x="5" y="10" width="14" height="10" rx="2"/><path d="M8 10V7a4 4 0 0 1 8 0v3"/>',
  key: '<circle cx="8" cy="15" r="4"/><path d="M11 12l9-9M17 6l3 3M15 8l2 2"/>',
  sun: '<circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M2 12h2M20 12h2M5 5l1.5 1.5M17.5 17.5L19 19M5 19l1.5-1.5M17.5 6.5L19 5"/>',
  moon: '<path d="M20 14.5A8 8 0 0 1 9.5 4 8 8 0 1 0 20 14.5z"/>',
  menu: '<path d="M4 7h16M4 12h16M4 17h16"/>',
  check: '<path d="M5 12.5l4.5 4.5L19 7.5"/>',
  alert: '<path d="M12 4l9.5 16h-19L12 4z"/><path d="M12 10v4M12 17v.5"/>',
  x: '<path d="M6 6l12 12M18 6L6 18"/>',
  barrier: '<path d="M4 20V9M4 12h16M7 12v-2M11 12v-2M15 12v-2"/>',
  clock: '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
  db: '<ellipse cx="12" cy="6" rx="7" ry="3"/><path d="M5 6v6c0 1.7 3.1 3 7 3s7-1.3 7-3V6M5 12v6c0 1.7 3.1 3 7 3s7-1.3 7-3v-6"/>',
  entry: '<path d="M14 4h4a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2h-4M4 12h11M11 8l4 4-4 4"/>',
  exit: '<path d="M10 4H6a2 2 0 0 0-2 2v12a2 2 0 0 0 2 2h4M20 12H9M16 8l4 4-4 4"/>',
  info: '<circle cx="12" cy="12" r="9"/><path d="M12 11v5M12 8v.5"/>',
  shield: '<path d="M12 3l7 3v5c0 4.5-3 8.3-7 10-4-1.7-7-5.5-7-10V6l7-3z"/><path d="M9 12l2 2 4-4"/>',
  image: '<rect x="3" y="5" width="18" height="14" rx="2"/><circle cx="9" cy="10" r="2"/><path d="M21 16l-5-5-8 8"/>',
  log: '<path d="M8 4h11v16H8z"/><path d="M5 7h3M5 12h3M5 17h3M11 9h5M11 13h5"/>',
  download: '<path d="M12 4v11M7 10l5 5 5-5M5 20h14"/>',
  transfer: '<path d="M4 8h13l-3-3M20 16H7l3 3"/>',
  wifioff: '<path d="M3 3l18 18M8.5 16.5a5 5 0 0 1 7 0M5 12.6a10 10 0 0 1 4.2-2.4M19 12.6a10 10 0 0 0-2.4-1.6M12 20h.01"/>',
};
const ic = (n, s) => `<svg class="i" viewBox="0 0 24 24" aria-hidden="true"${s ? ` style="width:${s}px;height:${s}px"` : ''}>${ICONS[n] || ''}</svg>`;

/* ================= state ================= */
const S = {
  me: null, page: 'dashboard', theme: localStorage.getItem('theme'), navOpen: false,
  loginRole: 'admin', loginErr: '', forgot: false, pwErr: '',
  offline: false, modal: null,
};
const isAdmin = () => !!S.me && S.me.role === 'admin';
const PAGES = {};    // filled by pages.js and gate.js: {title, icon, admin, render(), load(), every}
const ACT = {};      // click / input handlers by data-act name
const OFFLINE_HOOKS = [];  // gate.js listens for connection lost / restored

/* ================= backend ================= */
async function api(url, method = 'GET', body) {
  let r;
  try {
    r = await fetch(url, { method, headers: body ? { 'Content-Type': 'application/json' } : {}, body: body ? JSON.stringify(body) : undefined });
  } catch (e) {
    setOffline(true);
    throw new Error('Cannot reach the server. Check the network connection.');
  }
  setOffline(false);
  let d = null;
  try { d = await r.json(); } catch (e) { /* not JSON */ }
  if (!r.ok) {
    if (r.status === 401 && S.me && url !== '/api/login') sessionEnded();
    else if (r.status === 403 && d && d.must_change_password && S.me) { S.me.must_change_password = true; render(); }
    const err = new Error((d && d.error) || 'Error ' + r.status);
    err.status = r.status; err.data = d || {};
    throw err;
  }
  return d;
}
function setOffline(v) {
  if (S.offline === v) return;
  S.offline = v;
  const b = $('#netbanner');
  if (b) b.hidden = !v;
  OFFLINE_HOOKS.forEach(f => f(v));
}
function sessionEnded() {
  stopPolling();
  S.me = null; S.modal = null; renderModal();
  S.loginErr = 'Your session ended. Please log in again.';
  render();
}

/* ================= toast / theme ================= */
function toast(msg, bad) {
  const t = document.createElement('div');
  t.className = 'toast' + (bad ? ' bad' : '');
  t.innerHTML = ic(bad ? 'alert' : 'check', 16) + '<span>' + esc(msg) + '</span>';
  $('#toasts').appendChild(t);
  setTimeout(() => t.remove(), bad ? 6000 : 3200);
}
function applyTheme() { const r = document.documentElement; S.theme ? r.setAttribute('data-theme', S.theme) : r.removeAttribute('data-theme'); }
const isDark = () => S.theme ? S.theme === 'dark' : matchMedia('(prefers-color-scheme: dark)').matches;

/* ================= shell ================= */
const NAV = ['dashboard', 'gate', 'people', 'vehicles', 'records', 'accounts', 'logs', 'images', 'settings'];
const canSee = p => !!PAGES[p] && (isAdmin() || !PAGES[p].admin);

function shell(inner) {
  const pg = PAGES[S.page];
  return `<div class="shell">
  <aside class="side${S.navOpen ? ' open' : ''}" aria-label="Main">
    <div class="brand"><img class="seal" src="${LOGO}" alt=""><div><b>Quezon City University</b><span>Parking Management System</span></div></div>
    <nav class="nav">${NAV.filter(canSee).map(id => `<a href="#${id}" data-act="nav" data-page="${id}"${S.page === id ? ' aria-current="page"' : ''}>${ic(PAGES[id].icon)}<span>${PAGES[id].title}</span></a>`).join('')}</nav>
    <div class="spacer"></div>
    <button class="logout" data-act="change-password">${ic('key')}<span>Change password</span></button>
    <button class="logout" data-act="logout">${ic('logout')}<span>Log out</span></button>
  </aside>
  ${S.navOpen ? '<div class="scrim" data-act="nav-close" style="z-index:25"></div>' : ''}
  <div class="main">
    <header class="topbar">
      <button class="iconbtn menubtn" data-act="nav-toggle" aria-label="Open menu">${ic('menu')}</button>
      <span class="crumb">${esc(pg.title)}</span><span class="grow"></span>
      <button class="iconbtn" data-act="theme" aria-label="Switch theme">${ic(isDark() ? 'sun' : 'moon')}</button>
      <div class="who"><span class="av">${ic('user', 16)}</span><span>${esc(S.me.full_name || S.me.username)} · ${isAdmin() ? 'Admin' : 'Guard'}</span></div>
    </header>
    <div class="netbanner" id="netbanner" role="alert"${S.offline ? '' : ' hidden'}>${ic('wifioff')}<span><b>Backend connection lost.</b> Trying again… Gate stations cannot record transactions until the connection is back. Use the manual (paper) procedure if this continues.</span></div>
    <main class="content" id="view">${inner}</main>
  </div></div>`;
}

/* ================= login ================= */
const LOGIN_ART = `<svg viewBox="0 0 600 700" preserveAspectRatio="xMidYMid slice" aria-hidden="true">
  <rect width="600" height="700" fill="#2d3c50"/>
  <rect y="470" width="600" height="230" fill="#202d3c"/>
  <rect x="215" y="120" width="170" height="350" fill="#3d4f66"/><rect x="195" y="300" width="210" height="170" fill="#475b75"/>
  <g fill="#2a3a4e">${Array.from({ length: 9 }, (_, r) => [0, 1, 2, 3].map(c => `<rect x="${232 + c * 34}" y="${140 + r * 32}" width="20" height="20"/>`).join('')).join('')}</g>
  <circle cx="300" cy="104" r="22" fill="#566b87"/><circle cx="300" cy="104" r="14" fill="#2d3c50"/>
  <rect x="120" y="440" width="360" height="14" fill="#566b87"/>
  <path d="M0 700V540L210 505h180L600 540v160z" fill="#18222f"/>
  <path d="M250 700L285 505h30L350 700z" fill="#2a3848"/>
  <g fill="#8fa0b8"><rect x="276" y="540" width="48" height="8"/><rect x="268" y="590" width="64" height="9"/><rect x="258" y="650" width="84" height="10"/></g>
  <rect x="430" y="470" width="86" height="76" fill="#566b87"/><rect x="444" y="484" width="26" height="34" fill="#2d3c50"/>
  <rect x="86" y="510" width="344" height="9" rx="3" fill="#d6dde8"/><g fill="#d86a5f"><rect x="150" y="510" width="34" height="9"/><rect x="230" y="510" width="34" height="9"/><rect x="310" y="510" width="34" height="9"/></g>
  <rect x="76" y="470" width="16" height="76" fill="#566b87"/>
  <circle cx="90" cy="150" r="90" fill="#3d4f66" opacity=".35"/><circle cx="520" cy="70" r="60" fill="#3d4f66" opacity=".35"/>
  </svg>`;

function loginFrame(card) {
  return `<div class="login">
  <header class="login-top"><img class="seal" src="${LOGO}" alt=""><div class="brand"><b>Quezon City University</b><span>Parking Management System</span></div>
    <div class="tag"><span>Safe Campus</span><span>Organized Parking</span><span>Better Tomorrow</span></div></header>
  <div class="login-main">
    <div class="login-form">${card}</div>
    <div class="login-art">${LOGIN_ART}</div>
  </div></div>`;
}
const pwField = (id, label, auto, ph) => `<div class="field"><label for="${id}">${label}</label><div class="iwrap">${ic('lock')}<input class="input" id="${id}" type="password" autocomplete="${auto}" placeholder="${ph}"><button type="button" class="reveal" data-act="reveal" data-for="${id}" aria-label="Show password">${ic('eye')}</button></div></div>`;

function vLogin() {
  const guard = S.loginRole === 'guard';
  return loginFrame(`<form class="login-card" id="loginform" novalidate>
    <img class="seal big" src="${LOGO}" alt="Quezon City University seal">
    <h1>QUEZON CITY UNIVERSITY<span>Parking Management System</span></h1>
    ${S.loginErr ? `<div class="notice bad" role="alert">${ic('alert')}<span>${esc(S.loginErr)}</span></div>` : ''}
    ${S.forgot ? `<div class="notice" role="status">${ic('info')}<span>Password resets are handled by a system administrator. An admin can reset your password from the Accounts page.</span></div>` : ''}
    <div class="rolesel" role="radiogroup" aria-label="Log in as">${[['admin', 'Admin', 'shield'], ['guard', 'Guard', 'user']].map(([r, l, i]) => `<button type="button" role="radio" aria-checked="${S.loginRole === r}" data-act="login-role" data-role="${r}">${ic(i, 17)}<span>${l}</span></button>`).join('')}</div>
    <div class="field"><label for="u">Username</label><div class="iwrap">${ic('user')}<input class="input" id="u" autocomplete="username" placeholder="Username"></div></div>
    ${pwField('p', 'Password', 'current-password', 'Password')}
    <button class="btn primary block" type="submit" style="min-height:44px">Log in as ${guard ? 'Guard' : 'Admin'}</button>
    <button type="button" class="linkbtn" data-act="forgot">Forgot password?</button>
    <p class="hint" style="text-align:center;font-size:12px;color:var(--muted)">${guard ? 'Sign in with the guard account given by your administrator.' : 'Sign in with your administrator account.'}</p>
  </form>`);
}

/* shown after login until a new password is set (initial Admin account, or after a reset) */
function vForcePassword() {
  return loginFrame(`<form class="login-card" id="pwform" novalidate>
    <img class="seal big" src="${LOGO}" alt="Quezon City University seal">
    <h1>Set a new password<span>${esc(S.me.username)} · ${isAdmin() ? 'Admin' : 'Guard'}</span></h1>
    <div class="notice" role="status">${ic('info')}<span>You must change your password before using the system.</span></div>
    ${S.pwErr ? `<div class="notice bad" role="alert">${ic('alert')}<span>${esc(S.pwErr)}</span></div>` : ''}
    ${pwField('pw-cur', 'Current password', 'current-password', 'Current password')}
    ${pwField('pw-new', 'New password', 'new-password', 'At least 8 characters')}
    ${pwField('pw-new2', 'Confirm new password', 'new-password', 'Type the new password again')}
    <button class="btn primary block" type="submit" style="min-height:44px">Save new password</button>
    <button type="button" class="linkbtn" data-act="logout">Log out</button>
  </form>`);
}

/* ================= modals ================= */
/* openForm({title, body, cta, danger, wide, onSubmit(values, form)}): onSubmit throws to show an error */
function openForm(m) { S.modal = m; renderModal(); }
function closeModal() { S.modal = null; renderModal(); }
function renderModal() {
  const root = $('#modal-root'), m = S.modal;
  if (!m) { root.innerHTML = ''; return; }
  const foot = m.info
    ? `<button type="button" class="btn primary" data-act="close-modal">Close</button>`
    : `<button type="button" class="btn" data-act="close-modal">Cancel</button><button class="btn ${m.danger ? 'danger solid' : 'primary'}" type="submit">${esc(m.cta || 'Save')}</button>`;
  root.innerHTML = `<div class="scrim" data-act="close-modal"></div>
  <div class="dialog${m.wide ? ' wide' : ''}" role="dialog" aria-modal="true" aria-labelledby="mt">
    <header><h2 id="mt">${esc(m.title)}</h2><button class="iconbtn" data-act="close-modal" aria-label="Close">${ic('x')}</button></header>
    <form id="mform" novalidate>
      <div class="notice bad" role="alert" id="merr" hidden>${ic('alert')}<span></span></div>
      ${m.body || ''}
      <div class="foot">${foot}</div>
    </form></div>`;
  const first = $('.dialog input:not([readonly]):not([type=hidden]), .dialog select, .dialog textarea', root) || $('.dialog .foot .btn:last-child', root);
  first && first.focus();
}
const confirmBox = (title, text, cta, onConfirm) => openForm({ title, body: `<p>${esc(text)}</p>`, cta, danger: true, onSubmit: onConfirm });
const infoBox = (title, html) => openForm({ title, body: html, info: true });
/* form field builders */
const fText = (name, label, val = '', o = {}) => `<div class="field"><label for="f-${name}">${label}</label><input class="input${o.mono ? ' mono' : ''}" id="f-${name}" name="${name}" value="${esc(val)}" autocomplete="off"${o.type ? ` type="${o.type}"` : ''}${o.ph ? ` placeholder="${esc(o.ph)}"` : ''}${o.ro ? ' readonly' : ''}${o.extra || ''}>${o.hint ? `<span class="hint">${o.hint}</span>` : ''}</div>`;
const fSelect = (name, label, opts, val, o = {}) => `<div class="field"><label for="f-${name}">${label}</label><select class="select" id="f-${name}" name="${name}"${o.dis ? ' disabled' : ''}>${opts.map(([v, l]) => `<option value="${esc(v)}"${String(v) === String(val ?? '') ? ' selected' : ''}>${esc(l)}</option>`).join('')}</select>${o.hint ? `<span class="hint">${o.hint}</span>` : ''}</div>`;
const fArea = (name, label, val = '', o = {}) => `<div class="field"><label for="f-${name}">${label}</label><textarea class="input area" id="f-${name}" name="${name}" rows="${o.rows || 3}"${o.ph ? ` placeholder="${esc(o.ph)}"` : ''}>${esc(val)}</textarea>${o.hint ? `<span class="hint">${o.hint}</span>` : ''}</div>`;
const CAT_OPTS = [['Motorcycle', 'Motorcycle'], ['FourWheel', 'Four-wheel vehicle']];

function changePasswordForm() {
  openForm({
    title: 'Change password', cta: 'Save new password',
    body: fText('current', 'Current password', '', { type: 'password', extra: ' autocomplete="current-password"' })
      + fText('new', 'New password', '', { type: 'password', ph: 'At least 8 characters', extra: ' autocomplete="new-password"' })
      + fText('new2', 'Confirm new password', '', { type: 'password', extra: ' autocomplete="new-password"' }),
    async onSubmit(v) {
      if (v.new !== v.new2) throw new Error('The new passwords do not match.');
      await api('/api/password', 'POST', { current: v.current, new: v.new });
      toast('Password changed');
    },
  });
}

/* ================= render / routing ================= */
const typing = () => { const a = document.activeElement; return !!a && /INPUT|SELECT|TEXTAREA/.test(a.tagName) && a.closest('#view'); };
function render() {
  const app = $('#app');
  if (!S.me) { stopPolling(); app.innerHTML = vLogin(); return; }
  if (S.me.must_change_password) { stopPolling(); app.innerHTML = vForcePassword(); return; }
  if (!canSee(S.page)) S.page = 'dashboard';
  const inner = PAGES[S.page].render();
  app.innerHTML = shell(inner);
  $('#view')._html = inner;
  PAGES[S.page].mounted && PAGES[S.page].mounted();
}
/* redraw only the page body, and only if it changed and nobody is typing in it */
function refreshView(force) {
  const v = $('#view');
  if (!v || !S.me) return;
  const html = PAGES[S.page].render();
  if (!force && (html === v._html || typing())) return;
  v._html = html; v.innerHTML = html;
  PAGES[S.page].mounted && PAGES[S.page].mounted();
}
let pollTimer = null;
function stopPolling() { clearInterval(pollTimer); pollTimer = null; }
function go(p) {
  if (!canSee(p)) p = 'dashboard';
  const leaving = PAGES[S.page];
  if (leaving && leaving.leave && p !== S.page) leaving.leave();
  S.page = p; S.navOpen = false;
  if (S.modal) closeModal();
  try { if (location.hash !== '#' + p) history.replaceState(null, '', '#' + p); } catch (e) { /* file:// */ }
  stopPolling();
  render();
  const pg = PAGES[p];
  if (pg.load && !S.me.must_change_password) {
    pg.load();
    if (pg.every) pollTimer = setInterval(() => { if (!document.hidden && (!S.modal || pg.modalPoll)) pg.load(true); }, pg.every);
  }
  scrollTo(0, 0);
}
/* standard page loader: fetch, keep the result in pg.data, redraw */
async function loadInto(pg, url, quiet) {
  try { pg.data = await api(url); pg.error = ''; }
  catch (e) { if (e.status === 401) return; pg.error = e.message; if (!quiet) toast(e.message, true); }
  if (PAGES[S.page] === pg) pg.update ? pg.update() : refreshView(!quiet);
}
const loading = pg => pg.error ? `<div class="empty"><b>Could not load</b><span>${esc(pg.error)}</span><button class="btn sm" data-act="reload">Try again</button></div>` : '<div class="empty"><span>Loading…</span></div>';

async function startSession() {
  S.me = (await api('/api/me')).me;
  S.loginErr = ''; S.forgot = false; S.pwErr = '';
  const h = (location.hash || '').slice(1);
  go(PAGES[h] ? h : S.page);
}

/* ================= events ================= */
Object.assign(ACT, {
  nav: (t, e) => { e.preventDefault(); go(t.dataset.page); },
  'nav-toggle': () => { S.navOpen = !S.navOpen; render(); },
  'nav-close': () => { S.navOpen = false; render(); },
  theme: () => { S.theme = isDark() ? 'light' : 'dark'; localStorage.setItem('theme', S.theme); applyTheme(); render(); },
  reload: () => go(S.page),
  logout: () => {
    const leaving = PAGES[S.page]; leaving && leaving.leave && leaving.leave();
    api('/api/logout', 'POST').catch(() => {});
    stopPolling(); S.me = null; S.loginErr = ''; S.forgot = false; S.modal = null; renderModal(); render();
  },
  'change-password': () => changePasswordForm(),
  'login-role': t => { S.loginRole = t.dataset.role; S.loginErr = ''; const u = $('#u').value, p = $('#p').value; render(); $('#u').value = u; $('#p').value = p; $(`[data-role="${S.loginRole}"]`).focus(); },
  forgot: () => { S.forgot = true; S.loginErr = ''; const u = $('#u').value, p = $('#p').value; render(); $('#u').value = u; $('#p').value = p; },
  reveal: t => { const p = $('#' + t.dataset.for); const show = p.type === 'password'; p.type = show ? 'text' : 'password'; t.innerHTML = ic(show ? 'eyeoff' : 'eye'); t.setAttribute('aria-label', show ? 'Hide password' : 'Show password'); },
  'close-modal': () => closeModal(),
});

document.addEventListener('click', e => {
  const t = e.target.closest('[data-act]');
  if (!t || t.disabled) return;
  const f = ACT[t.dataset.act];
  if (f) f(t, e);
});
document.addEventListener('input', e => { const t = e.target, f = t.dataset.input && ACT[t.dataset.input]; if (f) f(t, e); });
document.addEventListener('change', e => { const t = e.target, f = t.dataset.change && ACT[t.dataset.change]; if (f) f(t, e); });
document.addEventListener('submit', async e => {
  e.preventDefault();
  const f = e.target;
  if (f.id === 'loginform') {
    const u = $('#u').value.trim(), p = $('#p').value;
    if (!u || !p) { S.loginErr = !u ? 'Enter your username.' : 'Enter your password.'; S.forgot = false; render(); $('#u').value = u; return; }
    try {
      await api('/api/login', 'POST', { username: u, password: p, role: S.loginRole });
      await startSession();
    } catch (err) { S.loginErr = err.message; S.forgot = false; render(); $('#u').value = u; }
  } else if (f.id === 'pwform') {
    const cur = $('#pw-cur').value, n1 = $('#pw-new').value, n2 = $('#pw-new2').value;
    S.pwErr = !cur ? 'Enter your current password.' : n1.length < 8 ? 'Use at least 8 characters for the new password.' : n1 !== n2 ? 'The new passwords do not match.' : '';
    if (!S.pwErr) {
      try { await api('/api/password', 'POST', { current: cur, new: n1 }); S.me.must_change_password = false; toast('Password changed'); go(S.page); return; }
      catch (err) { S.pwErr = err.message; }
    }
    render();
  } else if (f.id === 'mform' && S.modal) {
    const m = S.modal, btn = $('button[type=submit]', f);
    if (!m.onSubmit) { closeModal(); return; }
    btn && (btn.disabled = true);
    try {
      await m.onSubmit(Object.fromEntries(new FormData(f)), f);
      if (S.modal === m) closeModal();
    } catch (err) {
      const box = $('#merr', f);
      if (box) { box.hidden = false; $('span', box).textContent = err.message; }
      btn && (btn.disabled = false);
    }
  } else if (f.dataset.submit && ACT[f.dataset.submit]) {
    ACT[f.dataset.submit](f, e);
  }
});
document.addEventListener('keydown', e => { if (e.key === 'Escape' && S.modal) closeModal(); });
addEventListener('hashchange', () => { const h = location.hash.slice(1); if (S.me && canSee(h) && h !== S.page) go(h); });
/* notice a deactivated account or an ended session even on pages that do not poll */
setInterval(() => { if (S.me && !document.hidden && !pollTimer) api('/api/me').catch(() => {}); }, 30000);

applyTheme();
addEventListener('DOMContentLoaded', () => {
  try { const h = location.hash.slice(1); if (h) S.page = h; } catch (e) { /* ignore */ }
  startSession().catch(() => render());
});
