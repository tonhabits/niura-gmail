"""Deterministic local panel HTML (self-contained, no external assets)."""
from __future__ import annotations

from . import __version__

PANEL_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Niura Gmail — Panel</title>
<link rel="icon" href="/favicon.ico" sizes="any">
<link rel="icon" type="image/svg+xml" href="/favicon.svg">
<style>
  :root { --bg:#f4f4f5; --card:#ffffff; --line:#e4e4e7; --ink:#18181b; --muted:#71717a; --accent:#18181b; --ok:#16a34a; --warn:#d97706; --bad:#dc2626; }
  * { box-sizing: border-box; }
  body { margin:0; padding:20px; background:var(--bg); color:var(--ink); font-family:-apple-system,Segoe UI,Roboto,Helvetica,Arial,sans-serif; }
  .brand { display:flex; align-items:center; gap:10px; margin-bottom:4px; }
  .brand img { width:36px; height:36px; border-radius:9px; box-shadow:0 2px 8px rgba(49,46,129,.22); }
  h1 { font-size:20px; margin:0; }
  .sub { color:var(--muted); font-size:13px; margin-bottom:16px; }
  .grid { display:grid; grid-template-columns:repeat(auto-fit,minmax(260px,1fr)); gap:12px; }
  .card { background:var(--card); border:1px solid var(--line); border-radius:14px; padding:16px; }
  .card h2 { font-size:12px; text-transform:uppercase; letter-spacing:.06em; color:var(--muted); margin:0 0 10px; }
  .big { font-size:26px; font-weight:700; }
  .row { display:flex; justify-content:space-between; font-size:13px; padding:3px 0; border-bottom:1px dashed #f0f0f2; }
  .row:last-child { border-bottom:0; }
  .alert-row { padding:6px 0; border-bottom:1px dashed #f0f0f2; font-size:13px; }
  .alert-row:last-child { border-bottom:0; }
  .pill { display:inline-block; padding:2px 8px; border-radius:999px; font-size:11px; font-weight:700; }
  .ok { background:#dcfce7; color:#166534; }
  .warn { background:#fef3c7; color:#92400e; }
  .bad { background:#fee2e2; color:#991b1b; }
  button { border:1px solid var(--line); background:var(--card); border-radius:10px; padding:8px 12px; font-weight:600; cursor:pointer; margin-right:6px; }
  button.primary { background:var(--accent); color:#fff; border-color:var(--accent); }
  input { border:1px solid var(--line); border-radius:8px; padding:6px 8px; font-size:13px; }
  pre { background:#fafafa; border:1px solid var(--line); border-radius:10px; padding:10px; overflow:auto; font-size:12px; max-height:180px; }
  .muted { color:var(--muted); font-size:12px; }
  table { width:100%; border-collapse:collapse; font-size:12px; }
  td, th { text-align:left; padding:4px 6px; border-bottom:1px solid #f0f0f2; }
  th { color:var(--muted); font-weight:600; }
  .banners { display:none; margin-bottom:12px; }
  .banner { display:flex; gap:10px; align-items:flex-start; padding:11px 13px; border-radius:12px; border:1px solid; margin-bottom:8px; font-size:13px; }
  .banner:last-child { margin-bottom:0; }
  .banner.sev-info { background:#eff6ff; border-color:#bfdbfe; color:#1e3a8a; }
  .banner.sev-warning { background:#fffbeb; border-color:#fde68a; color:#78350f; }
  .banner.sev-critical { background:#fef2f2; border-color:#fecaca; color:#7f1d1d; }
  .banner .body { flex:1; min-width:0; }
  .banner .code { font-weight:700; }
  .banner .hint { font-size:12px; opacity:.88; margin-top:3px; }
  .banner code { display:inline-block; background:rgba(255,255,255,.75); padding:3px 7px; border-radius:7px; font-size:12px; margin-top:6px; word-break:break-all; }
  .banner button { padding:4px 9px; font-size:12px; margin:6px 0 0 4px; }
</style>
</head>
<body>
  <div class="brand"><img src="/assets/icon-256.png" alt="Niura Gmail" width="36" height="36"><h1>Niura Gmail</h1></div>
  <div class="sub">Local control panel · v__VERSION__ · deterministic gateway</div>
  <div class="card" style="margin-bottom:12px;">
    <label class="muted" for="token">API token (only if NIURA_API_TOKEN is set): </label>
    <input id="token" type="password" placeholder="bearer token" onchange="saveToken()">
    <button class="primary" onclick="refresh()">Refresh</button>
    <button onclick="action('/v1/flush', {max_batches: 10})">Flush queue</button>
    <button onclick="action('/v1/replay', {statuses: ['failed','deferred']})">Replay failed/deferred</button>
    <button onclick="dryRun('/v1/replay', {statuses: ['failed','deferred']}, 'replay')">Dry-run replay</button>
    <button onclick="action('/v1/spool/cleanup', {})">Cleanup orphan spool</button>
    <button onclick="dryRun('/v1/spool/cleanup', {}, 'spool cleanup')">Dry-run cleanup</button>
    <button onclick="purgeSpool()">Purge spool (ZDR)</button>
    <label class="muted" for="autoRefresh">Auto-refresh:</label>
    <select id="autoRefresh" onchange="setAutoRefresh()">
      <option value="0">off</option>
      <option value="10" selected>10s</option>
      <option value="30">30s</option>
      <option value="60">60s</option>
    </select>
    <button onclick="exportJson('/v1/status','niura-status.json')">Export status</button>
    <button onclick="exportJson('/v1/uptime','niura-uptime.json')">Export uptime</button>
    <button onclick="exportJson('/v1/audit?limit=200','niura-audit.json')">Export audit</button>
    <span id="msg" class="muted"></span>
    <div id="dryRunOut" class="muted" role="status" style="margin-top:8px;"></div>
  </div>
  <div id="banners" class="banners"></div>
  <div class="card" id="firstRunCard" style="margin-bottom:12px;">
    <h2>First-run checklist</h2>
    <div id="firstRun">loading…</div>
  </div>
  <div class="grid">
    <div class="card"><h2>Health &amp; transport</h2><div id="health">loading…</div></div>
    <div class="card"><h2>Quota</h2><div id="quota">loading…</div></div>
    <div class="card"><h2>Queue</h2><div id="queue">loading…</div></div>
    <div class="card"><h2>Alerts</h2><div id="alerts">loading…</div></div>
    <div class="card"><h2>Gmail labels (Niura/*)</h2><div id="labels">loading…</div></div>
    <div class="card"><h2>ZDR spool</h2><div id="spool">loading…</div></div>
    <div class="card"><h2>Quota history</h2><div id="quotaHistory">loading…</div></div>
    <div class="card"><h2>Recent audit (metadata only)</h2><div id="audit">loading…</div></div>
  </div>
  <div class="card" style="margin-top:12px;">
    <h2>Recent events (metadata only)</h2>
    <div style="margin-bottom:8px;">
      <label class="muted" for="evStatus">Status:</label>
      <select id="evStatus" onchange="refreshEvents()">
        <option value="">all</option>
        <option value="queued">queued</option>
        <option value="sent">sent</option>
        <option value="failed">failed</option>
        <option value="deferred">deferred</option>
      </select>
      <label class="muted" for="evKind">Kind:</label>
      <select id="evKind" onchange="refreshEvents()">
        <option value="">all</option>
        <option value="request">request</option>
        <option value="summary">summary</option>
        <option value="report">report</option>
      </select>
      <button onclick="refreshEvents()">Apply</button>
      <span id="evCount" class="muted"></span>
    </div>
    <div id="events">loading…</div>
  </div>
<script>
const $ = (id) => document.getElementById(id);
function token() { return localStorage.getItem('niura_token') || ''; }
function saveToken() { localStorage.setItem('niura_token', $('token').value.trim()); refresh(); }
function headers(extra) {
  const h = Object.assign({}, extra || {});
  const t = token();
  if (t) h['Authorization'] = 'Bearer ' + t;
  return h;
}
async function api(path, opts) {
  const res = await fetch(path, Object.assign({ headers: headers() }, opts || {}));
  const text = await res.text();
  let data; try { data = JSON.parse(text); } catch (e) { data = { raw: text }; }
  if (!res.ok) throw new Error((data && (data.error || data.message)) || ('http_' + res.status));
  return data;
}
function esc(s) { return String(s == null ? '' : s).replace(/[&<>"']/g, (c) => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c])); }
function row(k, v) { return '<div class="row"><span>' + esc(k) + '</span><b>' + esc(v) + '</b></div>'; }
function badge(ok, text) { return '<span class="pill ' + (ok ? 'ok' : 'warn') + '">' + esc(text) + '</span>'; }
function alertHelp(a) {
  const code = (a && a.code) || '';
  const map = {
    quota_exhausted: {
      command: 'niura-gmail-ctl quota --brief',
      hint: 'Daily quota budget used; deferred events resume automatically after the 08:00 UTC reset. Do not resend.'
    },
    transport_unconfigured: {
      command: 'niura-gmail oauth start --client-json client_secret.json',
      hint: 'Connect Gmail with OAuth (or configure the Apps Script webhook); queued events stay pending until a transport is ready.'
    },
    queue_stalled: {
      command: 'niura-gmail-ctl flush --wait --timeout 60',
      hint: 'Pending events are older than the stall threshold; inspect transport health and flush manually.'
    },
    spool_high: {
      command: 'niura-gmail-ctl spool cleanup --grace 0',
      hint: 'Spool is above 90% of its limit; clean orphaned payloads or purge pending spool.'
    },
    recent_failures: {
      command: 'niura-gmail-ctl replay --status failed --wait --timeout 60',
      hint: 'Events failed permanently in the last hour; inspect last_error in Recent events, then replay.'
    },
    worker_errors: {
      command: 'niura-gmail-ctl doctor --brief --fail-on-warn',
      hint: 'Worker tick raised exceptions in the last 15 minutes; check logs/daemon.log and run doctor.'
    },
    worker_stalled: {
      command: 'niura-gmail status',
      hint: 'Worker has not ticked recently; check daemon health and restart if needed (niura-gmail restart).'
    }
  };
  return map[code] || {
    command: 'niura-gmail-ctl doctor --brief --fail-on-warn',
    hint: 'Inspect status, metrics and the daemon log for details.'
  };
}
function alertBanner(a) {
  const sev = a.severity === 'critical' ? 'critical' : (a.severity === 'warning' ? 'warning' : 'info');
  const help = alertHelp(a);
  const pill = sev === 'critical' ? 'bad' : (sev === 'warning' ? 'warn' : 'ok');
  return '<div class="banner sev-' + sev + '"><div class="body"><div><span class="pill ' + pill + '">' + esc(a.severity || 'info') + '</span> <span class="code">' + esc(a.code) + '</span> — ' + esc(a.message) + '</div>' +
    '<div class="hint">' + esc(help.hint) + '</div>' +
    '<div><code>' + esc(help.command) + '</code> <button type="button" data-cmd="' + esc(help.command) + '" onclick="copyCmd(this)">Copy</button></div></div></div>';
}
function fallbackCopy(text, done) {
  try {
    const ta = document.createElement('textarea');
    ta.value = text;
    ta.style.position = 'fixed';
    ta.style.opacity = '0';
    document.body.appendChild(ta);
    ta.select();
    document.execCommand('copy');
    ta.remove();
    done();
  } catch (e) { $('msg').textContent = 'copy failed: ' + e.message; }
}
function copyCmd(btn) {
  const text = btn.getAttribute('data-cmd') || '';
  const done = () => { btn.textContent = 'Copied'; setTimeout(() => { btn.textContent = 'Copy'; }, 1500); };
  if (navigator.clipboard && navigator.clipboard.writeText) {
    navigator.clipboard.writeText(text).then(done).catch(() => fallbackCopy(text, done));
  } else {
    fallbackCopy(text, done);
  }
}
function firstRunRow(ok, label, detail, command) {
  const b = ok ? badge(true, 'ok') : badge(false, 'action');
  return '<div class="row"><span><b>' + esc(label) + '</b> <span class="muted">' + esc(detail) + '</span></span><span>' + b +
    (command ? ' <code>' + esc(command) + '</code> <button type="button" data-cmd="' + esc(command) + '" onclick="copyCmd(this)">Copy</button>' : '') + '</span></div>';
}
function renderFirstRun(st) {
  const worker = st.worker || {};
  const transportReady = !!st.transport_ready;
  const workerOk = !worker.stalled && !(worker.errors_total > 0);
  const enc = !!st.spool_encrypted;
  const tick = worker.last_tick_duration_s == null ? '—' : worker.last_tick_duration_s + 's';
  $('firstRun').innerHTML =
    firstRunRow(true, '1. Daemon up', 'v' + st.version + ' · home ok', '') +
    firstRunRow(transportReady, '2. Transport ready', st.transport || '—', transportReady ? '' : 'niura-gmail oauth start --client-json client_secret.json') +
    firstRunRow(workerOk, '3. Worker healthy', 'tick age ' + (worker.tick_age_s == null ? '—' : worker.tick_age_s + 's') + ' · last tick ' + tick, 'niura-gmail-ctl doctor --brief --fail-on-warn') +
    firstRunRow(enc, '4. Spool encryption', enc ? 'enabled' : 'optional · plaintext 0600', enc ? '' : 'niura-gmail spool-key init') +
    '<div class="row"><span><b>Quickstart / desktop</b> <span class="muted">checks, starts daemon, opens the native window</span></span><span><code>niura-gmail quickstart --desktop</code> <button type="button" data-cmd="niura-gmail quickstart --desktop" onclick="copyCmd(this)">Copy</button></span></div>';
}
async function refresh() {
  try {
    const st = await api('/v1/status');
    try { const inf = await api('/v1/info'); st.info = inf; } catch (e) {}
    renderFirstRun(st);
    $('health').innerHTML = row('version', st.version) + row('uptime (s)', st.uptime_s) + row('transport', st.transport) +
      row('transport ready', st.transport_ready ? 'yes' : 'no') + row('daemon', 'up') +
      row('last tick', st.worker.last_tick || '—') + row('oldest pending', st.oldest_pending_at || '—') +
      row('account profile', st.profile || 'default') + row('inbound poll', ((st.inbound || {}).last_poll || {}).source || '—') +
      row('inbound errors', ((st.inbound || {}).last_poll || {}).errors || 0) +
      row('provider errors', ((st.provider_errors || {}).rate_limit_403 || 0) + ' 403 / ' + ((st.provider_errors || {}).quota_exceeded || 0) + ' quota');
    const q = st.quota;
    $('quota').innerHTML = '<div class="big">' + esc(q.remaining) + ' / ' + esc(q.limit) + '</div>' +
      row('profile', (st.info && st.info.limits && st.info.limits.quota_profile) || '—') +
      row('used', q.used) + row('day', q.day) + row('reset', q.reset_at) + row('exhausted', q.exhausted ? 'yes' : 'no');
    const b = st.queue.by_status;
    $('queue').innerHTML = row('queued', b.queued) + row('deferred', b.deferred) + row('sent', b.sent) + row('failed', b.failed) +
      row('pending', st.queue.pending) + row('spool files', st.spool_files) + row('spool bytes', st.spool_bytes);
    const al = st.alerts || [];
    $('alerts').innerHTML = al.length ? al.map((a) => '<div class="alert-row"><div>' + badge(a.severity === 'info', a.severity) + ' <b>' + esc(a.code) + '</b></div><div class="muted">' + esc(a.message) + '</div></div>').join('') : badge(true, 'no alerts');
    const banners = $('banners');
    banners.innerHTML = al.length ? al.map(alertBanner).join('') : '';
    banners.style.display = al.length ? 'block' : 'none';
    $('spool').innerHTML = row('files', st.spool_files) + row('bytes', st.spool_bytes) +
      row('max files', st.spool_limits.max_files) + row('max bytes', st.spool_limits.max_bytes) +
      '<div class="row"><span>at-rest encryption</span>' + badge(!!st.spool_encrypted, st.spool_encrypted ? 'encrypted' : 'plaintext 0600') + '</div>';
    try {
      const lb = await api('/v1/labels');
      $('labels').innerHTML = lb.labels.map((l) => '<div class="row"><span>' + esc(l.name) + '</span>' + badge(l.present, l.present ? 'present' : 'missing') + '</div>').join('') +
        (lb.error ? '<div class="muted">note: ' + esc(lb.error) + '</div>' : '');
    } catch (e) { $('labels').innerHTML = '<span class="muted">' + esc(e.message) + '</span>'; }
    try {
      const qh = await api('/v1/quota/history?limit=7');
      $('quotaHistory').innerHTML = qh.days.length ? '<table><tr><th>day</th><th>used</th><th>remaining</th><th>exhausted</th></tr>' +
        qh.days.map((d) => '<tr><td>' + esc(d.day) + '</td><td>' + esc(d.used) + '</td><td>' + esc(d.remaining) + '</td><td>' + esc(d.exhausted ? 'yes' : 'no') + '</td></tr>').join('') + '</table>' : '<span class="muted">no quota usage yet</span>';
    } catch (e) { $('quotaHistory').innerHTML = '<span class="muted">' + esc(e.message) + '</span>'; }
    try {
      const au = await api('/v1/audit?limit=20');
      $('audit').innerHTML = au.entries.length ? '<table><tr><th>ts</th><th>action</th><th>event</th><th>status</th></tr>' +
        au.entries.slice().reverse().map((a) => '<tr><td>' + esc(a.ts || '') + '</td><td>' + esc(a.action || '') + '</td><td>' + esc(a.event_id || '') + '</td><td>' + esc(a.status || '') + '</td></tr>').join('') + '</table>' : '<span class="muted">no audit entries yet</span>';
    } catch (e) { $('audit').innerHTML = '<span class="muted">' + esc(e.message) + '</span>'; }
    await refreshEvents();
    $('msg').textContent = 'updated';
  } catch (e) { $('msg').textContent = 'error: ' + e.message; }
}
async function refreshEvents() {
  try {
    const params = new URLSearchParams({limit: '15'});
    if ($('evStatus').value) params.set('status', $('evStatus').value);
    if ($('evKind').value) params.set('kind', $('evKind').value);
    const ev = await api('/v1/events?' + params.toString());
    $('evCount').textContent = ev.count + ' shown';
    $('events').innerHTML = '<table><tr><th>id</th><th>kind</th><th>status</th><th>attempts</th><th>last_error</th><th>batch</th></tr>' +
      ev.events.map((e) => '<tr><td>' + esc(e.id) + '</td><td>' + esc(e.kind) + '</td><td>' + esc(e.status) + '</td><td>' + esc(e.attempts) + '</td><td>' + esc(e.last_error || '') + '</td><td>' + esc(e.batch_id || '') + '</td></tr>').join('') + '</table>';
  } catch (e) { $('events').innerHTML = '<span class="muted">' + esc(e.message) + '</span>'; }
}
async function action(path, body) {
  try {
    const res = await api(path, { method: 'POST', headers: headers({'Content-Type': 'application/json'}), body: JSON.stringify(body || {}) });
    $('msg').textContent = JSON.stringify(res).slice(0, 180);
    refresh();
  } catch (e) { $('msg').textContent = 'error: ' + e.message; }
}
function dryRunText(label, r) {
  if (r && Array.isArray(r.would_replay)) {
    const reasons = {};
    (r.skipped || []).forEach((s) => { reasons[s.reason] = (reasons[s.reason] || 0) + 1; });
    const parts = Object.keys(reasons).sort().map((k) => k + ' ' + reasons[k]).join(', ');
    return 'Dry-run ' + label + ': would replay ' + r.would_replay.length + ', skipped ' + (r.skipped || []).length + (parts ? ' (' + parts + ')' : '') + ' — no changes made';
  }
  if (r && r.would_shred != null) {
    return 'Dry-run ' + label + ': would shred ' + r.would_shred + ' orphan file(s), free ' + r.would_free_bytes + ' B (grace ' + r.grace_seconds + 's, spool files ' + r.spool_files + ') — no changes made';
  }
  return 'Dry-run ' + label + ': ' + JSON.stringify(r).slice(0, 160);
}
async function dryRun(path, body, label) {
  try {
    const payload = Object.assign({dry_run: true}, body || {});
    const res = await api(path, { method: 'POST', headers: headers({'Content-Type': 'application/json'}), body: JSON.stringify(payload) });
    const text = dryRunText(label, res);
    $('dryRunOut').textContent = text;
    $('msg').textContent = text;
  } catch (e) {
    $('dryRunOut').textContent = 'error: ' + e.message;
    $('msg').textContent = 'error: ' + e.message;
  }
}
function purgeSpool() {
  if (!confirm('Shred all pending spool payloads and mark queued events failed?')) return;
  action('/v1/spool/purge', {});
}
let refreshTimer = null;
function setAutoRefresh() {
  const v = parseInt($('autoRefresh').value, 10) || 0;
  localStorage.setItem('niura_auto_refresh', String(v));
  if (refreshTimer) clearInterval(refreshTimer);
  refreshTimer = v > 0 ? setInterval(refresh, v * 1000) : null;
}
async function exportJson(path, name) {
  try {
    const data = await api(path);
    const blob = new Blob([JSON.stringify(data, null, 2)], { type: 'application/json' });
    const a = document.createElement('a');
    a.href = URL.createObjectURL(blob);
    a.download = name;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(a.href), 1000);
    $('msg').textContent = 'exported ' + name;
  } catch (e) { $('msg').textContent = 'error: ' + e.message; }
}
const savedAuto = localStorage.getItem('niura_auto_refresh');
if (savedAuto !== null) $('autoRefresh').value = savedAuto;
$('token').value = token();
refresh();
setAutoRefresh();
</script>
</body>
</html>
""".replace("__VERSION__", __version__)


def panel_html() -> str:
    return PANEL_HTML
