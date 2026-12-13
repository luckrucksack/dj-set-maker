/* The crate browser — the scope. Everything else on this page is the shell. */

import { $, bootChrome, clock, drawWave, el, f1, f3, peaks, placePlayhead, state, tick } from '/shared/chrome.js';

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


bootChrome({ app: 'browse', render: renderBrowse });
