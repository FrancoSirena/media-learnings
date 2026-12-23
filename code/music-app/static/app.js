/* Streamnico Music: single-page app, no build step. */
'use strict';

// ------------------------------------------------------------------ icons
const I = {
  home: '<svg viewBox="0 0 24 24"><path d="M12 3 3 10.5V21h6.5v-6h5v6H21V10.5z"/></svg>',
  disc: '<svg viewBox="0 0 24 24"><path d="M12 2a10 10 0 1 0 0 20 10 10 0 0 0 0-20zm0 6.5a3.5 3.5 0 1 1 0 7 3.5 3.5 0 0 1 0-7zM12 11a1 1 0 1 0 0 2 1 1 0 0 0 0-2z"/></svg>',
  search: '<svg viewBox="0 0 24 24"><path d="M10.5 3a7.5 7.5 0 0 1 5.96 12.05l4.74 4.75-1.41 1.41-4.75-4.74A7.5 7.5 0 1 1 10.5 3zm0 2a5.5 5.5 0 1 0 0 11 5.5 5.5 0 0 0 0-11z"/></svg>',
  lib: '<svg viewBox="0 0 24 24"><path d="M4 3h2v18H4zm5 0h2v18H9zm5.2.6 1.9-.6 5.1 17.4-1.9.6z"/></svg>',
  play: '<svg viewBox="0 0 24 24"><path d="M7 4.5v15a1 1 0 0 0 1.5.86l12.5-7.5a1 1 0 0 0 0-1.72L8.5 3.64A1 1 0 0 0 7 4.5z"/></svg>',
  pause: '<svg viewBox="0 0 24 24"><path d="M6 4h4v16H6zm8 0h4v16h-4z"/></svg>',
  next: '<svg viewBox="0 0 24 24"><path d="M5 5.5v13a1 1 0 0 0 1.55.83L15 13.7V18h3V6h-3v4.3L6.55 4.67A1 1 0 0 0 5 5.5z"/></svg>',
  prev: '<svg viewBox="0 0 24 24"><path d="M19 5.5v13a1 1 0 0 1-1.55.83L9 13.7V18H6V6h3v4.3l8.45-5.63A1 1 0 0 1 19 5.5z"/></svg>',
  shuffle: '<svg viewBox="0 0 24 24"><path d="M17 3l4 4-4 4V8h-2.1a3 3 0 0 0-2.5 1.34l-4.97 7.45A5 5 0 0 1 3.27 19H2v-2h1.27a3 3 0 0 0 2.5-1.34l4.97-7.45A5 5 0 0 1 14.9 6H17zM2 6h1.27a5 5 0 0 1 4.16 2.22l.8 1.2-1.2 1.8-1.26-1.88A3 3 0 0 0 3.27 8H2zm12.2 8.58.8 1.2a3 3 0 0 0 2.5 1.22H17v-3l4 4-4 4v-3h-.5a5 5 0 0 1-4.16-2.22l-.33-.5z"/></svg>',
  repeat: '<svg viewBox="0 0 24 24"><path d="M17 1l4 4-4 4V6H7a2 2 0 0 0-2 2v3H3V8a4 4 0 0 1 4-4h10zM7 23l-4-4 4-4v3h10a2 2 0 0 0 2-2v-3h2v3a4 4 0 0 1-4 4H7z"/></svg>',
  repeat1: '<svg viewBox="0 0 24 24"><path d="M17 1l4 4-4 4V6H7a2 2 0 0 0-2 2v3H3V8a4 4 0 0 1 4-4h10zM7 23l-4-4 4-4v3h10a2 2 0 0 0 2-2v-3h2v3a4 4 0 0 1-4 4H7zm4.5-14H13v6h-1.5v-4.3l-1.2.5V9.7z"/></svg>',
  more: '<svg viewBox="0 0 24 24"><circle cx="5" cy="12" r="2"/><circle cx="12" cy="12" r="2"/><circle cx="19" cy="12" r="2"/></svg>',
  down: '<svg viewBox="0 0 24 24"><path d="M5.3 8.3 12 15l6.7-6.7 1.4 1.4L12 17.8 3.9 9.7z"/></svg>',
  back: '<svg viewBox="0 0 24 24"><path d="M15.7 3.3 7 12l8.7 8.7-1.4 1.4L4.2 12 14.3 1.9z"/></svg>',
  speaker: '<svg viewBox="0 0 24 24"><path d="M7 2h10a2 2 0 0 1 2 2v16a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2zm0 2v16h10V4H7zm5 1.5a1.75 1.75 0 1 1 0 3.5 1.75 1.75 0 0 1 0-3.5zm0 5.5a4 4 0 1 1 0 8 4 4 0 0 1 0-8zm0 2a2 2 0 1 0 0 4 2 2 0 0 0 0-4z"/></svg>',
  phone: '<svg viewBox="0 0 24 24"><path d="M8 1h8a2 2 0 0 1 2 2v18a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2V3a2 2 0 0 1 2-2zm0 2v18h8V3H8zm4 15a1 1 0 1 1 0 2 1 1 0 0 1 0-2z"/></svg>',
  tv: '<svg viewBox="0 0 24 24"><path d="M3 4h18a1 1 0 0 1 1 1v12a1 1 0 0 1-1 1h-8v2h4v2H7v-2h4v-2H3a1 1 0 0 1-1-1V5a1 1 0 0 1 1-1zm1 2v10h16V6H4z"/></svg>',
  airplay: '<svg viewBox="0 0 24 24"><path d="M3 3h18a1 1 0 0 1 1 1v12a1 1 0 0 1-1 1h-3l-1.6-2H20V5H4v10h2.6L5 17H3a1 1 0 0 1-1-1V4a1 1 0 0 1 1-1zm9 10 6 8H6l6-8z"/></svg>',
  chev: '<svg viewBox="0 0 24 24" style="width:18px;height:18px"><path d="M9.7 4.3 17.4 12l-7.7 7.7-1.4-1.4 6.3-6.3-6.3-6.3z"/></svg>',
  plus: '<svg viewBox="0 0 24 24"><path d="M11 4h2v7h7v2h-7v7h-2v-7H4v-2h7z"/></svg>',
  check: '<svg viewBox="0 0 24 24"><path d="m9 16.2-4.2-4.2-1.4 1.4L9 19 21 7l-1.4-1.4z"/></svg>',
  heart: '<svg viewBox="0 0 24 24"><path d="M12 21s-7.5-4.6-9.6-9.3C.9 8.3 3 4.5 6.7 4.5c2 0 3.6 1.1 4.3 2.4h2c.7-1.3 2.3-2.4 4.3-2.4 3.7 0 5.8 3.8 4.3 7.2C19.5 16.4 12 21 12 21z"/></svg>',
  heartO: '<svg viewBox="0 0 24 24"><path d="M16.7 4.5c3.7 0 5.8 3.8 4.3 7.2C19.5 16.4 12 21 12 21s-7.5-4.6-9.6-9.3C.9 8.3 3 4.5 6.7 4.5c2 0 4.4 1.1 5.3 3 .9-1.9 3.3-3 4.7-3zm0 2c-1.5 0-3.3.9-3.8 2.6h-1.8C10.6 7.4 8.8 6.5 6.7 6.5c-2.2 0-3.4 2.4-2.5 4.4 1.4 3.2 6 6.6 7.8 7.7 1.8-1.1 6.4-4.5 7.8-7.7.9-2-.3-4.4-2.5-4.4z"/></svg>',
  queue: '<svg viewBox="0 0 24 24"><path d="M3 5h14v2H3zm0 4h14v2H3zm0 4h9v2H3zm12 0 6 3.5-6 3.5z"/></svg>',
  listAdd: '<svg viewBox="0 0 24 24"><path d="M3 5h13v2H3zm0 4h13v2H3zm0 4h8v2H3zm15 0h2v3h3v2h-3v3h-2v-3h-3v-2h3z"/></svg>',
  playNext: '<svg viewBox="0 0 24 24"><path d="M3 5h12v2H3zm0 4h12v2H3zm0 4h7v2H3zm10-1 8 5-8 5z"/></svg>',
  person: '<svg viewBox="0 0 24 24"><path d="M12 3a4.5 4.5 0 1 1 0 9 4.5 4.5 0 0 1 0-9zm0 11c4.4 0 8 2.2 8 5v2H4v-2c0-2.8 3.6-5 8-5z"/></svg>',
  album: '<svg viewBox="0 0 24 24"><path d="M12 2a10 10 0 1 0 0 20 10 10 0 0 0 0-20zm0 7a3 3 0 1 1 0 6 3 3 0 0 1 0-6z"/></svg>',
  radio: '<svg viewBox="0 0 24 24"><path d="M12 10a2 2 0 1 1 0 4 2 2 0 0 1 0-4zM7.05 7.05l1.41 1.41a5 5 0 0 0 0 7.08l-1.41 1.41a7 7 0 0 1 0-9.9zm9.9 0a7 7 0 0 1 0 9.9l-1.41-1.41a5 5 0 0 0 0-7.08zM4.22 4.22l1.42 1.42a9 9 0 0 0 0 12.72l-1.42 1.42a11 11 0 0 1 0-15.56zm15.56 0a11 11 0 0 1 0 15.56l-1.42-1.42a9 9 0 0 0 0-12.72z"/></svg>',
  thumbUp: '<svg viewBox="0 0 24 24"><path d="M2 10h4v11H2zm6 11h9.3a2 2 0 0 0 1.96-1.6l1.6-8A2 2 0 0 0 18.9 9H14l.9-4.3a1.5 1.5 0 0 0-2.6-1.3L8 9z"/></svg>',
  thumbDown: '<svg viewBox="0 0 24 24"><path d="M22 14h-4V3h4zM16 3H6.7a2 2 0 0 0-1.96 1.6l-1.6 8A2 2 0 0 0 5.1 15H10l-.9 4.3a1.5 1.5 0 0 0 2.6 1.3L16 15z"/></svg>',
  trash: '<svg viewBox="0 0 24 24"><path d="M9 3h6l1 2h4v2H4V5h4zm-3 6h12l-1 12H7z"/></svg>',
  edit: '<svg viewBox="0 0 24 24"><path d="M3 17.2V21h3.8l11-11-3.8-3.8zM20.7 7a1 1 0 0 0 0-1.4l-2.3-2.3a1 1 0 0 0-1.4 0l-1.8 1.8 3.8 3.8z"/></svg>',
  dl: '<svg viewBox="0 0 24 24"><path d="M11 3h2v10l3.5-3.5 1.4 1.4L12 16.8l-5.9-5.9 1.4-1.4L11 13zM4 19h16v2H4z"/></svg>',
  note: '<svg viewBox="0 0 24 24"><path d="M9 3v12.3A4 4 0 1 0 11 19V7h8V3z"/></svg>',
};
const GENRE_COLORS = ['#ff8a3d', '#ff5f6d', '#a66cff', '#3d8bff', '#3ddc97', '#ffd23d', '#ff6fb5', '#2ec4d6', '#c0a16b', '#8bd346'];

// ------------------------------------------------------------------ utils
const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const fmt = s => { s = Math.max(0, Math.floor(s || 0)); return Math.floor(s / 60) + ':' + String(s % 60).padStart(2, '0'); };
const img = (id, s = 300) => !id ? '' : id.startsWith('dz:') ? '/dzcover?q=' + id.slice(3) : `/img/${id}?s=${s}`;
const artpic = name => '/artpic?name=' + encodeURIComponent(name);
const norm = s => String(s || '').toLowerCase().replace(/&/g, ' and ').normalize('NFKD').replace(/[\u0300-\u036f]/g, '').replace(/[^0-9a-z]+/g, '');
const shuffleArr = a => { a = a.slice(); for (let i = a.length - 1; i > 0; i--) { const j = Math.floor(Math.random() * (i + 1)); [a[i], a[j]] = [a[j], a[i]]; } return a; };
const genreColor = g => GENRE_COLORS[[...String(g)].reduce((h, c) => (h * 31 + c.charCodeAt(0)) >>> 0, 7) % GENRE_COLORS.length];
const PH = 'data:image/svg+xml,' + encodeURIComponent('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"><rect width="10" height="10" fill="#1e1e28"/></svg>');
async function api(path, body) {
  const r = await fetch(path, body === undefined ? {} : { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
  if (!r.ok) throw new Error((await r.text()) || r.status);
  return r.json();
}
let toastT;
function toast(msg) { const t = $('#toast'); t.textContent = msg; t.classList.add('on'); clearTimeout(toastT); toastT = setTimeout(() => t.classList.remove('on'), 2200); }
function cover(src, cls = 'cv', alt = '') { return `<img class="${cls}" src="${esc(src || PH)}" loading="lazy" alt="${esc(alt)}" onerror="this.onerror=null;this.src='${PH}'">`; }

// ------------------------------------------------------------------ store
const S = {
  songs: [], byId: new Map(), albums: [], albumByK: new Map(), artists: [], byArtist: new Map(),
  state: { ratings: {}, playlists: {}, wants: [] }, home: null, disc: null, libTs: 0,
};
const LIKED = 'Liked songs';
let ownedOnly = localStorage.ownedOnly === '1';
const ownedToggle = () => `<div class="chips"><button class="chip${ownedOnly ? '' : ' on'}" data-act="setOwned" data-v="0">Everything</button><button class="chip${ownedOnly ? ' on' : ''}" data-act="setOwned" data-v="1">Only in my library</button></div>`;

async function loadLibrary(force) {
  const d = await api('/api/library' + (force ? '?force=1' : ''));
  S.songs = d.songs; S.byId = new Map(d.songs.map(s => [s.id, s]));
  S.albums = d.albums; S.albumByK = new Map(d.albums.map(a => [a.k, a]));
  S.byArtist = new Map();
  for (const s of d.songs) { if (!S.byArtist.has(s.ak)) S.byArtist.set(s.ak, []); S.byArtist.get(s.ak).push(s); }
  S.artists = [...S.byArtist.entries()].map(([k, v]) => ({ k, name: v[0].a, n: v.length }))
    .sort((a, b) => a.name.localeCompare(b.name));
  S.libTs = Date.now();
}
async function loadState() { S.state = await api('/api/state'); }
const albumSongs = k => S.songs.filter(s => s.alk === k).sort((a, b) => (a.disc - b.disc) || (a.n - b.n) || a.t.localeCompare(b.t));
const artistName = k => (S.byArtist.get(k) || [{}])[0].a || '';
const isLiked = id => (S.state.playlists[LIKED] || []).includes(id);

// ------------------------------------------------------------------ player
const audio = $('#audio');
const P = {
  queue: [], order: [], pos: -1, shuffle: false, repeat: 'off', from: '', fromHref: '',
  listened: 0, lastT: 0, logged: false,
};
const curId = () => P.queue[P.order[P.pos]];
const cur = () => S.byId.get(curId());

// ---- casting: the queue runs on the server (cast/caster.py), so it keeps going when the phone sleeps
let CAST = JSON.parse(localStorage.cast || 'null');   // {id, name} while playing on a speaker
let CS = null;                                        // last status from the speaker
const casting = () => !!CAST;
const isPlaying = () => casting() ? !!CS && !CS.ended && ['PLAYING', 'BUFFERING'].includes(CS.state) : !audio.paused;
const curT = () => casting() ? (CS?.t || 0) : audio.currentTime;
const curD = () => casting() ? (CS?.d || cur()?.d || 0) : (audio.duration || cur()?.d || 0);
const orderIds = () => P.order.map(i => P.queue[i]);
const errMsg = e => { try { return JSON.parse(e.message).error || e.message; } catch (x) { return e.message; } };
async function castSend(force, t = 0) {
  if (!CAST || !P.queue.length) return;
  try { CS = await api('/api/cast/queue', { device: CAST.id, ids: orderIds(), pos: P.pos, t, force }); castApply(); }
  catch (e) { toast(`Couldn't play on ${CAST.name}: ${errMsg(e)}`); }
}
async function castCmd(op, v) {
  try { CS = await api('/api/cast/cmd', { op, v }); castApply(); } catch (e) { toast(errMsg(e)); }
}
function castApply() {
  if (!CAST || !CS) return;
  if (CS.device === CAST.id && CS.ids?.length) {
    if (CS.ids.join() !== orderIds().join()) {          // queue changed elsewhere (another phone, the Mac): follow it
      P.queue = CS.ids.filter(id => S.byId.has(id)); P.order = P.queue.map((_, i) => i); P.shuffle = false;
      P.pos = Math.max(0, P.queue.indexOf(CS.ids[CS.pos])); updateNow(); savePlayer(); renderQueue();
    } else if (CS.pos !== P.pos && CS.pos >= 0) { P.pos = CS.pos; updateNow(); savePlayer(); renderQueue(); }
  }
  updatePlayState(); progress(curT(), curD());
}
async function castPoll() {
  if (!CAST || document.visibilityState !== 'visible') return;
  try { CS = await api('/api/cast/status'); castApply(); } catch (e) { }
}
setInterval(castPoll, 1000);
function progress(t, d) {
  const pct = d ? (t / d * 100) : 0;
  $('#mini .mini-prog i').style.width = pct + '%';
  if (npOpen && !seeking) { const r = $('#np .seek input'); if (r) { r.max = d || 1; r.value = t; r.style.setProperty('--p', pct + '%'); $('#np .t0').textContent = fmt(t); $('#np .t1').textContent = '-' + fmt(d - t); } }
}

function savePlayer() {
  try {
    localStorage.np = JSON.stringify({ q: P.queue, o: P.order, p: P.pos, sh: P.shuffle, r: P.repeat, f: P.from, fh: P.fromHref, t: curT() || 0 });
  } catch (e) { }
}
function restorePlayer() {
  try {
    const n = JSON.parse(localStorage.np || 'null'); if (!n || !n.q?.length) return;
    P.queue = n.q.filter(id => S.byId.has(id)); if (!P.queue.length) return;
    P.order = n.o.filter(i => i < P.queue.length); if (P.order.length !== P.queue.length) P.order = P.queue.map((_, i) => i);
    P.pos = Math.min(n.p, P.order.length - 1); P.shuffle = n.sh; P.repeat = n.r || 'off'; P.from = n.f; P.fromHref = n.fh;
    load(false, n.t || 0);
  } catch (e) { }
}

function logListen(why) {
  const s = cur(); if (!s || P.logged || P.listened < 3 || casting()) return;   // the speaker logs its own plays
  P.logged = true;
  const body = JSON.stringify({ id: s.id, secs: P.listened, dur: s.d, a: s.a, why });
  try { fetch('/api/play', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body, keepalive: true }); } catch (e) { }
}

function load(autoplay = true, startAt = 0) {
  const s = cur(); if (!s) return;
  P.listened = 0; P.logged = false; P.lastT = startAt;
  if (casting()) {
    if (!audio.paused) audio.pause();
    stopPreview(); updateNow(); savePlayer();
    if (autoplay) castSend(true, startAt); else castPoll();
    return;
  }
  audio.src = '/stream/' + s.id;
  if (startAt) audio.addEventListener('loadedmetadata', () => { audio.currentTime = startAt; }, { once: true });
  if (autoplay) audio.play().catch(() => { });
  stopPreview();
  updateNow(); savePlayer();
}

function playList(ids, start = 0, opts = {}) {
  ids = ids.filter(id => S.byId.has(id)); if (!ids.length) return;
  logListen('switch');
  P.queue = ids.slice(); P.from = opts.from || ''; P.fromHref = opts.href || '';
  P.shuffle = !!opts.shuffle;
  P.order = ids.map((_, i) => i);
  if (P.shuffle) {
    const first = opts.shuffle && start === -1 ? Math.floor(Math.random() * ids.length) : start;
    P.order = [first, ...shuffleArr(P.order.filter(i => i !== first))];
    P.pos = 0;
  } else P.pos = Math.max(0, start);
  load(true);
  const n1 = upcoming(1)[0];
  if (opts.from && P.queue.length > 1) toast(`${P.shuffle ? 'Shuffling' : 'Playing'} ${opts.from}: ${cur().t}${n1 ? ', then ' + n1.t : ''}`);
}
function setShuffle(on) {
  if (!P.queue.length) { P.shuffle = on; return; }
  const ci = P.order[P.pos];
  P.shuffle = on;
  if (on) { P.order = [ci, ...shuffleArr(P.queue.map((_, i) => i).filter(i => i !== ci))]; P.pos = 0; }
  else { P.order = P.queue.map((_, i) => i); P.pos = ci; }
  updateNow(); savePlayer(); if (casting()) castSend(false);
}
function next(auto) {
  if (!P.queue.length) return;
  logListen(auto ? 'end' : 'skip');
  if (auto && P.repeat === 'one') { audio.currentTime = 0; P.listened = 0; P.logged = false; audio.play(); return; }
  if (P.pos + 1 < P.order.length) P.pos++;
  else if (P.repeat === 'all') { if (P.shuffle) P.order = shuffleArr(P.order); P.pos = 0; }
  else { if (casting()) return; audio.pause(); audio.currentTime = 0; updateNow(); return; }
  load(true);
}
function prev() {
  if (!P.queue.length) return;
  if (curT() > 4 || P.pos === 0) { if (casting()) castCmd('seek', 0); else audio.currentTime = 0; return; }
  logListen('back');
  P.pos--; load(true);
}
function toggle() {
  if (!P.queue.length) return;
  if (casting()) {
    if (!CS?.device || CS.ended || CS.state === 'IDLE') castSend(true, CS && !CS.ended ? CS.t : 0);
    else castCmd(isPlaying() ? 'pause' : 'play');
    return;
  }
  if (audio.paused) { stopPreview(); audio.play().catch(() => { }); } else audio.pause();
}
function insertNext(ids) {
  ids = ids.filter(id => S.byId.has(id)); if (!ids.length) return;
  if (!P.queue.length) return playList(ids, 0, { from: 'Queue' });
  const base = P.queue.length; P.queue.push(...ids);
  P.order.splice(P.pos + 1, 0, ...ids.map((_, i) => base + i));
  toast(ids.length > 1 ? `${ids.length} songs play next` : 'Plays next'); savePlayer(); if (casting()) castSend(false); renderQueue(); if (npOpen && !npQueue) renderNP();
}
function addToQueue(ids) {
  ids = ids.filter(id => S.byId.has(id)); if (!ids.length) return;
  if (!P.queue.length) return playList(ids, 0, { from: 'Queue' });
  const base = P.queue.length; P.queue.push(...ids);
  P.order.push(...ids.map((_, i) => base + i));
  toast(ids.length > 1 ? `Added ${ids.length} songs to queue` : 'Added to queue'); savePlayer(); if (casting()) castSend(false); renderQueue(); if (npOpen && !npQueue) renderNP();
}

audio.addEventListener('timeupdate', () => {
  if (casting()) return;
  const t = audio.currentTime, d = audio.duration || cur()?.d || 0;
  const dt = t - P.lastT; if (dt > 0 && dt < 2) P.listened += dt; P.lastT = t;
  progress(t, d);
  if ('mediaSession' in navigator && d && Math.floor(t) % 5 === 0) { try { navigator.mediaSession.setPositionState({ duration: d, position: Math.min(t, d), playbackRate: 1 }); } catch (e) { } }
  if (Math.floor(t) % 10 === 0) savePlayer();
});
audio.addEventListener('ended', () => next(true));
audio.addEventListener('play', () => { updatePlayState(); });
audio.addEventListener('pause', () => { updatePlayState(); savePlayer(); });
let errRun = 0;
audio.addEventListener('playing', () => { errRun = 0; });
audio.addEventListener('error', () => {
  if (!audio.src || !P.queue.length) return;
  if (++errRun > 3) { toast("Can't reach the music server right now"); return; }
  toast("Couldn't play this song, skipping"); setTimeout(() => next(false), 800);
});
window.addEventListener('pagehide', () => { savePlayer(); logListen('close'); });

if ('mediaSession' in navigator) {
  const ms = navigator.mediaSession;
  ms.setActionHandler('play', () => toggle());
  ms.setActionHandler('pause', () => casting() ? castCmd('pause') : audio.pause());
  ms.setActionHandler('nexttrack', () => next(false));
  ms.setActionHandler('previoustrack', () => prev());
  try { ms.setActionHandler('seekto', e => { if (casting()) castCmd('seek', e.seekTime); else audio.currentTime = e.seekTime; }); } catch (e) { }
}

// dominant-ish colour of the cover for the mini player / now playing background
const colorCache = new Map();
function coverColor(src, cb) {
  if (!src) return cb('#2a2a37');
  if (colorCache.has(src)) return cb(colorCache.get(src));
  const im = new Image(); im.crossOrigin = 'anonymous';
  im.onload = () => {
    try {
      const c = document.createElement('canvas'); c.width = c.height = 12;
      const x = c.getContext('2d'); x.drawImage(im, 0, 0, 12, 12);
      const d = x.getImageData(0, 0, 12, 12).data; let r = 0, g = 0, b = 0, n = 0;
      for (let i = 0; i < d.length; i += 4) { const m = Math.max(d[i], d[i + 1], d[i + 2]), mn = Math.min(d[i], d[i + 1], d[i + 2]); const w = (m - mn) + 10; r += d[i] * w; g += d[i + 1] * w; b += d[i + 2] * w; n += w; }
      let col = [r / n, g / n, b / n]; const L = Math.max(...col); if (L > 120) col = col.map(v => v * 120 / L);
      const v = `rgb(${col.map(Math.round).join(',')})`; colorCache.set(src, v); cb(v);
    } catch (e) { cb('#2a2a37'); }
  };
  im.onerror = () => cb('#2a2a37'); im.src = src;
}

function updatePlayState() {
  const playing = isPlaying();
  $$('[data-act="toggle"]').forEach(b => { if (!b.classList.contains('keep')) b.innerHTML = playing ? I.pause : I.play; });
  $('#np').classList.toggle('paused', !playing);
  if ('mediaSession' in navigator) navigator.mediaSession.playbackState = playing ? 'playing' : 'paused';
}
function updateNow() {
  const s = cur(); const mini = $('#mini');
  if (!s) { mini.hidden = true; return; }
  mini.hidden = false;
  $('img', mini).src = img(s.img, 120) || PH;
  $('b', mini).textContent = s.t; $('small', mini).textContent = casting() ? 'On ' + CAST.name : (s.fa || s.a);
  mini.classList.toggle('cast', casting());
  coverColor(img(s.img, 60), c => { document.documentElement.style.setProperty('--mc', c); });
  $$('.row.on').forEach(r => r.classList.remove('on'));
  $$(`.row[data-id="${s.id}"]`).forEach(r => r.classList.add('on'));
  if ('mediaSession' in navigator) {
    navigator.mediaSession.metadata = new MediaMetadata({
      title: s.t, artist: s.fa || s.a, album: s.al,
      artwork: s.img ? [96, 256, 512].map(z => ({ src: location.origin + img(s.img, z), sizes: `${z}x${z}`, type: 'image/jpeg' })) : [],
    });
  }
  updatePlayState();
  if (npOpen) renderNP();
}

// ------------------------------------------------------------------ previews (30 s from Deezer)
const pv = new Audio(); pv.preload = 'none';
let pvBtn = null, pvResume = false;
function stopPreview() {
  if (pvBtn) { pvBtn.classList.remove('on', 'loading'); pvBtn.innerHTML = I.play + '<span class="ring"></span>'; }
  pvBtn = null; if (!pv.paused) pv.pause();
}
function togglePreview(dzid, btn) {
  if (pvBtn === btn) { stopPreview(); if (pvResume) audio.play(); return; }
  stopPreview();
  pvResume = !audio.paused; if (pvResume) audio.pause();
  pvBtn = btn; btn.classList.add('on', 'loading'); btn.innerHTML = I.pause + '<span class="ring"></span>';
  pv.src = '/preview/' + dzid; pv.play().catch(() => { stopPreview(); toast('No preview for this one'); });
}
pv.addEventListener('playing', () => pvBtn && pvBtn.classList.remove('loading'));
pv.addEventListener('ended', () => { stopPreview(); if (pvResume) audio.play(); });
pv.addEventListener('error', () => { if (pvBtn) { stopPreview(); toast('No preview for this one'); } });
const pvBtnHtml = (dzid, cls = 'pv') => `<button class="${cls}" data-act="preview" data-dz="${dzid}" aria-label="Preview">${I.play}<span class="ring"></span></button>`;

// ------------------------------------------------------------------ list rendering
const ctx = {};    // ctxId -> {ids, from, href}
let ctxN = 0;
function songRows(list, opts = {}) {
  const id = 'c' + (ctxN++);
  ctx[id] = { ids: list.map(s => s.id), from: opts.from || '', href: opts.href || location.hash };
  const c = curId();
  return list.map((s, i) => `<div class="row${s.id === c ? ' on' : ''}" data-id="${s.id}" data-act="playRow" data-ctx="${id}" data-i="${i}">
    ${opts.num ? `<span class="num">${s.n || i + 1}</span>` : cover(img(s.img, 96))}
    <span class="tx"><b>${esc(s.t)}</b><small>${opts.num ? esc(s.fa !== s.a ? s.fa : fmt(s.d)) : esc(s.a) + (opts.noAlbum ? '' : ' · ' + esc(s.al))}</small></span>
    ${opts.num ? '' : `<span class="dur">${fmt(s.d)}</span>`}
    <button class="more" data-act="songMenu" data-id="${s.id}" data-ctx="${id}" aria-label="More">${I.more}</button></div>`).join('');
}
const albumCard = a => `<a class="card" href="#/album/${encodeURIComponent(a.k)}">${cover(img(a.img, 300), 'art')}<b>${esc(a.t)}</b><small>${esc(a.a)}${a.y ? ' · ' + a.y : ''}</small></a>`;
const artistCard = (name, k) => `<a class="card round" href="#/artist/${encodeURIComponent(name)}">${cover(artpic(name), 'art')}<b>${esc(name)}</b><small>Artist</small></a>`;
const shelf = (title, body, more, sub) => body ? `<h2>${esc(title)}${more ? `<small><a href="${more}">See all</a></small>` : ''}</h2>${sub ? `<div class="sub">${esc(sub)}</div>` : ''}<div class="shelf">${body}</div>` : '';

const WANT_LABEL = { new: 'Requested', adding_artist: 'Requested', searching: 'Looking for it', downloading: 'Downloading', done: 'In your library', not_found: "Couldn't find it", check: 'Needs a look' };
function wantChip(w) {
  if (!w) return '';
  const st = typeof w === 'string' ? w : w.status;
  const pct = typeof w === 'object' && w.progress != null && st !== 'done' ? `Downloading ${w.progress}%` : '';
  const cls = st === 'done' ? 'ok' : (st === 'not_found' || st === 'check') ? 'warn' : '';
  return `<span class="chip ${cls}">${st === 'done' ? I.check.replace('<svg', '<svg style="width:16px;height:16px"') : ''}${esc(pct || WANT_LABEL[st] || st)}</span>`;
}

// ------------------------------------------------------------------ views
const V = {};
function hello() { const h = new Date().getHours(); return h < 5 ? 'Good night' : h < 12 ? 'Good morning' : h < 18 ? 'Good afternoon' : 'Good evening'; }

V.home = async () => {
  if (!S.home) S.home = await api('/api/home');
  if (!S.disc) S.disc = await api('/api/discover').catch(() => null);
  const h = S.home;
  const tiles = [`<button class="qt" data-act="shuffleAll"><span class="gi">${I.shuffle}</span><span>Shuffle everything</span></button>`];
  if ((S.state.playlists[LIKED] || []).length) tiles.push(`<a class="qt" href="#/playlist/${encodeURIComponent(LIKED)}"><span class="gi" style="background:linear-gradient(135deg,#a66cff,#3d8bff)">${I.heart}</span><span>Liked songs</span></a>`);
  for (const k of h.recentAlbums) { const a = S.albumByK.get(k); if (a && tiles.length < 6) tiles.push(`<a class="qt" href="#/album/${encodeURIComponent(k)}">${cover(img(a.img, 120), '')}<span>${esc(a.t)}</span></a>`); }
  for (const a of S.albums) { if (tiles.length >= 6) break; if (!h.recentAlbums.includes(a.k)) tiles.push(`<a class="qt" href="#/album/${encodeURIComponent(a.k)}">${cover(img(a.img, 120), '')}<span>${esc(a.t)}</span></a>`); }
  const radios = h.topArtists.slice(0, 8).map(a => `<button class="card mix" data-act="radio" data-k="${esc(a.k)}"><div class="mixcov">${cover(artpic(a.name), '')}<span class="band" style="background:${genreColor(a.k)}"></span><span class="lbl">${esc(a.name)} Radio</span></div><small>${esc(a.name)} and similar artists you have</small></button>`).join('');
  const genres = h.mixes.map(g => { const s = S.songs.find(x => x.g === g && x.img); return `<button class="card mix" data-act="genreMix" data-g="${esc(g)}"><div class="mixcov" style="background:${genreColor(g)}">${s ? cover(img(s.img, 300), '') : ''}<span class="band" style="background:${genreColor(g)}"></span><span class="lbl">${esc(g)} Mix</span></div><small>${S.songs.filter(x => x.g === g).length} songs, shuffled</small></button>`; }).join('');
  const top = (h.topPlayed || h.onRepeat).map(id => S.byId.get(id)).filter(Boolean);
  const pending = S.state.wants.filter(w => !['done', 'not_found', 'check'].includes(w.status));
  const firstRow = S.disc?.rows?.[0];
  let html = `<h1>${hello()}</h1>${ownedToggle()}<div class="quick">${tiles.join('')}</div>`;
  html += shelf('Your playlists', Object.entries(S.state.playlists).filter(([n, ids]) => n !== LIKED && ids.length).map(([n, ids]) => playlistCard(n, ids)).join(''), '#/library/playlists');
  html += shelf('Your mixes', radios + genres, null, 'Radio from an artist, or a genre, from your own library');
  if (top.length) {
    const tid = 'c' + (ctxN++); ctx[tid] = { ids: top.map(s => s.id), from: 'Top played', href: '#/' };
    html += `<h2>Top played<small><button class="linkbtn" data-act="playTop">Play all</button></small></h2>` + songRows(top.slice(0, 6), { from: 'Top played', href: '#/' }).replace(/data-ctx="c\d+"/g, `data-ctx="${tid}"`)
      + (top.length > 6 ? `<details class="grp more"><summary>${top.length - 6} more<span class="chev">${I.chev}</span></summary>${songRows(top.slice(6), { from: 'Top played', href: '#/' }).replace(/data-ctx="c\d+"/g, `data-ctx="${tid}"`).replace(/data-i="(\d+)"/g, (m, i) => `data-i="${+i + 6}"`)}</details>` : '');
  }
  html += shelf('Your top artists', h.topArtists.map(a => artistCard(a.name, a.k)).join(''));
  if (firstRow && !ownedOnly) html += shelf(firstRow.title, firstRow.items.slice(0, 10).map(discCard).join(''), '#/discover', firstRow.sub);
  html += shelf('Recently added', S.albums.slice(0, 14).map(albumCard).join(''), '#/library/albums');
  if (pending.length && !ownedOnly) html += shelf('On its way', pending.map(w => `<a class="card" href="#/library/requests">${cover(w.cover, 'art')}<b>${esc(w.album)}</b><small>${esc(w.artist)}</small><div style="margin-top:6px">${wantChip(w)}</div></a>`).join(''), '#/library/requests');
  if (h.plays < 20) html += `<div class="empty"><b>The more you play, the better it gets</b>Every song you finish or skip here tunes your mixes and Discover. Right now it's starting from your Spotify top artists.</div>`;
  return html;
};

// big playlist card: 2x2 collage of its first different album covers, play button
function playlistCard(n, ids) {
  const covers = [], seen = new Set();
  for (const id of ids) { const s = S.byId.get(id); if (s?.img && !seen.has(s.alk)) { seen.add(s.alk); covers.push(img(s.img, 240)); } if (covers.length === 4) break; }
  const art = covers.length >= 4 ? `<div class="plcov">${covers.map(c => `<img src="${esc(c)}" loading="lazy" alt="">`).join('')}</div>` : cover(covers[0] || '', 'art');
  const arts = [...new Set(ids.map(id => S.byId.get(id)?.a).filter(Boolean))];
  return `<div class="card wide pl"><a href="#/playlist/${encodeURIComponent(n)}">${art}<b>${esc(n)}</b><small>${esc(arts.slice(0, 3).join(', '))}${arts.length > 3 ? ' and more' : ''} · ${ids.length} songs</small></a><button class="fab" data-act="playPlaylist" data-name="${esc(n)}" data-sh="1" aria-label="Shuffle ${esc(n)}">${I.shuffle}</button></div>`;
}
function discCard(c) {
  const because = c.because?.length ? 'Because you like ' + c.because.slice(0, 2).join(' & ') : '';
  return `<div class="card round" style="text-align:center"><a href="#/artist/${encodeURIComponent(c.name)}?dz=${c.dz}">${cover(c.pic, 'art')}<b>${esc(c.name)}</b></a>
    ${c.track ? pvBtnHtml(c.track.dz, 'fab') : ''}<small>${esc(c.track ? '“' + c.track.t + '”' : '')}${because ? '<br>' + esc(because) : ''}</small></div>`;
}
function discAlbumCard(a) {
  const w = S.state.wants.find(x => norm(x.artist) === norm(a.name) && x.album === a.t);
  return `<div class="card"><a href="#/dzalbum/${a.dz}">${cover(a.cover, 'art')}<b>${esc(a.t)}</b><small>${esc(a.name)}${a.y ? ' · ' + a.y : ''}</small></a>
    <div style="margin-top:8px">${w ? wantChip(w) : `<button class="chip ac" data-act="want" data-artist="${esc(a.name)}" data-album="${esc(a.t)}" data-dz="${a.dz}" data-cover="${esc(a.cover)}">${I.dl.replace('<svg', '<svg style="width:16px;height:16px"')}Get album</button>`}</div></div>`;
}

V.discover = async () => {
  S.disc = await api('/api/discover');
  const d = S.disc;
  let html = `<h1>Discover</h1><div class="sub" style="margin-top:-4px">Tap ▶ for a 30-second preview. Open an artist to get one album, not their whole catalogue.</div>`;
  if (!d.rows?.length) return html + `<div class="empty"><b>Building your suggestions…</b>This takes a minute the first time. Pull down or come back shortly.</div>`;
  for (const r of d.rows) {
    html += shelf(r.title, r.kind === 'albums' ? r.items.map(discAlbumCard).join('') : r.items.map(discCard).join(''), null, r.sub);
  }
  html += `<div class="empty" style="padding-top:28px"><button class="btn" data-act="refreshDisc">Refresh suggestions</button><br><br><span class="dim">Updated ${new Date(d.ts * 1000).toLocaleString()}</span></div>`;
  return html;
};

let searchQ = sessionStorage.searchQ || '';
const onlineCache = new Map();   // query -> online results, so Back shows them instantly
V.search = async () => {
  return `<div class="search"><label>${I.search}<input id="q" type="search" placeholder="Artists, songs, albums" autocomplete="off" autocorrect="off" spellcheck="false" value="${esc(searchQ)}"></label></div><div id="sres">${searchResults(searchQ)}</div>`;
};
function searchResults(q) {
  q = q.trim();
  if (!q) {
    const gs = [...new Set(S.songs.map(s => s.g).filter(Boolean))];
    return `<h2>Browse genres</h2><div class="grid" style="grid-template-columns:repeat(auto-fill,minmax(150px,1fr))">${gs.map(g => `<a class="qt" style="background:${genreColor(g)};color:#111;height:64px;padding-left:14px" href="#/genre/${encodeURIComponent(g)}"><span>${esc(g)}</span></a>`).join('')}</div>`;
  }
  const n = norm(q);
  const ar = S.artists.filter(a => norm(a.name).includes(n)).slice(0, 6);
  const al = S.albums.filter(a => norm(a.t).includes(n) || norm(a.a).includes(n)).slice(0, 10);
  const so = S.songs.filter(s => norm(s.t).includes(n) || norm(s.a).includes(n) || norm(s.al).includes(n)).slice(0, 30);
  let h = '';
  if (ar.length) h += `<h2>Artists</h2>` + ar.map(a => `<a class="row" href="#/artist/${encodeURIComponent(a.name)}">${cover(artpic(a.name), 'cv round')}<span class="tx"><b>${esc(a.name)}</b><small>${a.n} songs</small></span></a>`).join('');
  if (so.length) h += `<h2>Songs</h2>` + songRows(so, { from: 'Search' });
  if (al.length) h += shelf('Albums', al.map(albumCard).join(''));
  if (!h) h = `<div class="empty"><b>Nothing in your library</b>${ownedOnly ? 'Switch to “Everything” on Home to search online.' : 'Looking online…'}</div>`;
  if (!ownedOnly) h += `<div id="online"><h2>Find new music <small class="sk" style="width:60px;height:12px;display:inline-block"></small></h2></div>`;
  return h;
}
let searchT, searchSeq = 0;
function onSearchInput(e) {
  searchQ = e.target.value; try { sessionStorage.searchQ = searchQ; } catch (x) { }
  $('#sres').innerHTML = searchResults(searchQ);
  clearTimeout(searchT);
  const q = searchQ.trim(); if (q.length < 2 || ownedOnly) { $('#online')?.remove(); return; }
  const seq = ++searchSeq;
  if (onlineCache.has(q)) return renderOnline(onlineCache.get(q));
  searchT = setTimeout(async () => {
    const r = await api('/api/search?q=' + encodeURIComponent(q)).catch(() => null);
    if (seq !== searchSeq || !$('#online')) return;
    if (r) { onlineCache.set(q, r); if (onlineCache.size > 30) onlineCache.delete(onlineCache.keys().next().value); }
    renderOnline(r);
  }, 350);
}
function renderOnline(r) {
  {
    if (!$('#online')) return;
    if (!r || (!r.artists.length && !r.albums.length)) { $('#online').innerHTML = ''; return; }
    $('#online').innerHTML = `<h2>Find new music</h2>` +
      r.artists.map(a => `<a class="row" href="#/artist/${encodeURIComponent(a.name)}?dz=${a.dz}">${cover(a.pic, 'cv round')}<span class="tx"><b>${esc(a.name)}</b><small>${a.owned ? 'In your library' : 'Artist · ' + (a.fans || 0).toLocaleString() + ' fans'}</small></span>${I.chev}</a>`).join('') +
      shelf('Albums', r.albums.map(a => `<a class="card" href="#/dzalbum/${a.dz}">${cover(a.cover, 'art')}<b>${esc(a.t)}</b><small>${esc(a.artist)}</small></a>`).join(''));
  }
}

let libTab = localStorage.libTab || 'playlists';
let songSort = localStorage.songSort || 'genre';
V.library = async (sub) => {
  if (sub) libTab = sub; localStorage.libTab = libTab;
  const tabs = [['playlists', 'Playlists'], ['songs', 'Songs'], ['albums', 'Albums'], ['artists', 'Artists'], ['requests', 'Requests']];
  let h = `<h1>Library</h1><div class="chips">${tabs.map(([k, n]) => `<a class="chip${k === libTab ? ' on' : ''}" href="#/library/${k}">${n}</a>`).join('')}</div>`;
  if (libTab === 'playlists') {
    const pls = Object.entries(S.state.playlists).sort((a, b) => (a[0] === LIKED ? -1 : b[0] === LIKED ? 1 : a[0].localeCompare(b[0])));
    h += `<button class="row" data-act="newPlaylist"><span class="cv gi" style="display:grid;place-items:center">${I.plus}</span><span class="tx"><b>New playlist</b></span></button>`;
    h += pls.map(([n, ids]) => { const s = S.byId.get(ids.find(i => S.byId.get(i)?.img)); return `<a class="row" href="#/playlist/${encodeURIComponent(n)}">${n === LIKED ? `<span class="cv gi" style="display:grid;place-items:center;background:linear-gradient(135deg,#a66cff,#3d8bff)">${I.heart}</span>` : cover(s ? img(s.img, 96) : '')}<span class="tx"><b>${esc(n)}</b><small>Playlist · ${ids.length} songs</small></span></a>`; }).join('');
    if (!pls.length) h += `<div class="empty">Tap ♡ on any song to start your Liked songs, or make a playlist.</div>`;
  } else if (libTab === 'songs') {
    const sorts = [['genre', 'By genre'], ['added', 'Recently added'], ['title', 'A–Z'], ['artist', 'Artist'], ['plays', 'Most played']];
    h += `<div class="actions"><button class="play" data-act="shuffleAll" aria-label="Shuffle all">${I.shuffle}</button><span class="grow muted">${S.songs.length} songs</span></div>`;
    h += `<div class="chips">${sorts.map(([k, n]) => `<button class="chip${k === songSort ? ' on' : ''}" data-act="songSort" data-k="${k}">${n}</button>`).join('')}</div>`;
    if (songSort === 'genre') {
      const by = new Map(); for (const s of S.songs) { const g = s.g || 'Other'; if (!by.has(g)) by.set(g, []); by.get(g).push(s); }
      const open = JSON.parse(localStorage.openGenres || '[]');
      h += [...by.entries()].sort((a, b) => b[1].length - a[1].length).map(([g, list]) => {
        list.sort((a, b) => a.a.localeCompare(b.a) || a.al.localeCompare(b.al) || a.n - b.n);
        return `<details class="grp" data-g="${esc(g)}"${open.includes(g) ? ' open' : ''}><summary><span class="sw" style="background:${genreColor(g)}"></span>${esc(g)}<small>${list.length}</small><button class="ib" data-act="genreMix" data-g="${esc(g)}" aria-label="Shuffle ${esc(g)}">${I.shuffle}</button><span class="chev">${I.chev}</span></summary>${open.includes(g) ? songRows(list, { from: g + ' songs' }) : ''}</details>`;
      }).join('');
    } else {
      let list = S.songs.slice();
      if (songSort === 'added') list.sort((a, b) => b.added.localeCompare(a.added));
      if (songSort === 'title') list.sort((a, b) => a.t.localeCompare(b.t));
      if (songSort === 'artist') list.sort((a, b) => a.a.localeCompare(b.a) || a.al.localeCompare(b.al) || a.n - b.n);
      if (songSort === 'plays') { if (!S.home) S.home = await api('/api/home'); const pc = playCounts(); list.sort((a, b) => (pc[b.id] || 0) - (pc[a.id] || 0) || b.jfp - a.jfp); }
      h += songRows(list, { from: 'Your songs' });
    }
  } else if (libTab === 'albums') {
    h += `<div class="grid">${S.albums.slice().sort((a, b) => a.a.localeCompare(b.a) || (a.y - b.y)).map(albumCard).join('')}</div>`;
  } else if (libTab === 'artists') {
    h += S.artists.map(a => `<a class="row" href="#/artist/${encodeURIComponent(a.name)}">${cover(artpic(a.name), 'cv round')}<span class="tx"><b>${esc(a.name)}</b><small>${a.n} songs</small></span>${I.chev}</a>`).join('');
  } else if (libTab === 'requests') {
    await loadState();
    const ws = S.state.wants;
    h += ws.length ? ws.map(w => `<div class="row">${cover(w.cover)}<span class="tx"><b>${esc(w.album)}</b><small>${esc(w.artist)}${w.note ? ' · ' + esc(w.note) : ''}</small></span>${wantChip(w)}<button class="more" data-act="wantMenu" data-artist="${esc(w.artist)}" data-album="${esc(w.album)}" aria-label="More">${I.more}</button></div>`).join('')
      : `<div class="empty"><b>No requests yet</b>Open any artist in Discover or Search and tap “Get album”. Only that album is downloaded.</div>`;
  }
  return h;
};
function playCounts() { return S.home?.counts || {}; }

function topbar(title) { return `<div class="topbar"><button class="ib" data-act="back" aria-label="Back">${I.back}</button><span class="ttl">${esc(title)}</span></div>`; }

V.album = async (k) => {
  const a = S.albumByK.get(k); if (!a) return topbar('') + `<div class="empty">Album not found</div>`;
  const list = albumSongs(k); const dur = list.reduce((t, s) => t + s.d, 0);
  return topbar(a.t) + `<div class="albhead">${cover(img(a.img, 600), '', a.t)}<h1>${esc(a.t)}</h1><a class="by" href="#/artist/${encodeURIComponent(a.a)}">${esc(a.a)}</a><div class="meta">${a.y ? a.y + ' · ' : ''}${list.length} songs · ${Math.round(dur / 60)} min</div></div>
  <div class="actions"><button class="ib" data-act="albumMenu" data-k="${esc(k)}" aria-label="More">${I.more}</button><span class="grow"></span><button class="ib" data-act="playAlbum" data-k="${esc(k)}" data-sh="1" aria-label="Shuffle">${I.shuffle}</button><button class="play" data-act="playAlbum" data-k="${esc(k)}" aria-label="Play">${I.play}</button></div>
  ${songRows(list, { num: true, from: a.t, href: '#/album/' + encodeURIComponent(k) })}`;
};

V.artist = async (name, params) => {
  const k = norm(name);
  const own = (S.byArtist.get(k) || []);
  const info = await api('/api/artist?name=' + encodeURIComponent(name) + (params.get('dz') ? '&dz=' + params.get('dz') : '')).catch(() => ({ top: [], albums: [], related: [] }));
  const nm = info.name || name;
  const myAlbums = S.albums.filter(a => a.ak === k).sort((a, b) => b.y - a.y);
  const rating = S.state.ratings[k]?.v || 0;
  let h = topbar(nm) + `<div class="hero">${info.pic || own.length ? cover(info.pic || artpic(nm), 'bg') : ''}<div><h1>${esc(nm)}</h1><div class="meta">${own.length ? own.length + ' songs in your library' : 'Not in your library yet'}${info.fans ? ' · ' + info.fans.toLocaleString() + ' fans' : ''}</div></div></div>`;
  h += `<div class="actions">
    <button class="ib${rating > 0 ? ' act' : ''}" data-act="rateArtist" data-name="${esc(nm)}" data-v="1" aria-label="More like this">${I.thumbUp}</button>
    <button class="ib${rating < 0 ? ' act' : ''}" data-act="rateArtist" data-name="${esc(nm)}" data-v="-1" aria-label="Not for me">${I.thumbDown}</button>
    <span class="grow"></span>
    ${own.length ? `<button class="ib" data-act="radio" data-k="${esc(k)}" aria-label="Radio">${I.radio}</button><button class="ib" data-act="playArtist" data-k="${esc(k)}" data-sh="1" aria-label="Shuffle">${I.shuffle}</button><button class="play" data-act="playArtist" data-k="${esc(k)}" aria-label="Play">${I.play}</button>` : ''}</div>`;
  // popular: local where we have it, preview otherwise
  if (info.top?.length) {
    const id = 'c' + (ctxN++); const localIds = info.top.filter(t => t.local).map(t => t.local);
    ctx[id] = { ids: localIds, from: nm + ' · Popular', href: location.hash };
    const tops = info.top.slice(0, 8).filter(t => !ownedOnly || (t.local && S.byId.get(t.local)));
    if (tops.length) h += `<h2>Popular</h2>` + tops.map((t, i) => t.local && S.byId.get(t.local)
      ? `<div class="row" data-id="${t.local}" data-act="playRow" data-ctx="${id}" data-i="${localIds.indexOf(t.local)}"><span class="num">${i + 1}</span>${cover(img(S.byId.get(t.local).img, 96))}<span class="tx"><b>${esc(t.t)}</b><small>${esc(t.al)}</small></span><button class="more" data-act="songMenu" data-id="${t.local}" data-ctx="${id}" aria-label="More">${I.more}</button></div>`
      : `<div class="row ghost"><span class="num">${i + 1}</span>${cover(t.cover)}<span class="tx"><b>${esc(t.t)}</b><small><span class="tag">Preview</span>${esc(t.al)}</small></span>${pvBtnHtml(t.dz)}</div>`).join('');
  } else if (own.length) {
    h += `<h2>Songs</h2>` + songRows(own.slice(0, 10), { from: nm });
  }
  if (myAlbums.length) h += shelf('In your library', myAlbums.map(albumCard).join(''));
  const other = ownedOnly ? [] : (info.albums || []).filter(a => !a.have);
  if (other.length) {
    const studio = other.filter(a => !a.live && a.type === 'album'), rest = other.filter(a => a.live || a.type !== 'album');
    const row = a => `<div class="row"><a href="#/dzalbum/${a.dz}" style="display:contents">${cover(a.cover)}<span class="tx"><b>${esc(a.t)}</b><small>${a.type === 'ep' ? '<span class="tag">EP</span>' : a.live ? '<span class="tag">Live</span>' : ''}${a.y}</small></span></a>${a.want ? wantChip(a.want) : `<button class="chip" data-act="want" data-artist="${esc(nm)}" data-album="${esc(a.t)}" data-dz="${a.dz}" data-cover="${esc(a.cover)}">${I.dl.replace('<svg', '<svg style="width:16px;height:16px"')}Get</button>`}</div>`;
    h += `<h2>${own.length ? 'More albums' : 'Albums'}</h2><div class="sub">Tap an album to preview its songs. “Get” downloads just that album.</div>` + studio.slice(0, 12).map(row).join('');
    if (rest.length) h += `<details class="grp"><summary>Live albums & EPs<small>${rest.length}</small><span class="chev">${I.chev}</span></summary>${rest.map(row).join('')}</details>`;
  }
  const rel = (info.related || []).filter(r => !ownedOnly || r.owned);
  if (rel.length) h += shelf('Fans also like', rel.map(r => `<a class="card round" href="#/artist/${encodeURIComponent(r.name)}?dz=${r.dz}">${cover(r.pic, 'art')}<b>${esc(r.name)}</b><small>${r.owned ? 'In your library' : 'Artist'}</small></a>`).join(''));
  return h;
};

V.dzalbum = async (id) => {
  const a = await api('/api/dzalbum?id=' + id);
  const w = S.state.wants.find(x => norm(x.artist) === norm(a.artist) && norm(x.album) === norm(a.t));
  const id2 = 'c' + (ctxN++); const localIds = a.tracks.filter(t => t.local).map(t => t.local);
  ctx[id2] = { ids: localIds, from: a.t, href: location.hash };
  return topbar(a.t) + `<div class="albhead">${cover(a.cover, '', a.t)}<h1>${esc(a.t)}</h1><a class="by" href="#/artist/${encodeURIComponent(a.artist)}">${esc(a.artist)}</a><div class="meta">${a.y} · ${a.tracks.length} songs</div></div>
  <div class="actions" style="justify-content:center">${a.have ? `<span class="chip ok">${I.check.replace('<svg', '<svg style="width:16px;height:16px"')}In your library</span>` : (w ? wantChip(w) : `<button class="btn pri" data-act="want" data-artist="${esc(a.artist)}" data-album="${esc(a.t)}" data-dz="${a.dz}" data-cover="${esc(a.cover)}">${I.dl}Get this album</button>`)}</div>
  ${a.tracks.map((t, i) => t.local ? `<div class="row" data-id="${t.local}" data-act="playRow" data-ctx="${id2}" data-i="${localIds.indexOf(t.local)}"><span class="num">${i + 1}</span><span class="tx"><b>${esc(t.t)}</b><small>${fmt(t.d)}</small></span></div>`
    : `<div class="row ghost"><span class="num">${i + 1}</span><span class="tx"><b>${esc(t.t)}</b><small>${fmt(t.d)}</small></span>${t.pv ? pvBtnHtml(t.dz) : ''}</div>`).join('')}`;
};

V.playlist = async (name) => {
  const ids = S.state.playlists[name] || []; const list = ids.map(i => S.byId.get(i)).filter(Boolean);
  const s = list.find(x => x.img);
  return topbar(name) + `<div class="albhead">${name === LIKED ? `<div class="gi" style="width:min(64vw,260px);aspect-ratio:1;border-radius:8px;background:linear-gradient(135deg,#a66cff,#3d8bff)">${I.heart.replace('<svg', '<svg style="width:72px;height:72px"')}</div>` : cover(s ? img(s.img, 600) : '', '', name)}<h1>${esc(name)}</h1><div class="meta">${list.length} songs · ${Math.round(list.reduce((t, x) => t + x.d, 0) / 60)} min</div></div>
  <div class="actions">${name === LIKED ? '' : `<button class="ib" data-act="playlistMenu" data-name="${esc(name)}" aria-label="More">${I.more}</button>`}<span class="grow"></span>${list.length ? `<button class="ib" data-act="playPlaylist" data-name="${esc(name)}" data-sh="1" aria-label="Shuffle">${I.shuffle}</button><button class="play" data-act="playPlaylist" data-name="${esc(name)}" aria-label="Play">${I.play}</button>` : ''}</div>
  ${list.length ? songRows(list, { from: name, href: '#/playlist/' + encodeURIComponent(name) }) : `<div class="empty">Add songs with the ⋯ button on any song.</div>`}`;
};

V.genre = async (g) => {
  const list = S.songs.filter(s => s.g === g).sort((a, b) => a.a.localeCompare(b.a) || a.al.localeCompare(b.al) || a.n - b.n);
  const arts = [...new Set(list.map(s => s.a))];
  return topbar(g) + `<h1>${esc(g)}</h1><div class="actions"><span class="grow muted">${list.length} songs · ${arts.length} artists</span><button class="play" data-act="genreMix" data-g="${esc(g)}" aria-label="Shuffle">${I.shuffle}</button></div>` +
    shelf('Artists', arts.map(n => artistCard(n)).join('')) + `<h2>Songs</h2>` + songRows(list, { from: g });
};

// ------------------------------------------------------------------ router
const scrollPos = {};
let renderSeq = 0;
// Every in-app page gets an index in history.state, so Back knows where it came from.
// If the browser's own history can't go back (fresh launch, iOS home-screen app), we navigate there ourselves.
let NAV = JSON.parse(sessionStorage.nav || '[]'), navI = -1;
function navTrack() {
  const st = history.state;
  if (st && typeof st.navI === 'number') navI = st.navI;
  else { navI = navI + 1; NAV = NAV.slice(0, navI); try { history.replaceState({ navI }, ''); } catch (e) { } }
  NAV[navI] = location.hash || '#/';
  try { sessionStorage.nav = JSON.stringify(NAV); } catch (e) { }
}
const TAB_ROOT = { home: '#/', discover: '#/discover', search: '#/search', library: '#/library' };
function goBack() {
  const prevH = navI > 0 ? NAV[navI - 1] : null;
  if (prevH) {
    const before = location.href;
    history.back();
    setTimeout(() => { if (location.href === before) location.hash = prevH; }, 400);
  } else {
    const root = TAB_ROOT[sessionStorage.tab] || '#/';
    location.hash = root !== (location.hash || '#/') ? root : '#/';
  }
}
async function route() {
  const seq = ++renderSeq;
  navTrack();
  const hash = location.hash || '#/';
  const [pathPart, qs] = hash.slice(1).split('?');
  const parts = pathPart.split('/').filter(Boolean).map(decodeURIComponent);
  const params = new URLSearchParams(qs || '');
  const tab = { discover: 'discover', search: 'search', library: 'library', playlist: 'library' }[parts[0]] || (parts.length ? '' : 'home');
  const activeTab = tab || sessionStorage.tab || $('#tabs a.on')?.dataset.tab || 'home';
  if (tab) sessionStorage.tab = tab;
  $$('#tabs a').forEach(a => a.classList.toggle('on', a.dataset.tab === activeTab));
  const view = $('#view');
  const fn = { '': V.home, discover: V.discover, search: V.search, library: V.library, album: V.album, artist: V.artist, dzalbum: V.dzalbum, playlist: V.playlist, genre: V.genre }[parts[0] || ''];
  if (!fn) { location.hash = '#/'; return; }
  if (!view.innerHTML || parts[0] !== view.dataset.p) view.innerHTML = `<div class="pad" style="padding-top:20px"><div class="sk" style="height:34px;width:60%;margin-bottom:22px"></div><div class="sk" style="height:150px;margin-bottom:14px"></div><div class="sk" style="height:60px;margin-bottom:8px"></div><div class="sk" style="height:60px"></div></div>`;
  try {
    const html = await fn(parts[1] || '', params);
    if (seq !== renderSeq) return;
    view.innerHTML = html; view.dataset.p = parts[0] || '';
  } catch (e) {
    if (seq !== renderSeq) return;
    view.innerHTML = topbar('') + `<div class="empty"><b>Couldn't load this</b>${esc(e.message)}<br><br><button class="btn" data-act="reload">Try again</button></div>`;
  }
  if (parts[0] === 'search') { const q = $('#q'); q.addEventListener('input', onSearchInput); if (!searchQ) q.focus(); else onSearchInput({ target: q }); }
  window.scrollTo(0, scrollPos[hash] || 0);
  $$('details.grp[data-g]').forEach(d => d.addEventListener('toggle', () => {
    const open = new Set(JSON.parse(localStorage.openGenres || '[]')); const g = d.dataset.g;
    if (d.open) { open.add(g); if (!d.querySelector('.row')) { const list = S.songs.filter(s => (s.g || 'Other') === g).sort((a, b) => a.a.localeCompare(b.a) || a.al.localeCompare(b.al) || a.n - b.n); d.insertAdjacentHTML('beforeend', songRows(list, { from: g + ' songs' })); } }
    else open.delete(g);
    localStorage.openGenres = JSON.stringify([...open]);
  }));
}
let lastHash = location.hash;
window.addEventListener('hashchange', () => { scrollPos[lastHash] = window.scrollY; lastHash = location.hash; route(); });
window.addEventListener('scroll', () => { const t = $('.topbar'); if (t) t.classList.toggle('solid', window.scrollY > 180); }, { passive: true });

// ------------------------------------------------------------------ now playing sheet
let npOpen = false, seeking = false, npQueue = false;
function openNP() { npOpen = true; renderNP(); $('#np').classList.add('open'); $('#np').setAttribute('aria-hidden', 'false'); }
function closeNP() { if (!npOpen) return; npOpen = false; npQueue = false; $('#np').classList.remove('open'); $('#np').setAttribute('aria-hidden', 'true'); }
// swipe down on the player to close it
(() => { let y0 = null; const np = $('#np');
  np.addEventListener('touchstart', e => { if (e.target.closest('input,.np-q')) return; y0 = e.touches[0].clientY; }, { passive: true });
  np.addEventListener('touchmove', e => { if (y0 == null) return; const dy = e.touches[0].clientY - y0; if (dy > 0) np.style.transform = `translateY(${dy}px)`; }, { passive: true });
  np.addEventListener('touchend', e => { if (y0 == null) return; const dy = e.changedTouches[0].clientY - y0; y0 = null; np.style.transform = ''; if (dy > 120) closeNP(); });
})();
function renderNP() {
  const s = cur(); if (!s) return;
  const d = curD(), t = curT();
  $('#np').innerHTML = `<div class="np-bg"></div><div class="np-in">
    <div class="np-top"><button class="ib" data-act="closeNP" aria-label="Close">${I.down}</button><a class="from" ${P.fromHref ? `href="${esc(P.fromHref)}" data-act="closeNP"` : ''}>Playing from<b>${esc(P.from || 'your library')}</b></a><button class="ib" data-act="songMenu" data-id="${s.id}" data-np="1" aria-label="More">${I.more}</button></div>
    ${npQueue ? `<div class="np-q" id="npq"></div>` : `<div class="np-art">${cover(img(s.img, 800), '', s.al)}</div>`}
    <div class="np-meta"><span class="tx"><b>${esc(s.t)}</b><a href="#/artist/${encodeURIComponent(s.a)}" data-act="closeNP">${esc(s.fa || s.a)}</a></span><button class="ib${isLiked(s.id) ? ' on' : ''}" data-act="like" data-id="${s.id}" aria-label="Like">${isLiked(s.id) ? I.heart : I.heartO}</button></div>
    <div class="seek"><input type="range" min="0" max="${d || 1}" step="0.1" value="${t}" aria-label="Seek" style="--p:${d ? t / d * 100 : 0}%"><div class="times"><span class="t0">${fmt(t)}</span><span class="t1">-${fmt(d - t)}</span></div></div>
    <div class="ctrls"><button class="ib sm${P.shuffle ? ' on' : ''}" data-act="shuffle" aria-label="Shuffle">${I.shuffle}</button><button class="ib" data-act="prev" aria-label="Previous">${I.prev}</button><button class="big" data-act="toggle" aria-label="Play or pause">${isPlaying() ? I.pause : I.play}</button><button class="ib" data-act="next" aria-label="Next">${I.next}</button><button class="ib sm${P.repeat !== 'off' ? ' on' : ''}" data-act="repeat" aria-label="Repeat">${P.repeat === 'one' ? I.repeat1 : I.repeat}</button></div>
    ${casting() ? `<button class="castpill" data-act="devices">${I.speaker}<span>Playing on <b>${esc(CAST.name)}</b></span></button>` : ''}
    ${npQueue ? '' : upNextPeek()}
    <div class="np-bot"><a class="ib" href="#/album/${encodeURIComponent(s.alk)}" data-act="closeNP" aria-label="Go to album">${I.album}</a><button class="ib" data-act="addToPlaylist" data-id="${s.id}" aria-label="Add to playlist">${I.listAdd}</button><button class="ib${casting() ? ' act' : ''}" data-act="devices" aria-label="Play on another device">${I.speaker}</button><button class="ib${npQueue ? ' act' : ''}" data-act="npQueue" aria-label="Queue">${I.queue}</button></div>
  </div>`;
  const r = $('#np .seek input');
  r.addEventListener('input', () => { seeking = true; const v = +r.value; r.style.setProperty('--p', (v / (curD() || 1) * 100) + '%'); $('#np .t0').textContent = fmt(v); });
  r.addEventListener('change', () => { if (casting()) castCmd('seek', +r.value); else audio.currentTime = +r.value; seeking = false; });
  if (npQueue) renderQueue();
}
function upcoming(n) { return P.order.slice(P.pos + 1, P.pos + 1 + n).map(i => S.byId.get(P.queue[i])).filter(Boolean); }
function upNextPeek() {
  const up = upcoming(3);
  const left = P.order.length - P.pos - 1;
  if (!up.length) return `<div class="peek"><div class="peek-h">Up next</div><div class="muted" style="font-size:14px">${P.repeat === 'all' ? 'Starts over from the top' : 'Nothing after this song'}</div></div>`;
  return `<button class="peek" data-act="npQueue"><div class="peek-h">Up next${left > 3 ? ` · ${left} songs` : ''}<span>See queue</span></div>${up.map(x => `<div class="peek-r">${cover(img(x.img, 96))}<span class="tx"><b>${esc(x.t)}</b><small>${esc(x.a)}</small></span></div>`).join('')}</button>`;
}
function renderQueue() {
  const el = $('#npq'); if (!el) return;
  const upcoming = P.order.slice(P.pos + 1).map(i => S.byId.get(P.queue[i])).filter(Boolean);
  const id = 'q' + (ctxN++); ctx[id] = { queue: true };
  el.innerHTML = `<h3>Now playing</h3>${songRowsQ([cur()], -1, id)}<h3>Next up${upcoming.length ? ` · ${upcoming.length}` : ''}</h3>${upcoming.length ? songRowsQ(upcoming.slice(0, 100), P.pos + 1, id) : '<div class="muted">Nothing queued. Shuffle or play something to fill it.</div>'}`;
}
const songRowsQ = (list, startPos, id) => list.map((s, i) => `<div class="row${startPos < 0 ? ' on' : ''}" data-act="${startPos < 0 ? '' : 'jumpQueue'}" data-pos="${startPos + i}">${cover(img(s.img, 96))}<span class="tx"><b>${esc(s.t)}</b><small>${esc(s.a)}</small></span>${startPos < 0 ? '' : `<button class="more" data-act="removeQueue" data-pos="${startPos + i}" aria-label="Remove">${I.trash}</button>`}</div>`).join('');

// ------------------------------------------------------------------ bottom sheet menus
let sheetOpen = false;
function openSheet(html) { $('#sheet').innerHTML = '<div class="grab"></div>' + html; $('#sheet').classList.add('open'); $('#sheet-bg').classList.add('open'); sheetOpen = true; }
function closeSheet() { if (!sheetOpen) return; sheetOpen = false; $('#sheet').classList.remove('open'); $('#sheet-bg').classList.remove('open'); }
const it = (act, icon, label, data = '') => `<button class="it" data-act="${act}" ${data}>${icon}<span>${label}</span></button>`;

function songMenu(id) {
  const s = S.byId.get(id); if (!s) return;
  const inPl = location.hash.startsWith('#/playlist/') ? decodeURIComponent(location.hash.split('/')[2]) : null;
  openSheet(`<div class="head">${cover(img(s.img, 96), '')}<span><b>${esc(s.t)}</b><small>${esc(s.a)} · ${esc(s.al)}</small></span></div>
    ${it('like', isLiked(id) ? I.heart : I.heartO, isLiked(id) ? 'Remove from Liked songs' : 'Like', `data-id="${id}"`)}
    ${it('playNext', I.playNext, 'Play next', `data-id="${id}"`)}
    ${it('addQueue', I.queue, 'Add to queue', `data-id="${id}"`)}
    ${it('addToPlaylist', I.listAdd, 'Add to playlist', `data-id="${id}"`)}
    ${inPl && inPl !== LIKED ? it('removeFromPlaylist', I.trash, 'Remove from this playlist', `data-id="${id}" data-name="${esc(inPl)}"`) : ''}
    ${it('radio', I.radio, 'Start radio', `data-k="${esc(s.ak)}"`)}
    ${it('go', I.album, 'Go to album', `data-href="#/album/${encodeURIComponent(s.alk)}"`)}
    ${it('go', I.person, 'Go to artist', `data-href="#/artist/${encodeURIComponent(s.a)}"`)}`);
}
function playlistPicker(ids) {
  const names = Object.keys(S.state.playlists).filter(n => n !== LIKED);
  openSheet(`<div class="head"><span><b>Add to playlist</b><small>${ids.length} song${ids.length > 1 ? 's' : ''}</small></span></div>
    ${it('newPlaylist', I.plus, 'New playlist', `data-ids="${ids.join(',')}"`)}
    ${names.map(n => it('addToPl', I.note, esc(n), `data-name="${esc(n)}" data-ids="${ids.join(',')}"`)).join('')}`);
}
async function devicesSheet() {
  const row = (act, icon, label, sub, on, data = '') => `<button class="it${on ? ' on' : ''}" data-act="${act}" ${data}>${icon}<span>${label}${sub ? `<small>${sub}</small>` : ''}</span>${on ? I.check : ''}</button>`;
  const draw = (devs, note) => {
    let h = `<div class="head"><span><b>Play on</b><small>${note}</small></span></div>`;
    h += row('castTo', I.phone, 'This device', '', !casting(), 'data-id=""');
    h += (devs || []).map(d => row('castTo', d.kind === 'display' ? I.tv : I.speaker, esc(d.name), esc(d.model), CAST?.id === d.id, `data-id="${esc(d.id)}" data-name="${esc(d.name)}"`)).join('');
    if (window.WebKitPlaybackTargetAvailabilityEvent && audio.webkitShowPlaybackTargetPicker) h += row('airplay', I.airplay, 'AirPlay', 'TV, soundbar or Mac, from this device', false);
    if (casting() && CS?.vol != null) h += `<label class="vol">${I.speaker}<input type="range" min="0" max="1" step="0.02" value="${CS.vol}" id="castvol" aria-label="Volume"></label>`;
    return h;
  };
  openSheet(draw(null, 'Looking for speakers…'));
  const devs = await api('/api/cast/devices').catch(() => []);
  if (!sheetOpen || !$('#sheet [data-act="castTo"]')) return;
  $('#sheet').innerHTML = '<div class="grab"></div>' + draw(devs, devs.length ? 'Speakers and screens on your home network' : 'No speakers found on the network');
  $('#castvol')?.addEventListener('change', e => castCmd('vol', +e.target.value));
}
async function castTo(id, name) {
  if (!id) {                                    // back to this device, where the speaker was
    if (!casting()) return;
    const was = isPlaying();
    const r = await api('/api/cast/cmd', { op: 'stop' }).catch(() => null);
    if (r?.device) { CS = r; castApply(); }
    const t = r?.t ?? CS?.t ?? 0;
    CAST = null; CS = null; localStorage.removeItem('cast');
    load(was, t); toast('Playing on this device'); return;
  }
  if (CAST?.id === id) return;
  const t = curT();
  audio.pause();
  CAST = { id, name }; CS = null; localStorage.cast = JSON.stringify(CAST);
  updateNow();
  if (!P.queue.length) return toast(`Songs you play now go to ${name}`);
  toast(`Connecting to ${name}…`);
  await castSend(true, t);
  if (CS?.device === id) toast(`Playing on ${name}`);
}
async function plOp(body) { const r = await api('/api/playlist', body); S.state.playlists = r.playlists; return r; }

// ------------------------------------------------------------------ actions
function radioIds(k) {
  let rel = (S.disc?.radio?.[k] || []).filter(x => S.byArtist.has(x));
  if (rel.length < 4) {   // few known similar artists: add ones whose genres share words ("Thrash Metal" ~ "Heavy Metal")
    const words = g => String(g || '').toLowerCase().split(/[^a-z]+/).filter(w => w.length > 2 && !['and', 'the', 'music'].includes(w));
    const mine = {}; for (const s of S.byArtist.get(k) || []) for (const w of words(s.g)) mine[w] = (mine[w] || 0) + 1;
    const score = {};
    for (const s of S.songs) { if (s.ak === k || rel.includes(s.ak)) continue; for (const w of words(s.g)) if (mine[w]) score[s.ak] = (score[s.ak] || 0) + (w === 'rock' ? 0.2 : 1); }
    rel = [...rel, ...Object.entries(score).sort((a, b) => b[1] - a[1]).slice(0, 6 - rel.length).map(e => e[0])];
  }
  const seed = shuffleArr(S.byArtist.get(k) || []).slice(0, 25);
  const others = shuffleArr(rel.flatMap(x => shuffleArr(S.byArtist.get(x)).slice(0, 8)));
  // interleave: 2 seed songs, 1 related
  const out = []; let i = 0, j = 0;
  while (out.length < 80 && (i < seed.length || j < others.length)) {
    if (i < seed.length) out.push(seed[i++]); if (i < seed.length && out.length % 3 === 1) out.push(seed[i++]);
    if (j < others.length) out.push(others[j++]);
  }
  return out.map(s => s.id);
}
const A = {
  playRow: el => { const c = ctx[el.dataset.ctx]; if (!c) return; const i = +el.dataset.i; if (i < 0) return; playList(c.ids, i, { from: c.from, href: c.href }); },
  toggle, next: () => next(false), prev,
  openNP, closeNP: () => closeNP(),
  shuffle: () => { setShuffle(!P.shuffle); toast(P.shuffle ? 'Shuffle on' : 'Shuffle off'); },
  repeat: () => { P.repeat = { off: 'all', all: 'one', one: 'off' }[P.repeat]; toast({ off: 'Repeat off', all: 'Repeat all', one: 'Repeat this song' }[P.repeat]); renderNP(); savePlayer(); },
  npQueue: () => { npQueue = !npQueue; renderNP(); },
  jumpQueue: el => { logListen('skip'); P.pos = +el.dataset.pos; load(true); },
  removeQueue: (el, e) => { e.stopPropagation(); const p = +el.dataset.pos; P.order.splice(p, 1); renderQueue(); savePlayer(); if (casting()) castSend(false); },
  devices: () => devicesSheet(),
  castTo: el => { closeSheet(); return castTo(el.dataset.id, el.dataset.name); },
  airplay: () => {
    closeSheet();
    if (casting()) return toast('Switch to “This device” first, then pick AirPlay');
    if (!P.queue.length) return toast('Play something first, then pick AirPlay');
    audio.webkitShowPlaybackTargetPicker();
  },
  playTop: () => { const ids = (S.home?.topPlayed || []).filter(id => S.byId.has(id)); playList(ids, 0, { from: 'Top played', href: '#/' }); },
  shuffleAll: () => playList(S.songs.map(s => s.id), -1, { shuffle: true, from: 'All your songs', href: '#/library/songs' }),
  playAlbum: el => { const k = el.dataset.k; playList(albumSongs(k).map(s => s.id), el.dataset.sh ? -1 : 0, { shuffle: !!el.dataset.sh, from: S.albumByK.get(k)?.t, href: '#/album/' + encodeURIComponent(k) }); },
  playArtist: el => { const k = el.dataset.k; const list = (S.byArtist.get(k) || []).slice().sort((a, b) => b.y - a.y || a.al.localeCompare(b.al) || a.n - b.n); playList(list.map(s => s.id), el.dataset.sh ? -1 : 0, { shuffle: !!el.dataset.sh, from: artistName(k), href: '#/artist/' + encodeURIComponent(artistName(k)) }); },
  playPlaylist: el => { const n = el.dataset.name; playList(S.state.playlists[n] || [], el.dataset.sh ? -1 : 0, { shuffle: !!el.dataset.sh, from: n, href: '#/playlist/' + encodeURIComponent(n) }); },
  radio: el => { closeSheet(); const k = el.dataset.k; const ids = radioIds(k); playList(ids, 0, { from: artistName(k) + ' Radio' }); },
  genreMix: (el, e) => { e.preventDefault(); e.stopPropagation(); const g = el.dataset.g; playList(S.songs.filter(s => (s.g || 'Other') === g).map(s => s.id), -1, { shuffle: true, from: g + ' Mix', href: '#/genre/' + encodeURIComponent(g) }); },
  songSort: el => { songSort = el.dataset.k; localStorage.songSort = songSort; route(); },
  songMenu: (el, e) => { e.stopPropagation(); songMenu(el.dataset.id); },
  closeSheet: () => closeSheet(),
  go: el => { closeSheet(); closeNP(); setTimeout(() => location.hash = el.dataset.href, 60); },
  back: () => goBack(),
  reload: () => route(),
  playNext: el => { closeSheet(); insertNext([el.dataset.id]); },
  addQueue: el => { closeSheet(); addToQueue([el.dataset.id]); },
  like: async el => {
    const id = el.dataset.id; const on = isLiked(id);
    if (!S.state.playlists[LIKED]) await plOp({ op: 'create', name: LIKED, ids: [] });
    await plOp({ op: on ? 'remove' : 'add', name: LIKED, ids: [id] });
    toast(on ? 'Removed from Liked songs' : 'Added to Liked songs'); closeSheet(); if (npOpen) renderNP();
  },
  addToPlaylist: el => { closeSheet(); setTimeout(() => playlistPicker([el.dataset.id]), 280); },
  addToPl: async el => { await plOp({ op: 'add', name: el.dataset.name, ids: el.dataset.ids.split(',') }); closeSheet(); toast('Added to ' + el.dataset.name); },
  newPlaylist: el => {
    const ids = el.dataset.ids ? el.dataset.ids.split(',') : [];
    closeSheet(); setTimeout(() => {
      openSheet(`<div class="head"><span><b>New playlist</b></span></div><input id="plname" placeholder="Playlist name" maxlength="80"><div class="actions"><span class="grow"></span><button class="btn pri" data-act="createPl" data-ids="${ids.join(',')}">Create</button></div>`);
      setTimeout(() => $('#plname').focus(), 250);
    }, 280);
  },
  createPl: async el => { const n = $('#plname').value.trim(); if (!n) return; await plOp({ op: 'create', name: n, ids: el.dataset.ids ? el.dataset.ids.split(',') : [] }); closeSheet(); toast('Created ' + n); if (location.hash.startsWith('#/library')) route(); },
  removeFromPlaylist: async el => { await plOp({ op: 'remove', name: el.dataset.name, ids: [el.dataset.id] }); closeSheet(); route(); },
  playlistMenu: el => { const n = el.dataset.name; openSheet(`<div class="head"><span><b>${esc(n)}</b></span></div>${it('renamePl', I.edit, 'Rename', `data-name="${esc(n)}"`)}${it('deletePl', I.trash, 'Delete playlist', `data-name="${esc(n)}"`)}`); },
  renamePl: el => { const n = el.dataset.name; closeSheet(); setTimeout(() => { openSheet(`<div class="head"><span><b>Rename playlist</b></span></div><input id="plname" value="${esc(n)}" maxlength="80"><div class="actions"><span class="grow"></span><button class="btn pri" data-act="doRename" data-name="${esc(n)}">Save</button></div>`); }, 280); },
  doRename: async el => { const to = $('#plname').value.trim(); if (!to) return; await plOp({ op: 'rename', name: el.dataset.name, to }); closeSheet(); location.hash = '#/playlist/' + encodeURIComponent(to); },
  deletePl: el => { const n = el.dataset.name; closeSheet(); setTimeout(() => openSheet(`<div class="head"><span><b>Delete “${esc(n)}”?</b><small>The songs stay in your library.</small></span></div><div class="actions"><button class="btn" data-act="closeSheet">Cancel</button><span class="grow"></span><button class="btn pri" data-act="doDelete" data-name="${esc(n)}">Delete</button></div>`), 280); },
  doDelete: async el => { await plOp({ op: 'delete', name: el.dataset.name }); closeSheet(); location.hash = '#/library/playlists'; },
  albumMenu: el => { const k = el.dataset.k; const ids = albumSongs(k).map(s => s.id); const a = S.albumByK.get(k); openSheet(`<div class="head">${cover(img(a.img, 96), '')}<span><b>${esc(a.t)}</b><small>${esc(a.a)}</small></span></div>${it('playNextMany', I.playNext, 'Play next', `data-ids="${ids.join(',')}"`)}${it('queueMany', I.queue, 'Add to queue', `data-ids="${ids.join(',')}"`)}${it('addManyToPl', I.listAdd, 'Add to playlist', `data-ids="${ids.join(',')}"`)}${it('go', I.person, 'Go to artist', `data-href="#/artist/${encodeURIComponent(a.a)}"`)}`); },
  playNextMany: el => { closeSheet(); insertNext(el.dataset.ids.split(',')); },
  queueMany: el => { closeSheet(); addToQueue(el.dataset.ids.split(',')); },
  addManyToPl: el => { closeSheet(); setTimeout(() => playlistPicker(el.dataset.ids.split(',')), 280); },
  preview: (el, e) => { e.preventDefault(); e.stopPropagation(); togglePreview(el.dataset.dz, el); },
  want: async (el, e) => {
    e.preventDefault(); e.stopPropagation();
    const d = el.dataset;
    await api('/api/want', { artist: d.artist, album: d.album, dz: +d.dz, cover: d.cover });
    await loadState();
    el.outerHTML = wantChip({ status: 'new' });
    toast(`Getting “${d.album}”. It'll show up in your library when it's downloaded.`);
  },
  wantMenu: el => openSheet(`<div class="head"><span><b>${esc(el.dataset.album)}</b><small>${esc(el.dataset.artist)}</small></span></div>${it('go', I.person, 'Go to artist', `data-href="#/artist/${encodeURIComponent(el.dataset.artist)}"`)}${it('removeWant', I.trash, 'Remove from this list', `data-artist="${esc(el.dataset.artist)}" data-album="${esc(el.dataset.album)}"`)}`),
  removeWant: async el => { await api('/api/want/remove', { artist: el.dataset.artist, album: el.dataset.album }); closeSheet(); route(); },
  rateArtist: async el => {
    const k = norm(el.dataset.name); const v = +el.dataset.v; const curV = S.state.ratings[k]?.v || 0; const nv = curV === v ? 0 : v;
    await api('/api/rate', { name: el.dataset.name, v: nv });
    if (nv) S.state.ratings[k] = { name: el.dataset.name, v: nv }; else delete S.state.ratings[k];
    $$('[data-act="rateArtist"]').forEach(b => b.classList.toggle('act', +b.dataset.v === nv));
    toast(nv > 0 ? 'Got it: more like this' : nv < 0 ? "Got it: you won't see them in Discover" : 'Rating cleared');
  },
  setOwned: el => { ownedOnly = el.dataset.v === '1'; localStorage.ownedOnly = ownedOnly ? '1' : '0'; route(); },
  refreshDisc: async () => { await api('/api/discover?refresh=1'); toast('Refreshing suggestions, give it a minute'); },
};
document.addEventListener('click', e => {
  const el = e.target.closest('[data-act]'); if (!el || !el.dataset.act) return;
  const fn = A[el.dataset.act]; if (!fn) return;
  if (el.tagName === 'A' && el.dataset.act === 'closeNP') { closeNP(); return; }   // let the link navigate
  if (el.tagName !== 'A') e.preventDefault();
  Promise.resolve(fn(el, e)).catch(err => toast('Something went wrong: ' + err.message));
});
$('#mini [data-act="next"]').innerHTML = I.next;
$$('#tabs a').forEach(a => { a.querySelector('.ic').innerHTML = { home: I.home, discover: I.disc, search: I.search, library: I.lib }[a.dataset.tab]; });
// re-tapping the current tab scrolls to top
$$('#tabs a').forEach(a => a.addEventListener('click', () => { if (location.hash === a.getAttribute('href')) window.scrollTo({ top: 0, behavior: 'smooth' }); }));
document.addEventListener('visibilitychange', async () => {
  if (document.visibilityState !== 'visible') return;
  if (Date.now() - S.libTs > 5 * 60e3) { await loadLibrary().catch(() => { }); S.home = null; await loadState().catch(() => { }); }
});

// ------------------------------------------------------------------ boot
(async () => {
  try { await Promise.all([loadLibrary(), loadState()]); }
  catch (e) { $('#view').innerHTML = `<div class="empty"><b>Can't reach the music server</b>${esc(e.message)}<br><br><button class="btn" onclick="location.reload()">Try again</button></div>`; return; }
  restorePlayer();
  route();
  setInterval(async () => { if (S.state.wants.some(w => !['done', 'not_found'].includes(w.status))) { await loadState().catch(() => { }); } }, 30000);
})();
