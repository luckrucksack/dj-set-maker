/* The Crate — direction A behaviour.
   Everything on screen is read from /api/bundle, which is built from the stores on this
   machine. There is no fixture file: if a number is missing the cell shows a dash. */

const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];

const state = {
  screen: 'crate',
  q: '',
  sort: { key: 'artist', dir: 1 },
  facets: { genre: new Set(), stereo: new Set(), grade: new Set() },
  sel: null,
  lead: null,
  bed: null,
  flavor: 'tape-bed',
  now: null,
};

let bundle = null;
const peaks = new Map();
const audio = $('#player');

const fmt = {
  n: (v, d = 1) => (v === null || v === undefined ? '—' : Number(v).toFixed(d)),
  key: (t) => (t.camelot ? t.camelot : '—'),
  clock: (s) => {
    if (!isFinite(s)) return '0:00';
    const m = Math.floor(s / 60);
    const r = Math.floor(s % 60);
    return `${m}:${String(r).padStart(2, '0')}`;
  },
  dur: (s) => {
    if (!s) return '—';
    const m = Math.floor(s / 60);
    return `${m}:${String(Math.round(s % 60)).padStart(2, '0')}`;
  },
};

function el(tag, cls, text) {
  const node = document.createElement(tag);
  if (cls) node.className = cls;
  if (text !== undefined) node.textContent = text;
  return node;
}

/* ------------------------------------------------------------------ filtering */

function visibleTracks() {
  const q = state.q.trim().toLowerCase();
  return bundle.library.tracks.filter((t) => {
    if (state.facets.genre.size && !state.facets.genre.has(t.genre || 'unknown')) return false;
    if (state.facets.stereo.size && !state.facets.stereo.has(t.stereo || 'unknown')) return false;
    if (state.facets.grade.size && !state.facets.grade.has(t.grade || 'unknown')) return false;
    if (!q) return true;
    return `${t.artist} ${t.title} ${t.album} ${t.genre}`.toLowerCase().includes(q);
  });
}

function sortedTracks(rows) {
  const { key, dir } = state.sort;
  const val = (t) => {
    const v = t[key];
    if (v === null || v === undefined) return key === 'grade' ? -1 : '';
    return v;
  };
  return [...rows].sort((a, b) => {
    const av = val(a);
    const bv = val(b);
    if (typeof av === 'number' && typeof bv === 'number') return (av - bv) * dir;
    return String(av).localeCompare(String(bv), undefined, { sensitivity: 'base' }) * dir;
  });
}

/* ---------------------------------------------------------------------- facets */

function renderFacets() {
  const host = $('#facets');
  host.replaceChildren();
  const groups = [
    ['Genre', 'genre', bundle.library.facets.genre.slice(0, 11)],
    ['Stereo field', 'stereo', bundle.library.facets.stereo],
    ['Use', 'grade', bundle.library.facets.grade],
  ];
  for (const [title, key, values] of groups) {
    const group = el('div', 'group');
    group.append(el('h3', null, title));
    for (const v of values) {
      const label = v.value === 'unknown' ? 'not curated' : v.value;
      const b = el('button', 'facet' + (state.facets[key].has(v.value) ? ' on' : ''));
      b.append(el('span', null, label), el('i', null, String(v.n)));
      b.onclick = () => {
        const set = state.facets[key];
        set.has(v.value) ? set.delete(v.value) : set.add(v.value);
        render();
      };
      group.append(b);
    }
    host.append(group);
  }
  const keys = el('div', 'group');
  keys.append(el('h3', null, 'Camelot present'));
  const row = el('div');
  row.style.cssText = 'padding:0 16px;display:grid;grid-template-columns:repeat(6,1fr);gap:4px';
  for (const code of bundle.library.facets.camelot) {
    const chip = el('span', 'key' + (code.endsWith('A') ? ' minor' : ''), code);
    row.append(chip);
  }
  keys.append(row);
  host.append(keys);
}

/* ------------------------------------------------------------------------ rows */

function renderRows() {
  const rows = sortedTracks(visibleTracks());
  const host = $('#rows');
  host.replaceChildren();
  const sbw = host.offsetWidth - host.clientWidth;
  document.documentElement.style.setProperty('--sbw', `${sbw}px`);
  $('#hits').textContent = `${rows.length} of ${bundle.library.count}`;
  if (!rows.length) {
    host.append(el('div', 'empty', 'Nothing in the crate matches that.'));
    return;
  }
  for (const t of rows) {
    const row = el('button', 'row' + (state.sel && state.sel.id === t.id ? ' sel' : ''));
    row.append(
      el('span', 'artist', t.artist || '—'),
      el('span', 'title', t.title),
      el('span', 'album', t.album || '—'),
      el('span', 'n', fmt.n(t.bpm)),
      el('span', 'key' + (t.camelot.endsWith('A') ? ' minor' : ''), fmt.key(t)),
      el('span', 'n', fmt.n(t.lufs)),
      el('span', 'n dim', fmt.n(t.onset, 2)),
    );
    const use = el('span', 'use');
    use.title = t.grade === 'both' ? 'lead or bed' : t.grade === 'lead-grade' ? 'lead only' : 'not curated';
    const bars = t.grade === 'both' ? 2 : t.grade === 'lead-grade' ? 1 : 0;
    for (let i = 0; i < 2; i += 1) {
      const b = el('b');
      if (i < bars) b.classList.add('on');
      if (i === 1 && bars === 1) b.classList.add('lead');
      use.append(b);
    }
    row.append(use);
    row.onclick = () => select(t);
    host.append(row);
  }
}

/* ------------------------------------------------------------------- inspector */

function select(track) {
  state.sel = track;
  state.now = track;
  renderRows();
  renderInspector();
  renderTransport();
  loadPeaks(track.id).then(() => renderInspector());
}

function renderInspector() {
  const host = $('#inspect');
  host.replaceChildren();
  const t = state.sel;
  if (!t) {
    host.append(el('div', 'kicker', 'Inspector'));
    host.append(el('p', 'alb', 'Select a row. The numbers are the ones the build reads.'));
    return;
  }
  host.append(el('div', 'kicker', 'Selected'));
  host.append(el('h3', null, t.title));
  host.append(el('div', 'by', t.artist || '—'));
  host.append(el('div', 'alb', [t.album, t.genre].filter(Boolean).join(' · ') || '—'));

  const canvas = el('canvas', 'wave');
  host.append(canvas);
  const note = el('div', 'wavenote', 'waveform · real peaks');
  host.append(note);
  drawWave(canvas, peaks.get(t.id), getComputedStyle(document.documentElement).getPropertyValue('--accent').trim());

  const prim = el('div', 'pgroup');
  prim.append(el('h4', null, 'Build reads these'));
  const grid = el('div', 'primaries');
  const cell = (label, value, unit) => {
    const c = el('div', 'pcell');
    c.append(el('span', null, label));
    const b = el('b', null, value);
    c.append(b);
    if (unit) c.append(el('i', null, unit));
    grid.append(c);
  };
  cell('Tempo', fmt.n(t.bpm), t.bpm_conf ? `${Math.round(t.bpm_conf * 100)}%` : '');
  cell('Key', t.camelot || '—', t.key ? t.key.replace(/ [AB]$/, '') : '');
  cell('Loudness', fmt.n(t.lufs), 'LUFS');
  cell('True peak', fmt.n(t.peak), 'dBTP');
  prim.append(grid);
  host.append(prim);

  const more = el('div', 'pgroup');
  more.append(el('h4', null, 'Character'));
  const secs = el('div', 'secs');
  const add = (label, value) => {
    const m = el('div', 'sec');
    m.append(el('span', null, label), el('b', null, value));
    secs.append(m);
  };
  add('Onset', fmt.n(t.onset, 2));
  add('Articulation', t.articulation ? fmt.n(t.articulation, 3) : '—');
  add('Pulse', t.pulse ? fmt.n(t.pulse, 3) : '—');
  add('Width', t.width ? fmt.n(t.width, 3) : '—');
  add('Range', t.lra ? `${fmt.n(t.lra)} LU` : '—');
  add('Crest', t.dr ? `${fmt.n(t.dr)} dB` : '—');
  add('Stereo', t.stereo || '—');
  add('Use', t.grade || '—');
  more.append(secs);
  host.append(more);

  const acts = el('div', 'actions');
  const lead = el('button', 'lead', 'Use as lead');
  const bed = el('button', null, 'Use as bed');
  lead.onclick = () => {
    state.lead = t;
    go('pair');
  };
  bed.onclick = () => {
    state.bed = t;
    go('pair');
  };
  acts.append(lead, bed);
  host.append(acts);
}

/* ---------------------------------------------------------------------- pairing */

function slotFor(track, role) {
  const wrap = el('div', 'slot');
  const head = el('div', 'role');
  head.append(el('span', null, role));
  head.append(el('b', null, track && track.bpm ? `${fmt.n(track.bpm)} BPM` : 'from the ledger'));
  wrap.append(head);
  wrap.append(el('h4', null, track ? track.title : 'empty'));
  wrap.append(el('p', null, track ? track.artist || '—' : 'pick a row and use it here'));

  if (track && track.id) {
    const canvas = el('canvas', 'wave');
    wrap.append(canvas);
    loadPeaks(track.id).then(() => {
      drawWave(canvas, peaks.get(track.id), '#8fa8b5', 0.35);
    });
  } else {
    wrap.append(el('div', 'stub', track && track.slug ? `candidate file · ${track.slug}` : 'no audio'));
  }
  return wrap;
}

function renderPair() {
  $('#slotLead').replaceWith(Object.assign(slotFor(state.lead, 'Lead · acapella'), { id: 'slotLead' }));
  $('#slotBed').replaceWith(Object.assign(slotFor(state.bed, 'Bed · instrumental'), { id: 'slotBed' }));

  const meta = (bundle.pairing && bundle.pairing.meta) || {};
  const pristine =
    state.lead && state.bed && state.lead.slug === bundle.pairing.lead.slug && state.bed.slug === bundle.pairing.bed.slug;
  $('#bMaster').textContent = pristine ? fmt.n(meta.master_bpm, 2) : '—';
  $('#bLock').textContent = pristine ? fmt.n(meta.bed_cents, 2) : '—';
  $('#bLufs').textContent = pristine ? fmt.n(meta.lufs, 2) : '—';
  $('#bPeak').textContent = pristine ? fmt.n(meta.true_peak_db, 2) : '—';
  $('#build').textContent = pristine ? 'Re-render' : 'Render pairing';

  const rack = $('#rack');
  rack.replaceChildren();
  bundle.flavors.forEach((f, i) => {
    const row = el('button', 'preset' + (f.name === state.flavor ? ' on' : ''));
    row.append(el('span', 'idx', String(i + 1).padStart(2, '0')));
    row.append(el('span', 'nm', f.name));
    row.append(el('span', 'ds', f.description));
    row.append(el('span', 'mods', `${f.modules} mod`));
    row.onclick = () => {
      state.flavor = f.name;
      renderPair();
    };
    rack.append(row);
  });
  $('#rackNote').textContent = `${bundle.flavors.length} shipped · ${state.flavor} armed`;

  $$('.hist').forEach((n) => n.remove());
  const v = $('#verdict');
  v.replaceChildren();
  const p = bundle.pairing;
  if (p) {
    const q = el('div');
    q.append(el('div', 'q', `“${p.why}”`));
    const who = el('div', 'who');
    who.append(el('b', null, 'keeper'), document.createTextNode(` · slot ${p.meta.slot || '—'} · ${p.name}`));
    q.append(who);
    const acts = el('div', 'acts');
    const keep = el('button', 'yes', 'Keep');
    const reject = el('button', 'no', 'Reject');
    acts.append(keep, reject);
    v.append(q, acts);
  }

  const past = (bundle.taste.entries || [])
    .filter((e) => e.kind === 'keep' || e.kind === 'reject')
    .filter((e) => !(p && e.name === p.name))
    .filter((e) => e.lead && e.lead.title && e.bed && e.bed.title)
    .slice(-4)
    .reverse();
  if (past.length) {
    const h = el('div', 'hist');
    h.append(el('h5', null, 'Earlier calls'));
    for (const e of past) {
      const row = el('div', 'hrow ' + (e.kind === 'keep' ? 'k' : 'r'));
      row.append(el('span', 'dot'));
      const nm = (o) => (o && o.title ? o.title : '');
      row.append(el('span', 'nm', `${nm(e.lead)} vs. ${nm(e.bed)}`));
      row.append(el('span', 'sl', e.meta.slot ? `slot ${e.meta.slot}` : '—'));
      row.append(el('span', 'dt', (e.at || '').slice(0, 10)));
      h.append(row);
    }
    v.after(h);
  }
}

/* ----------------------------------------------------------------------- setlist */

function renderSet() {
  const s = bundle.session;
  $('#setName').textContent = s.name;
  $('#setMeta').textContent = `${s.tracks.length} tracks · master ${fmt.n(s.master_tempo, 2)} BPM · ${
    s.transition_bars
  }-bar transitions · ${fmt.dur(s.total_seconds)} total`;
  const curve = $('#energyCurve');
  curve.replaceChildren();
  const top = Math.max(...s.tracks.map((t) => t.energy || 0));
  for (const t of s.tracks) {
    const b = el('b');
    b.style.height = `${Math.max(2, ((t.energy || 0) / top) * 34)}px`;
    if ((t.energy || 0) > 0.75) b.classList.add('hot');
    curve.append(b);
  }
  const host = $('#setlist');
  host.replaceChildren();
  for (const t of s.tracks) {
    const row = el('button', 'trow');
    row.append(el('span', 'idx', String(t.index).padStart(2, '0')));
    row.append(el('span', 'a', t.artist || '—'));
    row.append(el('span', 't', t.title));
    row.append(el('span', 'n', fmt.n(t.bpm)));
    row.append(el('span', 'key' + (t.camelot.endsWith('A') ? ' minor' : ''), t.camelot || '—'));
    const bar = el('span', 'bar');
    const fill = el('i');
    fill.style.width = `${Math.round((t.energy || 0) * 100)}%`;
    bar.append(fill);
    row.append(bar);
    row.append(el('span', 'gone', t.audio ? 'audio' : 'src gone'));
    host.append(row);
  }
}

/* --------------------------------------------------------------------- transport */

function renderTransport() {
  const t = state.now;
  const btn = $('#play');
  btn.disabled = !(t && t.media);
  $('#npTitle').textContent = t ? t.title : 'nothing selected';
  $('#npArtist').textContent = t ? t.artist || '—' : 'pick a row in the crate';
  $('#tDur').textContent = '0:30';
  $('#txmeta').textContent = t ? `${fmt.n(t.bpm)} BPM · ${t.camelot || '—'}` : '';
  if (t && t.media) {
    if (audio.dataset.id !== t.id) {
      audio.dataset.id = t.id;
      audio.src = t.media;
      audio.load();
      $('#tCur').textContent = '0:00';
      $('#scrubfill').style.width = '0%';
    }
  } else {
    audio.removeAttribute('src');
    audio.dataset.id = '';
  }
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

function drawWave(canvas, data, color, alpha = 1) {
  const dpr = window.devicePixelRatio || 1;
  const w = canvas.clientWidth || 300;
  const h = canvas.clientHeight || 34;
  canvas.width = Math.round(w * dpr);
  canvas.height = Math.round(h * dpr);
  const ctx = canvas.getContext('2d');
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, w, h);
  ctx.globalAlpha = 1;
  ctx.strokeStyle = '#20262a';
  ctx.beginPath();
  ctx.moveTo(0, h / 2 + 0.5);
  ctx.lineTo(w, h / 2 + 0.5);
  ctx.stroke();
  if (!data) {
    ctx.fillStyle = '#4a5255';
    ctx.font = '9px ui-monospace, monospace';
    ctx.fillText('no waveform', 4, h / 2 - 4);
    return;
  }
  ctx.globalAlpha = alpha;
  ctx.fillStyle = color;
  const n = data.length;
  const bw = w / n;
  for (let i = 0; i < n; i += 1) {
    const v = Math.max(0.012, data[i]);
    const bh = v * (h - 2);
    ctx.fillRect(i * bw, h / 2 - bh / 2, Math.max(0.8, bw - 0.35), bh);
  }
  ctx.globalAlpha = 1;
}

audio.addEventListener('timeupdate', () => {
  const pct = audio.duration ? (audio.currentTime / audio.duration) * 100 : 0;
  $('#scrubfill').style.width = `${pct}%`;
  $('#tCur').textContent = fmt.clock(audio.currentTime);
  if (audio.duration) $('#tDur').textContent = fmt.clock(audio.duration);
});
audio.addEventListener('play', () => $('#play').classList.add('on'));
audio.addEventListener('pause', () => $('#play').classList.remove('on'));
audio.addEventListener('ended', () => {
  $('#play').classList.remove('on');
  $('#scrubfill').style.width = '0%';
});

$('#play').onclick = () => {
  if (audio.paused) audio.play().catch(() => {});
  else audio.pause();
};

$('#scrub').onclick = (ev) => {
  if (!audio.duration) return;
  const box = ev.currentTarget.getBoundingClientRect();
  audio.currentTime = ((ev.clientX - box.left) / box.width) * audio.duration;
};

/* ------------------------------------------------------------------------- chrome */

function go(screen) {
  state.screen = screen;
  $$('.screen').forEach((s) => s.classList.toggle('on', s.dataset.screen === screen));
  $$('#screens button').forEach((b) => b.classList.toggle('on', b.dataset.go === screen));
}

$$('#screens button').forEach((b) => {
  b.onclick = () => go(b.dataset.go);
});

$('#q').oninput = (ev) => {
  state.q = ev.target.value;
  renderRows();
};

$$('#thead button').forEach((b) => {
  b.onclick = () => {
    const key = b.dataset.sort;
    state.sort = { key, dir: state.sort.key === key ? -state.sort.dir : 1 };
    $$('#thead button').forEach((x) => x.classList.toggle('sorted', x === b));
    b.classList.toggle('asc', state.sort.dir === 1);
    renderRows();
  };
});

function renderStatus() {
  const s = $('#status');
  s.replaceChildren();
  const bits = [
    ['tracks', bundle.library.count],
    ['keepers', bundle.taste.counts.keep],
    ['rejects', bundle.taste.counts.reject],
    ['flavors', bundle.flavors.length],
  ];
  for (const [label, n] of bits) {
    const span = el('span');
    span.append(el('b', null, String(n)), document.createTextNode(` ${label}`));
    s.append(span);
  }
  const right = el('span', 'right', bundle.data_root);
  s.append(right);
}

function render() {
  renderFacets();
  renderRows();
  renderPair();
  renderSet();
  renderStatus();
}

(async function boot() {
  const res = await fetch('/api/bundle');
  bundle = await res.json();
  state.sel = bundle.library.tracks[0] || null;
  state.now = state.sel;
  if (bundle.pairing) {
    state.lead = { ...bundle.pairing.lead };
    state.bed = { ...bundle.pairing.bed };
  }
  $$('#thead button')[0].classList.add('sorted', 'asc');
  render();
  renderInspector();
  renderTransport();
  if (state.sel) loadPeaks(state.sel.id).then(() => renderInspector());
  window.addEventListener('resize', () => {
    renderInspector();
    $$('.slot canvas').forEach((c) => c.getContext('2d'));
  });
})();
