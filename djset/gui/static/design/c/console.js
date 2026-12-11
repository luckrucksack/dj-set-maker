/* The Console — direction C behaviour. Every figure comes from /api/bundle. */

const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => [...r.querySelectorAll(s)];

const state = { q: '', genre: '', sel: null, deckA: null, deckB: null, flavor: 'tape-bed' };
let bundle = null;
const peaks = new Map();
const audio = $('#player');

const f1 = (v) => (v === null || v === undefined ? '—' : Number(v).toFixed(1));
const f2 = (v) => (v === null || v === undefined ? '—' : Number(v).toFixed(2));
const f3 = (v) => (v === null || v === undefined ? '—' : Number(v).toFixed(3));
const clock = (s) => {
  if (!isFinite(s)) return '0:00.0';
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

function go(view) {
  $$('.view').forEach((v) => v.classList.toggle('on', v.dataset.view === view));
  $$('#tabs button').forEach((b) => b.classList.toggle('on', b.dataset.go === view));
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
    const tt = el('span', 'tt');
    tt.append(el('span', 't', t.title), el('span', 'a', t.artist || '—'));
    b.append(tt, el('span', 'n', f1(t.bpm)), el('span', 'k', t.camelot || '—'));
    b.onclick = () => select(t);
    host.append(b);
  }
}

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

/* ------------------------------------------------------------------- browse */

function renderBrowse() {
  const t = state.sel;
  $('#pvTitle').textContent = t ? t.title : '—';
  $('#pvArtist').textContent = t ? [t.artist, t.album, t.genre].filter(Boolean).join(' · ') : '—';
  const read = $('#pvRead');
  read.replaceChildren();
  const cell = (label, value, unit) => {
    const d = el('div', 'rd');
    d.append(el('span', null, label));
    const b = el('b', null, value);
    d.append(b);
    if (unit) d.append(el('i', null, unit));
    read.append(d);
  };
  cell('Tempo', t ? f1(t.bpm) : '—', t && t.bpm_conf ? `${Math.round(t.bpm_conf * 100)}%` : '');
  cell('Key', t ? t.camelot || '—' : '—', t && t.key ? t.key.replace(/ [AB]$/, '') : '');
  cell('Loudness', t ? f1(t.lufs) : '—', 'LUFS');
  cell('True peak', t ? f1(t.peak) : '—', 'dBTP');
  cell('Range', t && t.lra ? f1(t.lra) : '—', 'LU');
  cell('Crest', t && t.dr ? f1(t.dr) : '—', 'dB');
  cell('Width', t ? f3(t.width) : '—', '');
  cell('Stereo', t && t.stereo ? t.stereo : '—', '');
  $('#pvHint').textContent = t ? (t.media ? 'preview ready' : 'no preview') : '';
  const c = $('#pvWave');
  requestAnimationFrame(() => draw(c, t ? peaks.get(t.id) : null, '#6fe3a1', 0.55));
}

/* ---------------------------------------------------------------------- mix */

function deckPanel(host, deck, side) {
  host.replaceChildren();
  const head = el('div', 'dh');
  head.append(el('span', 'lbl', `Deck ${side}`));
  head.append(el('b', null, deck && deck.source === 'ledger' ? 'from ledger' : 'from library'));
  host.append(head);
  const t = deck ? deck.track : null;
  host.append(el('div', 'dtitle', t ? t.title : 'empty'));
  host.append(el('div', 'dartist', t ? t.artist || '—' : 'load from the browser'));
  const w = el('div', 'dwave');
  const c = el('canvas');
  w.append(c);
  if (!t || !t.id) {
    w.classList.add('void');
    w.append(el('span', 'voidtag', 'source gone · ledger record only'));
  }
  host.append(w);
  if (t && t.id) loadPeaks(t.id).then(() => draw(c, peaks.get(t.id), '#e9a13b', 0.5));
  else requestAnimationFrame(() => draw(c, null, '#e9a13b'));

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

  if (deck && deck.source === 'ledger') {
    const sw = el('button', 'swap', `use the selected track on ${side}`);
    sw.onclick = () => {
      if (!state.sel) return;
      state[side === 'A' ? 'deckA' : 'deckB'] = { source: 'library', track: state.sel };
      renderMix();
    };
    host.append(sw);
  }
}

function renderMix() {
  deckPanel($('#deckA'), state.deckA, 'A');
  deckPanel($('#deckB'), state.deckB, 'B');

  const prog = $('#progrow');
  prog.replaceChildren();
  for (const f of bundle.flavors) {
    const b = el('button', 'prog' + (f.name === state.flavor ? ' on' : ''));
    b.append(el('span', 'led'));
    b.append(el('span', 'nm', f.name));
    b.title = f.description;
    b.onclick = () => {
      state.flavor = f.name;
      renderMix();
    };
    prog.append(b);
  }
  $('#progNote').textContent = state.flavor;

  const p = bundle.pairing;
  const meta = (p && p.meta) || {};
  const pristine =
    p &&
    state.deckA &&
    state.deckB &&
    state.deckA.source === 'ledger' &&
    state.deckB.source === 'ledger' &&
    state.deckA.track.slug === p.lead.slug &&
    state.deckB.track.slug === p.bed.slug;
  const strip = $('#buildstrip');
  strip.replaceChildren();
  const bs = (label, value, unit) => {
    const d = el('div', 'bs');
    d.append(el('span', null, label));
    const b = el('b', null, value);
    d.append(b);
    if (unit) d.append(el('i', null, unit));
    strip.append(d);
  };
  bs('Master', pristine ? f2(meta.master_bpm) : '—', 'BPM');
  bs('Bed lock', pristine ? f2(meta.bed_cents) : '—', 'cents');
  bs('Loudness', pristine ? f2(meta.lufs) : '—', 'LUFS');
  bs('Ceiling', pristine ? f2(meta.true_peak_db) : '—', 'dBTP');
  bs('Transition', pristine ? String(bundle.session.transition_bars) : '—', 'bars');
  const holder = el('div', 'bs buildbtn');
  const btn = el('button', null, pristine ? 'Re-render' : 'Build');
  holder.append(btn);
  strip.append(holder);

  $('#miniA').replaceChildren(el('span', 'lbl', 'A'), el('b', null, state.deckA ? state.deckA.track.title : '—'));
  $('#miniB').replaceChildren(el('b', null, state.deckB ? state.deckB.track.title : '—'), el('span', 'lbl', 'B'));
}

/* ---------------------------------------------------------------------- set */

function renderSet() {
  const s = bundle.session;
  $('#setName').textContent = s.name;
  $('#setMeta').textContent = `${s.tracks.length} tracks · master ${f2(s.master_tempo)} BPM · ${
    s.transition_bars
  }-bar transitions · ${Math.round(s.total_seconds / 60)}:${String(Math.round(s.total_seconds % 60)).padStart(2, '0')}`;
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
  const table = $('#settable');
  table.replaceChildren();
  for (const t of s.tracks) {
    const b = el('button', 'strow' + (t.audio ? '' : ' gone'));
    b.append(el('span', 'no', String(t.index).padStart(2, '0')));
    b.append(el('span', 'a', t.artist || '—'));
    b.append(el('span', 't', t.title));
    b.append(el('span', 'n', f1(t.bpm)));
    b.append(el('span', 'n', t.camelot || '—'));
    const e = el('span', 'e');
    const i = el('i');
    i.style.width = `${Math.round((t.energy || 0) * 100)}%`;
    e.append(i);
    b.append(e);
    b.onclick = () => {
      const lib = bundle.library.tracks.find((x) => x.title === t.title);
      if (lib) {
        select(lib);
        go('browse');
      }
    };
    table.append(b);
  }
}

/* --------------------------------------------------------------------- info */

function renderInfo() {
  const host = $('#info');
  host.replaceChildren();
  const t = state.sel;
  host.append(el('div', 'panelhead', 'Inspector'));
  if (!t) return;
  const head = el('div', 'ihead');
  head.append(el('h3', null, t.title));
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
  im('Preview', t.media ? 'on disk' : 'none');
  host.append(meta);

  if (t.camelot) {
    host.append(el('div', 'igroup', 'Compatible keys'));
    const keys = el('div', 'keys');
    const num = parseInt(t.camelot, 10);
    const letter = t.camelot.slice(-1);
    const ring = letter === 'B' ? [0, 7, 2] : [0, 7, -3];
    for (const d of ring) {
      let n = num + d;
      if (n > 12) n -= 12;
      if (n < 1) n += 12;
      keys.append(el('span', 'keychip', `${n}${letter}`));
    }
    host.append(keys);
  }

  const acts = el('div', 'iacts');
  const a = el('button', null, 'Load A');
  const b = el('button', null, 'Load B');
  a.onclick = () => {
    state.deckA = { source: 'library', track: t };
    renderMix();
    go('mix');
  };
  b.onclick = () => {
    state.deckB = { source: 'library', track: t };
    renderMix();
    go('mix');
  };
  acts.append(a, b);
  host.append(acts);

  if (bundle.pairing) {
    const p = bundle.pairing;
    const v = el('div', 'iverdict');
    v.append(el('div', 'q', `“${p.why}”`));
    v.append(el('div', 'w', `keeper · slot ${(p.meta && p.meta.slot) || '—'} · ${p.at.slice(0, 10)}`));
    host.append(v);
  }
}

/* --------------------------------------------------------------------- dock */

function renderDock() {
  const t = state.sel;
  const btn = $('#play');
  btn.disabled = !(t && t.media);
  $('#npTitle').textContent = t ? t.title : '—';
  $('#npArtist').textContent = t ? `${t.artist || '—'} · ${f1(t.bpm)} BPM · ${t.camelot || '—'}` : '—';
  if (t && t.media && audio.dataset.id !== t.id) {
    audio.dataset.id = t.id;
    audio.src = t.media;
    audio.load();
    $('#scrubfill').style.width = '0%';
    $('#clock').textContent = '0:00.0';
  }
  const bars = $('#meterBars');
  bars.replaceChildren();
  const level = t && t.lufs !== null && t.lufs !== undefined ? Math.min(1, Math.max(0.12, (t.lufs + 30) / 24)) : 0.12;
  for (let i = 0; i < 14; i += 1) {
    const b = el('b');
    if (i / 14 < level) b.classList.add('on');
    if (i / 14 < level && i > 11) b.classList.add('hot');
    bars.append(b);
  }
  $('#meterVal').textContent = t && t.lufs !== null ? `${f1(t.lufs)}` : '—';
}

/* ------------------------------------------------------------------- canvas */

function draw(canvas, data, color, alpha = 0.7) {
  const dpr = window.devicePixelRatio || 1;
  const w = canvas.clientWidth || 400;
  const h = canvas.clientHeight || 120;
  canvas.width = Math.round(w * dpr);
  canvas.height = Math.round(h * dpr);
  const ctx = canvas.getContext('2d');
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, w, h);
  ctx.strokeStyle = '#1a2426';
  ctx.beginPath();
  ctx.moveTo(0, h / 2 + 0.5);
  ctx.lineTo(w, h / 2 + 0.5);
  ctx.stroke();
  if (!data) {
    ctx.fillStyle = '#3f4a4d';
    ctx.font = '9px ui-monospace, monospace';
    ctx.fillText('NO SIGNAL', 8, h / 2 - 6);
    return;
  }
  ctx.globalAlpha = alpha;
  ctx.fillStyle = color;
  const n = data.length;
  const bw = w / n;
  for (let i = 0; i < n; i += 1) {
    const bh = Math.max(1, data[i] * (h - 6));
    ctx.fillRect(i * bw, h / 2 - bh / 2, Math.max(0.8, bw - 0.4), bh);
  }
  ctx.globalAlpha = 1;
}

async function loadPeaks(id) {
  if (!id || peaks.has(id)) return peaks.get(id);
  peaks.set(id, null);
  try {
    const doc = await fetch(`/api/peaks/${id}`).then((r) => (r.ok ? r.json() : null));
    peaks.set(id, doc ? doc.peaks : null);
  } catch {
    peaks.set(id, null);
  }
  return peaks.get(id);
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

$('#loadA').onclick = () => {
  if (!state.sel) return;
  state.deckA = { source: 'library', track: state.sel };
  renderMix();
};
$('#loadB').onclick = () => {
  if (!state.sel) return;
  state.deckB = { source: 'library', track: state.sel };
  renderMix();
};
$('#pvPlay').onclick = () => {
  if (!audio.src) return;
  if (audio.paused) audio.play().catch(() => {});
  else audio.pause();
};
$('#play').onclick = () => {
  if (audio.paused) audio.play().catch(() => {});
  else audio.pause();
};
$('#scrub').onclick = (ev) => {
  if (!audio.duration) return;
  const box = ev.currentTarget.getBoundingClientRect();
  audio.currentTime = ((ev.clientX - box.left) / box.width) * audio.duration;
};
audio.addEventListener('timeupdate', () => {
  const pct = audio.duration ? (audio.currentTime / audio.duration) * 100 : 0;
  $('#scrubfill').style.width = `${pct}%`;
  $('#clock').textContent = clock(audio.currentTime);
  const head = $('#playhead');
  const live = state.sel && audio.dataset.id === String(state.sel.id);
  head.classList.toggle('live', !!live);
  if (live) head.style.left = `${pct}%`;
});
audio.addEventListener('pause', () => $('#playhead').classList.remove('live'));

$('.scopewrap').onclick = (ev) => {
  const t = state.sel;
  if (!t || !t.media || audio.dataset.id !== String(t.id) || !audio.duration) return;
  const box = ev.currentTarget.getBoundingClientRect();
  audio.currentTime = ((ev.clientX - box.left) / box.width) * audio.duration;
};
audio.addEventListener('play', () => {
  $('#play').classList.add('on');
  $('#pvPlay').textContent = 'Pause';
});
audio.addEventListener('pause', () => {
  $('#play').classList.remove('on');
  $('#pvPlay').textContent = 'Play';
});

window.addEventListener('resize', () => {
  renderBrowse();
  renderMix();
});

(async function boot() {
  bundle = await (await fetch('/api/bundle')).json();
  state.sel = bundle.library.tracks[0] || null;
  if (bundle.pairing) {
    state.deckA = { source: 'ledger', track: { ...bundle.pairing.lead } };
    state.deckB = { source: 'ledger', track: { ...bundle.pairing.bed } };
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
  renderMix();
  renderSet();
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
