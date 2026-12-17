// The child's reader for an Asset Forge picture book (/static/reader.html?book=<id>), and, with &edit=1, the tap-spot
// editor people use to drag each interaction target onto the art. Same look and rules as the approved Fablewood
// prototype: full picture, only the words, few big round controls, story-bound taps, and the
// narration: a page's approved take (else its newest take, for preview), with a Read-to-me toggle.

const $ = (s) => document.querySelector(s);
const q = new URLSearchParams(location.search);
const BID = q.get('book');
const EDIT = q.get('edit') === '1';
const reader = $('#reader'), art = $('#art'), img = $('#artimg'), textEl = $('#text'), fx = $('#fx'), bg = $('#bg');
const S = { page: 0, para: 0, wide: false, visited: new Set(), taps: {}, taught: new Set(), idleT: 0, readyT: 0,
  set: { read: true, hint: true, snd: true, rm: matchMedia('(prefers-reduced-motion: reduce)').matches } };
let BOOK = null, PAGES = [], RAW = null, dirty = false, TITLE_VOICE = null;  // TITLE_VOICE: the cover's take

const media = (rel) => (rel ? `/book-media/${BID}/${rel}` : '');
const esc = (t) => String(t).replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));

async function api(path, body) {
  const r = await fetch(path, body ? { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) } : {});
  const d = await r.json();
  if (!r.ok || d.status === 'error') throw new Error(d.error?.message || r.statusText);
  return d;
}

// Every target becomes one hotspot; a target that stands for several things (count) takes that many taps.
function hotspots(page) {
  const out = [];
  (page.interactions || []).forEach((it, i) => (it.targets || []).forEach((t) => {
    const b = t.box || [0.5, 0.5, 0.2, 0.2];
    out.push({ id: t.id, ii: i, target: t, label: t.label, count: t.count || 1, placed: !!t.box,
      x: b[0], y: b[1], w: b[2], h: b[3], fx: it.effect || [], line: it.line || '', teach: !!it.teach });
  }));
  return out;
}

async function load() {
  RAW = await api(`/api/books/${BID}`);
  const pages = RAW.pages?.pages || [];
  BOOK = RAW;
  PAGES = pages.map((p) => ({ ...p, img: media(p.image), card: p.layout?.card || 'tl', focus: p.layout?.focus ?? 0.5, hot: hotspots(p) }));
  document.title = `${RAW.title} — preview`;
  $('#ctitle').textContent = RAW.title;
  const src = RAW.config?.source;
  $('#cby').textContent = src ? [src.author, src.illustrator].filter(Boolean).join(' & ') : (RAW.concept?.logline || '');
  $('#credit').innerHTML = src ? esc(src.attribution || '') + (src.url ? ` <a href="${esc(src.url)}" target="_blank" rel="noopener">source</a>` : '')
    : 'Made with Asset Forge for Fablewood. Preview only: words and art still need a person’s approval.';
  try {  // narration takes: approved first; a ready take stands in so people can preview before approving
    const nar = await api(`/api/books/${BID}/narration`);
    for (const n of nar.pages || []) { const pg = PAGES.find((p) => p.n === n.n); if (pg) pg.voice = media(n.approved || n.audio); }
    const t = (nar.pages || []).find((p) => p.n === 0);  // page 0 is the title, read on the cover
    TITLE_VOICE = t && (t.approved || t.audio) ? media(t.approved || t.audio) : null;
  } catch { /* no script yet: the book reads silently */ }
  $('#listen').hidden = EDIT || !PAGES.some((p) => p.voice);
  const cover = RAW.cover || PAGES.find((p) => p.img)?.img;
  $('#cover').classList.toggle('blank', !cover);
  if (cover) $('#coverimg').src = cover;
  $('#hear').hidden = EDIT || !TITLE_VOICE;
  sayTitle();
}

/* ---------- sound effects only (Web Audio, no files) ---------- */
let AC;
function ac() { if (!S.set.snd) return null; try { if (!AC) AC = new (window.AudioContext || window.webkitAudioContext)(); if (AC.state === 'suspended') AC.resume(); } catch { return null; } return AC; }
function chime(up = 0) { const a = ac(); if (!a) return; [784, 1175].forEach((f, i) => { const t = a.currentTime + i * 0.09, o = a.createOscillator(), g = a.createGain(); o.frequency.value = f * (1 + up * 0.12); g.gain.setValueAtTime(0, t); g.gain.linearRampToValueAtTime(0.12, t + 0.02); g.gain.exponentialRampToValueAtTime(0.001, t + 0.7); o.connect(g).connect(a.destination); o.start(t); o.stop(t + 0.8); }); }
function noise(dur, freq, vol, attack) { const a = ac(); if (!a) return; const n = a.sampleRate * dur, b = a.createBuffer(1, n, a.sampleRate), d = b.getChannelData(0); let l = 0; for (let i = 0; i < n; i++) { l = (l + 0.02 * (Math.random() * 2 - 1)) / 1.02; d[i] = l * 3.5; }
  const s = a.createBufferSource(), f = a.createBiquadFilter(), g = a.createGain(); s.buffer = b; f.type = 'lowpass'; f.frequency.value = freq; g.gain.setValueAtTime(0, a.currentTime); g.gain.linearRampToValueAtTime(vol, a.currentTime + attack); g.gain.exponentialRampToValueAtTime(0.001, a.currentTime + dur); s.connect(f).connect(g).connect(a.destination); s.start(); }
const rumble = (v) => noise(2.4, 180, v, 0.05), thunder = () => { noise(0.35, 2000, 0.5, 0.005); setTimeout(() => noise(3, 150, 0.9, 0.03), 80); }, patter = () => noise(1.6, 3200, 0.12, 0.2);
function boing() { const a = ac(); if (!a) return; const o = a.createOscillator(), g = a.createGain(), t = a.currentTime; o.frequency.setValueAtTime(300, t); o.frequency.exponentialRampToValueAtTime(700, t + 0.18); g.gain.setValueAtTime(0.15, t); g.gain.exponentialRampToValueAtTime(0.001, t + 0.35); o.connect(g).connect(a.destination); o.start(t); o.stop(t + 0.4); }

/* ---------- narration ---------- */
const voice = new Audio();
voice.addEventListener('playing', () => $('#listen').classList.add('speaking'));
['pause', 'ended'].forEach((e) => voice.addEventListener(e, () => $('#listen').classList.remove('speaking')));
function speak(force = false) {
  voice.pause();
  const src = PAGES[S.page]?.voice;
  $('#replay').hidden = EDIT || !src;  // every page with a voice can be heard again, Read to me on or off
  if ((!S.set.read && !force) || !src || EDIT || reader.style.display !== 'block') return;
  if (!voice.src.endsWith(src)) voice.src = src;
  voice.currentTime = 0;
  voice.play().catch(() => {});  // a browser may block the first play until a tap; the replay button is that tap
}
function setRead(on) {
  S.set.read = on; $('#sRead').checked = on;
  const b = $('#listen'); b.setAttribute('aria-pressed', String(on)); b.setAttribute('aria-label', `Read to me: ${on ? 'on' : 'off'}`);
  if (on) speak(); else voice.pause();
}
$('#listen').addEventListener('click', (e) => { e.stopPropagation(); setRead(!S.set.read); });
$('#replay').addEventListener('click', (e) => { e.stopPropagation(); speak(true); });
voice.addEventListener('playing', () => $('#replay').classList.add('speaking'));
['pause', 'ended'].forEach((ev) => voice.addEventListener(ev, () => $('#replay').classList.remove('speaking')));
$('#sRead').addEventListener('change', (e) => setRead(e.target.checked));
function sayTitle(force = false) {  // the cover reads the title (Read to me on), and the speaker reads it again
  if ((!S.set.read && !force) || !TITLE_VOICE || EDIT) return;
  voice.pause();
  if (!voice.src.endsWith(TITLE_VOICE)) voice.src = TITLE_VOICE;
  voice.currentTime = 0;
  voice.play().catch(() => {});  // a first play may be blocked until a tap: the speaker is that tap
}
$('#hear').addEventListener('click', (e) => { e.stopPropagation(); sayTitle(true); });
voice.addEventListener('playing', () => $('#hear').classList.toggle('speaking', voice.src.endsWith(TITLE_VOICE || '\0')));
['pause', 'ended'].forEach((ev) => voice.addEventListener(ev, () => $('#hear').classList.remove('speaking')));

/* ---------- layout (as the prototype) ---------- */
function layout() {
  const W = innerWidth, H = innerHeight, pg = PAGES[S.page]; if (!pg) return;
  const ar = img.naturalWidth ? img.naturalWidth / img.naturalHeight : 16 / 9;
  S.wide = W / H > 1.8; reader.classList.toggle('wide', S.wide);
  let aw, ah, ax, ay, mask = 'none';
  if (S.wide) { aw = W; ah = W / ar; if (ah < H) { ah = H; aw = H * ar; } ax = (W - aw) / 2; ay = (H - ah) / 2; }
  else if (W >= H) { ah = Math.max(W / ar, H * 0.78); aw = ah * ar; ax = (W - aw) * pg.focus; ay = 0; mask = 'linear-gradient(180deg,#000 88%,transparent)'; }
  else { aw = W; ah = W / ar; ax = 0; ay = Math.max(84, (H - ah) * 0.14); mask = 'linear-gradient(180deg,transparent,#000 8%,#000 90%,transparent)'; }
  if (EDIT) mask = 'none';
  Object.assign(art.style, { left: ax + 'px', top: ay + 'px', width: aw + 'px', height: ah + 'px' }); art.style.setProperty('--mask', mask);
  const src = pg.img ? 'url("' + pg.img + '")' : 'none', bandB = H - (ay + ah), bandT = ay;
  for (const [el, band] of [[$('#extB'), bandB], [$('#extT'), bandT]]) {
    el.classList.toggle('on', band > 4 && !!pg.img); if (band <= 4) continue;
    const strip = ah * 0.12, scale = (band + strip) / strip;
    Object.assign(el.style, { top: (el.id === 'extB' ? ay + ah - strip : 0) + 'px', height: (band + strip) + 'px', left: ax + 'px', width: aw + 'px',
      backgroundImage: src, backgroundSize: '100% ' + (ah * scale) + 'px', backgroundPosition: el.id === 'extB' ? 'center bottom' : 'center top' });
  }
  const fs = S.wide ? Math.max(19, Math.min(25, H * 0.056)) : Math.max(20, Math.min(28, W * 0.024));
  document.documentElement.style.setProperty('--fs', fs + 'px');
  textEl.classList.toggle('one', S.wide);
  const T = textEl.style; T.transform = 'none'; T.top = T.bottom = T.left = T.right = 'auto';
  const card = pg.card;
  if (S.wide && card !== 'b') {
    T.width = Math.min(W * 0.4, 460) + 'px';
    if (card[0] === 'b') T.bottom = 'calc(16px + env(safe-area-inset-bottom))'; else T.top = 'calc(16px + env(safe-area-inset-top))';
    if (card[1] === 'l') T.left = 'calc(96px + env(safe-area-inset-left))'; else T.right = 'calc(' + (card[0] === 'b' ? 130 : 74) + 'px + env(safe-area-inset-right))';
  } else if (S.wide) { T.width = Math.min(W - 260, 560) + 'px'; T.left = '50%'; T.transform = 'translateX(-50%)'; T.bottom = 'calc(16px + env(safe-area-inset-bottom))'; }
  else { T.width = W < H ? 'min(88vw,640px)' : Math.min(W - 2 * 136, 860) + 'px'; T.left = '50%'; T.transform = 'translateX(-50%)'; if (W < H) T.top = (ay + ah + 14) + 'px'; else T.bottom = 'calc(20px + env(safe-area-inset-bottom))'; } // iPad: clear of the Back and Next buttons
  reader.classList.toggle('dots-top', !S.wide || card === 'b');
  sizeRain();
}

/* ---------- pages ---------- */
function render() {
  clearTimeout(S.idleT); stopRain(); fx.innerHTML = '';
  const pg = PAGES[S.page]; S.para = 0; S.visited = new Set(); S.taps = {};
  art.classList.toggle('blank', !pg.img);
  img.onload = layout; if (pg.img) img.src = pg.img; else img.removeAttribute('src');
  bg.style.backgroundImage = pg.img ? 'url("' + pg.img + '")' : 'linear-gradient(160deg,#30407a,#6c86c2)';
  textEl.innerHTML = pg.text.map((t, i) => '<p data-p="' + i + '">' + esc(t) + '</p>').join(''); showPara();
  $('#dots').innerHTML = PAGES.map((_, i) => '<i class="' + (i === S.page ? 'on' : i < S.page ? 'done' : '') + '"></i>').join('');
  $('#next').classList.remove('ready');
  if (!pg.img) { const b = pg.illustration; const d = document.createElement('div'); d.className = 'nobrief';
    d.innerHTML = '<div><b>Picture not painted yet</b>' + esc(b ? b.story_beat : pg.beat || '') + '</div>'; fx.appendChild(d); }
  layout(); placeHot(); armIdle(2500);
  clearTimeout(S.readyT); S.readyT = setTimeout(() => $('#next').classList.add('ready'), pg.hot.length ? (S.wide ? 9000 : 12000) : 4000);
  if (EDIT) edStatus();
  setTimeout(speak, S.set.rm ? 50 : 450);  // after the page settles
}
function placeHot() {
  PAGES[S.page].hot.forEach((h) => {
    const b = document.createElement('button'); b.className = 'hot' + (h.placed ? '' : ' unplaced'); b.dataset.id = h.id; b.setAttribute('aria-label', h.label);
    posHot(b, h);
    b.innerHTML = '<span class="ring"></span>' + (EDIT ? '<span class="lab">' + esc(h.label) + (h.placed ? '' : ' (not placed)') + '</span><span class="grip"></span>' : '');
    if (EDIT) dragHot(b, h); else b.addEventListener('click', (e) => { e.stopPropagation(); hit(h, b); });
    fx.appendChild(b);
  });
}
function posHot(b, h) {
  const min = EDIT ? '0px' : '72px';
  Object.assign(b.style, { left: h.x * 100 + '%', top: h.y * 100 + '%', width: 'max(' + h.w * 100 + '%,' + min + ')', height: 'max(' + h.h * 100 + '%,' + min + ')' });
}
function showPara() { textEl.querySelectorAll('p').forEach((p) => p.classList.toggle('cur', +p.dataset.p === S.para)); }

function armIdle(ms = 6000) {
  clearTimeout(S.idleT); fx.querySelectorAll('.hint').forEach((h) => h.classList.remove('hint')); if (!S.set.hint || EDIT) return;
  S.idleT = setTimeout(() => { const h = PAGES[S.page].hot.find((x) => !S.visited.has(x.id)); if (!h) return; const b = fx.querySelector('[data-id="' + h.id + '"]'); b && b.classList.add('hint');
    if (h.teach && !S.taught.has(S.page)) { S.taught.add(S.page); showHand(h); } }, ms);
}
function showHand(h) {
  const d = document.createElement('div'); d.className = 'hand'; d.style.left = h.x * 100 + '%'; d.style.top = h.y * 100 + '%';
  d.innerHTML = '<svg viewBox="0 0 64 64"><path d="M26 30V12a4 4 0 0 1 8 0v14l12 3c3 .8 5 3.6 4.6 6.7L49 50c-.4 3-3 5-6 5H30c-2 0-3.8-1-5-2.6l-9-12a4 4 0 0 1 6-5.2z" fill="#fff" stroke="#2a2340" stroke-width="3" stroke-linejoin="round"/></svg>';
  fx.appendChild(d); setTimeout(() => d.remove(), 4200);
}

/* ---------- interactions: each effect is one the page's plan names ---------- */
const COUNT = ['One', 'Two', 'Three', 'Four', 'Five', 'Six'];
function hit(h, b) {
  armIdle(7000);
  const AW = art.clientWidth, AH = art.clientHeight, px = h.x * AW, py = h.y * AH, size = Math.max(h.w * AW, h.h * AH, 72);
  const n = (S.taps[h.id] = (S.taps[h.id] || 0) + 1);
  const fxs = h.fx.length ? h.fx : ['glow'];
  if (h.count > 1 && n < h.count) { chime(n); glow(px, py, size); pop(COUNT[n - 1], px, py - h.h * AH * 0.45); return; } // counting several things
  if (h.count > 1 && n > h.count) { chime(); glow(px, py, size); return; }
  S.visited.add(h.id);
  for (const f of fxs) {
    if (f === 'flash') { thunder(); flash(); if (!S.set.rm) { art.classList.remove('shake'); void art.offsetWidth; art.classList.add('shake'); } }
    else if (f === 'rain') { patter(); moreRain(); }
    else if (f === 'darken') { rumble(0.6); darken(h); }
    else if (f === 'grow' || f === 'wiggle') { boing(); bounce(b, f); glow(px, py, size); }
    else if (f === 'sound') chime();
    else if (f === 'glow') { chime(); glow(px, py, size * 1.2); sparks(px, py); }
  }
  const line = h.line || (fxs.includes('word') ? h.label : '');
  if (line) pop(line, px, py - h.h * AH * 0.45, fxs.includes('flash'));
  if (PAGES[S.page].hot.every((x) => S.visited.has(x.id))) $('#next').classList.add('ready');
}
function visible(x, y) { const r = art.getBoundingClientRect(); return [Math.min(Math.max(x, -r.left + 150), innerWidth - r.left - 150), Math.min(Math.max(y, -r.top + 110), innerHeight - r.top - 40)]; }
function pop(t, x, y, boom) { const d = document.createElement('div'); d.className = 'wordpop' + (boom ? ' boom' : ''); d.textContent = t; [x, y] = visible(x, y); d.style.left = x + 'px'; d.style.top = y + 'px'; fx.appendChild(d); setTimeout(() => d.remove(), 2900); }
function glow(x, y, s) { const d = document.createElement('div'); d.className = 'glowfx'; Object.assign(d.style, { left: x + 'px', top: y + 'px', width: s + 'px', height: s + 'px' }); fx.appendChild(d); setTimeout(() => d.remove(), 1700); }
function sparks(x, y) { if (S.set.rm) return; for (let i = 0; i < 10; i++) { const d = document.createElement('div'), an = i / 10 * 6.28, r = 55 + Math.random() * 45; d.className = 'spark'; d.style.left = x + 'px'; d.style.top = y + 'px'; d.style.setProperty('--dx', Math.cos(an) * r + 'px'); d.style.setProperty('--dy', Math.sin(an) * r + 'px'); fx.appendChild(d); setTimeout(() => d.remove(), 950); } }
function flash() { const f = $('#flash'); f.style.transition = 'none'; f.style.opacity = S.set.rm ? 0.3 : 0.85; requestAnimationFrame(() => requestAnimationFrame(() => { f.style.transition = 'opacity .9s'; f.style.opacity = 0; })); }
function bounce(b, kind) { if (S.set.rm) return; b.animate(kind === 'grow' ? [{ transform: 'translate(-50%,-50%) scale(1)' }, { transform: 'translate(-50%,-50%) scale(1.25)' }, { transform: 'translate(-50%,-50%) scale(1)' }]
  : [{ transform: 'translate(-50%,-50%) rotate(0)' }, { transform: 'translate(-50%,-50%) rotate(-8deg)' }, { transform: 'translate(-50%,-50%) rotate(8deg)' }, { transform: 'translate(-50%,-50%) rotate(0)' }], { duration: 600 }); }
function darken(h) {
  const W = art.clientWidth, H = art.clientHeight, s = Math.max(h.w * W, h.h * H) * 1.5, d = document.createElement('div'); d.className = 'dim';
  Object.assign(d.style, { left: h.x * W - s / 2 + 'px', top: h.y * H - s / 2 + 'px', width: s + 'px', height: s + 'px', opacity: 0, transform: 'translateY(-10px) scale(.8)' }); fx.insertBefore(d, fx.firstChild);
  requestAnimationFrame(() => requestAnimationFrame(() => { d.style.opacity = 1; d.style.transform = 'translateY(' + H * 0.05 + 'px) scale(1.05)'; }));
}
const rc = $('#rain'), rx = rc.getContext('2d'); let drops = [], raf = 0;
function sizeRain() { rc.width = art.clientWidth * devicePixelRatio; rc.height = art.clientHeight * devicePixelRatio; }
function moreRain() { for (let i = 0; i < (S.set.rm ? 20 : 80); i++) drops.push({ x: Math.random(), y: -Math.random() * 0.6, v: 0.006 + Math.random() * 0.006, l: 0.03 + Math.random() * 0.03 }); drops = drops.slice(-450); if (!raf) tick(); }
function tick() { const W = rc.width, H = rc.height; rx.clearRect(0, 0, W, H); rx.strokeStyle = 'rgba(205,228,255,.9)'; rx.lineWidth = 2.6 * devicePixelRatio; rx.lineCap = 'round'; rx.beginPath();
  for (const d of drops) { d.y += d.v * (S.set.rm ? 0.5 : 1); if (d.y > 1.05) { d.y = -0.05; d.x = Math.random(); } rx.moveTo(d.x * W, d.y * H); rx.lineTo(d.x * W - d.l * H * 0.15, (d.y + d.l) * H); } rx.stroke(); raf = requestAnimationFrame(tick); }
function stopRain() { cancelAnimationFrame(raf); raf = 0; drops = []; rx.clearRect(0, 0, rc.width, rc.height); }

/* ---------- navigation ---------- */
function go(d) {
  ac();
  const pg = PAGES[S.page];
  if (!EDIT && S.wide && d > 0 && S.para < pg.text.length - 1) { S.para++; showPara(); armIdle(); return; }
  if (!EDIT && S.wide && d < 0 && S.para > 0) { S.para--; showPara(); return; }
  const n = S.page + d; if (n < 0) return EDIT ? null : toCover();
  if (n >= PAGES.length) { if (!EDIT) $('#end').classList.add('show'); return; }
  const p = $('#page'); p.className = d > 0 ? 'out-l' : 'out-r';
  setTimeout(() => { S.page = n; render(); p.style.transition = 'none'; p.className = d > 0 ? 'out-r' : 'out-l'; void p.offsetWidth; p.style.transition = ''; p.className = ''; }, S.set.rm ? 10 : 300);
}
$('#next').addEventListener('click', () => go(1)); $('#prev').addEventListener('click', () => go(-1));
textEl.addEventListener('click', () => { if (S.wide && S.para < PAGES[S.page].text.length - 1) { S.para++; showPara(); } });
addEventListener('keydown', (e) => { if (reader.style.display !== 'block') return; if (e.key === 'ArrowRight') go(1); if (e.key === 'ArrowLeft') go(-1); });
let sx = null, sy = 0;
reader.addEventListener('pointerdown', (e) => { sx = e.clientX; sy = e.clientY; });
reader.addEventListener('pointerup', (e) => { if (sx === null || EDIT) return; const dx = e.clientX - sx, dy = e.clientY - sy; sx = null; if (Math.abs(dx) > 70 && Math.abs(dx) > Math.abs(dy) * 1.5) go(dx < 0 ? 1 : -1); else armIdle(); });

function openBook() { ac(); $('#cover').style.display = 'none'; reader.style.display = 'block'; $('#end').classList.remove('show'); render(); }
function toCover() { voice.pause(); $('#replay').hidden = true; stopRain(); reader.style.display = 'none'; $('#cover').style.display = 'block'; $('#end').classList.remove('show'); S.page = 0; sayTitle(); }
$('#open').addEventListener('click', () => { S.page = 0; openBook(); });
$('#home').addEventListener('click', toCover);
$('#again').addEventListener('click', () => { $('#end').classList.remove('show'); S.page = 0; render(); });
$('#tocover').addEventListener('click', toCover);

/* ---------- grown-ups: a sum written in words ---------- */
const NUM = ['zero', 'one', 'two', 'three', 'four', 'five', 'six', 'seven', 'eight', 'nine'];
$('#lock').addEventListener('click', () => {
  const a = 3 + Math.floor(Math.random() * 6), b = 2 + Math.floor(Math.random() * 6), ans = a + b;
  $('#qtext').textContent = 'What is ' + NUM[a] + ' plus ' + NUM[b] + '?';
  $('#qopts').innerHTML = [ans, ans + 2, ans - 3].sort(() => Math.random() - 0.5).map((o) => '<button>' + o + '</button>').join('');
  $('#qopts').querySelectorAll('button').forEach((x) => x.addEventListener('click', () => { if (+x.textContent === ans) { $('#gq').style.display = 'none'; $('#settings').style.display = 'block'; } else $('#gate').classList.remove('show'); }));
  $('#gq').style.display = 'block'; $('#settings').style.display = 'none'; $('#gate').classList.add('show');
});
$('#gclose').addEventListener('click', () => $('#gate').classList.remove('show'));
$('#sHint').addEventListener('change', (e) => { S.set.hint = e.target.checked; armIdle(); });
$('#sSnd').addEventListener('change', (e) => { S.set.snd = e.target.checked; });
$('#sRm').addEventListener('change', (e) => { S.set.rm = e.target.checked; document.body.classList.toggle('rm', S.set.rm); });
$('#sRm').checked = S.set.rm;
addEventListener('resize', layout);

/* ---------- tap-spot editor: AI suggests, a person drags ---------- */
function dragHot(b, h) {
  b.addEventListener('pointerdown', (e) => {
    e.preventDefault(); e.stopPropagation(); b.setPointerCapture(e.pointerId);
    const resize = e.target.classList.contains('grip'), r = art.getBoundingClientRect(), start = { x: e.clientX, y: e.clientY, h: { ...h } };
    const move = (ev) => {
      const dx = (ev.clientX - start.x) / r.width, dy = (ev.clientY - start.y) / r.height;
      if (resize) { h.w = Math.min(1, Math.max(0.04, start.h.w + dx * 2)); h.h = Math.min(1, Math.max(0.04, start.h.h + dy * 2)); }
      else { h.x = Math.min(1, Math.max(0, start.h.x + dx)); h.y = Math.min(1, Math.max(0, start.h.y + dy)); }
      h.target.box = [h.x, h.y, h.w, h.h].map((v) => Math.round(v * 1e4) / 1e4); h.placed = true;
      b.classList.remove('unplaced'); b.querySelector('.lab').textContent = h.label; posHot(b, h); dirty = true; edStatus();
    };
    const up = () => { b.removeEventListener('pointermove', move); b.removeEventListener('pointerup', up); };
    b.addEventListener('pointermove', move); b.addEventListener('pointerup', up);
  });
}
function edStatus(msg) {
  const left = PAGES.flatMap((p) => p.hot).filter((h) => !h.placed).length;
  $('#edsave').disabled = !dirty;
  $('#edmsg').textContent = msg || `Page ${S.page + 1} of ${PAGES.length}. Drag each box onto the thing it names; drag the corner to resize.`
    + (left ? ` ${left} not placed yet.` : ' Every spot is placed.');
}
async function edSave() {
  const pages = RAW.pages; // the same objects the boxes were written into
  $('#edsave').disabled = true;
  try { await api(`/api/books/${BID}/save`, { part: 'pages', data: pages }); dirty = false; edStatus('Saved.'); parent.postMessage({ book: BID, saved: true }, location.origin); }
  catch (e) { edStatus('Could not save: ' + e.message); $('#edsave').disabled = false; }
}
async function edSuggest() {
  if (dirty && !confirm('Save your changes first? Suggestions only fill spots that are not placed.')) return;
  if (dirty) await edSave();
  $('#edsuggest').disabled = true; edStatus('Looking at the pictures to place the tap spots…');
  try {
    const { task_id } = await api(`/api/books/${BID}/run`, { stage: 'spots' });
    for (;;) { await new Promise((r) => setTimeout(r, 1500)); const t = (await api(`/api/tasks/${task_id}`)).task;
      if (!['queued', 'running'].includes(t.state)) { if (t.state !== 'succeeded') throw new Error(t.error?.message || t.state); break; } }
    const page = S.page; await load(); S.page = page; render(); edStatus('Suggested. Check each box and drag any that are off.');
  } catch (e) { edStatus('Suggestion failed: ' + e.message); }
  $('#edsuggest').disabled = false;
}

(async () => {
  if (!BID) { document.body.textContent = 'No book given.'; return; }
  try { await load(); } catch (e) { document.body.innerHTML = '<p style="color:#fff;font:16px system-ui;padding:24px">Could not open the book: ' + esc(e.message) + '</p>'; return; }
  if (!PAGES.length) { document.body.innerHTML = '<p style="color:#fff;font:16px system-ui;padding:24px">This book has no pages yet.</p>'; return; }
  if (EDIT) {
    document.body.classList.add('edit'); $('#edsave').addEventListener('click', edSave); $('#edsuggest').addEventListener('click', edSuggest);
    addEventListener('beforeunload', (e) => { if (dirty) e.preventDefault(); });
  }
  const start = Math.max(0, Math.min(PAGES.length - 1, (+q.get('p') || 1) - 1));
  if (EDIT || q.get('p')) { S.page = start; openBook(); }
})();
