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

function go(view) {
  state.view = view;
  $$('.view').forEach((v) => v.classList.toggle('on', v.dataset.view === view));
  $$('#tabs button').forEach((b) => b.classList.toggle('on', b.dataset.go === view));
  // Returning to a pairing should show its takes without a re-render: the index is on disk and
  // survives a restart, which is the point of it.
  if (view === 'mix' && state.deckA && state.deckB) loadRenders();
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

function select(t) {
  state.sel = t;
  renderBrowser();
  renderInfo();
  renderBrowse();
  renderDock();
  loadPeaks(t.id).then(() => {
    renderBrowse();
    renderInfo();
  });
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
        state[side === 'A' ? 'deckA' : 'deckB'] = { source: 'library', track: t };
        if (state.view !== 'mix') go('mix');
        renderMix();
        renderInfo();
      };
      load.append(lb);
    }
    b.append(load);
    b.onclick = () => select(t);
    host.append(b);
  }
}


/* ------------------------------------------------------------------- browse */

function renderBrowse() {
  const t = state.sel;
  $('#pvTitle').textContent = t ? t.title : '—';
  $('#pvTitle').title = t ? t.title : '';
  const under = t ? [t.artist, t.album, t.genre].filter(Boolean).join(' · ') : '—';
  $('#pvArtist').textContent = under;
  $('#pvArtist').title = under;
  const read = $('#pvRead');
  read.replaceChildren();
  const cell = (labelText, value, unit, note) => {
    const d = el('div', 'rd');
    d.append(el('span', null, labelText));
    const b = el('b', null, value);
    if (note) b.title = note;
    d.append(b);
    if (unit) d.append(el('i', null, unit));
    read.append(d);
  };
  cell('Tempo', t ? f1(t.bpm) : '—', 'BPM', t && t.bpm_conf ? `confidence ${Math.round(t.bpm_conf * 100)}%` : '');
  cell('Key', t ? t.camelot || '—' : '—', t && t.key ? t.key.replace(/ [AB]$/, '') : '');
  cell('Loudness', t ? f1(t.lufs) : '—', 'LUFS');
  cell('True peak', t ? f1(t.peak) : '—', 'dBTP');
  cell('Range', t && t.lra ? f1(t.lra) : '—', 'LU');
  cell('Crest', t && t.dr ? f1(t.dr) : '—', 'dB');
  cell('Width', t ? f3(t.width) : '—', '');
  cell('Stereo', t && t.stereo ? t.stereo : '—', '');
  const doc = t ? peaks.get(t.id) : null;
  const grid = doc && doc.grid;
  $('#pvHint').textContent = !t
    ? ''
    : !doc
      ? 'no preview'
      : grid
        ? `${grid.bpm.toFixed(2)} BPM · ${grid.bar_s.toFixed(2)} s bar · grid ${grid.strength >= 1.35 ? 'found' : 'weak'}`
        : 'no tempo, so no grid';
  drawWave($('#pvWave'), doc, '#6fe3a1');
  drawRuler($('#pvRuler'), doc);
  placePlayhead();
}

function drawRuler(host, doc) {
  host.replaceChildren();
  if (!doc) return;
  const dur = doc.duration || 0;
  if (!dur) return;
  const step = dur > 240 ? 60 : dur > 90 ? 30 : 10;
  for (let s = 0; s <= dur; s += step) {
    const tick = el('span', 'rtick', clock(s).replace(/\.\d$/, ''));
    tick.style.left = `${(s / dur) * 100}%`;
    host.append(tick);
  }
}

/* ---------------------------------------------------------------------- mix */

function deckPanel(host, deck, side) {
  host.replaceChildren();
  const head = el('div', 'dh');
  head.append(el('span', 'lbl', `Deck ${side}`));
  const t = deck ? deck.track : null;
  head.append(el('b', null, deck ? (deck.source === 'ledger' ? 'from ledger' : 'from library') : 'empty'));
  if (deck) {
    const x = el('button', 'clear', '×');
    x.title = `clear deck ${side}`;
    x.onclick = () => {
      state[side === 'A' ? 'deckA' : 'deckB'] = null;
      state.ab = { a: null, b: null, prefer: null };
      renderMix();
      renderInfo();
    };
    head.append(x);
  }
  host.append(head);
  const title = el('div', 'dtitle', t ? t.title : 'empty');
  if (t) title.title = t.title;
  host.append(title);
  const artist = el('div', 'dartist', t ? t.artist || '—' : 'pick a row in the crate');
  artist.title = t ? [t.artist, t.album].filter(Boolean).join(' · ') || t.title : 'pick a row in the crate';
  host.append(artist);

  const w = el('div', 'dwave');
  const c = el('canvas');
  w.append(c);
  // The "source gone" tag belongs to a ledger record whose audio is gone, and only to that. An
  // empty deck used to wear it too, which told him a record existed when nothing was loaded.
  if (deck && deck.source === 'ledger' && !(t && t.id)) {
    w.classList.add('void');
    w.append(el('span', 'voidtag', 'source gone · ledger record only'));
  }
  host.append(w);
  if (t && t.id) {
    loadPeaks(t.id).then(() => drawWave(c, peaks.get(t.id), '#e9a13b'));
  } else {
    requestAnimationFrame(() => drawWave(c, null, '#e9a13b'));
  }

  const figs = el('div', 'dfigs');
  const fig = (k, v) => {
    const d = el('div', 'dfig');
    d.append(el('span', null, k), el('b', null, v));
    figs.append(d);
  };
  fig('Tempo', t && t.bpm ? f1(t.bpm) : '—');
  fig('Key', t && t.camelot ? t.camelot : '—');
  fig('Loudness', t && t.lufs !== null && t.lufs !== undefined ? f1(t.lufs) : '—');
  fig('Width', t && t.width !== null && t.width !== undefined ? f3(t.width) : '—');
  host.append(figs);

  // Every deck plays. Before this, the only transport was the dock, which played whatever row
  // was selected in the crate — so "hear deck A" meant selecting A's row and hoping. One clock
  // still: the deck button hands its track to the dock's <audio> element and starts it.
  const ctl = el('div', 'deckctl');
  const play = el('button', 'act deckplay', t && t.id ? '▶ hear' : '—');
  play.disabled = !(t && t.id);
  play.title = t && t.id ? `play ${t.title} through the console` : 'this deck has no audio';
  play.onclick = () => {
    if (!t || !t.id) return;
    state.sel = bundle.library.tracks.find((x) => x.id === t.id) || state.sel;
    renderDock();
    if (audio.dataset.id === t.id) {
      if (audio.paused) audio.play().catch(() => {});
      else audio.pause();
    } else {
      audio.dataset.id = t.id;
      audio.src = `/api/audio/${t.id}`;
      audio.load();
      audio.play().catch(() => {});
    }
    renderBrowse();
    renderInfo();
  };
  ctl.append(play);
  if (!t) {
    const hint = el('span', 'hint', 'A / B on any crate row');
    ctl.append(hint);
  }
  host.append(ctl);
}

function renderMix() {
  deckPanel($('#deckA'), state.deckA, 'A');
  deckPanel($('#deckB'), state.deckB, 'B');

  // Two objects can be rendered from these decks, and they are not the same object:
  //
  //   a pairing      the lead laid over the bed, through the arranger (djset mashup build)
  //   a bed render   the bed alone, through the flavour rack (djset render)
  //
  // A flavour is a rack that colours a bed. It does not reach a pairing, and a button that
  // implied otherwise would be the exact dead knob this view is being rebuilt to remove. So the
  // strip asks which object he wants, the flavour row stays live for both but the note says
  // which one it affects, and the render call carries only what it actually applies.
  const mode = state.mode || 'pairing';
  const pick = el('div', 'modepick');
  for (const [key, label, why] of [
    ['pairing', 'Pairing', 'lead over bed, through the arranger — the flavour rack does not apply'],
    ['bed', 'Bed + flavour', 'the bed alone, through the selected flavour rack'],
  ]) {
    const b = el('button', 'mode' + (key === mode ? ' on' : ''), label);
    b.title = why;
    b.onclick = () => {
      state.mode = key;
      renderMix();
    };
    pick.append(b);
  }
  $('#progrow').replaceChildren(pick);
  for (const f of bundle.flavors) {
    const b = el('button', 'prog' + (f.name === state.flavor ? ' on' : '') + (mode === 'bed' ? '' : ' dim'));
    b.append(el('span', 'led'));
    b.append(el('span', 'nm', f.name));
    b.title = mode === 'bed' ? f.description : `${f.description}\n(colours a bed render; the pairing ignores it)`;
    b.onclick = () => {
      state.flavor = f.name;
      renderMix();
      loadFlavor(f.name);
    };
    $('#progrow').append(b);
  }
  $('#progNote').textContent =
    mode === 'pairing' ? 'pairing — no flavour' : `bed through ${state.flavor}`;

  const strip = $('#buildstrip');
  strip.replaceChildren();

  const leadT = state.deckA && state.deckA.track;
  const bedT = state.deckB && state.deckB.track;
  const leadLive = !!(leadT && leadT.id);
  const bedLive = !!(bedT && bedT.id);

  // What is about to be paired, in words, before the button that pairs it.
  const head = el('div', 'pairhead');
  const who = (t) => (t ? `${t.artist ? `${t.artist} — ` : ''}${t.title}` : 'nothing loaded');
  const l = el('div', 'pside');
  l.append(el('span', 'lbl', 'lead'), el('b', null, who(leadT)));
  const r = el('div', 'pside');
  r.append(el('span', 'lbl', 'bed'), el('b', null, who(bedT)));
  head.append(l, el('span', 'arrow', 'over'), r);
  strip.append(head);

  const facts = el('div', 'pairfacts');
  const fact = (k, v, note) => {
    const d = el('div', 'bs');
    d.append(el('span', null, k), el('b', null, v));
    if (note) d.append(el('i', null, note));
    facts.append(d);
  };
  if (mode === 'pairing') {
    // Stretch is arithmetic on the two tempos already measured, so it is known before the
    // render runs; the gate itself only the build can answer.
    const stretch =
      leadT && bedT && leadT.bpm && bedT.bpm
        ? `${(((leadT.bpm - bedT.bpm) / bedT.bpm) * 100).toFixed(1)}`
        : '—';
    fact('Stretch', stretch, '%');
    fact('Top layer', 'lead mix', 'no separator');
  } else {
    fact('Flavour', state.flavor, '');
    fact('Bed', bedLive ? f1(bedT.bpm) : '—', 'BPM');
  }
  strip.append(facts);

  const holder = el('div', 'bs buildbtn');
  const busy = mode === 'pairing'
    ? state.mashup && state.mashup.state === 'running'
    : state.render && state.render.state === 'running';
  const btn = el('button', null, busy ? (mode === 'pairing' ? 'Pairing…' : 'Rendering…') : (mode === 'pairing' ? 'Render pairing' : 'Render bed'));
  btn.disabled = busy || !bedLive || (mode === 'pairing' && !leadLive);
  btn.title =
    mode === 'pairing'
      ? 'lay the lead over the bed through djset mashup build — the same arranger the CLI runs'
      : 'render the bed through the selected flavour rack';
  btn.onclick = mode === 'pairing' ? startMashup : startRender;
  holder.append(btn);
  strip.append(holder);
  if (mode === 'pairing' && (!leadLive || !bedLive)) {
    const why = el('span', 'hint', leadLive ? 'load a bed (B)' : bedLive ? 'load a lead (A)' : 'load A and B from the crate');
    holder.append(why);
  }

  const status = el('div', 'renderstatus');
  if (mode === 'pairing') fillPairStatus(status);
  else fillBedStatus(status);
  strip.append(status);

  const titleA = leadT ? leadT.title : '—';
  const titleB = bedT ? bedT.title : '—';
  $('#miniA').replaceChildren(el('span', 'lbl', 'A'), el('b', null, titleA));
  $('#miniB').replaceChildren(el('b', null, titleB), el('span', 'lbl', 'B'));
  $('#miniA').title = leadT ? titleA : 'deck A is empty';
  $('#miniB').title = bedT ? titleB : 'deck B is empty';
}

function fillPairStatus(status) {
  const m = state.mashup;
  if (!m) {
    status.append(el('span', 'lbl', 'no pairing rendered yet'));
    return;
  }
  if (m.state === 'running') {
    // Elapsed, not a percentage. The build reports nothing until it is done, and a bar that
    // invented its own progress would be the one lie this strip must not tell.
    const t = el('span', 'lbl', `pairing — ${m.elapsed_s !== undefined ? m.elapsed_s.toFixed(0) : 0} s`);
    status.append(t, el('span', 'figs', m.stage === 'rendering' ? 'decoding, gating, mixing' : 'starting'));
    return;
  }
  if (m.state === 'failed') {
    // The build's own refusal, whole. A gate message names the measurement that failed and
    // truncating it would hide the number he needs.
    status.append(el('p', 'bad', `pairing refused — ${m.error}`));
    return;
  }
  const name = (m.out || '').split('/').pop() || 'pairing.wav';
  const listen = el('a', 'out', `▶ listen${m.duration_s ? ` · ${clock(m.duration_s)}` : ''}`);
  listen.href = m.url;
  listen.target = '_blank';
  listen.rel = 'noopener';
  const dl = el('a', 'out dl', '⤓ wav');
  dl.href = m.url;
  dl.setAttribute('download', name);
  dl.title = `save ${name}${m.bytes ? ` — ${(m.bytes / 1048576).toFixed(1)} MB on disk` : ''}`;
  status.append(listen, dl);
  const bits = [
    m.lufs !== undefined ? `${f2(m.lufs)} LUFS` : null,
    m.true_peak_db !== undefined ? `${f2(m.true_peak_db)} dBTP` : null,
    m.master_bpm ? `${f2(m.master_bpm)} BPM` : null,
    m.stretch_pct !== undefined ? `stretch ${f1(m.stretch_pct)}%` : null,
    m.bed_lock_residual_ms !== undefined ? `bed lock ${f1(m.bed_lock_residual_ms)} ms` : null,
  ].filter(Boolean);
  status.append(el('span', 'figs', bits.join(' · ')));
  const top = m.top_layer === 'full_mix'
    ? 'top layer: the lead\'s own mix — no isolated voice'
    : m.top_layer === 'isolated_vocal'
      ? 'top layer: isolated voice'
      : null;
  if (top) status.append(el('p', 'topnote', top));
  const file = el('span', 'fname', name);
  file.title = m.out || name;
  status.append(file);
  if (m.silence_gaps) status.append(el('p', 'blocked', m.silence_gaps));
  status.append(abBlock(m));
}

// A/B is the whole point of the ledger: he judges two takes against each other by ear, never one
// alone. Both takes share a clock — pressing B carries A's position into B — so the comparison is
// the same four bars twice, not two different moments of two different files.
function abBlock(current) {
  const box = el('div', 'abbox');
  const takes = (state.renders || []).filter((r) => r.url);
  if (takes.length < 2) {
    box.append(el('span', 'hint', 'A/B appears once this pairing has two renders'));
    return box;
  }
  const [b, a] = takes; // newest first from the server
  state.ab.a = a;
  state.ab.b = b;
  const row = el('div', 'abrow');
  const mk = (side, take) => {
    const d = el('div', 'abside');
    const h = el('div', 'abh');
    h.append(el('span', 'lbl', side), el('b', null, (take.at || '').slice(11, 19)));
    const aud = el('audio');
    aud.controls = true;
    aud.preload = 'none';
    aud.src = take.url;
    aud.onplay = () => {
      const other = side === 'A' ? d.nextSibling : d.previousSibling;
      if (other && other.querySelector) {
        const o = other.querySelector('audio');
        if (o && !o.paused) o.pause();
      }
      for (const sib of row.children) sib.classList.toggle('playing', sib === d);
    };
    const figs = [
      take.lufs !== undefined ? `${f2(take.lufs)} LUFS` : null,
      take.duration_s ? clock(take.duration_s) : null,
      take.top_layer === 'full_mix' ? 'lead mix' : take.top_layer === 'isolated_vocal' ? 'vocal' : null,
    ].filter(Boolean);
    d.append(h, aud, el('span', 'figs', figs.join(' · ')));
    return d;
  };
  row.append(mk('A', a), mk('B', b));
  box.append(row);
  const pref = el('div', 'abpref');
  pref.append(el('span', 'lbl', 'which one'));
  for (const [side, take] of [['A', a], ['B', b]]) {
    const p = el('button', 'act', `prefer ${side}`);
    p.title = `record that ${side} is the better take — feeds the ledger`;
    p.onclick = () => judgePair(side, a, b);
    pref.append(p);
  }
  box.append(pref);
  return box;
}

function fillBedStatus(status) {
  const r = state.render;
  if (!r) {
    status.append(el('span', 'lbl', 'no render yet'));
    return;
  }
  if (r.state === 'running') {
    status.append(el('span', 'lbl', 'rendering…'));
    return;
  }
  if (r.state === 'failed') {
    status.append(el('span', 'bad', `render failed — ${r.error}`));
    return;
  }
  // Two verbs. A single "listen" link hid the fact that the render is a file on disk that can be
  // taken away — the render is the deliverable, so it gets a download of its own.
  const name = (r.out || '').split('/').pop() || 'render.wav';
  const listen = el('a', 'out', `▶ listen · ${clock(r.seconds)}`);
  listen.href = r.url;
  listen.target = '_blank';
  listen.rel = 'noopener';
  listen.title = 'play the render in a new tab';
  const dl = el('a', 'out dl', '⤓ wav');
  dl.href = r.url;
  dl.setAttribute('download', name);
  dl.title = `save ${name}${r.bytes ? ` — ${(r.bytes / 1048576).toFixed(1)} MB on disk` : ''}`;
  const bits = [
    r.lufs_out !== null && r.lufs_out !== undefined ? `${f2(r.lufs_out)} LUFS` : '— LUFS',
    r.true_peak_out !== null && r.true_peak_out !== undefined ? `${f2(r.true_peak_out)} dBTP` : '— dBTP',
  ].join(' · ');
  const file = el('span', 'fname', name);
  file.title = r.out || name;
  status.append(listen, dl, el('span', 'figs', bits), file);
  if (r.blocked) status.append(el('p', 'blocked', r.blocked));
}

async function loadFlavor(name) {
  const host = $('#progDetail');
  host.replaceChildren(el('span', 'lbl', 'loading…'));
  try {
    const doc = await fetch(`/api/flavor/${encodeURIComponent(name)}`).then((r) => r.json());
    host.replaceChildren();
    host.append(el('p', 'fdesc', doc.description || ''));
    for (const m of doc.modules) {
      const row = el('div', 'fmod');
      row.append(el('span', 'ft', m.type));
      const parts = Object.entries(m.params).map(
        ([k, v]) => `${k} ${typeof v === 'number' ? Math.round(v * 1000) / 1000 : v}`,
      );
      row.append(el('span', 'fp', parts.join(' · ') || '—'));
      host.append(row);
    }
  } catch {
    host.replaceChildren(el('span', 'bad', 'flavor could not be read'));
  }
}

async function startRender() {
  const bed = state.deckB && state.deckB.track;
  if (!bed || !bed.id) return;
  try {
    const res = await fetch('/api/render', {
      method: 'POST',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify({
        bed_id: bed.id,
        lead_id: state.deckA && state.deckA.track ? state.deckA.track.id : null,
        flavor: state.flavor,
      }),
    }).then((r) => r.json());
    if (res.error) throw new Error(res.error);
    state.render = res;
    renderMix();
    clearInterval(state.poll);
    state.poll = setInterval(pollRender, 900);
  } catch (err) {
    toast(`render did not start — ${err.message}`, true);
  }
}

async function pollRender() {
  if (!state.render) return;
  try {
    const res = await fetch(`/api/render/status?job=${encodeURIComponent(state.render.job)}`).then((r) => r.json());
    state.render = res;
    renderMix();
    if (res.state !== 'running') {
      clearInterval(state.poll);
      state.poll = null;
      if (res.state === 'done') toast(`rendered ${clock(res.seconds)} · ${f2(res.lufs_out)} LUFS`);
      if (res.state === 'failed') toast(`render failed — ${res.error}`, true);
    }
  } catch {
    clearInterval(state.poll);
    state.poll = null;
  }
}

/* ------------------------------------------------------------------- pairing */

async function startMashup() {
  const lead = state.deckA && state.deckA.track;
  const bed = state.deckB && state.deckB.track;
  if (!lead || !lead.id || !bed || !bed.id) return;
  state.mashup = { state: 'running', stage: 'starting', elapsed_s: 0 };
  state.ab = { a: null, b: null, prefer: null };
  renderMix();
  try {
    const res = await fetch('/api/mashup', {
      method: 'POST',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify({
        lead_id: lead.id,
        bed_id: bed.id,
        // The pairing build applies no flavour rack; sending a name would let the index claim
        // a flavour coloured a file it never touched.
        lead_in_full: true,
      }),
    }).then((r) => r.json());
    if (res.error) throw new Error(res.error);
    state.mashup = res;
    renderMix();
    clearInterval(state.mpoll);
    state.mpoll = setInterval(pollMashup, 700);
  } catch (err) {
    state.mashup = { state: 'failed', error: err.message };
    renderMix();
    toast(`pairing did not start — ${err.message}`, true);
  }
}

async function pollMashup() {
  if (!state.mashup || !state.mashup.job) return;
  try {
    const res = await fetch(`/api/mashup/status?job=${encodeURIComponent(state.mashup.job)}`).then((r) => r.json());
    state.mashup = res;
    renderMix();
    if (res.state !== 'running') {
      clearInterval(state.mpoll);
      state.mpoll = null;
      if (res.state === 'done') {
        // The file is on disk before this fires: the job only reports done after the build
        // exited zero and the WAV's size was read.
        toast(`paired · ${f2(res.lufs)} LUFS · ${f1(res.bed_lock_residual_ms)} ms bed lock`);
        await loadRenders();
      } else if (res.state === 'failed') {
        toast('the pairing was refused', true);
      }
    }
  } catch {
    clearInterval(state.mpoll);
    state.mpoll = null;
  }
}

async function loadRenders() {
  const lead = state.deckA && state.deckA.track;
  const bed = state.deckB && state.deckB.track;
  if (!lead || !bed) {
    state.renders = [];
    return;
  }
  try {
    const q = new URLSearchParams({ lead: lead.id, bed: bed.id });
    const res = await fetch(`/api/mashup/renders?${q}`).then((r) => r.json());
    state.renders = res.renders || [];
  } catch {
    state.renders = [];
  }
  renderMix();
}

// A verdict on a pair is a verdict about the pairing, not about one file: the ledger row carries
// both takes so the same judgement can be read later without the audio.
async function judgePair(side, a, b) {
  const lead = state.deckA && state.deckA.track;
  const bed = state.deckB && state.deckB.track;
  if (!lead || !bed) return;
  const winner = side === 'A' ? a : b;
  const loser = side === 'A' ? b : a;
  const kind = 'keep';
  const why = `${side} preferred: ${(winner.at || '').slice(0, 16)} over ${(loser.at || '').slice(0, 16)}`;
  const ok = await sendVerdict(kind, why, {
    judged: 'pairing',
    a: { at: a.at, out: a.out, lufs: a.lufs, stretch_pct: a.stretch_pct, top_layer: a.top_layer },
    b: { at: b.at, out: b.out, lufs: b.lufs, stretch_pct: b.stretch_pct, top_layer: b.top_layer },
    preferred: side,
  });
  if (ok) toast(`recorded — ${side} preferred`);
}

/* ---------------------------------------------------------------------- set */

/* Every dead entry, in words, with the reason it cannot play. A set that silently loses its
   tracks is worse than one that admits them: this list is the admission, and it stays on the
   page as long as the audio is gone. A repoint is offered only where a preview of the same work
   exists in the pool, and it happens on a click, never on its own. */
function renderSetDead(s) {
  const table = $('#settable');
  let panel = $('#setDead');
  if (!panel) {
    panel = el('div', 'setdead');
    panel.id = 'setDead';
    table.parentElement.insertBefore(panel, table);
  }
  panel.replaceChildren();
  const dead = s.tracks.filter((t) => !t.audio);
  if (!dead.length) {
    panel.hidden = true;
    return;
  }
  panel.hidden = false;
  const withPreview = dead.filter((t) => t.play && t.play.preview);
  panel.append(
    el('div', 'sdhead',
      `${dead.length} of ${s.tracks.length} entries cannot play. ` +
      (withPreview.length
        ? `${withPreview.length} ${withPreview.length === 1 ? 'has' : 'have'} a preview of the same work in the pool.`
        : 'None of them has a preview of the same work in the pool.'))
  );
  for (const t of dead) {
    const row = el('div', 'sdrow');
    row.append(el('span', 'no', String(t.index).padStart(2, '0')));
    row.append(el('span', 'sdwhat', `${t.artist || '—'} — ${t.title}`));
    row.append(el('span', 'sdwhy', t.play.reason));
    const pv = t.play.preview;
    if (pv) {
      const go = el('button', 'sdgo', 'use preview');
      go.title = `point this entry at ${pv.path} (matched on ${pv.how}` +
        (pv.same_work_but ? `; the preview is not the same mix — it is the ${pv.same_work_but}` : '') + ')';
      go.onclick = (ev) => {
        ev.stopPropagation();
        repointSet(t.index - 1, pv.path);
      };
      row.append(go);
      row.append(el('span', 'sdmatch',
        `${pv.artist || '—'} — ${pv.title} (${pv.how}` +
        (pv.same_work_but ? `, different mix: ${pv.same_work_but}` : '') + ')'));
    } else {
      row.append(el('span', 'sdmatch', 'no preview of this work in the pool'));
    }
    panel.append(row);
  }
}

async function repointSet(index, path) {
  const s = bundle.session;
  try {
    const res = await fetch('/api/set/repoint', {
      method: 'POST',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify({ project_id: s.project_id, index, path }),
    }).then((r) => r.json());
    if (res.error) throw new Error(res.error);
    bundle.session = res.session;
    renderSet();
    toast('repointed to the preview');
  } catch (err) {
    toast(err.message);
  }
}

function renderSet() {
  const s = bundle.session;
  $('#setName').textContent = s.name;
  // Two lengths, both true: what the set would run if every entry played, and what it can
  // actually play now. One number here would be a lie in whichever direction it rounded.
  const mmss = (x) => `${Math.floor(x / 60)}:${String(Math.round(x % 60)).padStart(2, '0')}`;
  $('#setMeta').textContent =
    `${s.tracks.length} tracks (${s.playable_tracks} playable) · master ${f2(s.master_tempo)} BPM · ` +
    `${s.transition_bars}-bar transitions · ${mmss(s.total_seconds)} as written, ${mmss(s.playable_seconds)} playable`;
  const tempo = $('#setTempo');
  if (document.activeElement !== tempo) tempo.value = s.master_tempo !== null ? s.master_tempo : '';
  renderExportBar(s);

  const env = $('#env');
  env.replaceChildren();
  const top = Math.max(...s.tracks.map((t) => t.energy || 0));
  for (const t of s.tracks) {
    const b = el('b');
    b.style.height = `${Math.max(2, ((t.energy || 0) / top) * 40)}px`;
    if ((t.energy || 0) > 0.75) b.classList.add('hot');
    env.append(b);
  }
  const tl = $('#timeline');
  tl.replaceChildren();
  for (const t of s.tracks) {
    const b = el('div', 'blk' + (t.audio ? '' : ' gone'));
    b.style.height = `${34 + (t.energy || 0) * 8}px`;
    b.append(el('span', null, String(t.index)));
    b.title = `${t.title} — ${t.artist || ''}`;
    tl.append(b);
  }
  renderSetDead(s);
  const table = $('#settable');
  table.replaceChildren();
  const byFrom = new Map((s.transitions || []).map((tr) => [tr.from_index, tr]));
  for (const t of s.tracks) {
    const b = el('div', 'strow' + (t.audio ? '' : ' gone'));
    b.append(el('span', 'no', (t.audio ? '' : '⚠ ') + String(t.index).padStart(2, '0')));
    const art = el('span', 'a', t.artist || '—');
    art.title = t.artist || 'unknown artist';
    const tit = el('span', 't', t.title);
    tit.title = `${t.artist || '—'} — ${t.title}`;
    b.append(art, tit);
    b.append(el('span', 'n', f1(t.bpm)));
    b.append(el('span', 'n', t.camelot || '—'));
    const e = el('span', 'e');
    const i = el('i');
    i.style.width = `${Math.round((t.energy || 0) * 100)}%`;
    e.append(i);
    b.append(e);

    const tr = byFrom.get(t.index - 1);
    const j = el('span', 'j');
    if (tr) {
      const len = el('input', 'jlen');
      len.type = 'number';
      len.step = '0.5';
      len.min = '0.5';
      len.max = '64';
      len.value = tr.length_bars;
      len.title = 'transition length in bars — written to the project store';
      len.onchange = () => saveJunction(t.index - 1, { length_bars: Number(len.value) });
      const kind = el('select', 'jkind');
      for (const k of ['cut', 'crossfade', 'beat_blend', 'filter', 'echo_out']) {
        const o = el('option', null, k);
        o.value = k;
        if (k === tr.kind) o.selected = true;
        kind.append(o);
      }
      kind.title = 'transition kind — written to the project store';
      kind.onchange = () => saveJunction(t.index - 1, { kind: kind.value });
      j.append(len, kind);
    } else {
      j.append(el('span', 'lbl', '—'));
    }
    b.append(j);

    // Order is the set. Until these existed the sequence was read-only, which made the whole
    // view a report rather than an instrument — a set you cannot reorder is not a set you can
    // build. Each press writes the new order and re-derives every start beat from it.
    b.title = t.audio ? '' : t.play.reason;
    const ctl = el('span', 'sctl');
    const up = el('button', 'mv', '↑');
    up.title = `move ${t.title} earlier`;
    up.disabled = t.index <= 1;
    up.onclick = (ev) => {
      ev.stopPropagation();
      editSet('move_up', t.index - 1);
    };
    const down = el('button', 'mv', '↓');
    down.title = `move ${t.title} later`;
    down.disabled = t.index >= s.tracks.length;
    down.onclick = (ev) => {
      ev.stopPropagation();
      editSet('move_down', t.index - 1);
    };
    const rm = el('button', 'mv rm', '×');
    rm.title = `take ${t.title} out of the set`;
    rm.disabled = s.tracks.length <= 2;
    rm.onclick = (ev) => {
      ev.stopPropagation();
      editSet('remove', t.index - 1);
    };
    ctl.append(up, down, rm);
    b.append(ctl);
    b.onclick = (ev) => {
      if (ev.target.closest('input,select')) return;
      const lib = bundle.library.tracks.find((x) => x.title === t.title);
      if (lib) {
        select(lib);
        go('browse');
      } else {
        toast('that title is not in the library by name', true);
      }
    };
    table.append(b);
  }
}

async function editSet(op, index) {
  const s = bundle.session;
  try {
    const res = await fetch('/api/set/edit', {
      method: 'POST',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify({ project_id: s.project_id, op, index }),
    }).then((r) => r.json());
    if (res.error) throw new Error(res.error);
    bundle.session = res.session;
    renderSet();
    toast(`${op.replace('_', ' ')} — ${res.session.tracks.length} tracks`);
  } catch (err) {
    toast(`not saved — ${err.message}`, true);
  }
}

function renderExportBar(s) {
  let bar = document.getElementById('setexp');
  if (!bar) {
    bar = el('div', 'setexp');
    bar.id = 'setexp';
    const host = document.querySelector('.setbar');
    if (host) host.append(bar);
  }
  bar.replaceChildren();
  const live = s.tracks.filter((t) => t.audio).length;
  const e = state.export;
  const btn = el('button', 'act', e && e.state === 'running' ? 'Exporting…' : 'Export set');
  btn.disabled = !!(e && e.state === 'running') || live === 0;
  // The button is not merely disabled when nothing can render: it says which fact blocks it, so
  // a grey control still answers the question "why can't I".
  btn.title = live
    ? 'render the whole set and write the files djset exports (wav24 + mp3, cue, chapters)'
    : 'no track in this set still has audio on disk, so there is nothing to render';
  btn.onclick = startExport;
  bar.append(btn);
  if (e && e.state === 'running') {
    bar.append(el('span', 'lbl', `rendering — ${(e.elapsed_s || 0).toFixed(0)} s`));
  } else if (e && e.state === 'failed') {
    bar.append(el('span', 'bad', `export failed — ${e.error}`));
  } else if (e && e.state === 'done') {
    for (const f of e.files || []) {
      const a = el('a', 'out', `⤓ ${f.name}`);
      a.href = `/api/export/file?job=${encodeURIComponent(e.job)}&name=${encodeURIComponent(f.name)}`;
      a.setAttribute('download', f.name);
      a.title = `${f.format} · ${(f.size_bytes / 1048576).toFixed(1)} MB`;
      bar.append(a);
    }
    if (e.out) bar.append(el('span', 'fname', e.out));
  } else {
    bar.append(el('span', 'hint', live ? `${live}/${s.tracks.length} tracks have audio` : 'every track in this set has lost its audio'));
  }
}

async function startExport() {
  const s = bundle.session;
  state.export = { state: 'running', elapsed_s: 0 };
  renderSet();
  try {
    const res = await fetch('/api/export', {
      method: 'POST',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify({ project_id: s.project_id }),
    }).then((r) => r.json());
    if (res.error) throw new Error(res.error);
    state.export = res;
    clearInterval(state.epoll);
    state.epoll = setInterval(pollExport, 900);
  } catch (err) {
    state.export = { state: 'failed', error: err.message };
    renderSet();
  }
}

async function pollExport() {
  if (!state.export || !state.export.job) return;
  try {
    const res = await fetch(`/api/export/status?job=${encodeURIComponent(state.export.job)}`).then((r) => r.json());
    state.export = res;
    renderSet();
    if (res.state !== 'running') {
      clearInterval(state.epoll);
      state.epoll = null;
      toast(res.state === 'done' ? `exported ${(res.files || []).length} files` : `export failed — ${res.error}`, res.state !== 'done');
    }
  } catch {
    clearInterval(state.epoll);
    state.epoll = null;
  }
}

async function saveJunction(fromIndex, patch) {
  const s = bundle.session;
  try {
    const res = await fetch('/api/session', {
      method: 'POST',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify({ project_id: s.project_id, op: 'transition', from_index: fromIndex, ...patch }),
    }).then((r) => r.json());
    if (res.error) throw new Error(res.error);
    bundle.session = res.session;
    renderSet();
    toast(`junction ${fromIndex} saved`);
  } catch (err) {
    toast(`not saved — ${err.message}`, true);
  }
}

$('#setTempoSave').onclick = async () => {
  const s = bundle.session;
  const value = Number($('#setTempo').value);
  try {
    const res = await fetch('/api/session', {
      method: 'POST',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify({ project_id: s.project_id, op: 'tempo', master_tempo: value }),
    }).then((r) => r.json());
    if (res.error) throw new Error(res.error);
    bundle.session = res.session;
    renderSet();
    toast(`master tempo ${f2(res.session.master_tempo)} BPM saved`);
  } catch (err) {
    toast(`not saved — ${err.message}`, true);
  }
};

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
  a.onclick = () => {
    state.deckA = { source: 'library', track: t };
    renderMix();
    renderInfo();
    go('mix');
  };
  b.onclick = () => {
    state.deckB = { source: 'library', track: t };
    renderMix();
    renderInfo();
    go('mix');
  };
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
    $('#playhead').classList.remove('live');
    if (wasPlaying) audio.play().catch(() => {});
  }
  // The meter reads the transport, not the catalogue. The old body drew a bar from the track's
  // measured LUFS, which is a different quantity entirely — it showed −11.8 dB of level while
  // the deck said NO SIGNAL and the clock said 0:00.0. A meter that shows level for silence is
  // a lie, so silence draws an empty meter and the readout says so.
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

/* ------------------------------------------------------------------- chrome */

$('#tabs').addEventListener('click', (e) => {
  const b = e.target.closest('button[data-go]');
  if (b) go(b.dataset.go);
});

$('#q').oninput = (e) => {
  state.q = e.target.value;
  renderBrowser();
};

$('#pvPlay').onclick = () => {
  if (!audio.src) return;
  if (audio.paused) audio.play().catch(() => {});
  else audio.pause();
};
$('#play').onclick = () => {
  if (!audio.src) return;
  if (audio.paused) audio.play().catch(() => {});
  else audio.pause();
};
$('#scrub').onclick = (ev) => {
  const box = ev.currentTarget.getBoundingClientRect();
  seekFraction((ev.clientX - box.left) / box.width);
};
$('#scopewrap').onclick = (ev) => {
  const box = ev.currentTarget.getBoundingClientRect();
  seekFraction((ev.clientX - box.left) / box.width);
};

audio.addEventListener('timeupdate', () => {
  const dur = audio.duration || 0;
  $('#scrubfill').style.width = `${dur ? (audio.currentTime / dur) * 100 : 0}%`;
  $('#clock').textContent = clock(audio.currentTime);
  placePlayhead();
});
audio.addEventListener('play', () => {
  $('#play').classList.add('on');
  $('#pvPlay').textContent = 'Pause';
  requestAnimationFrame(tick);
});
audio.addEventListener('pause', () => {
  $('#play').classList.remove('on');
  $('#pvPlay').textContent = 'Play';
  placePlayhead();
  meterLast = null;
  paintMeter(null);
});
audio.addEventListener('ended', () => {
  $('#play').classList.remove('on');
  $('#pvPlay').textContent = 'Play';
});
audio.addEventListener('error', () => {
  if (audio.dataset.id) toast('that preview would not play', true);
});

let resizeTimer = null;
window.addEventListener('resize', () => {
  clearTimeout(resizeTimer);
  resizeTimer = setTimeout(() => {
    renderBrowse();
    renderMix();
    placePlayhead();
  }, 120);
});

(async function boot() {
  bundle = await fetch('/api/bundle').then((r) => r.json());
  state.sel = bundle.library.tracks[0] || null;
  // Boot with something that can actually be heard. The ledger's last keeper is offered as a
  // recall button instead of being loaded by default: its sources are gone, and a Mix view that
  // opens on two dead decks reads as broken when it is being honest.
  state.deckB = state.sel ? { source: 'library', track: state.sel } : null;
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
  renderMix();
  renderSet();
  loadFlavor(state.flavor);
  if (state.sel) {
    renderInfo();
    renderBrowse();
    renderDock();
    loadPeaks(state.sel.id).then(() => {
      renderBrowse();
      renderInfo();
    });
  }
})();
// An async boot with no catch is a silent failure: the app just stops half-built and looks
// broken rather than saying so. Surface it on the page instead of the console only.
window.addEventListener('unhandledrejection', (e) => {
  const bar = document.querySelector('#pvHint');
  if (bar) bar.textContent = `boot failed: ${e.reason && e.reason.message ? e.reason.message : e.reason}`;
});