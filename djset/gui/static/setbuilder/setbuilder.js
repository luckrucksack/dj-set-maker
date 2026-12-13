/* The set builder — the set bar, the timeline and the row list.
   One store, one truth: this app reads and writes the same project store the studio
   renders, so a set edited here is the set the studio sees. */

import { $, audio, bootChrome, bundle, el, f1, f2, openApp, select, state, toast } from '/shared/chrome.js';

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
        openApp('browse');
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


bootChrome({ app: 'set', render: renderSet });
