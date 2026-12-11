/* The Sleeve — direction B behaviour. All values from /api/bundle (the real stores). */

const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];

const state = { q: '', genre: '', lead: null, bed: null, flavor: 'tape-bed', selId: null };
let bundle = null;
const peaks = new Map();
const audio = $('#player');

const fmt = (v, d = 1) => (v === null || v === undefined ? '—' : Number(v).toFixed(d));
const clock = (s) => {
  if (!isFinite(s)) return '0:00';
  return `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, '0')}`;
};

function el(tag, cls, text) {
  const n = document.createElement(tag);
  if (cls) n.className = cls;
  if (text !== undefined) n.textContent = text;
  return n;
}

function go(screen) {
  $$('.screen').forEach((s) => s.classList.toggle('on', s.dataset.screen === screen));
  $$('#screens button').forEach((b) => b.classList.toggle('on', b.dataset.go === screen));
}

/* -------------------------------------------------------------------- index */

function renderFilters() {
  const host = $('#filters');
  host.replaceChildren();
  const all = el('button', state.genre ? '' : 'on', 'All');
  all.onclick = () => {
    state.genre = '';
    renderFilters();
    renderIndex();
  };
  host.append(all);
  for (const g of bundle.library.facets.genre.slice(0, 7)) {
    host.append(el('span', 'sep', '·'));
    const b = el('button', state.genre === g.value ? 'on' : '', `${g.value} ${g.n}`);
    b.onclick = () => {
      state.genre = state.genre === g.value ? '' : g.value;
      renderFilters();
      renderIndex();
    };
    host.append(b);
  }
}

function renderIndex() {
  const q = state.q.trim().toLowerCase();
  const rows = bundle.library.tracks.filter((t) => {
    if (state.genre && t.genre !== state.genre) return false;
    return !q ? true : `${t.artist} ${t.title} ${t.album} ${t.genre}`.toLowerCase().includes(q);
  });
  const host = $('#indexbody');
  host.replaceChildren();
  if (!rows.length) {
    host.append(el('div', 'void', 'Nothing in the crate matches that.'));
    return;
  }
  rows.forEach((t, i) => {
    const b = el('button', 'entry' + (t.id === state.selId ? ' sel' : ''));
    b.append(el('span', 'no', String(i + 1).padStart(2, '0')));
    const main = el('span', 'main');
    main.append(el('span', 't', t.title));
    main.append(el('span', 'a', [t.artist, t.genre].filter(Boolean).join(' · ') || '—'));
    b.append(main);
    b.append(el('span', 'bpm', fmt(t.bpm)));
    b.append(el('span', 'key', t.camelot || '—'));
    b.append(el('span', 'go', '→'));
    b.onclick = () => {
      state.selId = t.id;
      state.lead = t;
      renderIndex();
      renderSpread();
      go('spread');
    };
    host.append(b);
  });
}

/* ------------------------------------------------------------------- spread */

function page(host, track, role, extra) {
  host.replaceChildren();
  host.append(el('div', 'kicker', role));
  host.append(el('h2', null, track ? track.title : 'empty'));
  host.append(el('div', 'by', track ? [track.artist, track.album].filter(Boolean).join(' · ') || '—' : 'pick a track in the index'));
  if (track && track.id) {
    const c = el('canvas');
    host.append(c);
    loadPeaks(track.id).then(() => draw(c, peaks.get(track.id), '#b5553c'));
  } else if (track && track.title) {
    host.append(el('div', 'note', 'No audio for this side on this machine. The verdict is the record.'));
  }
  host.append(el('div', 'hr'));
  if (extra) host.append(el('div', 'note', extra));
  host.append(el('div', 'stub', track && track.slug ? `stored as ${track.slug}` : 'nothing chosen'));
}

function renderSpread() {
  const p = bundle.pairing;
  const meta = (p && p.meta) || {};
  const pristine = p && state.lead && state.bed && state.lead.slug === p.lead.slug && state.bed.slug === p.bed.slug;
  page($('#pageA'), state.lead, 'Lead · acapella', '');
  page($('#pageB'), state.bed, 'Bed · instrumental', '');

  const ro = $('#readout');
  ro.replaceChildren();
  const rcell = (label, value, unit) => {
    const c = el('div', 'rcell');
    c.append(el('span', null, label));
    c.append(el('b', null, value));
    if (unit) c.append(el('i', null, unit));
    ro.append(c);
  };
  const has = (k) => pristine && meta[k] !== undefined;
  rcell('Master', has('master_bpm') ? fmt(meta.master_bpm, 2) : '—', 'BPM');
  rcell('Bed lock', has('bed_cents') ? fmt(meta.bed_cents, 2) : '—', 'cents');
  rcell('Loudness', has('lufs') ? fmt(meta.lufs, 2) : '—', 'LUFS');
  rcell('Ceiling', has('true_peak_db') ? fmt(meta.true_peak_db, 2) : '—', 'dBTP');
  rcell('Transition', pristine ? String(bundle.session.transition_bars) : '—', 'bars');

  const ol = $('#flavors');
  ol.replaceChildren();
  bundle.flavors.forEach((f, i) => {
    const li = el('li');
    const b = el('button', f.name === state.flavor ? 'on' : '');
    b.append(el('span', 'n', String(i + 1).padStart(2, '0')));
    b.append(el('span', 'nm', f.name));
    b.append(el('span', 'mods', `${f.modules}`));
    b.append(el('span', 'desc', f.description));
    b.onclick = () => {
      state.flavor = f.name;
      renderSpread();
    };
    li.append(b);
    ol.append(li);
  });

  const d = $('#decision');
  d.replaceChildren();
  if (p) {
    const q = el('blockquote', null, `“${p.why}”`);
    const who = el('div', 'who');
    who.append(el('b', null, 'keeper'), document.createTextNode(` · slot ${meta.slot || '—'} · ${p.at.slice(0, 10)}`));
    const acts = el('div', 'acts');
    const keep = el('button', 'yes', 'Keep');
    const rej = el('button', null, 'Reject');
    acts.append(keep, rej);
    d.append(q, who, acts);
  }
}

/* ---------------------------------------------------------------------- set */

function renderSet() {
  const s = bundle.session;
  $('#setName').textContent = s.name;
  $('#setMeta').textContent = `${s.tracks.length} tracks · master ${fmt(s.master_tempo, 2)} BPM · ${
    s.transition_bars
  }-bar transitions · ${Math.round(s.total_seconds / 60)}:${String(Math.round(s.total_seconds % 60)).padStart(2, '0')}`;

  const svg = $('#curve');
  const max = Math.max(...s.tracks.map((t) => t.energy || 0));
  const pts = s.tracks.map((t, i) => {
    const x = (i / Math.max(1, s.tracks.length - 1)) * 320;
    const y = 44 - ((t.energy || 0) / max) * 40;
    return `${x.toFixed(1)},${y.toFixed(1)}`;
  });
  svg.replaceChildren();
  const poly = document.createElementNS('http://www.w3.org/2000/svg', 'polyline');
  poly.setAttribute('points', pts.join(' '));
  poly.setAttribute('fill', 'none');
  poly.setAttribute('stroke', '#b5553c');
  poly.setAttribute('stroke-width', '1.2');
  poly.setAttribute('vector-effect', 'non-scaling-stroke');
  svg.append(poly);

  const host = $('#sides');
  host.replaceChildren();
  const half = Math.ceil(s.tracks.length / 2);
  const sides = [s.tracks.slice(0, half), s.tracks.slice(half)];
  sides.forEach((rows, idx) => {
    const side = el('div', 'side');
    side.append(el('h2', null, idx === 0 ? 'Side one' : 'Side two'));
    for (const t of rows) {
      const b = el('button', 'track' + (t.audio ? '' : ' gone'));
      b.append(el('span', 'no', String(t.index).padStart(2, '0')));
      const main = el('span');
      main.append(el('div', 't', t.title));
      main.append(el('div', 'a', t.artist || '—'));
      b.append(main);
      b.append(el('span', 'bpm', fmt(t.bpm)));
      b.append(el('span', 'key', t.camelot || '—'));
      b.onclick = () => {
        const lib = bundle.library.tracks.find((x) => x.title === t.title);
        if (lib) {
          state.selId = lib.id;
          state.lead = lib;
          renderSpread();
          go('spread');
        }
      };
      side.append(b);
    }
    host.append(side);
  });
}

/* ------------------------------------------------------------------ figures */

function draw(canvas, data, color) {
  const dpr = window.devicePixelRatio || 1;
  const w = canvas.clientWidth || 300;
  const h = canvas.clientHeight || 46;
  canvas.width = Math.round(w * dpr);
  canvas.height = Math.round(h * dpr);
  const ctx = canvas.getContext('2d');
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, w, h);
  if (!data) {
    ctx.fillStyle = '#5c534c';
    ctx.font = '9px ui-monospace, monospace';
    ctx.fillText('no waveform', 0, h / 2);
    return;
  }
  ctx.fillStyle = color;
  ctx.globalAlpha = 0.75;
  const n = data.length;
  const bw = w / n;
  for (let i = 0; i < n; i += 1) {
    const bh = Math.max(0.6, data[i] * (h - 4));
    ctx.fillRect(i * bw, h / 2 - bh / 2, Math.max(0.7, bw - 0.4), bh);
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

function renderChrome() {
  $('#stamp').textContent = `${bundle.library.count} tracks · ${bundle.taste.counts.keep} keepers`;
  const c = $('#colophon');
  c.replaceChildren();
  for (const [k, v] of [
    ['tracks', bundle.library.count],
    ['keepers', bundle.taste.counts.keep],
    ['rejects', bundle.taste.counts.reject],
    ['flavors', bundle.flavors.length],
  ]) {
    const s = el('span');
    s.append(el('b', null, String(v)), document.createTextNode(` ${k}`));
    c.append(s);
  }
  c.append(el('span', 'right', bundle.data_root));
}

$$('#screens button').forEach((b) => {
  b.onclick = () => go(b.dataset.go);
});

$('#q').oninput = (e) => {
  state.q = e.target.value;
  renderIndex();
};

window.addEventListener('resize', () => {
  $$('.page canvas').forEach((c) => draw(c, null, '#b5553c'));
  renderSpread();
});

/* ------------------------------------------------------------------ transport */

function bindTransport() {
  const t = (state.lead && state.lead.media ? state.lead : null) || bundle.library.tracks.find((x) => x.media) || null;
  const btn = $('#play');
  if (!t) {
    btn.disabled = true;
    return;
  }
  $('#nowline').textContent = `${t.title} — ${t.artist || ''}`;
  audio.src = t.media;
  audio.load();
  btn.onclick = () => {
    if (audio.paused) audio.play().catch(() => {});
    else audio.pause();
  };
  audio.addEventListener('timeupdate', () => {
    const pct = audio.duration ? (audio.currentTime / audio.duration) * 100 : 0;
    $('#scrubfill').style.width = `${pct}%`;
    $('#clock').textContent = `${clock(audio.currentTime)} / ${clock(audio.duration || 30)}`;
  });
  audio.addEventListener('play', () => btn.classList.add('on'));
  audio.addEventListener('pause', () => btn.classList.remove('on'));
  $('#scrub').onclick = (ev) => {
    if (!audio.duration) return;
    const box = ev.currentTarget.getBoundingClientRect();
    audio.currentTime = ((ev.clientX - box.left) / box.width) * audio.duration;
  };
}

(async function boot() {
  bundle = await (await fetch('/api/bundle')).json();
  if (bundle.pairing) {
    state.lead = { ...bundle.pairing.lead };
    state.bed = { ...bundle.pairing.bed };
  }
  state.selId = state.lead && state.lead.id ? state.lead.id : null;
  renderChrome();
  renderFilters();
  renderIndex();
  renderSpread();
  renderSet();
  bindTransport();
})();
