import { DeviationViewer, PALETTE } from './viewer.js';

const main = document.querySelector('#main');
const list = document.querySelector('#list');
const dialog = document.querySelector('#create');

const VERDICTS = {
  pass: 'Within tolerance',
  fail: 'Out of tolerance',
  inconclusive: 'Cannot tell from this scan',
};
const FEATURE_STATUS = {
  ok: ['OK', 'pass'],
  out: ['Out', 'fail'],
  missing: ['Missing', 'fail'],
  uncertain: ['Unclear', 'inconclusive'],
  not_seen: ['Not seen', 'soft'],
};

const state = { info: null, inspections: [], shown: null, viewer: null };

// ---------------------------------------------------------------- helpers

/** el('p', {class: 'x', onclick: f}, 'text', child) builds a DOM node; text is never parsed. */
function el(tag, attributes = {}, ...children) {
  const node = document.createElement(tag);
  for (const [name, value] of Object.entries(attributes)) {
    if (value === undefined || value === false || value === null) continue;
    if (name.startsWith('on')) node.addEventListener(name.slice(2), value);
    else if (value === true) node.setAttribute(name, '');
    else node.setAttribute(name, value);
  }
  node.append(...children.flat().filter((child) => child !== null && child !== undefined));
  return node;
}

function svg(tag, attributes = {}, ...children) {
  const node = document.createElementNS('http://www.w3.org/2000/svg', tag);
  for (const [name, value] of Object.entries(attributes)) {
    if (name.startsWith('on')) node.addEventListener(name.slice(2), value);
    else node.setAttribute(name, value);
  }
  node.append(...children);
  return node;
}

async function api(path, options) {
  let response;
  try {
    response = await fetch(path, options);
  } catch {
    throw new Error('The studio is not running. Start it again from the terminal.');
  }
  if (response.status === 204) return null;
  const body = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(body.error ?? `Request failed (${response.status}).`);
  return body;
}

const signed = (value, digits = 2) =>
  `${value < 0 ? '−' : '+'}${Math.abs(value).toFixed(digits)}`;
const when = (seconds) =>
  new Date(seconds * 1000).toLocaleString('en-GB', { dateStyle: 'medium', timeStyle: 'short' });
const fileUrl = (id, name) => `/api/inspections/${id}/files/${name}`;

function show(...content) {
  state.viewer?.dispose();
  state.viewer = null;
  main.replaceChildren(...content);
  main.scrollTop = 0;
}

// ---------------------------------------------------------------- routing

const go = (hash) => {
  if (location.hash === hash) route();
  else location.hash = hash;
};

async function route() {
  const [, kind, id] = location.hash.split('/');
  state.shown = kind === 'inspection' ? id : null;
  state.drawn = null;
  try {
    if (kind === 'inspection') await showInspection(id);
    else if (kind === 'part') await showTrend(id);
    else showWelcome();
  } catch (error) {
    show(el('section', { class: 'centre' }, el('h2', {}, 'This page could not be opened'), el('p', {}, error.message)));
  }
  drawList();
}

async function refresh() {
  try {
    state.inspections = await api('/api/inspections');
    drawList();
    const current = state.inspections.find((i) => i.id === state.shown);
    // Redraw only when something changed, or the 3D view would reset under the user.
    if (current && state.drawn !== version(current)) await showInspection(current.id);
  } catch (error) {
    console.warn(error);
  } finally {
    setTimeout(refresh, 1200);
  }
}

const version = (i) => [i.id, i.status, i.progress, i.stage].join('|');

// ---------------------------------------------------------------- sidebar

function drawList() {
  if (!state.inspections.length) {
    list.replaceChildren(el('p', { class: 'soft', style: 'padding: 0 8px' }, 'Inspections will be listed here.'));
    return;
  }
  list.replaceChildren(...state.inspections.map((i) => {
    const mark = i.status === 'done' ? i.verdict : i.status;
    const note = { done: VERDICTS[i.verdict], error: 'Failed' }[i.status] ?? `${i.stage} ${i.progress}%`;
    return el('button', {
      type: 'button', class: 'entry', 'aria-current': String(i.id === state.shown),
      onclick: () => go(`#/inspection/${i.id}`),
    }, el('i', { class: `is-${mark}` }), el('b', {}, i.title), el('span', {}, `${note} · ${i.part_name}`));
  }));
}

// ---------------------------------------------------------------- welcome

function showWelcome() {
  const message = el('p', { class: 'alert', role: 'alert' });
  show(el('section', { class: 'centre' },
    el('h2', {}, 'Compare a real part with its CAD model'),
    el('p', {}, 'Give a STEP file and a 3D scan, or a video of the part taken with a phone. You get a map of where the part differs, the size and position of every hole, and a verdict.'),
    el('div', { class: 'actions' },
      el('button', { type: 'button', class: 'primary', onclick: openDialog }, 'New inspection'),
      el('a', { class: 'button', href: '/mat.pdf?size=a4', target: '_blank' }, 'Print the scale mat (A4)')),
    el('div', {}, el('h3', {}, 'Or try a virtual bracket'), el('p', { class: 'soft' }, 'Each one is scanned by a simulated camera and has a known defect to find.')),
    el('div', { class: 'demos' }, state.info.demos.map((demo) =>
      el('button', { type: 'button', class: 'row', onclick: (event) => startDemo(demo.key, event.currentTarget, message) },
        el('b', {}, demo.title), el('span', { class: 'soft' }, 'Inspect'), el('small', {}, demo.description)))),
    message));
}

async function startDemo(key, button, message) {
  button.disabled = true;
  button.children[1].textContent = 'Scanning…';
  try {
    const { id } = await api(`/api/demo/${key}`, { method: 'POST' });
    go(`#/inspection/${id}`);
  } catch (error) {
    message.textContent = error.message;
    button.disabled = false;
    button.children[1].textContent = 'Inspect';
  }
}

// ---------------------------------------------------------------- one inspection

async function showInspection(id) {
  const inspection = await api(`/api/inspections/${id}`);
  if (state.shown !== id) return;
  state.drawn = version(inspection);
  if (inspection.status === 'done') showResult(inspection);
  else if (inspection.status === 'waiting') showPhoneInvite(inspection);
  else if (inspection.status === 'error') showFailure(inspection);
  else showProgress(inspection);
}

function showProgress(inspection) {
  const existing = main.querySelector(`[data-progress="${inspection.id}"]`);
  if (existing) {
    existing.querySelector('.bar i').style.width = `${inspection.progress}%`;
    existing.querySelector('.bar').setAttribute('aria-valuenow', inspection.progress);
    existing.querySelector('output').textContent = inspection.stage;
    return;
  }
  show(el('section', { class: 'centre', 'data-progress': inspection.id },
    el('h2', {}, inspection.title),
    el('div', { class: 'bar', role: 'progressbar', 'aria-valuemin': 0, 'aria-valuemax': 100, 'aria-valuenow': inspection.progress },
      el('i', { style: `width:${inspection.progress}%` })),
    el('output', {}, inspection.stage)));
}

function showFailure(inspection) {
  show(el('section', { class: 'centre' },
    el('h2', {}, inspection.title),
    el('p', { class: 'fail' }, inspection.error),
    el('div', { class: 'actions' },
      el('button', { type: 'button', class: 'primary', onclick: openDialog }, 'Try again with other files'),
      deleteButton(inspection))));
}

function showPhoneInvite(inspection) {
  show(el('section', { class: 'centre' },
    el('h2', {}, 'Scan this code with the phone'),
    el('img', { class: 'qr', src: `/api/inspections/${inspection.id}/qr.svg`, alt: 'QR code that opens the upload page on a phone' }),
    el('p', {}, 'Phone and computer must be on the same Wi-Fi. Put the part on the printed mat, then film a slow turn around it from the side and one from above.'),
    el('div', { class: 'actions' },
      el('a', { class: 'button', href: '/mat.pdf?size=a4', target: '_blank' }, 'Print the mat (A4)'),
      el('a', { class: 'button', href: '/mat.pdf?size=a3', target: '_blank' }, 'Print the mat (A3)'),
      deleteButton(inspection)),
    inspection.inputs.length ? el('p', { class: 'soft' }, `${inspection.inputs.length} files received so far.`) : null));
}

function deleteButton(inspection) {
  return el('button', {
    type: 'button', class: 'button danger',
    onclick: async () => {
      if (!confirm(`Delete “${inspection.title}” and its files? This cannot be undone.`)) return;
      try {
        await api(`/api/inspections/${inspection.id}`, { method: 'DELETE' });
        state.inspections = state.inspections.filter((i) => i.id !== inspection.id);
        go('#/');
      } catch (error) {
        alert(error.message);
      }
    },
  }, 'Delete');
}

function showResult(inspection) {
  const { summary } = inspection;
  const tolerance = summary.settings.tolerance_mm;
  const probe = el('div', { class: 'probe', hidden: true });
  const view = el('div', { class: 'view' });
  const stage = el('section', { class: 'stage', 'aria-label': '3D view' }, view, probe);
  const panel = el('section', { class: 'panel', 'aria-label': 'Result' });
  show(el('div', { class: 'result' }, stage, panel));

  const viewer = new DeviationViewer(view, {
    onProbe(hit) {
      probe.hidden = !hit;
      if (!hit) return;
      probe.textContent = Number.isNaN(hit.deviation) ? 'Not scanned' : `${signed(hit.deviation)} mm`;
      probe.style.left = `${hit.x}px`;
      probe.style.top = `${hit.y}px`;
    },
  });
  state.viewer = viewer;
  viewer.setTolerance(tolerance);
  viewer.load({ cad: fileUrl(inspection.id, 'cad_heatmap.ply'), scan: fileUrl(inspection.id, 'scan_heatmap.ply') })
    .then(() => {
      if (state.viewer !== viewer) return;
      stage.querySelector('[name=exaggeration]').max = viewer.maxExaggeration;
      viewer.setPins(summary.defects.slice(0, 12).map((defect, index) => ({
        position: defect.position, label: String(index + 1),
        title: `${signed(defect.peak_mm)} mm`, onClick: () => viewer.focus(defect.position),
      })));
    })
    .catch(() => stage.append(el('p', { class: 'centre fail' }, 'The 3D model could not be loaded.')));
  const photo = inspection.files.includes('splat.ply') ? splatLoader(viewer, inspection) : null;
  stage.append(toolbar(viewer, tolerance, photo));
  panel.append(...resultPanel(inspection, viewer));
}

/** Loads the photorealistic view the first time it is asked for. */
function splatLoader(viewer, inspection) {
  // One unit of the splat file is 100 mm (see photos/neural.py).
  const transform = inspection.summary.scan.transform.map((row, i) =>
    i < 3 ? [...row.slice(0, 3).map((value) => value * 100), row[3]] : row);
  let loading = null;
  return () => {
    loading ??= viewer.loadPhoto(fileUrl(inspection.id, 'splat.ply'), transform);
    return loading;
  };
}

function toolbar(viewer, tolerance, loadPhoto) {
  const limit = [el('span'), el('span', {}, 'as drawn'), el('span')];
  const writeLimit = (value) => {
    limit[0].textContent = `−${(2 * value).toFixed(1)} mm missing`;
    limit[2].textContent = `extra +${(2 * value).toFixed(1)} mm`;
  };
  writeLimit(tolerance);
  const toleranceText = el('output', {}, `±${tolerance.toFixed(2)} mm`);
  const exaggerationText = el('output', {}, 'off');
  const stops = PALETTE.map(([at, r, g, b]) => `rgb(${r} ${g} ${b}) ${(at + 1) * 50}%`).join(',');
  const choices = [['cad', 'CAD'], ['scan', 'Scan'], ['both', 'Both']];
  if (loadPhoto) choices.push(['photo', 'Photo']);
  const layers = choices.map(([key, label]) =>
    el('button', {
      type: 'button', 'aria-pressed': String(key === 'cad'),
      onclick: (event) => {
        layers.forEach((button) => button.setAttribute('aria-pressed', String(button === event.currentTarget)));
        viewer.setLayer(key);
        if (key !== 'photo') return;
        const button = event.currentTarget;
        button.textContent = 'Loading…';
        loadPhoto()
          .catch((error) => console.error(error))
          .finally(() => { button.textContent = label; });
      },
    }, label));
  return el('div', { class: 'toolbar' },
    el('fieldset', {}, 'Show', el('div', { class: 'segmented' }, layers)),
    el('label', {}, el('span', {}, 'Colour for a tolerance of ', toleranceText),
      el('input', {
        type: 'range', min: -2, max: 1, step: 0.01, value: Math.log10(tolerance),
        oninput: (event) => {
          const value = 10 ** Number(event.target.value);
          toleranceText.textContent = `±${value.toFixed(2)} mm`;
          writeLimit(value);
          viewer.setTolerance(value);
        },
      })),
    el('label', {}, el('span', {}, 'Exaggerate errors: ', exaggerationText),
      el('input', {
        type: 'range', name: 'exaggeration', min: 0, max: 20, step: 1, value: 0,
        oninput: (event) => {
          const factor = Number(event.target.value);
          exaggerationText.textContent = factor ? `${factor}×` : 'off';
          viewer.setExaggeration(factor);
        },
      })),
    el('div', { class: 'legend' }, el('i', { style: `background:linear-gradient(90deg,${stops})` }), el('div', {}, limit)));
}

function resultPanel(inspection, viewer) {
  const { summary } = inspection;
  const s = summary.statistics;
  const facts = [
    ['Surface within tolerance', `${s.conformity_pct.toFixed(1)}%`],
    ['Surface scanned', `${s.coverage_pct.toFixed(0)}%`],
    ['Typical range', `${signed(s.min_mm)} to ${signed(s.max_mm)}`],
    // Missing in inspections made before this was measured.
    ['Overall size', s.overall_size_error_pct === undefined ? '–' : `${signed(s.overall_size_error_pct)}%`],
    ['Tolerance', `±${summary.settings.tolerance_mm} mm`],
    ['Uncertainty', `±${s.uncertainty_mm.toFixed(2)} mm`],
  ];
  const downloads = [['report.html', 'Report'], ['cad_heatmap.ply', 'CAD heatmap'], ['scan_heatmap.ply', 'Scan heatmap'], ['summary.json', 'Data (JSON)'], ['splat.ply', 'Photorealistic model']];
  return [
    el('div', {}, el('h2', {}, inspection.title), el('p', { class: 'soft' }, `${inspection.part_name} · ${when(inspection.created)}`)),
    inspection.stage ? el('p', { class: 'soft' }, `${inspection.stage}…`) : null,
    el('div', { class: 'verdict' }, el('strong', { class: summary.verdict }, VERDICTS[summary.verdict]),
      el('ul', {}, summary.reasons.map((reason) => el('li', {}, reason))),
      summary.warnings.map((warning) => el('p', { class: 'soft' }, warning))),
    el('div', { class: 'actions' },
      el('a', { class: 'primary', href: fileUrl(inspection.id, 'report.html'), target: '_blank' }, 'Open the report'),
      el('a', { class: 'button', href: `#/part/${inspection.part_id}` }, 'Trend for this part')),
    el('dl', { class: 'facts' }, facts.map(([name, value]) => el('div', {}, el('dt', {}, name), el('dd', {}, value)))),
    summary.defects.length ? el('div', {}, el('h3', {}, 'Surface defects'), el('div', { class: 'rows' },
      summary.defects.map((d, index) => el('button', { type: 'button', class: 'row', onclick: () => viewer.focus(d.position) },
        el('b', {}, `${index + 1}. ${d.kind === 'excess' ? 'Extra' : 'Missing'} material`), el('span', { class: d.needs_check ? 'inconclusive' : 'fail' }, `${signed(d.peak_mm)} mm`),
        el('small', {}, `${(d.area_mm2 / 100).toFixed(1)} cm² on ${d.where}${d.needs_check ? ', check by eye' : ''}`))))) : null,
    el('div', {}, el('h3', {}, 'Holes, bosses and planes'), el('div', { class: 'rows' },
      summary.features.map((feature) => featureRow(feature, viewer)))),
    el('div', {}, el('h3', {}, 'Files'), el('div', { class: 'actions', style: 'margin-top:8px' },
      downloads.filter(([name]) => inspection.files.includes(name)).map(([name, label]) =>
        el('a', { class: 'button', href: fileUrl(inspection.id, name), download: name }, label)),
      deleteButton(inspection))),
  ].filter(Boolean);
}

function featureRow(feature, viewer) {
  const [label, tone] = FEATURE_STATUS[feature.status];
  const details = feature.measurements.map((m) => {
    const unit = m.unit === 'deg' ? '°' : ' mm';
    return m.nominal
      ? `${m.label} ${m.measured.toFixed(2)}${unit}, drawn ${m.nominal.toFixed(2)}${unit}`
      : `${m.label} ${signed(m.measured)}${unit}`;
  });
  return el('button', { type: 'button', class: 'row', onclick: () => viewer.focus(feature.position) },
    el('b', {}, feature.name), el('span', { class: tone }, label),
    el('small', {}, details.length ? details.join(' · ') : feature.message));
}

// ---------------------------------------------------------------- trend

async function showTrend(partId) {
  const trend = await api(`/api/parts/${partId}/trend`);
  const name = state.inspections.find((i) => i.part_id === partId)?.part_name ?? 'this part';
  show(el('section', { class: 'trend' },
    el('div', {}, el('h2', {}, `How ${name} changes over time`),
      el('p', { class: 'soft' }, `${trend.inspected} inspected. The capability index Cpk says how safely production stays inside the tolerance: 1.33 or more is good, below 1 bad parts are expected. It needs at least 5 parts.`)),
    trend.dimensions.length ? trend.dimensions.map(trendCard) : el('p', {}, 'No dimension has been measured yet.')));
}

function trendCard(dimension) {
  const verdict = dimension.cpk === null
    ? el('span', { class: 'soft' }, `Cpk needs ${Math.max(0, 5 - dimension.samples.length)} more parts`)
    : el('b', { class: dimension.capable ? 'pass' : 'fail' }, `Cpk ${dimension.cpk.toFixed(2)}`);
  return el('article', {}, el('header', {}, el('h3', {}, dimension.name), verdict), trendChart(dimension));
}

function trendChart({ samples, tolerance, one_sided: oneSided, mean }) {
  const [width, height, left, right, top, bottom] = [900, 170, 62, 74, 12, 12];
  const reach = 1.15 * Math.max(tolerance, ...samples.map((s) => Math.abs(s.deviation) + s.uncertainty));
  const low = oneSided ? 0 : -reach;
  const x = (i) => left + ((width - left - right) * (i + 0.5)) / samples.length;
  const y = (v) => top + ((height - top - bottom) * (reach - v)) / (reach - low);
  const line = (value, label, style) => [
    svg('line', { x1: left, x2: width - right, y1: y(value), y2: y(value), ...style }),
    svg('text', { x: left - 8, y: y(value) + 4, 'text-anchor': 'end', 'font-size': 12, fill: '#586461' }, label),
  ];
  const limit = { stroke: '#a5261f', 'stroke-dasharray': '5 4' };
  return svg('svg', { viewBox: `0 0 ${width} ${height}`, role: 'img', 'aria-label': `Deviation of ${samples.length} parts in millimetres` },
    ...line(tolerance, `+${tolerance}`, limit),
    ...(oneSided ? [] : line(-tolerance, `−${tolerance}`, limit)),
    ...line(0, '0 mm', { stroke: '#d6dbd7' }),
    svg('line', { x1: left, x2: width - right, y1: y(mean), y2: y(mean), stroke: '#1d4f91', 'stroke-width': 1.5 }),
    svg('text', { x: width - right + 8, y: y(mean) + 4, 'font-size': 12, fill: '#1d4f91' }, `mean ${signed(mean)}`),
    ...samples.map((s, i) => svg('g', { class: 'dot', onclick: () => go(`#/inspection/${s.id}`) },
      svg('title', {}, `${s.title}: ${signed(s.deviation)} ± ${s.uncertainty.toFixed(2)} mm`),
      svg('line', { x1: x(i), x2: x(i), y1: y(s.deviation + s.uncertainty), y2: y(Math.max(low, s.deviation - s.uncertainty)), stroke: '#9fb3cd', 'stroke-width': 2 }),
      svg('circle', { cx: x(i), cy: y(s.deviation), r: 5, fill: Math.abs(s.deviation) > tolerance ? '#a5261f' : '#1d4f91' }))));
}

// ---------------------------------------------------------------- new inspection

function openDialog() {
  const { info } = state;
  const alertText = el('p', { class: 'alert', role: 'alert' });
  const submit = el('button', { class: 'primary' }, 'Start');
  const photoTypes = info.photos_unavailable ? [] : info.photo_types;
  const files = el('input', { type: 'file', name: 'files', multiple: true, accept: [...info.scan_types, ...photoTypes].join(',') });
  const source = el('select', { name: 'source' },
    [['unknown', 'Not sure'], ['photogrammetry', 'Photos or video'], ['lidar', 'Phone LiDAR'], ['structured_light', 'Industrial scanner']]
      .map(([value, label]) => el('option', { value }, label)));
  files.addEventListener('change', () => {
    const first = files.files[0]?.name.toLowerCase() ?? '';
    if (info.photo_types.some((type) => first.endsWith(type))) source.value = 'photogrammetry';
  });
  const phone = el('input', { type: 'checkbox', name: 'from_phone', value: 'true', style: 'width:auto' });
  phone.addEventListener('change', () => {
    filesField.hidden = phone.checked;
    if (phone.checked) source.value = 'photogrammetry';
  });
  const filesField = el('label', { class: 'field' }, el('span', {}, '3D scan, photos or video'), files,
    el('small', {}, info.photos_unavailable ?? 'One scan (PLY, OBJ, STL…), or a video or 20+ photos of the part on the printed mat.'));
  const canUsePhone = info.lan && !info.photos_unavailable;
  const form = el('form', { method: 'dialog' },
    el('h2', { id: 'create-title' }, 'New inspection'),
    el('label', { class: 'field' }, el('span', {}, 'CAD model'), el('input', { type: 'file', name: 'step', accept: '.step,.stp', required: true })),
    canUsePhone ? el('label', {}, phone, ' Film the part with my phone now') : null,
    filesField,
    el('div', { class: 'pair' },
      el('label', { class: 'field' }, el('span', {}, 'Tolerance (± mm)'), el('input', { type: 'number', name: 'tolerance_mm', value: '1', min: '0.01', step: 'any', required: true })),
      el('label', { class: 'field' }, el('span', {}, 'How it was scanned'), source)),
    el('div', { class: 'pair' },
      el('label', { class: 'field' }, el('span', {}, 'Name'), el('input', { name: 'title', placeholder: 'Serial number, batch…' })),
      el('label', { class: 'field' }, el('span', {}, 'Unit of the scan'), el('select', { name: 'scan_units' },
        [['auto', 'Work it out'], ['mm', 'Millimetres'], ['cm', 'Centimetres'], ['m', 'Metres'], ['in', 'Inches']]
          .map(([value, label]) => el('option', { value }, label))))),
    canUsePhone || info.photos_unavailable ? null : el('small', { class: 'soft' }, 'To film with a phone, start the studio with: cadmatch studio --lan'),
    alertText,
    el('div', { class: 'dialog-actions' }, el('button', { type: 'button', class: 'button', onclick: () => dialog.close() }, 'Cancel'), submit));
  form.addEventListener('submit', async (event) => {
    event.preventDefault();
    submit.disabled = true;
    submit.textContent = 'Uploading…';
    alertText.textContent = '';
    try {
      const { id } = await api('/api/inspections', { method: 'POST', body: new FormData(form) });
      dialog.close();
      go(`#/inspection/${id}`);
    } catch (error) {
      alertText.textContent = error.message;
    } finally {
      submit.disabled = false;
      submit.textContent = 'Start';
    }
  });
  dialog.replaceChildren(form);
  dialog.showModal();
}

// ---------------------------------------------------------------- start

document.querySelector('#new').addEventListener('click', openDialog);
window.addEventListener('hashchange', route);
state.info = await api('/api/info');
state.inspections = await api('/api/inspections');
await route();
refresh();
