import { api } from './api.js';

// ---------------------------------------------------------------- helpers
const $ = (s, r = document) => r.querySelector(s);
const ST = ['pending', 'running', 'incomplete', 'done', 'failed'];
let PHASES = [];
const phaseLabel = (p) => (PHASES[p] ? PHASES[p].label : 'Phase ' + p);

function h(tag, attrs = {}, ...kids) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v == null || v === false) continue;
    if (k === 'class') e.className = v;
    else if (k.startsWith('on')) e.addEventListener(k.slice(2), v);
    else if (k === 'checked' || k === 'disabled' || k === 'value' || k === 'indeterminate') e[k] = v;
    else e.setAttribute(k, v === true ? '' : v);
  }
  const add = (c) => { if (c == null || c === false) return; if (Array.isArray(c)) c.forEach(add); else e.append(c.nodeType ? c : document.createTextNode(String(c))); };
  kids.forEach(add);
  return e;
}
let toastT;
function toast(msg) { const t = $('#toast'); t.textContent = msg; t.classList.add('show'); clearTimeout(toastT); toastT = setTimeout(() => t.classList.remove('show'), 2800); }
const fmtSize = (n) => n > 1e9 ? (n / 1e9).toFixed(2) + ' GB' : n > 1e6 ? (n / 1e6).toFixed(1) + ' MB' : n > 1e3 ? (n / 1e3).toFixed(0) + ' KB' : n + ' B';
const fmtTime = (t) => t ? new Date(t * 1000).toLocaleString() : '';
const fmtDur = (a, b) => { if (!a) return ''; const s = Math.round((b || Date.now() / 1000) - a); return s > 3600 ? `${(s / 3600).toFixed(1)}h` : s > 60 ? `${Math.round(s / 60)}m` : `${s}s`; };

function chip(p, st) {
  const s = (st && st.s) || 'pending';
  let tip = `${p} ${phaseLabel(p)}: ${s}`;
  if (st && st.n) tip += ` (${st.n[0]}/${st.n[1]})`;
  if (st && st.e) tip += `\n${st.e}`;
  if (st && st.inf) tip += '\n(inferred from later outputs)';
  return h('div', { class: 'chip s-' + s, title: tip }, String(p));
}
const chips = (map, which = [0, 1, 2, 3, 4]) => h('span', { class: 'chips' }, which.map((p) => chip(p, map[p] || map[String(p)])));

function poller(fn, isActive) {
  let stop = false, t;
  const loop = async () => {
    if (stop) return;
    if (!document.hidden) { try { await fn(); } catch (e) { console.warn(e); } }
    if (!stop) t = setTimeout(loop, isActive() ? 2000 : 10000);
  };
  loop();
  return () => { stop = true; clearTimeout(t); };
}

// ---------------------------------------------------------------- modal
function modal(title, body, footer) {
  const host = $('#modal-host');
  const close = () => ov.remove();
  const ov = h('div', { class: 'overlay', onmousedown: (e) => { if (e.target === ov) close(); } },
    h('div', { class: 'modal' },
      h('div', { class: 'mh' }, h('span', {}, title), h('button', { class: 'ghost sm', onclick: close }, '✕')),
      h('div', { class: 'mb' }, body), h('div', { class: 'mf' }, footer)));
  host.append(ov);
  return { close, el: ov };
}

// ---------------------------------------------------------------- action modal (plan -> preview -> execute)
function openAction(cfg) {
  const S = { checked: new Set(cfg.phases || []), locked: new Set(), plan: null, options: { ...(cfg.options || {}) },
    params: {}, units: cfg.units ? new Set(cfg.units.items) : null, seq: 0, timer: null, busy: false, confirm: '' };
  const phaseBox = h('div', { style: 'display:flex;flex-direction:column;gap:6px' });
  const extra = h('div', {});
  const previewBox = h('div', { class: 'preview' }, 'Calculating…');
  const runBtn = h('button', { class: cfg.danger ? 'danger' : 'primary', disabled: true }, cfg.runLabel || 'Run');
  const cancelBtn = h('button', {}, 'Cancel');
  const confirmBox = h('div', { class: 'row' });
  const m = modal(cfg.title, [cfg.intro && h('div', { class: 'muted' }, cfg.intro), cfg.mode !== 'none' && phaseBox, extra, previewBox, confirmBox], [cancelBtn, runBtn]);
  cancelBtn.onclick = m.close;

  const sorted = () => [...S.checked].sort();
  function click(k) {
    if (S.locked.has(k)) return;
    if (cfg.mode === 'suffix') {
      const wasOn = S.prev && S.prev.has(k);
      S.checked = new Set();
      for (let p = wasOn ? k + 1 : k; p <= 4; p++) S.checked.add(p);
    } else if (S.checked.has(k)) {
      const a = sorted();
      if (k !== a[0] && k !== a[a.length - 1]) return toast('Phases must be one continuous range');
      S.checked.delete(k);
    } else {
      S.checked.add(k);
      const a = sorted();
      for (let p = a[0]; p <= a[a.length - 1]; p++) S.checked.add(p);
    }
    refresh();
  }
  function drawPhases() {
    phaseBox.replaceChildren(...[0, 1, 2, 3, 4].map((p) => {
      const on = S.checked.has(p), lk = S.locked.has(p);
      return h('label', { class: 'phrow' + (lk ? ' locked' : '') + (on ? '' : ' off'), onclick: (e) => { e.preventDefault(); S.prev = new Set(S.checked); click(p); } },
        h('input', { type: 'checkbox', checked: on, disabled: lk }),
        chip(p, { s: 'pending' }), h('b', {}, phaseLabel(p)), h('span', { class: 'muted' }, PHASES[p] ? PHASES[p].note : ''),
        lk && h('span', { class: 'badge warn' }, 'required'));
    }));
  }
  function body() {
    const sel = cfg.buildSelection ? cfg.buildSelection(S) : cfg.selection;
    return { action: cfg.action, selection: sel, phases: [...S.checked], params: S.params, options: S.options };
  }
  function refresh(now) {
    clearTimeout(S.timer);
    drawPhases();
    previewBox.textContent = 'Calculating…'; runBtn.disabled = true;
    S.timer = setTimeout(async () => {
      const seq = ++S.seq;
      const b = body();
      if (b.selection === null) { previewBox.replaceChildren(h('div', { class: 'blocked' }, 'Select at least one item')); return; }
      let plan;
      try { plan = await api.plan(b); } catch (e) { previewBox.textContent = e.message; return; }
      if (seq !== S.seq) return;
      S.plan = plan;
      if (cfg.mode !== 'none') {
        const ok = plan.items.filter((i) => i.phases);
        if (ok.length) {
          const u = new Set(); const lk = new Set();
          ok.forEach((i) => { i.phases.forEach((p) => u.add(p)); Object.keys(i.auto_added || {}).forEach((p) => lk.add(+p)); });
          S.checked = u; S.locked = lk; drawPhases();
        }
      }
      drawPreview();
    }, now ? 0 : 160);
  }
  function drawPreview() {
    const plan = S.plan, out = [];
    const single = plan.items.length === 1;
    plan.items.forEach((it) => {
      out.push(h('div', {}, h('b', {}, it.survey || '')));
      if (it.blocked) { out.push(h('div', { class: 'blocked' }, it.blocked)); return; }
      out.push(h('ul', {}, it.steps.map((s) => h('li', {},
        `${s.phase} ${s.label}: ${s.units} ${s.unit_kind}${s.units === 1 ? '' : 's'}`,
        s.preview.length ? h('span', { class: 'muted' }, ` (${s.preview.join(', ')}${s.units > s.preview.length ? ', …' : ''})`) : '',
        it.auto_added && it.auto_added[s.phase] != null && h('span', { class: 'badge warn', style: 'margin-left:6px' }, 'auto: ' + it.auto_added[s.phase]),
        s.clears ? h('span', { class: 'muted' }, ` · ${s.clears} files ${cfg.action === 'delete' ? 'to trash' : 'overwritten'}`) : ''))));
      if (it.moves) out.push(h('div', { class: 'muted' }, `${it.moves} file(s) will be moved back into place first`));
      (it.notes || []).forEach((n) => out.push(h('div', { class: 'muted' }, '• ' + n)));
      (it.warnings || []).forEach((w) => out.push(h('div', { class: 'warnbox' }, h('span', {}, w.msg),
        cfg.mode === 'range' && h('button', { class: 'sm', onclick: () => { const all = [...S.checked, ...w.phases]; const lo = Math.min(...all), hi = Math.max(...all); S.checked = new Set(); for (let p = lo; p <= hi; p++) S.checked.add(p); refresh(true); } }, 'Include them'))));
      if (single) out.push(h('div', { class: 'muted' }, `Total: ${it.files_total} files · ${it.clear_total} folders/files affected`));
    });
    previewBox.replaceChildren(...out);
    const word = plan.items.length === 1 ? plan.items[0].survey : 'DELETE';
    confirmBox.replaceChildren();
    if (cfg.danger && !plan.blocked) {
      confirmBox.append(h('span', {}, `Type ${word} to confirm:`), h('input', { type: 'text', style: 'width:180px', oninput: (e) => { S.confirm = e.target.value.trim(); runBtn.disabled = S.confirm !== word || S.busy; } }));
      runBtn.disabled = S.confirm.trim() !== word;
    } else runBtn.disabled = !!plan.blocked || !plan.plan_id;
  }
  runBtn.onclick = async () => {
    S.busy = true; runBtn.disabled = true;
    try {
      const r = await api.execute({ plan_id: S.plan.plan_id, hash: S.plan.hash, confirm: S.confirm });
      m.close();
      toast(r.deleted ? `Moved to trash (${r.deleted.length} survey${r.deleted.length > 1 ? 's' : ''})` : `Queued ${r.jobs.length} job${r.jobs.length > 1 ? 's' : ''}`);
      cfg.onDone && cfg.onDone(r);
    } catch (e) { toast(e.message); S.busy = false; if (e.status === 409) refresh(true); else runBtn.disabled = false; }
  };
  if (cfg.render) cfg.render(extra, S, () => refresh());
  refresh(true);
  return m;
}

// ---- phase params + unit picker (survey page "single" runs)
function renderParamsForm(host, S, phase, again) {
  const spec = PHASES[phase], rows = [];
  S.params[phase] = S.params[phase] || {};
  spec.params.forEach((p) => {
    if (S.params[phase][p.name] === undefined && p.default !== null && p.default !== undefined) {
      S.params[phase][p.name] = p.default;
    }
    const cur = S.params[phase][p.name];
    let inp;
    const set = (v) => { S.params[phase][p.name] = v; again(); };
    if (p.type === 'bool') inp = h('input', { type: 'checkbox', checked: cur ?? p.default ?? false, onchange: (e) => set(e.target.checked) });
    else if (p.type === 'multiselect' && p.choices && p.choices.length) {
      inp = h('div', { class: 'unitlist' }, p.choices.map((c) => h('label', {}, h('input', { type: 'checkbox', checked: (cur || []).includes(c), onchange: (e) => { const s = new Set(S.params[phase][p.name] || []); e.target.checked ? s.add(c) : s.delete(c); set([...s]); } }), c)));
    } else if (p.type === 'select') inp = h('select', { onchange: (e) => set(e.target.value) }, [h('option', { value: '' }, '(default)'), ...(p.choices || []).map((c) => h('option', { value: c, selected: (cur ?? p.default) === c }, c))]);
    else inp = h('input', { type: p.type === 'int' || p.type === 'float' ? 'number' : 'text', step: p.type === 'float' ? 'any' : '1', min: p.min, max: p.max, placeholder: p.default !== null && p.default !== undefined ? String(p.default) : 'pipeline default', value: cur ?? (p.default !== null && p.default !== undefined ? p.default : ''), oninput: (e) => set(e.target.value) });
    rows.push(h('label', { title: p.help || '' }, p.label), inp);
  });
  if (rows.length) host.append(h('div', { class: 'form' }, rows)); else host.append(h('div', { class: 'muted' }, 'This phase has no parameters.'));
}
function renderUnitPicker(host, S, cfg, again) {
  const all = h('input', { type: 'checkbox', checked: true });
  const list = h('div', { class: 'unitlist' }, cfg.items.map((n) => h('label', {}, h('input', { type: 'checkbox', checked: true, 'data-n': n, onchange: () => { S.units = new Set([...list.querySelectorAll('input:checked')].map((x) => x.dataset.n)); all.checked = S.units.size === cfg.items.length; again(); } }), n)));
  all.onchange = () => { list.querySelectorAll('input').forEach((x) => (x.checked = all.checked)); S.units = new Set(all.checked ? cfg.items : []); again(); };
  host.append(h('div', {}, h('label', { class: 'row' }, all, h('b', {}, `${cfg.kind}s (${cfg.items.length})`)), list));
}

// ---------------------------------------------------------------- pages
let stopPage = () => {};

async function pageList(root) {
  const V = { surveys: [], open: new Set(), detail: new Map(), sel: new Map() };
  const selOf = (s) => { if (!V.sel.has(s)) V.sel.set(s, { all: false, segs: new Set(), recs: new Set() }); return V.sel.get(s); };
  const mat = (s) => { const x = selOf(s), d = V.detail.get(s); if (x.all && d) { x.all = false; d.segments.forEach((g) => x.segs.add(g.name)); d.recordings.forEach((r) => { if (!r.segs.length) x.recs.add(r.name); }); } return x; };
  const recSel = (s, r) => { const x = selOf(s); return x.all || (r.segs.length ? r.segs.every((g) => x.segs.has(g)) : x.recs.has(r.name)); };
  const fix = (s) => { const x = selOf(s), d = V.detail.get(s); if (d && d.segments.length && d.segments.every((g) => x.segs.has(g.name)) && d.recordings.every((r) => r.segs.length || x.recs.has(r.name))) { x.all = true; x.segs.clear(); x.recs.clear(); } };
  const surveyState = (s) => { const x = selOf(s); return x.all ? 'all' : (x.segs.size || x.recs.size) ? 'some' : 'none'; };
  function payload() {
    const out = [];
    for (const [s, x] of V.sel) {
      if (x.all) { out.push({ survey: s }); continue; }
      const d = V.detail.get(s); if (!d) continue;
      const recordings = [], segments = [];
      d.recordings.forEach((r) => { if (!r.segs.length) { if (x.recs.has(r.name)) recordings.push(r.name); } else { const g = r.segs.filter((n) => x.segs.has(n)); if (g.length === r.segs.length) recordings.push(r.name); else segments.push(...g); } });
      if (recordings.length || segments.length) out.push({ survey: s, recordings, segments });
    }
    return out;
  }
  const count = () => payload().length;

  const rowsHost = h('tbody'); const btnRe = h('button', { class: 'primary', disabled: true }, 'Reprocess'); const btnDel = h('button', { class: 'danger', disabled: true }, 'Delete'); const info = h('span', { class: 'muted' });
  const after = () => { load(); };
  btnRe.onclick = () => openAction({ title: 'Reprocess', intro: 'Pick the phases to re-run. Outputs of the chosen phases are cleared (to trash) and rebuilt.', action: 'reprocess', mode: 'range', selection: payload(), runLabel: 'Reprocess', onDone: after });
  btnDel.onclick = () => {
    const ex = (host, S, again) => host.append(h('label', { class: 'row' }, h('input', { type: 'checkbox', onchange: (e) => { S.options.delete_insv = e.target.checked; again(); } }), 'Also delete raw .insv files (phase 0 only)'));
    openAction({ title: 'Delete', intro: 'Ticking a phase also selects every later phase. Files go to the trash and can be restored.', action: 'delete', mode: 'suffix', danger: true, selection: payload(), runLabel: 'Move to trash', render: ex, onDone: after });
  };
  const syncBtns = () => { const n = count(); btnRe.disabled = btnDel.disabled = n === 0; info.textContent = n ? `${n} survey${n > 1 ? 's' : ''} selected` : ''; };

  function render() {
    rowsHost.replaceChildren();
    V.surveys.forEach((sv) => {
      const s = sv.survey, st = surveyState(s), open = V.open.has(s);
      const cb = h('input', { type: 'checkbox', checked: st === 'all', indeterminate: st === 'some', onchange: (e) => { const x = selOf(s), d = V.detail.get(s); x.all = e.target.checked; x.segs.clear(); x.recs.clear(); if (x.all && d) { d.segments.forEach((g) => x.segs.add(g.name)); } render(); syncBtns(); } });
      rowsHost.append(h('tr', {},
        h('td', {}, cb), h('td', {}, h('span', { class: 'exp', onclick: async () => { open ? V.open.delete(s) : V.open.add(s); if (!open) V.detail.set(s, await api.survey(s)); render(); } }, open ? '▾' : '▸'), h('a', { href: '#/s/' + s }, h('b', {}, s))),
        h('td', {}, chips(sv.chips)), h('td', { class: 'muted' }, `${sv.recs} rec · ${sv.segs} seg`),
        h('td', {}, sv.job ? h('span', { class: 'badge warn' }, sv.job.status + ' · ' + sv.job.kind) : sv.failed ? h('span', { class: 'badge red' }, sv.failed + ' failed') : '',
          sv.last_run ? h('span', { class: 'muted', style: 'margin-left:6px' }, fmtTime(sv.last_run.started)) : ''),
        h('td', {}, h('a', { href: '#/s/' + s }, 'Open'))));
      if (open && V.detail.get(s)) {
        const d = V.detail.get(s);
        d.recordings.forEach((r) => {
          rowsHost.append(h('tr', { class: 'rechead' },
            h('td', {}, h('input', { type: 'checkbox', checked: recSel(s, r), onchange: (e) => { const x = mat(s); r.segs.forEach((g) => (e.target.checked ? x.segs.add(g) : x.segs.delete(g))); if (!r.segs.length) (e.target.checked ? x.recs.add(r.name) : x.recs.delete(r.name)); fix(s); render(); syncBtns(); } })),
            h('td', { colspan: 2 }, '▪ ' + r.name, r.insv && h('span', { class: 'badge', style: 'margin-left:6px' }, 'insv: ' + r.insv)),
            h('td', {}, chips(r.phases, [0, 1, 2])), h('td', { colspan: 2, class: 'err' }, ['0', '1', '2'].map((p) => r.phases[p].e).filter(Boolean).join(' · '))));
          r.segs.forEach((g) => {
            const sg = d.segments.find((q) => q.name === g);
            rowsHost.append(h('tr', { class: 'seg' },
              h('td', {}, h('input', { type: 'checkbox', checked: selOf(s).all || selOf(s).segs.has(g), onchange: (e) => { const x = mat(s); e.target.checked ? x.segs.add(g) : x.segs.delete(g); fix(s); render(); syncBtns(); } })),
              h('td', { colspan: 2 }, g), h('td', {}, chips({ ...r.phases, ...sg.phases })), h('td', { colspan: 2, class: 'err' }, ['3', '4'].map((p) => sg.phases[p].e).filter(Boolean).join(' · '))));
          });
        });
      }
    });
    if (!V.surveys.length) rowsHost.append(h('tr', {}, h('td', { colspan: 6, class: 'muted pad' }, 'No surveys yet. Use “+ New survey”.')));
    syncBtns();
  }
  async function load() {
    V.surveys = await api.surveys();
    for (const s of V.open) V.detail.set(s, await api.survey(s));
    render();
  }
  root.replaceChildren(h('h1', {}, 'Surveys'),
    h('div', { class: 'legend' }, ...['pending', 'running', 'incomplete', 'done', 'failed'].map((s) => h('span', { class: 'row' }, h('div', { class: 'chip s-' + s }), s)), h('span', {}, '· chips = phases 0 1 2 3 4')),
    h('div', { class: 'toolbar' }, btnRe, btnDel, info, h('div', { class: 'spacer', style: 'flex:1' }), h('a', { href: '#/new' }, h('button', {}, '+ Create new survey'))),
    h('div', { class: 'card' }, h('table', {}, h('thead', {}, h('tr', {}, h('th', { style: 'width:34px' }), h('th', {}, 'Survey'), h('th', {}, 'Phases'), h('th', {}, 'Size'), h('th', {}, 'Status'), h('th', {}))), rowsHost)));
  stopPage = poller(load, () => V.surveys.some((s) => s.job));
}

async function pageNew(root) {
  const [list, nxt] = await Promise.all([api.insv(), api.nextNumber()]);
  const S = { sel: new Set(list.filter((f) => !f.growing).map((f) => f.name)), no: String(nxt.next), phases: [0, 1, 2, 3, 4] };
  const numIn = h('input', { type: 'text', value: S.no, style: 'width:120px', inputmode: 'numeric', oninput: (e) => { e.target.value = e.target.value.replace(/\D/g, ''); S.no = e.target.value; } });
  const body = h('tbody');
  const btn = h('button', { class: 'primary' }, 'Review & start');
  const draw = () => {
    body.replaceChildren(...list.map((f) => h('tr', {},
      h('td', {}, h('input', { type: 'checkbox', checked: S.sel.has(f.name), disabled: f.growing, onchange: (e) => (e.target.checked ? S.sel.add(f.name) : S.sel.delete(f.name)) })),
      h('td', {}, f.name), h('td', {}, fmtSize(f.size)), h('td', { class: 'muted' }, fmtTime(f.mtime)),
      h('td', {}, f.growing && h('span', { class: 'badge warn' }, 'still copying'), f.used_in.length > 0 && h('span', { class: 'badge' }, 'already in ' + f.used_in.join(', '))))));
  };
  draw();
  btn.onclick = () => openAction({
    title: 'Create survey', action: 'create', mode: 'range', phases: [0, 1, 2, 3, 4], selection: [], runLabel: 'Start pipeline',
    intro: 'Untick phases to stop early. A new survey must start at phase 0.', options: { survey_no: S.no, insv: [...S.sel] },
    buildSelection: () => [], onDone: (r) => { location.hash = '#/s/' + r.jobs[0].survey; },
  });
  root.replaceChildren(h('h1', {}, 'Create new survey'),
    h('div', { class: 'card pad' }, h('div', { class: 'row' }, h('b', {}, 'Survey number'), 'survey', numIn, h('span', { class: 'muted' }, 'digits only; next free number is suggested')), ),
    h('h2', {}, `Insv files in inbox (${list.length})`),
    h('div', { class: 'toolbar' }, h('button', { class: 'sm', onclick: () => { list.forEach((f) => !f.growing && S.sel.add(f.name)); draw(); } }, 'Select all'), h('button', { class: 'sm', onclick: () => { S.sel.clear(); draw(); } }, 'Deselect all')),
    h('div', { class: 'card' }, h('table', {}, h('thead', {}, h('tr', {}, h('th', {}), h('th', {}, 'File'), h('th', {}, 'Size'), h('th', {}, 'Modified'), h('th', {}, 'Flags'))), body)),
    list.length ? '' : h('p', { class: 'muted' }, 'The inbox is empty.'), h('div', { class: 'toolbar', style: 'margin-top:14px' }, btn));
  const open = btn.onclick;
  btn.onclick = () => { if (!S.no) return toast('Enter a survey number'); if (!S.sel.size) return toast('Select at least one insv file'); open(); };
  stopPage = () => {};
}

async function pageSurvey(root, S) {
  const V = { d: null, jobId: null, logOff: 0, evOff: 0, events: [] };
  const head = h('div', {}), jobBox = h('div', {}), tables = h('div', {}), evBox = h('tbody');
  const logPre = h('pre', { class: 'log' });
  root.replaceChildren(h('div', { class: 'row' }, h('a', { href: '#/' }, '← Surveys')), head, jobBox, tables,
    h('h2', {}, 'Live events'), h('div', { class: 'card', style: 'max-height:260px;overflow:auto' }, h('table', {}, evBox)));
  const active = () => !!(V.d && V.d.job);
  const phaseUnits = (p) => p <= 2 ? { kind: 'recording', items: V.d.recordings.map((r) => r.name) } : { kind: 'segment', items: V.d.segments.map((g) => g.name) };
  const busy = () => active();

  function openPhase(p) {
    const u = phaseUnits(p);
    openAction({
      title: `Run: ${p} ${phaseLabel(p)}`, action: 'single', mode: 'none', phases: [p], selection: [{ survey: S }], runLabel: 'Run phase', units: u,
      intro: 'Runs only this phase, overwriting existing output of the chosen units.',
      buildSelection: (st) => { if (!st.units.size) return null; if (st.units.size === u.items.length) return [{ survey: S }]; return [{ survey: S, [p <= 2 ? 'recordings' : 'segments']: [...st.units] }]; },
      render: (host, st, again) => { renderUnitPicker(host, st, u, again); renderParamsForm(host, st, p, again); }, onDone: refresh,
    });
  }
  const resume = (action, label) => openAction({ title: label, action, mode: 'none', phases: [], selection: [{ survey: S }], runLabel: label, onDone: refresh,
    intro: action === 'resume_start' ? 'Re-runs every phase for the whole survey from a clean slate.' : 'Only failed / incomplete / pending files restart from the beginning of their phase; finished files are skipped.' });
  const retry = (key, name) => openAction({ title: 'Retry ' + name, action: 'resume_stopped', mode: 'none', phases: [], selection: [{ survey: S, [key]: [name] }], runLabel: 'Retry', onDone: refresh });

  function drawHead() {
    const d = V.d, failed = d.recordings.some((r) => Object.values(r.phases).some((x) => x.s === 'failed')) || d.segments.some((g) => Object.values(g.phases).some((x) => x.s === 'failed'));
    head.replaceChildren(h('div', { class: 'row' }, h('h1', { style: 'margin:0' }, S), chips(d.chips), h('button', { class: 'sm', onclick: async () => { await api.rescan(S); refresh(); toast('Rescanned'); } }, 'Rescan')),
      d.warnings.map((w) => h('div', { class: 'warnbox' }, w)),
      h('div', { class: 'phasebar' }, [0, 1, 2, 3, 4].map((p) => h('button', { disabled: busy(), onclick: () => openPhase(p) }, chip(p, d.chips[p]), phaseLabel(p)))),
      h('div', { class: 'toolbar' }, h('button', { disabled: busy(), onclick: () => resume('resume_stopped', 'Resume where it stopped') }, '⟳ Resume where it stopped'),
        h('button', { disabled: busy(), onclick: () => resume('resume_start', 'Resume from start') }, '↺ Resume from start'),
        failed && h('span', { class: 'badge red' }, 'failed items present'), busy() && h('span', { class: 'muted' }, 'A job is active for this survey')));
  }
  const dismissedJobs = new Set();
  function drawJob() {
    const j = V.d.job || (!dismissedJobs.has(V.d.last_job?.id) ? V.d.last_job : null);
    if (!j) { jobBox.replaceChildren(); return; }
    if (j.status === 'running' || j.status === 'queued' || j.status === 'cancelling') {
      const jp = V.d.chips;
      jobBox.replaceChildren(h('div', { class: 'card pad' },
        h('div', { class: 'row' },
          h('b', {}, `Job ${j.status} · ${j.kind}`),
          h('span', { class: 'muted' }, `phases ${j.phases.join(', ')} · ${fmtDur(j.started)}`),
          h('div', { style: 'flex:1' }),
          h('button', { class: 'sm danger', onclick: async () => { await api.cancel(j.id); refresh(); } }, 'Cancel job')
        ),
        h('div', { class: 'progress' }, h('i', { style: `width:${Math.round(100 * [0, 1, 2, 3, 4].reduce((a, p) => a + (jp[p].n[1] ? jp[p].n[0] / jp[p].n[1] : 0), 0) / 5)}%` })),
        logPre
      ));
    } else if (j.status === 'failed') {
      jobBox.replaceChildren(h('div', { class: 'card pad', style: 'border-left: 4px solid var(--red); margin-bottom: 14px' },
        h('div', { class: 'row' },
          h('b', { style: 'color: var(--red)' }, `✕ Job Failed (${j.kind || 'run'})`),
          h('span', { class: 'muted' }, `phases ${(j.phases || []).join(', ')} · ${j.error || 'exit code ' + j.exit_code}`),
          h('div', { style: 'flex:1' }),
          h('button', { class: 'sm ghost', onclick: () => { dismissedJobs.add(j.id); drawJob(); } }, '✕ Dismiss')
        ),
        h('div', { class: 'err', style: 'margin: 8px 0; font-family: monospace; white-space: pre-wrap' }, j.error || 'Process failed'),
        logPre
      ));
    } else if (j.status === 'done') {
      jobBox.replaceChildren(h('div', { class: 'card pad', style: 'border-left: 4px solid var(--grn); margin-bottom: 14px' },
        h('div', { class: 'row' },
          h('b', { style: 'color: var(--grn)' }, `✓ Job Completed Successfully (${j.kind || 'run'})`),
          h('span', { class: 'muted' }, `phases ${(j.phases || []).join(', ')} · finished in ${fmtDur(j.started, j.ended)}`),
          h('div', { style: 'flex:1' }),
          h('button', { class: 'sm ghost', onclick: () => { dismissedJobs.add(j.id); drawJob(); } }, '✕ Dismiss')
        ),
        logPre
      ));
    }
  }
  function drawTables() {
    const d = V.d, segBy = (r) => d.segments.filter((g) => g.rec === r.name);
    const rows = [];
    d.recordings.forEach((r) => {
      const err = ['0', '1', '2'].map((p) => r.phases[p].e).filter(Boolean).join(' · ');
      const bad = Object.values(r.phases).some((x) => x.s === 'failed' || x.s === 'incomplete');
      rows.push(h('tr', {}, h('td', {}, h('b', {}, r.name), r.insv && h('span', { class: 'badge', style: 'margin-left:6px' }, 'insv: ' + r.insv)), h('td', {}, chips(r.phases, [0, 1, 2])), h('td', { class: 'err' }, err), h('td', {}, bad && h('button', { class: 'sm', disabled: busy(), onclick: () => retry('recordings', r.name) }, 'Retry'))));
      segBy(r).forEach((g) => {
        const annBadge = g.ann === 'Complete' ? h('span', { class: 'badge green', style: 'margin-left:6px' }, 'annotated: Complete') :
                         g.ann === 'Incomplete' ? h('span', { class: 'badge amber', style: 'margin-left:6px' }, 'annotated: Incomplete') : null;
        const sNum = S.replace(/\D/g, '');
        const annBtn = h('a', { class: 'btn sm', href: `http://127.0.0.1:5000/?survey=${sNum}&vid=${g.name}`, target: '_blank', style: 'margin-left:6px;text-decoration:none' }, '✏ Annotate ↗');
        rows.push(h('tr', { class: 'seg' },
          h('td', {}, g.name, h('span', { class: 'muted' }, `  ${g.frames[0]}/${g.frames[1]} frames`), annBadge),
          h('td', {}, chips({ ...r.phases, ...g.phases })),
          h('td', { class: 'err' }, ['3', '4', '5'].map((p) => g.phases[p]?.e).filter(Boolean).join(' · ')),
          h('td', {},
            Object.values(g.phases).some((x) => x.s === 'failed' || x.s === 'incomplete') && h('button', { class: 'sm', disabled: busy(), onclick: () => retry('segments', g.name) }, 'Retry'),
            annBtn
          )
        ));
      });
    });
    const runs = [...d.runs].reverse().map((r) => h('tr', {}, h('td', {}, r.id), h('td', {}, (r.phases || []).join(', ')), h('td', {}, fmtTime(r.started)), h('td', {}, fmtDur(r.started, r.ended)), h('td', {}, h('span', { class: 'badge' + (r.result === 'failed' ? ' red' : '') }, r.result))));
    tables.replaceChildren(h('h2', {}, 'Recordings & segments'), h('div', { class: 'card' }, h('table', {}, h('thead', {}, h('tr', {}, h('th', {}, 'Name'), h('th', {}, 'Phases 0-5'), h('th', {}, 'Errors'), h('th', {}))), h('tbody', {}, rows))),
      h('h2', {}, 'Run history'), h('div', { class: 'card' }, runs.length ? h('table', {}, h('thead', {}, h('tr', {}, ['Run', 'Phases', 'Started', 'Duration', 'Result'].map((x) => h('th', {}, x)))), h('tbody', {}, runs)) : h('div', { class: 'pad muted' }, 'No runs recorded yet.')));
  }
  async function refresh() {
    try { V.d = await api.survey(S); } catch (e) { root.replaceChildren(h('p', { class: 'err' }, e.message), h('a', { href: '#/' }, '← back')); return; }
    drawHead(); drawJob(); drawTables();
    const activeOrLastJob = V.d.job || (!dismissedJobs.has(V.d.last_job?.id) ? V.d.last_job : null);
    if (activeOrLastJob) {
      if (V.jobId !== activeOrLastJob.id) { V.jobId = activeOrLastJob.id; V.logOff = 0; logPre.textContent = ''; }
      const l = await api.jobLog(V.jobId, V.logOff); V.logOff = l.offset;
      if (l.text) { const near = logPre.scrollTop + logPre.clientHeight >= logPre.scrollHeight - 20; logPre.textContent += l.text; if (near) logPre.scrollTop = logPre.scrollHeight; }
    }
    const e = await api.events(S, V.evOff); V.evOff = e.offset;
    if (e.events.length) { V.events.push(...e.events); V.events = V.events.slice(-200); evBox.replaceChildren(...V.events.slice().reverse().map((x) => h('tr', {}, h('td', { class: 'muted' }, new Date(x.ts * 1000).toLocaleTimeString()), h('td', {}, x.type), h('td', {}, x.phase ?? ''), h('td', {}, x.unit || ''), h('td', { class: x.level === 'error' ? 'err' : 'muted' }, x.msg || '')))); }
  }
  stopPage = poller(refresh, active);
}

// ---------------------------------------------------------------- header: jobs + trash
function viewJobLogModal(j) {
  const pre = h('pre', { class: 'log', style: 'max-height:400px;overflow:auto' }, 'Loading log...');
  const m = modal(`Job ${j.id} (${j.status})`, [
    h('div', { class: 'row', style: 'margin-bottom:8px' },
      h('b', {}, `${j.survey} · ${j.kind} · phases ${j.phases.join(',')}`),
      j.error && h('span', { class: 'badge red', style: 'margin-left:8px' }, j.error)
    ),
    pre
  ], [h('button', { onclick: () => m.close() }, 'Close')]);
  api.jobLog(j.id, 0).then((l) => {
    pre.textContent = l.text || '(empty log)';
  });
}

function jobsModal() {
  const box = h('div', {}); const m = modal('Jobs', box, [h('button', { onclick: () => m.close() }, 'Close')]);
  api.jobs().then((js) => box.replaceChildren(js.length ? h('table', {}, h('tbody', {}, js.map((j) => h('tr', {},
    h('td', {}, h('a', { href: '#/s/' + j.survey, onclick: () => m.close() }, j.survey)),
    h('td', {}, j.kind),
    h('td', {}, 'phases ' + j.phases.join(',')),
    h('td', {}, h('span', { class: 'badge' + (j.status === 'failed' ? ' red' : j.status === 'done' ? ' green' : '') }, j.status)),
    h('td', { class: 'muted' }, fmtTime(j.created)),
    h('td', {},
      ['queued', 'running'].includes(j.status) && h('button', { class: 'sm', onclick: async () => { await api.cancel(j.id); m.close(); } }, 'Cancel'),
      h('button', { class: 'sm ghost', style: 'margin-left:4px', onclick: () => viewJobLogModal(j) }, 'Log')
    )
  )))) : h('div', { class: 'muted' }, 'No jobs yet.')));
}
function trashModal() {
  const box = h('div', {}); const m = modal('Trash (restorable)', box, [h('button', { onclick: () => m.close() }, 'Close')]);
  const load = async () => {
    const t = await api.trash();
    box.replaceChildren(t.length ? h('table', {}, h('tbody', {}, t.map((x) => h('tr', {}, h('td', {}, x.label), h('td', { class: 'muted' }, `${x.items.length} item(s)`), h('td', { class: 'muted' }, 'expires ' + fmtTime(x.expires)),
      h('td', {}, h('button', { class: 'sm', onclick: async () => { const r = await api.restore(x.id); toast(r.skipped.length ? `Restored with ${r.skipped.length} skipped (already exist)` : 'Restored'); load(); } }, 'Restore'),
        h('button', { class: 'sm danger', style: 'margin-left:6px', onclick: async () => { if (confirm('Delete permanently?')) { await api.purge(x.id); load(); } } }, 'Delete forever'))))) ) : h('div', { class: 'muted' }, 'Trash is empty.'));
  };
  load();
}
async function headerPoll() {
  try {
    const js = await api.jobs(), act = js.filter((j) => ['queued', 'running', 'cancelling'].includes(j.status));
    $('#job-dot').classList.toggle('on', act.length > 0);
    $('#job-label').textContent = act.length ? `Jobs (${act.length} active)` : 'Jobs';
  } catch (_) {}
  setTimeout(headerPoll, document.hidden ? 8000 : 3000);
}

// ---------------------------------------------------------------- router
async function route() {
  stopPage(); stopPage = () => {};
  const root = $('#root'), hash = location.hash || '#/';
  try {
    if (hash.startsWith('#/s/')) await pageSurvey(root, hash.slice(4));
    else if (hash === '#/new') await pageNew(root);
    else await pageList(root);
  } catch (e) { root.replaceChildren(h('p', { class: 'err' }, e.message)); }
}
(async () => {
  PHASES = await api.phases();
  $('#btn-jobs').onclick = jobsModal; $('#btn-trash').onclick = trashModal;
  window.addEventListener('hashchange', route);
  headerPoll(); route();
})();
