'use strict';
const $ = id => document.getElementById(id);
const film = $('film');
let S = null;            // scene data from the server
let lang = 'hi-IN';
let ctx = null;          // Web Audio context, created on the first click
let playing = [];        // sounds that are scheduled or playing
let busyUntil = 0;       // so two voices never talk over each other
let generation = 0;      // bumps whenever sound is stopped, to drop late replies
let fired = new Set();   // lines already spoken in this pass
let subtitleTimers = [];
let heardSource = 'auto';
let lastOwn = null;
const clips = new Map(); // "lang:index" -> promise of {text, buffer}

const status = text => { $('status').textContent = text; };
const nameOf = code => S.languages.find(l => l[0] === code)[1];

async function api(op, params = {}, options = {}) {
  const res = await fetch('/api/voice?' + new URLSearchParams({ op, ...params }), options);
  let data;
  try { data = await res.json(); } catch { throw new Error('The server did not answer properly.'); }
  if (!res.ok) throw new Error(data.error || 'Request failed.');
  return data;
}

// ---------- sound ----------
function audio() {
  ctx = ctx || new (window.AudioContext || window.webkitAudioContext)();
  if (ctx.state === 'suspended') ctx.resume();
  return ctx;
}

function decode(b64) {
  const bytes = Uint8Array.from(atob(b64), c => c.charCodeAt(0));
  return new Promise((ok, fail) => audio().decodeAudioData(bytes.buffer, ok, fail));
}

function stopSound() {
  generation++;
  playing.forEach(s => { try { s.stop(); } catch { /* already stopped */ } });
  playing = [];
  busyUntil = 0;
  subtitleTimers.forEach(clearTimeout);
  subtitleTimers = [];
  $('subtitle').hidden = true;
}

// Speak a clip (or demo beeps) and show its subtitle for as long as it lasts.
function voice(clip, who) {
  const c = audio();
  const start = Math.max(c.currentTime, busyUntil);
  let length;
  if (clip.buffer) {
    const s = c.createBufferSource();
    s.buffer = clip.buffer;
    s.connect(c.destination);
    s.start(start);
    playing.push(s);
    length = clip.buffer.duration;
  } else {
    length = Math.min(3.5, 0.045 * clip.text.length + 0.4);
    for (let t = 0; t < length; t += 0.18) {
      const o = c.createOscillator(), g = c.createGain();
      o.frequency.value = S.characters[who].pitch * (1 + 0.12 * ((t * 17) % 1));
      g.gain.value = 0.06;
      o.connect(g).connect(c.destination);
      o.start(start + t);
      o.stop(start + t + 0.11);
      playing.push(o);
    }
  }
  busyUntil = start + length + 0.15;
  const delay = (start - c.currentTime) * 1000;
  subtitleTimers.push(setTimeout(() => {
    $('speaker').textContent = S.characters[who].label + ':';
    $('words').textContent = clip.text;
    $('subtitle').hidden = false;
  }, delay));
  const until = busyUntil;
  subtitleTimers.push(setTimeout(() => { if (busyUntil <= until) $('subtitle').hidden = true; }, delay + length * 1000 + 900));
}

// ---------- the scene ----------
function getClip(i, code) {
  const key = code + ':' + i;
  if (!clips.has(key)) {
    const promise = api('line', { i, lang: code, v: S.version }).then(async d => {
      const clip = { text: d.text, buffer: d.audio ? await decode(d.audio) : null };
      showTranslation(i, code, clip.text);
      return clip;
    });
    // Keep a failure for a while, so the playback loop does not retry it ten times a second.
    promise.catch(e => { status(e.message); setTimeout(() => clips.delete(key), 15000); });
    clips.set(key, promise);
  }
  return clips.get(key);
}

async function prepare(from) {
  const wanted = S.lines.map((l, i) => i).filter(i => S.lines[i].at >= from - 0.3 && S.lines[i].at < from + 16);
  if (!wanted.length) return;
  status('Preparing ' + nameOf(lang) + ' voices...');
  const code = lang;
  for (let k = 0; k < wanted.length; k += 2) {
    await Promise.all(wanted.slice(k, k + 2).map(i => getClip(i, code)));
  }
  status('');
}

function markPosition(t) {
  fired = new Set(S.lines.map((l, i) => i).filter(i => S.lines[i].at < t - 0.3));
}

async function fire(i) {
  fired.add(i);
  const mine = generation, code = lang;
  try {
    const clip = await getClip(i, code);
    if (mine !== generation || code !== lang || film.paused) return;
    if (film.currentTime - S.lines[i].at > 5) return; // too late to make sense
    voice(clip, S.lines[i].who);
  } catch (e) { status(e.message); }
}

function tick() {
  const t = film.currentTime;
  $('seek').value = t;
  $('clock').textContent = Math.floor(t / 60) + ':' + String(Math.floor(t % 60)).padStart(2, '0');
  if (film.paused) return;
  S.lines.forEach((line, i) => {
    if (fired.has(i)) return;
    if (t >= line.at && t < line.at + 1.5) fire(i);
    else if (line.at > t && line.at - t < 12) getClip(i, lang).catch(() => {});
  });
  const scene = S.scenes.filter(s => s.start <= t + 0.5).length - 1;
  if (document.activeElement !== $('scene')) $('scene').value = scene;
  if (t >= S.end) film.pause();
}

async function play() {
  audio();
  if (film.currentTime >= S.end - 0.5) jump(0);
  $('play').disabled = true;
  try {
    markPosition(film.currentTime);
    await prepare(film.currentTime);
    await film.play();
  } catch (e) {
    status(e.message || 'Could not play the film.');
  } finally {
    $('play').disabled = false;
  }
}

function jump(t) {
  stopSound();
  film.currentTime = t;
  markPosition(t);
}

async function restartAt(t) {
  film.pause();
  jump(t);
  await play();
}

function chooseLanguage(code) {
  const wasPlaying = !film.paused, t = film.currentTime;
  lang = code;
  localStorage.setItem('scs-lang', code);
  stopSound();
  document.querySelectorAll('#languages button').forEach(b => b.setAttribute('aria-pressed', b.dataset.code === code));
  buildScript();
  // Say the line we were just on again, now in the new language.
  const recent = S.lines.filter(l => l.at <= t && t - l.at < 6).pop();
  if (recent) restartAt(Math.max(0, recent.at - 0.3));
  else if (wasPlaying) restartAt(t);
}

// ---------- the script list ----------
function showTranslation(i, code, text) {
  if (code !== lang) return;
  const el = document.querySelector('#script li[data-i="' + i + '"] .spoken');
  if (el) el.textContent = text === S.lines[i].text ? '' : text; // no need to print the same words twice
}

function buildScript() {
  $('script').replaceChildren(...S.lines.map((line, i) => {
    const li = document.createElement('li');
    li.dataset.i = i;
    const hear = Object.assign(document.createElement('button'), { textContent: 'Hear' });
    hear.onclick = async () => {
      audio();
      film.pause();
      stopSound();
      try { voice(await getClip(i, lang), line.who); status(''); } catch (e) { status(e.message); }
    };
    const source = line.source === 'title card' ? ' (title card)' : '';
    li.append(hear,
      Object.assign(document.createElement('b'), { textContent: S.characters[line.who].label + source + ': ' }),
      line.text + ' ',
      Object.assign(document.createElement('small'), { className: 'spoken' }));
    return li;
  }));
  S.lines.forEach((l, i) => {
    const p = clips.get(lang + ':' + i);
    if (p) p.then(c => showTranslation(i, lang, c.text), () => {});
  });
}

// ---------- your own line ----------
function playOwn() {
  if (!lastOwn) return;
  audio();
  film.pause();
  stopSound();
  voice(lastOwn.clip, lastOwn.who);
}

async function own(op) {
  const text = $('line').value.trim();
  if (!text) { $('answer').textContent = 'Type or say a line first.'; return; }
  audio();
  film.pause();
  stopSound();
  const who = op === 'ask' ? 'king' : $('who').value;
  const code = lang;
  $('say').disabled = $('ask').disabled = true;
  $('answer').textContent = op === 'ask' ? 'The king is thinking...' : 'Translating into ' + nameOf(code) + '...';
  try {
    const d = await api(op, {}, {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ text, lang: code, who, source: heardSource })
    });
    lastOwn = { who, clip: { text: d.text, buffer: d.audio ? await decode(d.audio) : null } };
    let shown = S.characters[who].label + ': ' + d.text;
    if (op === 'ask' && d.english !== d.text) shown += '  (' + d.english + ')';
    if (d.demo) shown += op === 'ask' ? '' : '  (Demo mode: with a key this is spoken in ' + nameOf(code) + '.)';
    $('answer').textContent = shown;
    $('again').hidden = false;
    playOwn();
  } catch (e) {
    $('answer').textContent = e.message;
  } finally {
    $('say').disabled = $('ask').disabled = false;
  }
}

let recorder = null;
async function record() {
  if (recorder) { recorder.stop(); return; }
  if (!navigator.mediaDevices || !window.MediaRecorder) {
    $('answer').textContent = 'This browser cannot record. Type your line instead.';
    return;
  }
  audio();
  film.pause();
  stopSound();
  let stream;
  try { stream = await navigator.mediaDevices.getUserMedia({ audio: true }); }
  catch { $('answer').textContent = 'The microphone is blocked. Allow it, or type your line.'; return; }
  const type = ['audio/webm;codecs=opus', 'audio/mp4', 'audio/ogg;codecs=opus'].find(t => MediaRecorder.isTypeSupported(t));
  const chunks = [];
  recorder = new MediaRecorder(stream, type ? { mimeType: type, audioBitsPerSecond: 32000 } : {});
  recorder.ondataavailable = e => chunks.push(e.data);
  const limit = setTimeout(() => recorder && recorder.stop(), S.limits.seconds * 1000);
  recorder.onstop = async () => {
    clearTimeout(limit);
    stream.getTracks().forEach(t => t.stop());
    const blob = new Blob(chunks, { type: recorder.mimeType || type || 'audio/webm' });
    recorder = null;
    $('mic').classList.remove('recording');
    $('mic').textContent = 'Speak';
    $('answer').textContent = 'Listening...';
    try {
      const d = await api('listen', {}, { method: 'POST', headers: { 'Content-Type': blob.type }, body: blob });
      if (d.demo) { $('answer').textContent = 'Demo mode: hearing you needs a key. Type your line instead.'; return; }
      $('line').value = d.text.slice(0, S.limits.chars);
      heardSource = d.source;
      await own('say');
    } catch (e) { $('answer').textContent = e.message; }
  };
  recorder.start();
  $('mic').classList.add('recording');
  $('mic').textContent = 'Stop';
  $('answer').textContent = 'Speak now, then press Stop.';
}

// ---------- start ----------
async function init() {
  S = await api('status');
  const saved = localStorage.getItem('scs-lang');
  if (S.languages.some(l => l[0] === saved)) lang = saved;
  $('note').textContent = S.note;
  if (!S.live) {
    $('mode').textContent = 'Demo mode: no Sarvam key yet. Voices are beeps and lines are not translated.';
    $('mode').hidden = false;
  }
  film.src = S.film;
  $('seek').max = S.end;
  S.languages.forEach(([code, english, native]) => {
    const b = document.createElement('button');
    b.dataset.code = code;
    b.setAttribute('aria-pressed', code === lang);
    b.append(Object.assign(document.createElement('span'), { textContent: english }));
    if (native !== english) b.append(Object.assign(document.createElement('span'), { textContent: native, lang: code }));
    b.onclick = () => chooseLanguage(code);
    $('languages').append(b);
  });
  S.scenes.forEach((s, i) => $('scene').append(new Option(s.title, i)));
  Object.entries(S.characters).forEach(([id, c]) => $('who').append(new Option(c.label, id, id === 'king', id === 'king')));
  buildScript();
  if (!S.custom) {
    document.querySelector('.own').hidden = true;
  }
  $('play').onclick = () => {
    if (film.paused) play();
    else { film.pause(); stopSound(); }
  };
  $('scene').onchange = e => { e.target.blur(); restartAt(S.scenes[+e.target.value].start); };
  $('seek').oninput = e => jump(+e.target.value);
  $('say').onclick = () => own('say');
  $('ask').onclick = () => own('ask');
  $('again').onclick = playOwn;
  $('mic').onclick = record;
  $('line').oninput = () => { heardSource = 'auto'; };
  $('line').onkeydown = e => { if (e.key === 'Enter') own('say'); };
  film.onplay = () => { $('play').textContent = 'Pause'; };
  film.onpause = () => { $('play').textContent = 'Play'; };
  film.onerror = () => status('The film did not load. Check your connection, or run get_film.py to keep a copy next to the app.');
  setInterval(tick, 100);
}

init().catch(e => status(e.message));
