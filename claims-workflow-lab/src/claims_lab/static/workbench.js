// Staff workbench client. Plain JavaScript, no build step. All rules are enforced by the server;
// this file only displays state and sends requests.
const $ = id => document.getElementById(id);
const W = { token: sessionStorage.getItem('lab_token'), who: sessionStorage.getItem('lab_who'), fields: {}, sel: null, lastJson: '', busy: false };
window.__wb = W;

function h(tag, attrs = {}, ...kids) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (k === 'class') e.className = v; else if (k.startsWith('on')) e.addEventListener(k.slice(2), v);
    else if (v === true) e.setAttribute(k, ''); else if (v !== false && v != null) e.setAttribute(k, v);
  }
  for (const k of kids.flat()) if (k != null && k !== false) e.append(k.nodeType ? k : document.createTextNode(String(k)));
  return e;
}
async function api(path, method = 'GET', body) {
  let r;
  try { r = await fetch('/api/v1' + path, { method, headers: { 'Content-Type': 'application/json', ...(W.token ? { Authorization: 'Bearer ' + W.token } : {}) }, body: body ? JSON.stringify(body) : undefined }); }
  catch (e) { throw new Error('Could not reach the local server. Is it still running? (./lab status)'); }
  let data = null; try { data = await r.json(); } catch (e) {}
  if (r.status === 401 && W.token) { signOut(); throw new Error('Your sign-in expired. Please sign in again.'); }
  if (!r.ok) {
    let msg = data && (data.error || data.detail) || `Request failed (${r.status})`;
    if (typeof msg !== 'string') msg = msg.error ? msg.error + ': ' + (msg.problems || []).join('; ') : (Array.isArray(msg) ? msg.map(x => (x.loc || []).slice(1).join('.') + ' ' + x.msg).join('; ') : JSON.stringify(msg));
    if (data && data.reasons && data.reasons.length) msg += ' - ' + data.reasons.join('; ');
    throw new Error(msg);
  }
  return data;
}
function showError(m) { const e = $('error'); e.textContent = m; e.classList.remove('hidden'); e.focus(); }
function notice(m) { const e = $('notice'); e.textContent = m; e.classList.remove('hidden'); $('error').classList.add('hidden'); setTimeout(() => e.classList.add('hidden'), 6000); }
async function act(fn, okMsg) { try { await fn(); if (okMsg) notice(okMsg); await refresh(true); } catch (e) { showError(e.message); await refresh(true); } }
const chip = (text, kind) => h('span', { class: 'chip ' + (kind || '') }, text);
const fmtTime = t => t ? new Date(t).toLocaleString() : '';
function fmtValue(f) {
  if (f.status === 'not_provided') return h('span', { class: 'muted' }, 'not provided');
  if (f.status === 'conflict') return h('span', { class: 'muted' }, 'sources disagree');
  return fmtRaw(f.kind || (W.fields[f.field] || {}).kind, f.state || f.status, f.value);
}
function fmtRaw(kind, state, v) {
  if (state === 'unknown') return h('em', {}, 'unknown (explicitly)');
  if (kind === 'tri') return v ? 'Yes' : 'No';
  if (kind === 'date') return v.value ? `${v.value}${v.precision !== 'day' ? ' (' + v.precision + ' only)' : ''}` : `"${v.raw}" (${v.precision.replace('_', ' ')})`;
  return String(v);
}
const STATUS_CHIP = { known: 'ok', unknown: 'warn', not_provided: '', conflict: 'bad' };

// ------------------------------------------------------------ note dialog (used for every audited action)
function askNote(title, extra) {
  return new Promise(resolve => {
    const d = $('note-dialog'); $('note-title').textContent = title; $('note-text').value = ''; $('note-error').classList.add('hidden');
    $('note-extra').replaceChildren(...(extra ? [extra] : []));
    const done = v => { d.close(); $('note-form').onsubmit = null; resolve(v); };
    $('note-cancel').onclick = () => done(null);
    d.oncancel = () => done(null);
    $('note-form').onsubmit = e => { e.preventDefault(); const n = $('note-text').value.trim();
      if (n.length < 3) { $('note-error').textContent = 'Please enter a short note explaining this action.'; $('note-error').classList.remove('hidden'); return; } done(n); };
    d.showModal(); (extra ? (d.querySelector('#note-extra select, #note-extra input') || $('note-text')) : $('note-text')).focus();
  });
}

// ------------------------------------------------------------ sign-in
async function initLogin() {
  const rs = await api('/auth/reviewers'); $('reviewer').replaceChildren(...rs.map(r => h('option', { value: r.id }, `${r.name} - ${r.role}`)));
  W.fields = await api('/fields');
  if (W.token) enter();
}
$('login-form').onsubmit = async e => {
  e.preventDefault();
  try { const out = await api('/auth/login', 'POST', { reviewer_id: $('reviewer').value, demo_pin: $('pin').value });
    W.token = out.token; W.who = out.reviewer_id; sessionStorage.setItem('lab_token', W.token); sessionStorage.setItem('lab_who', W.who); $('pin').value = ''; $('login-error').classList.add('hidden'); enter(); }
  catch (err) { const e = $('login-error'); e.textContent = err.message + '. The demo PIN for r.alvarez is demo-1234 (type all of it).'; e.classList.remove('hidden'); $('pin').focus(); $('pin').select(); }
};
function enter() { $('login-card').classList.add('hidden'); $('app').classList.remove('hidden'); $('signout').classList.remove('hidden'); $('whoami').textContent = 'Signed in: ' + W.who; refresh(true); }
function signOut() { W.token = null; sessionStorage.clear(); $('app').classList.add('hidden'); $('login-card').classList.remove('hidden'); $('signout').classList.add('hidden'); $('whoami').textContent = ''; }
$('signout').onclick = signOut;

// ------------------------------------------------------------ queues
async function refresh(force) {
  if (!W.token || W.busy) return; W.busy = true;
  try {
    const [claims, handoffs] = await Promise.all([api('/claims'), api('/staff/handoffs')]);
    $('queue').replaceChildren(...(claims.length ? claims.map(c => h('li', {}, h('button', { 'aria-current': W.sel && W.sel.id === c.claim_id ? 'true' : 'false', 'data-claim': c.claim_id, onclick: () => select('claim', c.claim_id) },
      h('div', {}, h('strong', {}, c.claimant_name || '(name not provided)'), ' ', h('span', { class: 'muted small' }, c.claim_id)),
      h('div', { class: 'small muted' }, `${c.employer_name || 'employer not provided'} - injury ${c.date_of_injury || 'date not provided'} - via ${c.origin}`),
      h('div', {}, chip(c.review_status.replace('_', ' '), c.review_status === 'approved' ? 'ok' : 'info'),
        c.top_priority ? chip(c.top_priority + ': ' + c.open_escalations.join(', '), c.top_priority === 'review' ? 'warn' : 'bad') : null,
        c.conflicts.length ? chip(c.conflicts.length + ' conflict(s)', 'bad') : null, c.missing.length ? chip(c.missing.length + ' missing', 'warn') : null,
        c.delivery_status ? chip('delivery: ' + c.delivery_status.replace('_', ' '), c.delivery_status === 'delivered' ? 'ok' : (c.delivery_status.startsWith('failed') ? 'bad' : 'info')) : null,
        c.handoff_status ? chip('handoff: ' + c.handoff_status.replace('_', ' '), '') : null)))) : [h('li', { class: 'muted small', style: 'border:0;padding:6px' }, 'No claims yet. Use "New report" or run the caller demo.')]));
    $('handoffs').replaceChildren(...(handoffs.length ? handoffs.map(x => h('li', {}, h('button', { 'aria-current': W.sel && W.sel.id === x.id ? 'true' : 'false', 'data-handoff': x.id, onclick: () => select('handoff', x.id) },
      h('div', {}, h('strong', {}, x.id), ' ', chip(x.status.replace('_', ' '), x.status === 'waiting' ? 'warn' : (x.status === 'completed' ? 'ok' : (['failed', 'timed_out'].includes(x.status) ? 'bad' : 'info'))), ' ', chip(x.priority, x.priority === 'review' ? '' : 'bad')),
      h('div', { class: 'small muted' }, `${x.reason} - requested ${fmtTime(x.requested_at)}`)))) : [h('li', { class: 'muted small', style: 'border:0;padding:6px' }, 'No handoffs.')]));
    if (W.sel && !document.querySelector('dialog[open]')) await renderDetail(force);
  } catch (e) { if (W.token) showError(e.message); } finally { W.busy = false; }
}
function select(kind, id) { W.sel = { kind, id }; W.lastJson = ''; refresh(true); }
setInterval(() => refresh(false), 2000);

async function renderDetail(force) {
  const data = W.sel.kind === 'claim' ? await api('/claims/' + W.sel.id) : await api('/staff/handoffs/' + W.sel.id);
  const json = JSON.stringify(data);
  if (!force && json === W.lastJson) return;
  if (!force && $('detail').contains(document.activeElement) && ['INPUT', 'TEXTAREA', 'SELECT'].includes(document.activeElement.tagName) && document.activeElement.value) return;
  W.lastJson = json;
  const focusId = document.activeElement && document.activeElement.id;
  $('detail').replaceChildren(...(W.sel.kind === 'claim' ? claimView(data) : handoffView(data)));
  if (focusId && $(focusId)) $(focusId).focus();
}

// ------------------------------------------------------------ claim detail
function escalationTable(list) {
  if (!list.length) return h('p', { class: 'muted' }, 'No escalation has been raised. That is not a classification: the intake path stays "potentially medical-only - pending human review".');
  return h('table', {}, h('thead', {}, h('tr', {}, ...['Reason code', 'Priority', 'Evidence (caller\'s words)', 'Rule version', 'Status'].map(t => h('th', {}, t)))),
    h('tbody', {}, ...list.map(e => h('tr', {}, h('td', {}, h('strong', {}, e.reason_code), h('div', { class: 'small muted' }, e.category.replaceAll('_', ' '))),
      h('td', {}, chip(e.priority, e.priority === 'review' ? 'warn' : 'bad')),
      h('td', {}, ...e.evidence.map(v => h('div', { class: 'small' }, `"${v.quote}"`, v.context && v.context.certainty === 'suspected' ? h('em', {}, ' (suspected, not confirmed)') : null, h('span', { class: 'muted' }, ' - ' + v.ref)))),
      h('td', { class: 'small' }, e.rule_version),
      h('td', {}, e.status === 'open' ? h('div', {}, chip('open', 'bad'), ' ', h('button', { 'data-dispose': e.id, onclick: () => dispose(e) }, 'Record disposition'))
        : h('div', { class: 'small' }, chip(e.disposition.replaceAll('_', ' '), 'ok'), h('div', {}, `${e.disposition_by}, ${fmtTime(e.disposition_at)}: ${e.disposition_note}`)))))));
}
async function dispose(e) {
  const sel = h('select', { id: 'disp-select' }, h('option', { value: 'handled_by_staff' }, 'Handled by staff - automation stays stopped'),
    h('option', { value: 'resume_automation_approved' }, 'Reviewed - automated questions may resume'), h('option', { value: 'no_action_needed' }, 'Reviewed - no further action needed'));
  const note = await askNote(`Disposition for ${e.reason_code}`, h('div', {}, h('label', { for: 'disp-select' }, 'Disposition'), sel));
  if (note) act(() => api(`/staff/escalations/${e.id}/disposition`, 'POST', { disposition: sel.value, note }), 'Disposition recorded.');
}
function claimView(d) {
  const s = d.summary, id = s.claim_id, out = [];
  const fact = fid => d.fields.flatMap(f => f.history).find(x => x.fact_id === fid);
  out.push(h('section', { class: 'card' }, h('div', { class: 'row' }, h('h2', { style: 'margin:0' }, `Claim ${id}`), chip(d.claim.review_status.replace('_', ' '), d.claim.review_status === 'approved' ? 'ok' : 'info'),
    chip('origin: ' + d.claim.origin), h('span', { class: 'sp' }), h('span', { class: 'muted small' }, 'created ' + fmtTime(d.claim.created_at))),
    h('p', { class: 'small muted', style: 'margin-bottom:0' }, 'Synthetic record. No coverage, compensability, benefit or medical decision is made by this system.')));

  out.push(h('section', { class: 'card' }, h('h2', {}, 'Routing reasons'), escalationTable(d.escalations)));

  // approval + delivery
  const dl = d.deliveries[d.deliveries.length - 1];
  out.push(h('section', { class: 'card' }, h('h2', {}, 'Approval and handoff to the simulated claims system'),
    d.approval_blockers.length ? h('div', { class: 'msg warn' }, h('strong', {}, 'Cannot be approved yet:'), h('ul', { style: 'margin:4px 0 0' }, ...d.approval_blockers.map(b => h('li', {}, b))))
      : (d.claim.review_status === 'approved' ? h('div', { class: 'msg ok' }, `Approved by ${d.claim.approved_by} on ${fmtTime(d.claim.approved_at)}: ${d.claim.approval_note}`) : h('div', { class: 'msg info' }, 'No blockers. A reviewer may approve this claim for submission.')),
    h('div', { class: 'row' },
      h('button', { id: 'approve-btn', class: 'primary', onclick: async () => { const n = await askNote('Approve this claim for downstream submission'); if (n) act(() => api(`/claims/${id}/approve`, 'POST', { confirm: true, note: n }), 'Approved.'); } }, 'Approve for submission'),
      h('button', { id: 'submit-btn', onclick: () => act(() => api(`/claims/${id}/submit`, 'POST'), 'Queued for delivery.') }, 'Submit to simulated claims system'),
      h('span', { class: 'muted small' }, 'Both buttons are always shown: the server refuses the request when the rules are not met.')),
    h('h3', {}, 'Delivery history'),
    !d.deliveries.length ? h('p', { class: 'muted' }, 'Nothing has been submitted.') : d.deliveries.map(x => h('div', {},
      h('div', { class: 'row' }, h('strong', {}, x.id), chip(x.status.replace('_', ' '), x.status === 'delivered' ? 'ok' : (x.status.startsWith('failed') ? 'bad' : 'info')),
        h('span', { class: 'small muted' }, `attempts ${x.attempts}/${x.max_attempts} - idempotency key ${x.idempotency_key}`),
        x.status === 'failed_exhausted' ? h('button', { onclick: () => act(() => api(`/deliveries/${x.id}/retry`, 'POST'), 'Retry scheduled.') }, 'Retry (same idempotency key)') : null),
      x.receipt ? h('div', { class: 'msg ok small' }, `Receipt ${x.receipt.receiptId} from the SIMULATED claims system at ${fmtTime(x.receipt.receivedAt)}`) : null,
      x.last_error && x.status !== 'delivered' ? h('div', { class: 'msg warn small' }, 'Last result: ' + x.last_error) : null,
      h('table', {}, h('thead', {}, h('tr', {}, ...['#', 'Started', 'Outcome', 'HTTP', 'Detail'].map(t => h('th', {}, t)))),
        h('tbody', {}, ...x.history.map(a => h('tr', {}, h('td', {}, a.attempt_no), h('td', { class: 'small' }, fmtTime(a.started_at)), h('td', {}, a.outcome || 'in progress'), h('td', {}, a.http_status || ''), h('td', { class: 'small' }, a.detail || ''))))),
      h('details', {}, h('summary', {}, 'Payload sent (simulated FNOL v1 format)'), h('pre', {}, JSON.stringify(x.payload, null, 2)))))));

  // discrepancies
  const openD = d.discrepancies.filter(x => x.status === 'open');
  if (openD.length) out.push(h('section', { class: 'card' }, h('h2', {}, 'Discrepancies - sources disagree'), ...openD.map(x => {
    const f = d.fields.find(y => y.field === x.field);
    return h('div', { style: 'margin-bottom:10px' }, h('strong', {}, f.label), h('table', {}, h('tbody', {}, ...x.signature.split(',').map(Number).map(fid => { const ft = fact(fid);
      return h('tr', {}, h('td', {}, fmtRaw(f.kind, ft.state, ft.value)), h('td', { class: 'small' }, `${ft.source_kind} (${ft.source_ref})`), h('td', { class: 'small muted' }, ft.evidence.map(e => `${e.ref}${e.quote ? ': "' + e.quote + '"' : ''}`).join(' | ')),
        h('td', {}, h('button', { 'data-accept-fact': fid, onclick: async () => { const n = await askNote(`Accept this value for ${f.label}`); if (n) act(() => api(`/claims/${id}/discrepancies/${x.id}/resolve`, 'POST', { accept_fact_id: fid, note: n }), 'Discrepancy resolved.'); } }, 'Accept this value'))); }))),
      h('button', { onclick: () => correct(id, f) }, 'Enter a different value'));
  })));

  // fields
  out.push(h('section', { class: 'card' }, h('h2', {}, 'Collected information'),
    h('table', {}, h('thead', {}, h('tr', {}, ...['Field', 'Current value', 'Status', 'Source and evidence', ''].map(t => h('th', {}, t)))),
      h('tbody', {}, ...d.fields.map(f => { const cur = f.current_fact_id ? fact(f.current_fact_id) : null;
        return h('tr', {}, h('td', {}, f.label), h('td', {}, fmtValue(f)), h('td', {}, chip(f.status.replace('_', ' '), STATUS_CHIP[f.status])),
          h('td', { class: 'small' }, cur ? h('div', {}, h('strong', {}, cur.source_kind), ` (${cur.source_ref}) `, ...cur.evidence.map(e => h('div', { class: 'muted' }, `${e.ref}${e.quote ? ': "' + e.quote + '"' : ''}`)), cur.note ? h('div', {}, h('em', {}, cur.note)) : null) : null,
            f.history.length > 1 ? h('details', {}, h('summary', {}, `History (${f.history.length} entries)`), h('ul', { class: 'tl' }, ...f.history.map(x => h('li', {}, fmtRaw(f.kind, x.state, x.value), ` - ${x.source_kind} (${x.source_ref}), recorded ${fmtTime(x.recorded_at)} by ${x.recorded_by}${x.note ? ' - ' + x.note : ''}`)))) : null),
          h('td', {}, h('button', { 'data-correct': f.field, onclick: () => correct(id, f) }, f.status === 'not_provided' ? 'Enter' : 'Correct'))); })))));

  out.push(h('section', { class: 'card' }, h('h2', {}, 'Missing information'),
    s.missing.length ? h('ul', {}, ...s.missing.map(m => h('li', {}, (W.fields[m] || {}).label || m))) : h('p', { class: 'muted' }, 'No required field is missing.'),
    h('h2', {}, 'Suggested administrative tasks'),
    d.tasks.length ? h('table', {}, h('tbody', {}, ...d.tasks.map(t => h('tr', {}, h('td', {}, chip(t.status, t.status === 'open' ? 'warn' : 'ok')), h('td', {}, h('strong', {}, t.title), h('div', { class: 'small muted' }, t.detail || '')),
      h('td', {}, t.status === 'open' ? h('button', { onclick: () => act(() => api(`/claims/${id}/tasks/${t.id}/close`, 'POST'), 'Task closed.') }, 'Mark done') : h('span', { class: 'small muted' }, `closed by ${t.closed_by}`)))))) : h('p', { class: 'muted' }, 'No tasks.')));

  out.push(h('section', { class: 'card' }, h('div', { class: 'row' }, h('h2', { style: 'margin:0' }, 'Employer / policy lookup (simulated policy API)'), h('span', { class: 'sp' }), h('button', { onclick: () => act(() => api(`/claims/${id}/policy-lookup`, 'POST'), 'Lookup repeated.') }, 'Retry lookup')),
    !d.policy_lookups.length ? h('p', { class: 'muted' }, 'No lookup attempted yet.') : h('table', {}, h('tbody', {}, ...d.policy_lookups.map(p => h('tr', {}, h('td', { class: 'small' }, fmtTime(p.at)),
      h('td', {}, chip(p.outcome.replaceAll('_', ' '), p.outcome === 'match_found' ? 'ok' : 'warn')),
      h('td', { class: 'small' }, p.outcome === 'match_found' ? p.result.matches.map(m => `${m.employerName} - ${m.policyNumber} (${m.state}) record on file ${m.effectiveFrom} to ${m.effectiveTo}`).join('; ')
        : p.outcome === 'unavailable' ? `System error: ${p.error}. This says nothing about whether a policy exists.` : p.outcome === 'no_match_returned' ? 'The simulator returned no matching record for the details given. Not a coverage determination.' : (p.error || ''))))))));

  out.push(h('section', { class: 'card' }, h('h2', {}, 'Source evidence'),
    ...d.submissions.map(x => h('details', {}, h('summary', {}, `Original submission ${x.id} - ${x.format} - source record ${x.source_record_id} - received ${fmtTime(x.received_at)}`), h('pre', {}, JSON.stringify(x.raw, null, 2)))),
    d.turns.length ? h('details', { open: true }, h('summary', {}, `Interview transcript (${d.turns.length} turns)`), h('div', { class: 'transcript' }, ...d.turns.map(t => h('div', { class: 'turn ' + t.speaker }, h('div', { class: 'who' }, `${t.speaker} - turn ${t.seq}`), h('div', {}, t.text))))) : null,
    !d.submissions.length && !d.turns.length ? h('p', { class: 'muted' }, 'No source material.') : null));

  out.push(h('section', { class: 'card' }, h('h2', {}, 'Timeline (audit trail)'), h('ul', { class: 'tl' }, ...d.timeline.map(t => h('li', {}, h('strong', {}, t.kind.replaceAll('_', ' ')), ` - ${t.actor} - ${fmtTime(t.at)}`,
    h('details', {}, h('summary', { class: 'small' }, 'detail'), h('pre', {}, JSON.stringify(t.detail, null, 2))))))));
  return out;
}
async function correct(claimId, f) {
  const spec = W.fields[f.field];
  const state = h('select', { id: 'corr-state' }, h('option', { value: 'known' }, 'Known value'), h('option', { value: 'unknown' }, 'Confirmed unknown'));
  let input;
  if (spec.kind === 'tri') input = h('select', { id: 'corr-value' }, h('option', { value: 'true' }, 'Yes'), h('option', { value: 'false' }, 'No'));
  else if (spec.kind === 'enum') input = h('select', { id: 'corr-value' }, ...spec.values.map(v => h('option', { value: v }, v.replaceAll('_', ' '))));
  else if (spec.kind === 'date') input = h('input', { id: 'corr-value', type: 'date' });
  else input = h('input', { id: 'corr-value', style: 'width:100%' });
  if (f.status === 'known') input.value = spec.kind === 'tri' ? String(f.value) : (spec.kind === 'date' ? (f.value.precision === 'day' ? f.value.value : '') : f.value);
  const note = await askNote(`Correct: ${f.label}`, h('div', {}, h('label', { for: 'corr-state' }, 'This field is'), state, h('label', { for: 'corr-value' }, 'Value'), input));
  if (!note) return;
  const known = state.value === 'known';
  const value = !known ? null : (spec.kind === 'tri' ? input.value === 'true' : input.value);
  act(() => api(`/claims/${claimId}/corrections`, 'POST', { field: f.field, state: state.value, value, note }), 'Correction recorded.');
}

// ------------------------------------------------------------ handoff detail
function handoffView(d) {
  const x = d.handoff, s = d.session, open = ['accepted', 'active'].includes(x.status), mine = x.accepted_by === W.who;
  return [
    h('section', { class: 'card' }, h('div', { class: 'row' }, h('h2', { style: 'margin:0' }, `Handoff ${x.id}`), chip(x.status.replace('_', ' '), x.status === 'completed' ? 'ok' : (['failed', 'timed_out'].includes(x.status) ? 'bad' : 'warn')), chip(x.priority, x.priority === 'review' ? '' : 'bad'),
      h('span', { class: 'sp' }), h('button', { onclick: () => select('claim', x.claim_id) }, 'Open claim ' + x.claim_id)),
      h('p', {}, h('strong', {}, 'Reason: '), x.reason, x.accepted_by ? ` - accepted by ${x.accepted_by}` : ''),
      x.priority === 'emergency' ? h('div', { class: 'msg error' }, 'Possible current emergency. The caller was immediately told to call 911; the system did not and cannot contact emergency services.') : null,
      ['timed_out', 'failed'].includes(x.status) ? h('div', { class: 'msg warn' }, 'This handoff was not completed. The escalation is still open and a follow-up task exists on the claim. Nothing has been scheduled automatically.') : null,
      h('div', { class: 'row' },
        x.status === 'waiting' ? h('button', { id: 'accept-btn', class: 'primary big', onclick: () => act(() => api(`/staff/handoffs/${x.id}/accept`, 'POST'), 'Accepted. Say hello to the caller.') }, 'Accept handoff') : null,
        x.status === 'active' && mine ? h('button', { id: 'complete-btn', onclick: async () => { const n = await askNote('Complete this handoff (what was the outcome?)'); if (n) act(() => api(`/staff/handoffs/${x.id}/complete`, 'POST', { note: n }), 'Handoff completed.'); } }, 'End chat and complete handoff') : null),
      h('details', {}, h('summary', {}, 'Handoff audit trail'), h('ul', { class: 'tl' }, ...d.transitions.map(t => h('li', {}, `${t.from_status || 'new'} -> ${t.to_status} - ${t.actor} - ${fmtTime(t.at)}${t.note ? ' - ' + t.note : ''}`))))),
    h('section', { class: 'card' }, h('h2', {}, 'Chat with caller (local text channel)'),
      h('div', { class: 'transcript', id: 'staff-chat' }, ...(d.messages.length ? d.messages.map(m => h('div', { class: 'turn ' + (m.sender === 'system' ? 'system' : m.sender) }, h('div', { class: 'who' }, m.sender === 'staff' ? m.sender_id : m.sender), h('div', {}, m.text))) : [h('p', { class: 'muted small' }, 'No messages yet.')])),
      h('form', { class: 'row', style: 'margin-top:8px', onsubmit: e => { e.preventDefault(); const i = $('staff-msg'); const v = i.value.trim(); if (!v) return; i.value = ''; act(() => api(`/staff/handoffs/${x.id}/messages`, 'POST', { text: v })); } },
        h('label', { for: 'staff-msg', class: 'hidden' }, 'Message to caller'), h('input', { id: 'staff-msg', style: 'flex:1', placeholder: open && mine ? 'Type a message to the caller' : 'Accept the handoff to chat', disabled: !(open && mine), autocomplete: 'off' }), h('button', { id: 'staff-send', disabled: !(open && mine) }, 'Send'))),
    h('section', { class: 'card' }, h('h2', {}, 'Why this was escalated - evidence'), escalationTable(s.escalations)),
    h('section', { class: 'card' }, h('h2', {}, 'Information collected so far'),
      d.collected.length ? h('table', {}, h('tbody', {}, ...d.collected.map(f => h('tr', {}, h('td', {}, f.label), h('td', {}, fmtValue(f)), h('td', {}, chip(f.status, STATUS_CHIP[f.status])))))) : h('p', { class: 'muted' }, 'Nothing collected yet.'),
      h('h3', {}, 'Interview transcript'), h('div', { class: 'transcript' }, ...s.turns.map(t => h('div', { class: 'turn ' + t.speaker }, h('div', { class: 'who' }, t.speaker), h('div', {}, t.text))))),
  ];
}

// ------------------------------------------------------------ new report dialog
const SAMPLE_A = { formatVersion: 'A1', claimRef: 'NM-2026-000123', rcvdTs: '11/04/2026 09:15', empName: 'Harborview Logistics', polNo: 'WC-SIM-10021', state: 'FL', wkrFirst: 'Dana', wkrLast: 'Sample', doi: '11/03/2026', dor: '11/03/2026', accDesc: 'Lifting a box of parts, felt a pull in the lower back', bodyPart: 'lower back', lostTimeInd: 'N', rtwRestrInd: 'U', txInd: 'Y', txType: 'CLINIC' };
const SAMPLE_B = { schema: 'harbor.fnol/2', meta: { submissionId: 'HT-88412', submittedAt: '2026-11-05T14:15:00Z' }, employer: { legalName: 'Harborview Logistics', policy: { number: 'WC-SIM-10021' }, jurisdiction: 'FL' }, employee: { fullName: 'Sample, Dana' }, injury: { occurred: { year: 2026, month: 11, day: 4 }, reportedToEmployer: '2026-11-04', narrative: 'Strained lower back moving stock', bodyParts: ['lower back'], description: 'strain' }, treatment: { received: true, setting: 'urgent_care' }, work: { lostTime: 'unknown', restrictions: { present: null, notes: '' }, reducedSchedule: false } };
const FORM_FIELDS = [['claimant_name', 'Worker name'], ['employer_name', 'Employer'], ['policy_number', 'Policy number'], ['jurisdiction_state', 'State'], ['date_of_injury', 'Date of injury', 'date'], ['date_reported', 'Date reported', 'date'],
  ['incident_description', 'What happened'], ['body_part', 'Body part'], ['treatment_received', 'Treatment received', 'tri'], ['missed_work', 'Missed work', 'tri'], ['reduced_hours', 'Reduced hours', 'tri'], ['restrictions', 'Restrictions', 'tri']];
let reportTab = 'form';
function setTab(t) {
  reportTab = t; $('report-form').classList.toggle('hidden', t !== 'form'); $('report-json').classList.toggle('hidden', t === 'form'); $('report-error').classList.add('hidden');
  for (const k of ['form', 'a', 'b']) $('tab-' + k).classList.toggle('primary', k === t);
  if (t !== 'form') { $('report-text').value = JSON.stringify(t === 'a' ? SAMPLE_A : SAMPLE_B, null, 2);
    $('report-json-note').textContent = t === 'a' ? 'SIMULATED flat format (fictional "Northfield Mutual A1"): US dates, Y/N/U flags.' : 'SIMULATED nested format (fictional "Harbor TPA harbor.fnol/2"): ISO or partial dates, yes/no/unknown.'; }
}
$('new-report').onclick = () => {
  $('report-form').replaceChildren(...FORM_FIELDS.map(([name, label, kind]) => h('div', {}, h('label', { for: 'rf-' + name }, label),
    kind === 'tri' ? h('select', { id: 'rf-' + name }, h('option', { value: '' }, 'not provided'), h('option', { value: 'yes' }, 'yes'), h('option', { value: 'no' }, 'no'), h('option', { value: 'unknown' }, 'unknown'))
      : h('input', { id: 'rf-' + name, type: kind === 'date' ? 'date' : 'text', style: 'width:100%', autocomplete: 'off' }))));
  setTab('form'); $('report-attach').value = ''; $('report-dialog').showModal(); $('tab-form').focus();
};
$('tab-form').onclick = () => setTab('form'); $('tab-a').onclick = () => setTab('a'); $('tab-b').onclick = () => setTab('b');
$('report-cancel').onclick = () => $('report-dialog').close();
$('report-submit').onclick = async () => {
  const attach = $('report-attach').value.trim(), qs = attach ? '?claim_id=' + encodeURIComponent(attach) : '';
  try {
    let out;
    if (reportTab === 'form') { const body = {}; for (const [name] of FORM_FIELDS) { const v = $('rf-' + name).value.trim(); if (v) body[name] = v; }
      if (!Object.keys(body).length) throw new Error('Enter at least one field.'); out = await api('/intake/form' + qs, 'POST', body); }
    else { let payload; try { payload = JSON.parse($('report-text').value); } catch (e) { throw new Error('The payload is not valid JSON: ' + e.message); }
      out = await api('/intake/carrier/sim-carrier-' + reportTab + qs, 'POST', payload); }
    $('report-dialog').close(); notice(out.duplicate ? `This exact payload was already received (claim ${out.claim_id}); nothing was duplicated.` : `Report recorded on claim ${out.claim_id}. Policy lookup: ${out.policy_lookup.replaceAll('_', ' ')}.` + (out.issues.length ? ' Issues: ' + out.issues.join(' | ') : ''));
    select('claim', out.claim_id);
  } catch (e) { $('report-error').textContent = e.message; $('report-error').classList.remove('hidden'); }
};

// ------------------------------------------------------------ simulator controls
async function loadSim() {
  const s = await api('/demo/sim');
  if (!s.reachable) { $('sim-state').textContent = s.error; return; }
  $('sim-policy').value = s.control.policy_mode; $('sim-claims').value = s.control.claims_mode; $('sim-count').value = s.control.fault_count || '';
  $('sim-state').textContent = `The simulated claims system currently holds ${s.received.count} record(s).`;
}
$('sim-open').onclick = async () => { $('sim-error').classList.add('hidden'); $('sim-dialog').showModal(); try { await loadSim(); } catch (e) { $('sim-state').textContent = e.message; } };
$('sim-close').onclick = () => $('sim-dialog').close();
$('sim-apply').onclick = async () => {
  try { await api('/demo/sim', 'POST', { policy_mode: $('sim-policy').value, claims_mode: $('sim-claims').value, fault_count: $('sim-count').value ? Number($('sim-count').value) : null }); await loadSim(); notice('Simulator settings applied.'); $('sim-dialog').close(); }
  catch (e) { $('sim-error').textContent = e.message; $('sim-error').classList.remove('hidden'); }
};
initLogin().catch(e => showError(e.message));
