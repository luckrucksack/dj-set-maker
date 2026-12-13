/* The Console — behaviour. Every figure comes from /api/bundle, every write goes back through
   a named endpoint. One clock: the <audio> element. The playhead, the scrub bar, the time
   readout and the ruler all read `currentTime` from it, so they cannot disagree. */

const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => [...r.querySelectorAll(s)];

const state = {
  q: '',
  genre: '',
  view: 'browse',
  sel: null,
  deckA: null,
  deckB: null,
  flavor: 'tape-bed',
  render: null,
  poll: null,
  mashup: null,
  mpoll: null,
  renders: [],
  ab: { a: null, b: null, prefer: null },
  export: null,
  epoll: null,
};

let bundle = null;
const peaks = new Map(); // id -> {peaks, duration, grid}
const audio = $('#player');

const f1 = (v) => (v === null || v === undefined ? '—' : Number(v).toFixed(1));
const f2 = (v) => (v === null || v === undefined ? '—' : Number(v).toFixed(2));
const f3 = (v) => (v === null || v === undefined ? '—' : Number(v).toFixed(3));
const clock = (s) => {
  if (!isFinite(s) || s < 0) return '0:00.0';
  const m = Math.floor(s / 60);
  const rest = s % 60;
  return `${m}:${rest.toFixed(1).padStart(4, '0')}`;
};

function el(tag, cls, text) {
  const n = document.createElement(tag);
  if (cls) n.className = cls;
  if (text !== undefined) n.textContent = text;
  return n;
}

function toast(msg, bad = false) {
  const t = $('#toast');
  t.textContent = msg;
  t.classList.toggle('bad', !!bad);
  t.classList.add('on');
  clearTimeout(toast._t);
  toast._t = setTimeout(() => t.classList.remove('on'), 4200);
}

/* The three apps are three pages now, so "go" is a navigation, not a tab toggle. One launcher,
   one port, three routes: three front doors would be three things to start on a phone. */
const ROUTES = { browse: '/crate', mix: '/studio', set: '/set' };
let APP = 'browse';

function openApp(view, params) {
  const url = new URL(ROUTES[view] || '/', location.origin);
  for (const [k, v] of Object.entries(params || {})) url.searchParams.set(k, v);
  location.assign(url.pathname + url.search);
}

/* The ledger wants a stable label per side. A track that came from the ledger already has a
   slug — writing it back keeps the pair's identity, so a re-judgement supersedes instead of
   forking. A library track gets "Artist — Title", which the reader splits back apart. */
function label(track) {
  if (!track) return '';
  if (track.slug) return track.slug;
  return track.artist ? `${track.artist} — ${track.title}` : track.title;
}

/* ------------------------------------------------------------- shared chrome

   The rule the split will be built on: a view may call shared chrome, and shared chrome may call
   nothing that belongs to a view. Everything in this section is cross-cutting — the DOM helper,
   the toast, the view switch, the ledger label, and "this track is the subject now", which every
   view needs and none of them owns. Anything below the view banners belongs to one view only.

   `select` lives here rather than in the browser because the set view and the mix view both open
   a track in the inspector, and a view that reaches into a sibling view is exactly what makes a
   split a rewrite instead of a packaging job. */

/* The one hook a view fills in: chrome never names a view's render function, so no view can
   reach into another. Each app hands its own render in at boot. */
let appRender = () => {};

function select(t) {
  state.sel = t;
  renderBrowser();
  renderInfo();
  appRender();
  renderDock();
  loadPeaks(t.id).then(() => {
    appRender();
    renderInfo();
  });
}

/* Sending a track to a deck is chrome, not the studio's: the crate row and the inspector both
   offer it on every page. When the studio is not the page you are on, the only honest thing the
   button can do is open the studio with that track on that deck. */
function sendToDeck(side, t) {
  state[side === 'A' ? 'deckA' : 'deckB'] = { source: 'library', track: t };
  if (APP === 'mix') {
    appRender();
    renderInfo();
    return;
  }
  openApp('mix', { deck: side.toLowerCase(), id: t.id });
}

/* ------------------------------------------------------------------ browser */

function renderChips() {
  const host = $('#bchips');
  host.replaceChildren();
  const all = el('button', 'chip' + (state.genre ? '' : ' on'), 'All');
  all.onclick = () => {
    state.genre = '';
    renderChips();
    renderBrowser();
  };
  host.append(all);
  for (const g of bundle.library.facets.genre.slice(0, 8)) {
    const b = el('button', 'chip' + (state.genre === g.value ? ' on' : ''), `${g.value} ${g.n}`);
    b.onclick = () => {
      state.genre = state.genre === g.value ? '' : g.value;
      renderChips();
      renderBrowser();
    };
    host.append(b);
  }
}

function renderBrowser() {
  const q = state.q.trim().toLowerCase();
  const rows = bundle.library.tracks.filter((t) => {
    if (state.genre && t.genre !== state.genre) return false;
    return !q ? true : `${t.artist} ${t.title} ${t.album} ${t.genre}`.toLowerCase().includes(q);
  });
  $('#libCount').textContent = `${rows.length}/${bundle.library.count}`;
  const host = $('#blist');
  host.replaceChildren();
  for (const t of rows) {
    const b = el('button', 'brow' + (state.sel && state.sel.id === t.id ? ' sel' : ''));
    const full = `${t.artist || 'unknown artist'} — ${t.title}`;
    b.title = `${full}${t.album ? `\n${t.album}` : ''}${t.genre ? ` · ${t.genre}` : ''}`;
    const tt = el('span', 'tt');
    const title = el('span', 't', t.title);
    title.title = full;
    const artist = el('span', 'a', t.artist || '—');
    artist.title = full;
    tt.append(title, artist);
    const bpm = el('span', 'n', f1(t.bpm));
    bpm.title = t.bpm_conf ? `tempo confidence ${Math.round(t.bpm_conf * 100)}%` : 'no tempo detected';
    const key = el('span', 'k', t.camelot || '—');
    key.title = t.key ? `${t.key}${t.key_conf ? ` · confidence ${Math.round(t.key_conf * 100)}%` : ''}` : 'no key detected';
    b.append(tt, bpm, key);
    // Crate to deck. A DJ's first gesture is picking the next record, and until this existed the
    // only way into a deck was to select a row, cross to the inspector and press Load A — three
    // moves for the thing the whole view is for. The buttons sit on the row, always visible,
    // because the phone has no hover.
    const load = el('span', 'rowload');
    for (const side of ['A', 'B']) {
      const lb = el('button', 'ld', side);
      lb.title = `load ${full} into deck ${side}`;
      lb.onclick = (ev) => {
        ev.stopPropagation();
        sendToDeck(side, t);
      };
      load.append(lb);
    }
    b.append(load);
    b.onclick = () => select(t);
    host.append(b);
  }
}


/* --------------------------------------------------------------------- info */

/* --------------------------------------------------------------- headphones

   The curve is a measurement of a *configuration* — device x connection x ANC — not of a
   model. The server resolves it and says which basis it landed on; this panel's only job is
   to keep an unmeasured curve looking like what it is. "measured on bluetooth" and
   "NOT MEASURED on usb-c" are different claims and must not be painted at the same weight,
   so the basis drives a class and the class drives the colour. */

const HP_PROFILE_WORDS = {
  'beats-signature': 'Beats Signature',
  entertainment: 'Entertainment',
  conversation: 'Conversation',
};

function hpWords(id) {
  return HP_PROFILE_WORDS[id] || id.replace(/-/g, ' ');
}

function hz(v) {
  const n = Number(v);
  if (!Number.isFinite(n)) return '—';
  return n >= 1000 ? `${(n / 1000).toFixed(1)} kHz` : `${Math.round(n)} Hz`;
}

function signed(v) {
  const n = Number(v);
  if (!Number.isFinite(n)) return '—';
  return `${n > 0 ? '+' : ''}${n.toFixed(1)}`;
}

async function postHeadphones(patch) {
  try {
    const res = await fetch('/api/headphones', {
      method: 'POST',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify(patch),
    }).then((r) => r.json());
    if (res.error) throw new Error(res.error);
    bundle.headphones = res;
    renderInfo();
    toast(patch.usb_profile
      ? `recorded: ${hpWords(patch.usb_profile)} set on the earcup — your setting, not detected`
      : `listening on ${res.device.display}`);
  } catch (err) {
    toast(`headphones — ${err.message}`, true);
  }
}

// What the machine says is live right now. This is a different fact from what the curve
// measures: one is about the cable, the other about the sweep. Keep them on separate lines —
// and never let the curve's basis stand in for the output, or the other way round.
function hpOutputLine(hp) {
  const d = hp.detected;
  if (!d) {
    return {
      cls: 'unknown',
      text: 'output now · the machine could not be asked which output is live',
      title: 'system_profiler did not answer, so nothing is claimed about the live path',
    };
  }
  const name = d.device || d.output_source || 'an unnamed device';
  if (d.connection) {
    return {
      cls: 'live',
      text: `output now · ${name} · ${d.connection}`,
      title: d.note || `the default output is on ${d.connection}`,
    };
  }
  return {
    cls: 'speakers',
    text: `output now · ${name} — not a headphone path, so this correction is not reaching your headphones`,
    title: d.note || 'the default output is not a headphone path',
  };
}

function renderHeadphones(host, hp) {
  if (!hp || !hp.available) return;
  host.append(el('div', 'igroup', 'Headphones'));

  const box = el('div', `hp ${hp.basis || 'none'}`);

  const top = el('div', 'hp-top');
  const sel = document.createElement('select');
  sel.className = 'hp-select';
  sel.id = 'hpDevice';
  sel.title = 'which headphones the correction is for — the curve describes that device';
  if (!hp.device) {
    const o = document.createElement('option');
    o.value = '';
    o.textContent = '— choose your headphones —';
    o.selected = true;
    sel.append(o);
  }
  for (const d of hp.devices || []) {
    const o = document.createElement('option');
    o.value = d.id;
    o.textContent = d.display;
    if (hp.device && d.id === hp.device.id) o.selected = true;
    sel.append(o);
  }
  sel.addEventListener('change', () => {
    if (sel.value) postHeadphones({ device: sel.value });
  });
  top.append(sel);
  box.append(top);
  // Say what the source is *about*, or it reads as a second status line for the curve.
  if (hp.device_source) box.append(el('div', 'hp-devsrc', `device — ${hp.device_source}`));

  const out = hpOutputLine(hp);
  const outLine = el('div', `hp-out ${out.cls}`, out.text);
  outLine.title = out.title;
  box.append(outLine);

  const line = el('div', 'hp-line', hp.line || 'no resolution recorded');
  line.title = hp.why || '';
  box.append(line);

  // The reason is the point of the warning: an unmeasured curve is not "probably fine".
  if (hp.basis !== 'measured' && hp.why) box.append(el('p', 'hp-why', hp.why));

  if (hp.correction) {
    const c = hp.correction;
    box.append(
      el(
        'div',
        'hp-figs',
        `preamp ${signed(c.preamp_db)} dB · max boost ${signed(c.max_boost_db)} dB @ ${hz(c.max_boost_hz)} · ${c.applied} bands` +
          (c.dropped ? ` · ${c.dropped} dropped` : ''),
      ),
    );
  }

  // Three profiles live on the earcup and the Mac cannot see which one is set. This is a
  // record of his choice, so it is labelled as his choice and never as a reading.
  if (hp.usb_profiles && hp.usb_profiles.length) {
    const eq = el('div', 'hp-eq');
    eq.append(el('div', 'hp-eqlabel', 'USB-C only · EQ profile on the earcup — your setting, the Mac cannot read it'));
    const chips = el('div', 'hp-chips');
    for (const p of hp.usb_profiles) {
      const b = el('button', 'hp-chip' + (p === hp.usb_profile ? ' on' : ''), hpWords(p));
      b.type = 'button';
      b.title = `record that you set ${hpWords(p)} on the earcup — this is not detected`;
      b.addEventListener('click', () => postHeadphones({ usb_profile: p }));
      chips.append(b);
    }
    eq.append(chips);
    box.append(eq);
  }

  host.append(box);
}

function renderInfo() {
  const host = $('#info');
  host.replaceChildren();
  const t = state.sel;
  host.append(el('div', 'panelhead', 'Inspector'));
  if (!t) {
    // No track selected, but the rig is still worth disclosing — this block is about what is
    // on his head, not about what is in the crate.
    renderHeadphones(host, bundle.headphones);
    return;
  }
  const head = el('div', 'ihead');
  const h = el('h3', null, t.title);
  h.title = t.title;
  head.append(h);
  head.append(el('p', null, t.artist || '—'));
  head.append(el('div', 'alb', [t.album, t.genre].filter(Boolean).join(' · ') || '—'));
  host.append(head);

  host.append(el('div', 'igroup', 'How it pairs'));
  const meta = el('div', 'imeta');
  const im = (k, v, note) => {
    const d = el('div', 'im');
    d.append(el('span', null, k));
    const b = el('b', null, v);
    if (note) b.title = note;
    d.append(b);
    meta.append(d);
  };
  im('Onset', f2(t.onset), 'beat-synced onset energy — keepers sit at 0.479 and up');
  im('Articulation', f3(t.articulation), 'articulation, not timbre, decides whether a lead sits over a percussive bed');
  im('Pulse', f3(t.pulse));
  im('Width', f3(t.width));
  im('Role', t.grade || '—');
  host.append(meta);

  host.append(el('div', 'igroup', 'Every measurement'));
  const full = el('div', 'imeta wide');
  const add = (k, v, note) => {
    const d = el('div', 'im');
    d.append(el('span', null, k));
    const b = el('b', null, v);
    if (note) b.title = note;
    d.append(b);
    full.append(d);
  };
  add('Tempo', f1(t.bpm), t.bpm_conf ? `confidence ${Math.round(t.bpm_conf * 100)}%` : 'not detected');
  add('Key', t.key || '—', t.key_conf ? `confidence ${Math.round(t.key_conf * 100)}%` : 'not detected');
  add('Camelot', t.camelot || '—');
  add('Loudness', t.lufs !== null ? `${f1(t.lufs)} LUFS` : '—');
  add('True peak', t.peak !== null ? `${f1(t.peak)} dBTP` : '—');
  add('LRA', t.lra !== null ? `${f1(t.lra)} LU` : '—');
  add('Crest', t.dr !== null ? `${f1(t.dr)} dB` : '—');
  add('Stereo', t.stereo || '—');
  add('Plays', t.plays !== null && t.plays !== undefined ? String(t.plays) : '—', 'from the Last.fm history');
  add('Loved', t.loved ? 'yes' : 'no', 'from the Last.fm history');
  add('Length', t.album_seconds ? clock(t.album_seconds) : '—');
  add('Grade', t.grade || '—');
  host.append(full);

  renderHeadphones(host, bundle.headphones);

  if (t.compatible && t.compatible.length) {
    host.append(el('div', 'igroup', 'Compatible keys'));
    const keys = el('div', 'keys');
    for (const k of t.compatible) {
      const chip = el('span', 'keychip' + (k.why === 'same' ? ' same' : ''), k.key);
      chip.title = k.why;
      keys.append(chip);
    }
    host.append(keys);
  }

  host.append(el('div', 'igroup', 'Verdict history'));
  if (!t.history || !t.history.length) {
    // Say which emptiness this is. "Never judged" and "judged, but the file could not be read"
    // look identical on a blank panel, and only one of them is good news.
    host.append(
      el(
        'p',
        'empty',
        'no ledger entry names this track — it has not been judged. Verdicts recorded here appear on this list.',
      ),
    );
  } else {
    const hist = el('div', 'ihist');
    for (const h of t.history.slice(0, 6)) {
      const row = el('div', 'hrow');
      row.append(el('span', 'hk ' + h.kind, h.kind));
      row.append(el('span', 'hw', `${h.side} with ${h.with}`));
      if (h.why) row.append(el('span', 'hq', `“${h.why}”`));
      row.append(el('span', 'hd', h.at.slice(0, 10)));
      hist.append(row);
    }
    host.append(hist);
  }

  const acts = el('div', 'iacts');
  const a = el('button', null, 'Load A');
  const b = el('button', null, 'Load B');
  a.title = 'put this track on deck A (the lead)';
  b.title = 'put this track on deck B (the bed)';
  a.onclick = () => sendToDeck('A', t);
  b.onclick = () => sendToDeck('B', t);
  acts.append(a, b);
  host.append(acts);

  const verdicts = el('div', 'ivote');
  verdicts.append(el('div', 'igroup', 'Verdict on this pairing'));
  const why = el('input', 'iwhy');
  why.placeholder = 'your words (optional)';
  why.setAttribute('aria-label', 'why');
  verdicts.append(why);
  const btns = el('div', 'vbtns');
  for (const [kind, text] of [
    ['keep', 'Keep'],
    ['potential', 'Potential'],
    ['reject', 'Reject'],
  ]) {
    const vb = el('button', 'vbtn ' + kind, text);
    vb.onclick = () => sendVerdict(kind, why.value);
    btns.append(vb);
  }
  verdicts.append(btns);
  const pairLine = el('div', 'pairline');
  const A = state.deckA && state.deckA.track;
  const B = state.deckB && state.deckB.track;
  pairLine.textContent = A && B ? `${label(A)} vs. ${label(B)}` : 'load both decks to record a pairing verdict';
  pairLine.title = pairLine.textContent;
  verdicts.append(pairLine);
  host.append(verdicts);

  if (bundle.pairing) {
    const p = bundle.pairing;
    const v = el('div', 'iverdict');
    v.append(el('div', 'q', `“${p.why}”`));
    v.append(el('div', 'w', `keeper · slot ${(p.meta && p.meta.slot) || '—'} · ${p.at.slice(0, 10)}`));
    host.append(v);
  }
}

async function sendVerdict(kind, why, meta) {
  const A = state.deckA && state.deckA.track;
  const B = state.deckB && state.deckB.track;
  if (!A || !B) {
    toast('both decks need a track before a pairing can be judged', true);
    return false;
  }
  try {
    const res = await fetch('/api/verdict', {
      method: 'POST',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify({ kind, lead: label(A), bed: label(B), why: why || '', meta: meta || null }),
    }).then((r) => r.json());
    if (res.error) throw new Error(res.error);
    toast(`${kind} written to the ledger — ${res.counts.keep} keep / ${res.counts.reject} reject`);
    const fresh = await fetch('/api/bundle').then((r) => r.json());
    bundle.taste = fresh.taste;
    bundle.pairing = fresh.pairing;
    for (const track of fresh.library.tracks) {
      const mine = bundle.library.tracks.find((x) => x.id === track.id);
      if (mine) mine.history = track.history;
    }
    renderInfo();
    return true;
  } catch (err) {
    toast(`not recorded — ${err.message}`, true);
    return false;
  }
}

/* --------------------------------------------------------------------- dock */

function renderDock() {
  const t = state.sel;
  const btn = $('#play');
  btn.disabled = !(t && t.media);
  $('#npTitle').textContent = t ? t.title : '—';
  $('#npTitle').title = t ? t.title : 'nothing loaded';
  const sub = t ? `${t.artist || '—'} · ${f1(t.bpm)} BPM · ${t.camelot || '—'}` : '—';
  $('#npArtist').textContent = sub;
  $('#npArtist').title = sub;
  if (t && t.media && audio.dataset.id !== t.id) {
    const wasPlaying = !audio.paused;
    audio.dataset.id = t.id;
    audio.src = `/api/audio/${t.id}`;
    audio.load();
    $('#scrubfill').style.width = '0%';
    $('#clock').textContent = '0:00.0';
    const ph = $('#playhead');  // the playhead is the crate browser's; the other two have none
    if (ph) ph.classList.remove('live');
    if (wasPlaying) audio.play().catch(() => {});
  }
  // The meter reads the transport, not the catalogue. The old body drew a bar from the track's
  // measured LUFS, which is a different quantity entirely — it showed −11.8 dB of level while
  // the deck said NO SIGNAL and the clock said 0:00.0. A meter that shows level for silence is
  // a lie, so silence draws an empty meter and the readout says so.
  // The A/B minis in the dock are shell, not studio: the decks are chrome state, and every page
  // shows the dock. When the studio drew them, the other two pages showed two dashes forever.
  const leadT = state.deckA && state.deckA.track;
  const bedT = state.deckB && state.deckB.track;
  const titleA = leadT ? leadT.title : '—';
  const titleB = bedT ? bedT.title : '—';
  $('#miniA').replaceChildren(el('span', 'lbl', 'A'), el('b', null, titleA));
  $('#miniB').replaceChildren(el('b', null, titleB), el('span', 'lbl', 'B'));
  $('#miniA').title = leadT ? titleA : 'deck A is empty';
  $('#miniB').title = bedT ? titleB : 'deck B is empty';
  paintMeter(audio.paused ? null : meterLast);
}

/* ------------------------------------------------------------------- canvas */

function drawWave(canvas, doc, color) {
  const dpr = window.devicePixelRatio || 1;
  const w = canvas.clientWidth || 400;
  const h = canvas.clientHeight || 120;
  canvas.width = Math.round(w * dpr);
  canvas.height = Math.round(h * dpr);
  const ctx = canvas.getContext('2d');
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, w, h);

  const data = doc && doc.peaks;
  const dur = (doc && doc.duration) || 0;
  const grid = doc && doc.grid;

  // Bar and beat lines first, so the waveform sits on top of its own grid.
  if (grid && dur) {
    const bar = grid.bar_s;
    const beat = bar / 4;
    for (let s = grid.phase_s; s <= dur; s += beat) {
      const x = Math.round((s / dur) * w) + 0.5;
      const isBar = Math.abs((s - grid.phase_s) % bar) < beat / 2;
      ctx.strokeStyle = isBar ? 'rgba(233,161,59,0.22)' : 'rgba(233,161,59,0.07)';
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.moveTo(x, 0);
      ctx.lineTo(x, h);
      ctx.stroke();
    }
  }

  ctx.strokeStyle = '#1a2426';
  ctx.beginPath();
  ctx.moveTo(0, h / 2 + 0.5);
  ctx.lineTo(w, h / 2 + 0.5);
  ctx.stroke();

  if (!data) {
    ctx.fillStyle = '#9dacb0';
    ctx.font = '9px ui-monospace, monospace';
    ctx.fillText(doc ? 'NO PEAKS' : 'NO SIGNAL', 8, h / 2 - 6);
    return;
  }
  ctx.fillStyle = color;
  const n = data.length;
  const bw = w / n;
  for (let i = 0; i < n; i += 1) {
    const bh = Math.max(1, data[i] * (h - 6));
    ctx.fillRect(i * bw, h / 2 - bh / 2, Math.max(0.8, bw - 0.4), bh);
  }
}

// Peaks are fetched at most once per track, and the second caller must get the *pending* job
// rather than the null placeholder. Storing the promise is what makes that true: with only the
// null sentinel in the cache, a concurrent caller saw `peaks.has(id)` and got handed `null` back
// as if it were a result, then threw on `.then` and killed whatever called it. That is how the
// deck preview sat on NO SIGNAL forever: renderMix() warmed the cache for the same track the boot
// path was about to ask for, so boot's `.then` ran against null and the whole re-render died.
const peakJobs = new Map(); // id -> Promise<doc|null>

function loadPeaks(id) {
  if (!id) return Promise.resolve(null);
  if (peakJobs.has(id)) return peakJobs.get(id);
  const job = fetch(`/api/peaks/${id}`)
    .then((r) => (r.ok ? r.json() : null))
    .catch(() => null)
    .then((doc) => {
      peaks.set(id, doc);
      return doc;
    });
  peakJobs.set(id, job);
  return job;
}

/* ---------------------------------------------------------------------- meter */

// A real output meter. The <audio> element is routed through an AnalyserNode exactly once, from
// the play handler — browsers will not start an AudioContext without a gesture, and one created
// too early can leave the transport silent until it resumes. Until it exists, and whenever the
// transport is paused, the meter is empty and the readout is a dash: a wrong number is worse
// than no number, which is the whole reason this replaced the static LUFS bar.
let meterAnalyser = null;
let meterBuf = null;
let meterCtx = null;
let meterLast = null;

function ensureMeter() {
  if (meterAnalyser) return meterAnalyser;
  const Ctx = window.AudioContext || window.webkitAudioContext;
  if (!Ctx) return null;
  try {
    meterCtx = new Ctx();
    const src = meterCtx.createMediaElementSource(audio);
    meterAnalyser = meterCtx.createAnalyser();
    meterAnalyser.fftSize = 1024;
    meterBuf = new Float32Array(meterAnalyser.fftSize);
    src.connect(meterAnalyser);
    meterAnalyser.connect(meterCtx.destination);
  } catch (err) {
    meterAnalyser = null; // the page still plays; it just has no meter
  }
  return meterAnalyser;
}

function meterLevel() {
  const a = ensureMeter();
  if (!a || !meterBuf) return null;
  if (meterCtx.state === 'suspended') meterCtx.resume().catch(() => {});
  a.getFloatTimeDomainData(meterBuf);
  let peak = 0;
  for (let i = 0; i < meterBuf.length; i += 1) {
    const v = Math.abs(meterBuf[i]);
    if (v > peak) peak = v;
  }
  return peak > 0 ? 20 * Math.log10(peak) : -Infinity;
}

function paintMeter(dbfs) {
  const bars = $('#meterBars');
  const val = $('#meterVal');
  if (!bars || !val) return;
  const live = dbfs !== null && dbfs !== undefined && isFinite(dbfs);
  bars.replaceChildren();
  // −48 dBFS is the bottom of the scale; the last two segments are the top 6 dB.
  const level = live ? Math.min(1, Math.max(0, (dbfs + 48) / 48)) : 0;
  for (let i = 0; i < 14; i += 1) {
    const b = el('b');
    if (i / 14 < level) b.classList.add('on');
    if (i / 14 < level && i > 11) b.classList.add('hot');
    bars.append(b);
  }
  val.textContent = live ? dbfs.toFixed(1) : '—';
  val.title = live ? `${dbfs.toFixed(1)} dBFS peak at the output` : 'nothing playing';
}

/* ------------------------------------------------------------------ transport */

function placePlayhead() {
  const head = $('#playhead');
  if (!head) return;  // only the crate browser draws a scope, so only it has a playhead
  const t = state.sel;
  const doc = t ? peaks.get(t.id) : null;
  const dur = (doc && doc.duration) || audio.duration || 0;
  const live = !!(t && audio.dataset.id === t.id && dur);
  head.classList.toggle('live', live);
  if (!live) {
    head.style.left = '0%';
    return;
  }
  head.style.left = `${Math.min(100, (audio.currentTime / dur) * 100)}%`;
}

function tick() {
  const dur = audio.duration || 0;
  const pct = dur ? (audio.currentTime / dur) * 100 : 0;
  $('#scrubfill').style.width = `${pct}%`;
  $('#clock').textContent = clock(audio.currentTime);
  placePlayhead();
  // One tick always lands after `pause` (the loop only stops once it sees paused), and the
  // analyser still holds the last buffer, so a paused transport must paint silence explicitly.
  meterLast = audio.paused ? null : meterLevel();
  paintMeter(meterLast);
  if (!audio.paused) requestAnimationFrame(tick);
}

function seekFraction(f) {
  const t = state.sel;
  const doc = t ? peaks.get(t.id) : null;
  const dur = audio.duration || (doc && doc.duration) || 0;
  if (!dur || !t || audio.dataset.id !== t.id) return;
  audio.currentTime = Math.max(0, Math.min(dur - 0.05, f * dur));
  tick();
}


/* ------------------------------------------------------------------- boot

   One page, one app. The shell is identical on all three, so it is built here and the page hands
   in the one thing that differs: its own centre panel's render. */
async function bootChrome(cfg) {
  APP = cfg.app;
  appRender = cfg.render;
  bundle = await fetch('/api/bundle').then((r) => r.json());
  state.sel = bundle.library.tracks[0] || null;
  // Boot with something that can actually be heard. The ledger's last keeper is offered as a
  // recall button instead of being loaded by default: its sources are gone, and a Mix view that
  // opens on two dead decks reads as broken when it is being honest.
  state.deckB = state.sel ? { source: 'library', track: state.sel } : null;

  // A deck hand-off from another app arrives as ?deck=a&id=..., so the button that sent it keeps
  // working after the navigation instead of being a control that only works on its own page.
  const q = new URLSearchParams(location.search);
  const side = (q.get('deck') || '').toUpperCase();
  const id = q.get('id');
  if ((side === 'A' || side === 'B') && id) {
    const t = bundle.library.tracks.find((x) => x.id === id);
    if (t) state[side === 'A' ? 'deckA' : 'deckB'] = { source: 'library', track: t };
  }

  const sr = $('#stripRight');
  for (const [k, v] of [
    ['tracks', bundle.library.count],
    ['keepers', bundle.taste.counts.keep],
    ['rejects', bundle.taste.counts.reject],
    ['flavors', bundle.flavors.length],
  ]) {
    const s = el('span');
    s.append(el('b', null, String(v)), document.createTextNode(` ${k}`));
    sr.append(s);
  }
  renderChips();
  renderBrowser();
  renderInfo();
  renderDock();
  cfg.render();
  if (cfg.afterBoot) cfg.afterBoot();
  if (state.sel) {
    loadPeaks(state.sel.id).then(() => {
      appRender();
      renderInfo();
    });
  }
}

$('#tabs').addEventListener('click', (e) => {
  const b = e.target.closest('button[data-go]');
  if (b) openApp(b.dataset.go);
});

$('#q').oninput = (e) => {
  state.q = e.target.value;
  renderBrowser();
};

/* Only what this page actually has: the scope and its play button belong to the crate browser,
   and the dock belongs to all three, so a shell that bound them unconditionally would throw on
   two pages out of three and take the rest of the boot with it. */
function bind(sel, fn) {
  const n = $(sel);
  if (n) n.onclick = fn;
}

const toggle = () => {
  if (!audio.src) return;
  if (audio.paused) audio.play().catch(() => {});
  else audio.pause();
};
const seek = (ev) => {
  const box = ev.currentTarget.getBoundingClientRect();
  seekFraction((ev.clientX - box.left) / box.width);
};

bind('#pvPlay', toggle);
bind('#play', toggle);
bind('#scrub', seek);
bind('#scopewrap', seek);

audio.addEventListener('timeupdate', () => {
  const dur = audio.duration || 0;
  $('#scrubfill').style.width = `${dur ? (audio.currentTime / dur) * 100 : 0}%`;
  $('#clock').textContent = clock(audio.currentTime);
  placePlayhead();
});
audio.addEventListener('play', () => {
  $('#play').classList.add('on');
  const pv = $('#pvPlay');
  if (pv) pv.textContent = 'Pause';
  requestAnimationFrame(tick);
});
audio.addEventListener('pause', () => {
  $('#play').classList.remove('on');
  const pv = $('#pvPlay');
  if (pv) pv.textContent = 'Play';
  placePlayhead();
  meterLast = null;
  paintMeter(null);
});
audio.addEventListener('ended', () => {
  $('#play').classList.remove('on');
  const pv = $('#pvPlay');
  if (pv) pv.textContent = 'Play';
});
audio.addEventListener('error', () => {
  if (audio.dataset.id) toast('that preview would not play', true);
});

let resizeTimer = null;
window.addEventListener('resize', () => {
  clearTimeout(resizeTimer);
  resizeTimer = setTimeout(() => {
    appRender();
    placePlayhead();
  }, 120);
});

window.addEventListener('unhandledrejection', (e) => {
  const bar = document.querySelector('#pvHint');
  if (bar) bar.textContent = `boot failed: ${e.reason && e.reason.message ? e.reason.message : e.reason}`;
});

export { $, $$, APP, ROUTES, appRender, audio, bootChrome, bundle, clock, drawWave, el, ensureMeter, f1, f2, f3, hpOutputLine, hpWords, hz, label, loadPeaks, meterLast, meterLevel, openApp, paintMeter, peakJobs, peaks, placePlayhead, postHeadphones, renderBrowser, renderChips, renderDock, renderHeadphones, renderInfo, seekFraction, select, sendToDeck, sendVerdict, signed, state, tick, toast };
