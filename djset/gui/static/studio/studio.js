/* The mashup studio — the decks, the mixer, the program strip and the pairing panel. */

import { $, appRender, audio, bootChrome, bundle, clock, drawWave, el, f1, f2, f3, label, loadPeaks, peaks, renderDock, renderInfo, sendVerdict, state, toast } from '/shared/chrome.js';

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
    appRender();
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


bootChrome({ app: 'mix', render: renderMix, afterBoot: () => {
  // The rack's detail panel is a fetch, not part of renderMix, so the page that shows it asks for
  // the selected flavour on boot. Without this the studio opened with an empty rack.
  loadFlavor(state.flavor);
  if (state.deckA && state.deckB) loadRenders();
} });
