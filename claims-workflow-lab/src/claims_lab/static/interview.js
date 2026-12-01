// Caller-side client for the voice interview. Plain JavaScript, no build step.
const $ = id => document.getElementById(id);
const S = { session: null, action: null, stream: null, rec: null, chunks: [], recording: false, busy: false,
            analyser: null, buf: null, heardVoice: false, lastVoice: 0, recStart: 0, interrupted: false,
            sendOnStop: true, manualStop: false, bargeTicks: 0, lastMsgId: 0, playedCount: 0, terminal: false };
const VOICE_RMS = 0.035, END_SILENCE_MS = 1600, NO_SPEECH_MS = 9000, MAX_REC_MS = 30000;
const TERMINAL = ['stopped_by_caller', 'completed', 'closed_by_staff'];
window.__lab = S;   // exposed for the automated browser check

async function api(path, opts = {}) {
  let r;
  try { r = await fetch(path, opts); }
  catch (e) { throw new Error('Could not reach the local server. Is it still running? (./lab status)'); }
  let body = null; try { body = await r.json(); } catch (e) {}
  if (!r.ok) {
    const d = body && (body.error || body.detail);
    throw new Error(typeof d === 'string' ? d : (d ? JSON.stringify(d) : `Request failed (${r.status})`));
  }
  return body;
}
function showError(msg) { const e = $('error'); e.textContent = msg; e.classList.remove('hidden'); e.focus(); }
function clearError() { $('error').classList.add('hidden'); }
function addTurn(box, who, text, cls) {
  const d = document.createElement('div'); d.className = 'turn ' + (cls || who);
  const w = document.createElement('div'); w.className = 'who'; w.textContent = who;
  const t = document.createElement('div'); t.textContent = text;
  d.append(w, t); $(box).append(d); $(box).scrollTop = $(box).scrollHeight;
}

// ---------------------------------------------------------------- playback
function stopPlayback() { const p = $('player'); if (!p.paused) { p.pause(); } $('stop-playback').disabled = true; }
function play(url) {
  const p = $('player'); p.src = url; $('stop-playback').disabled = false;
  p.play().catch(() => showError('The browser blocked audio playback. Press "Play prompt again" to hear the prompt. The text is shown above.'));
}
$('player').addEventListener('ended', () => {
  S.playedCount++; document.body.dataset.playedCount = S.playedCount; $('stop-playback').disabled = true;
  if ($('auto-listen').checked && S.stream && S.action && S.action.expects !== 'none' && !S.terminal) startRecording(false);
});
$('stop-playback').onclick = stopPlayback;
$('replay').onclick = () => { if (S.action && S.action.audio_ref) play(S.action.audio_ref.url); };

function setAction(a) {
  S.action = a;
  addTurn('transcript', 'Automated interviewer', a.prompt_text, 'system');
  if (a.action === 'emergency_stop') { const e = $('emergency'); e.textContent = a.prompt_text; e.classList.remove('hidden'); }
  if (a.audio_ref) play(a.audio_ref.url);
  else if (a.tts_error) showError('Speech synthesis failed, so this prompt is shown as text only: ' + a.tts_error);
  document.body.dataset.action = a.action;
}
function setStatus(state, label) {
  S.terminal = TERMINAL.includes(state);
  const text = { active: 'Interview in progress.', confirming: 'Waiting for you to confirm.', clarifying_capacity: 'Checking one answer with you.',
    paused_escalated: 'Automated questions are paused for a person to review.', paused_speech_failure: 'Paused: the last audio could not be processed.',
    emergency: 'Interview stopped. Follow the emergency instruction above.', stopped_by_caller: 'You stopped the interview.',
    completed: 'Interview finished. A person will review the answers.', closed_by_staff: 'A staff member has taken over this report.' }[state] || state;
  $('status').textContent = text; document.body.dataset.state = state;
  $('inspect-summary').textContent = `Session ${S.session} - state: ${state} - intake path: ${label || ''}`;
  for (const id of ['record', 'text-send', 'fixture-send', 'text-input']) $(id).disabled = S.terminal || (id === 'record' && !S.stream) || (id === 'fixture-send' && S.speechOff);
}

// ---------------------------------------------------------------- turns
function handleTurn(out) {
  const p = out.event.payload, res = out.result;
  let said = p.transcript ? p.transcript.text : (out.event.event_type === 'speech_failed' ? '(audio could not be processed)' : '(no speech detected)');
  addTurn('transcript', 'You', said, 'caller');
  if (p.transcript && p.transcript.stt && p.transcript.stt.uncertain)
    addTurn('transcript', 'Note', 'The recogniser was not confident about that audio, so it was not used as an answer.', 'system');
  if (out.event.event_type === 'speech_failed') showError('Speech processing failed: ' + p.failure.error + '. Nothing was recorded as an answer.');
  $('inspect-event').textContent = JSON.stringify(out.event, null, 2);
  $('inspect-result').textContent = JSON.stringify({ result: res, timings: out.timings }, null, 2);
  setStatus(res.session_state, res.routing.route_label);
  setAction(res.next_action);
}
async function turn(fn) {
  if (S.busy || !S.session) return; S.busy = true; clearError();
  try { handleTurn(await fn()); } catch (e) { showError(e.message); } finally { S.busy = false; }
}
const base = () => `/api/v1/interview/sessions/${S.session}`;
function sendAudio(blob, mode, interrupted) {
  const fd = new FormData(); fd.append('audio', blob, 'turn.audio'); fd.append('input_mode', mode); fd.append('interrupted_prompt', interrupted ? 'true' : 'false');
  return turn(() => api(base() + '/audio', { method: 'POST', body: fd }));
}
$('text-form').onsubmit = e => {
  e.preventDefault(); const v = $('text-input').value.trim(); if (!v) return; stopPlayback(); $('text-input').value = '';
  turn(() => api(base() + '/text', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ text: v }) }));
};
$('fixture-send').onclick = async () => {
  const url = $('fixture-select').value; if (!url || S.busy) return; stopPlayback(); clearError();
  try {
    const blob = await (await fetch(url)).blob();
    const fp = $('fixture-player'); fp.src = url;
    fp.onended = () => sendAudio(blob, 'fixture_audio', false);
    fp.play().catch(() => sendAudio(blob, 'fixture_audio', false));
  } catch (e) { showError('Could not load the fixture audio.'); }
};

// ---------------------------------------------------------------- microphone
$('enable-mic').onclick = async () => {
  clearError();
  if (S.stream) { S.stream.getTracks().forEach(t => t.stop()); S.stream = null; $('enable-mic').textContent = 'Turn microphone on';
    $('mic-state').textContent = 'Microphone is off.'; $('record').disabled = true; return; }
  if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
    showError('This page cannot use the microphone here. Browsers only allow it on localhost or HTTPS - open the app through http://localhost (for example over an SSH tunnel). You can still type or send a fixture.'); return; }
  try {
    S.stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true } });
  } catch (e) {
    const why = { NotAllowedError: 'Microphone permission was denied. Allow the microphone for this site in the browser address bar and try again',
                  NotFoundError: 'No microphone was found on this computer', NotReadableError: 'The microphone is in use by another application' }[e.name] || ('The microphone could not be started (' + e.name + ')');
    $('mic-state').textContent = 'Microphone unavailable.'; document.body.dataset.mic = 'denied';
    showError(why + '. You can still type your answers or send a synthetic fixture.'); return;
  }
  const ctx = new (window.AudioContext || window.webkitAudioContext)();
  S.analyser = ctx.createAnalyser(); S.analyser.fftSize = 1024; S.buf = new Float32Array(1024);
  ctx.createMediaStreamSource(S.stream).connect(S.analyser);
  $('enable-mic').textContent = 'Turn microphone off'; $('mic-state').textContent = 'Microphone is on. Nothing is recorded until recording starts.';
  $('record').disabled = S.terminal; document.body.dataset.mic = 'on';
};
function startRecording(interrupted) {
  if (!S.stream || S.recording || S.busy || S.terminal) return;
  stopPlayback(); S.chunks = [];
  S.rec = new MediaRecorder(S.stream);
  S.rec.ondataavailable = e => { if (e.data.size) S.chunks.push(e.data); };
  S.rec.onstop = () => {
    S.recording = false; $('rec-flag').classList.add('hidden'); $('record').textContent = 'Start recording'; $('record').setAttribute('aria-pressed', 'false');
    document.body.dataset.recording = 'false';
    if (!S.sendOnStop) return;
    if (!S.heardVoice && !S.manualStop) turn(() => api(base() + '/silence', { method: 'POST' }));
    else sendAudio(new Blob(S.chunks, { type: S.rec.mimeType }), 'microphone', S.interrupted);
  };
  S.rec.start(); S.recording = true; S.interrupted = interrupted; S.heardVoice = interrupted; S.manualStop = false; S.sendOnStop = true;
  S.recStart = performance.now(); S.lastVoice = S.recStart;
  $('rec-flag').classList.remove('hidden'); $('record').textContent = 'Stop and send'; $('record').setAttribute('aria-pressed', 'true');
  document.body.dataset.recording = 'true';
}
function stopRecording(manual) { if (S.recording) { S.manualStop = manual; S.rec.stop(); } }
$('record').onclick = () => S.recording ? stopRecording(true) : startRecording(false);
setInterval(() => {       // level meter, end-of-speech detection, and barge-in
  if (!S.analyser) return;
  S.analyser.getFloatTimeDomainData(S.buf);
  let sum = 0; for (const v of S.buf) sum += v * v; const rms = Math.sqrt(sum / S.buf.length);
  $('meter').style.width = Math.min(100, rms * 600) + '%';
  const now = performance.now(), voiced = rms > VOICE_RMS;
  if (S.recording) {
    if (voiced) { S.heardVoice = true; S.lastVoice = now; }
    if ((S.heardVoice && now - S.lastVoice > END_SILENCE_MS) || (!S.heardVoice && now - S.recStart > NO_SPEECH_MS) || now - S.recStart > MAX_REC_MS) stopRecording(false);
  } else if (!$('player').paused && $('barge-in').checked && S.stream) {
    S.bargeTicks = voiced ? S.bargeTicks + 1 : 0;
    if (S.bargeTicks >= 3) { S.bargeTicks = 0; document.body.dataset.bargedIn = 'true'; startRecording(true); }   // caller spoke: stop talking, start listening
  }
}, 100);

// ---------------------------------------------------------------- handoff chat + polling
function renderHandoff(h) {
  if (!h) return;
  $('chat-card').classList.remove('hidden'); document.body.dataset.handoff = h.status;
  $('handoff-status').textContent = { requested: 'A staff member has been requested.', waiting: 'Waiting for a staff member to accept. No one has joined yet.',
    accepted: 'A staff member has accepted and is joining.', active: 'You are chatting with a staff member.', completed: 'The staff member has ended the chat.',
    failed: 'The handoff failed. Your information is saved as an open task.', timed_out: 'No staff member was available. Your information is saved as an open task. Nothing has been scheduled.' }[h.status];
  const open = h.status === 'accepted' || h.status === 'active'; $('chat-input').disabled = !open; $('chat-send').disabled = !open;
  for (const m of h.messages || []) if (m.id > S.lastMsgId) { S.lastMsgId = m.id;
    addTurn('chat', m.sender === 'staff' ? 'Staff: ' + m.sender_id : (m.sender === 'claimant' ? 'You' : 'System'), m.text, m.sender === 'system' ? 'system' : m.sender); }
}
$('chat-form').onsubmit = async e => {
  e.preventDefault(); const v = $('chat-input').value.trim(); if (!v) return; $('chat-input').value = '';
  try { await api(base() + '/messages', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ text: v }) }); poll(); }
  catch (err) { showError(err.message); }
};
async function poll() {
  if (!S.session) return;
  try {
    const v = await api(base() + '?heartbeat=true');
    renderHandoff(v.handoff);
    if (!S.busy && S.action && v.next_action.prompt_text !== S.action.prompt_text) {   // staff or a timeout changed what happens next
      const next = await api(base() + '/speak', { method: 'POST' });
      setStatus(v.session_state, v.route_label); setAction(next);
    }
  } catch (e) { /* shown on the next user action */ }
}
setInterval(poll, 1500);

// ---------------------------------------------------------------- start
api('/api/v1/health').then(hl => {
  if (hl.speech_enabled) return;
  S.speechOff = true; document.body.dataset.speech = 'off';
  $('speech-off').textContent = 'Text-only mode: ' + hl.speech_disabled_reason + '. Prompts are shown as text and answers are typed.';
  $('speech-off').classList.remove('hidden');
  for (const id of ['enable-mic', 'fixture-send', 'replay', 'fixture-select']) $(id).disabled = true;
}).catch(() => {});
$('start').onclick = async () => {
  clearError();
  if (!$('ack').checked) { showError('Please tick the box to confirm you will only use made-up information.'); $('ack').focus(); return; }
  try {
    const out = await api('/api/v1/interview/sessions', { method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ claimant_name: $('name').value, retain_audio: $('retain').checked, acknowledge_synthetic: true }) });
    S.session = out.session_id; document.body.dataset.session = out.session_id; document.body.dataset.claim = out.claim_id;
    $('start-card').classList.add('hidden'); for (const id of ['talk-card', 'inspect-card']) $(id).classList.remove('hidden');
    setStatus(out.session_state, ''); setAction(out.next_action); $('enable-mic').focus();
    const fx = await api('/api/v1/voice/fixtures');
    $('fixture-select').replaceChildren(...fx.map(f => { const o = document.createElement('option'); o.value = f.url; o.textContent = `${f.id} - "${f.text}"`; return o; }));
    if (!fx.length || S.speechOff) { $('fixture-send').disabled = true; }
  } catch (e) { showError(e.message); }
};
