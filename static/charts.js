// charts.js: small SVG charts, no libraries.
//   trendCharts()    -> one line chart per vital sign over time, with the normal range shaded
//   stackedColumns() -> alerts per day, stacked by kind (admin analytics)
//   stackedBars()    -> alerts per vital sign, stacked by kind (admin analytics)
// Every chart has a hover/keyboard tooltip and a "Show as table" view with the same numbers,
// so nothing depends on color or on hovering. Needs common.js.

const SVG_NS = 'http://www.w3.org/2000/svg';
const ALERT_KINDS = [
  { key: 'warning', label: 'Outside normal' },
  { key: 'critical', label: 'Critical' },
  { key: 'implausible', label: 'Likely entry error' }
];

function svgEl(tag, attrs, cls) {
  const n = document.createElementNS(SVG_NS, tag);
  for (const k in (attrs || {})) n.setAttribute(k, attrs[k]);
  if (cls) n.setAttribute('class', cls);
  return n;
}

// Clean round tick values covering [lo, hi]
function niceTicks(lo, hi, count) {
  if (lo === hi) { lo -= 1; hi += 1; }
  const raw = (hi - lo) / Math.max(1, count - 1);
  const mag = Math.pow(10, Math.floor(Math.log10(raw)));
  const step = [1, 2, 2.5, 5, 10].map(m => m * mag).find(s => s >= raw) || raw;
  const start = Math.floor(lo / step) * step;
  const ticks = [];
  for (let v = start; v <= hi + step * 0.001; v += step) ticks.push(Math.round(v * 1000) / 1000);
  if (ticks[ticks.length - 1] < hi) ticks.push(Math.round((ticks[ticks.length - 1] + step) * 1000) / 1000);
  return ticks;
}

function shortDate(d) { return d.toLocaleDateString([], { month: 'short', day: 'numeric' }); }

// One tooltip element per chart card, placed inside the card
function makeTip(card) {
  const tip = make('div', 'chart-tip');
  tip.hidden = true;
  card.appendChild(tip);
  return {
    show(lines, x, y) {
      tip.textContent = '';
      lines.forEach((line, i) => tip.appendChild(make(i === 0 ? 'b' : 'div', i === 0 ? '' : 'k', line)));
      tip.hidden = false;
      const cw = card.clientWidth;
      const left = Math.min(Math.max(8, x + 12), cw - tip.offsetWidth - 8);
      tip.style.left = left + 'px';
      tip.style.top = Math.max(4, y - tip.offsetHeight - 10) + 'px';
    },
    hide() { tip.hidden = true; }
  };
}

function tableView(rows, columns) {
  const d = make('details', 'table-view');
  d.appendChild(make('summary', '', 'Show as table'));
  const wrap = make('div', 'scroll');
  wrap.appendChild(simpleTable(rows, columns, 'history'));
  d.appendChild(wrap);
  return d;
}

// trend charts
// readings: rows from /patients/{mrn}/readings or /me/readings
// ranges:   from /reference/ranges for the patient's age and sex ({field: {low, high}})
function trendCharts(container, readings, ranges) {
  container.textContent = '';
  // Only current values: a reading replaced by a correction is not part of the trend
  const current = readings.filter(r => r.status !== 'corrected');
  let drawn = 0;
  for (const v of VITALS) {
    const rows = current.filter(r => r.field_name === v.key)
      .map(r => ({ ...r, when: parseDbTime(r.measured_at || r.timestamp) }))
      .sort((a, b) => a.when - b.when);
    if (!rows.length) continue;
    container.appendChild(trendCard(v, rows, ranges[v.key]));
    drawn++;
  }
  if (!drawn) container.appendChild(make('p', 'empty', 'No readings yet. Trends appear here once vital signs are filed.'));
}

function trendCard(vital, rows, range) {
  const unit = UNIT[vital.key];
  const card = make('div', 'chart-card');
  card.appendChild(make('h3', '', vital.short));

  // Values no real measurement could produce would flatten the whole chart: keep them in the table only
  const plotted = rows.filter(r => r.rule_severity !== 'implausible');
  const skipped = rows.length - plotted.length;

  const last = rows[rows.length - 1];
  const latest = make('div', 'sub');
  const big = make('span', 'latest', last.value + ' ');
  latest.appendChild(big);
  latest.appendChild(document.createTextNode(unit + ' latest · '));
  latest.appendChild(severityTag(last.rule_severity));
  card.appendChild(latest);

  let subText = range ? 'Shaded: normal range ' + range.low + '–' + range.high + ' ' + unit : 'No normal range on file';
  if (rows.length > 1 && plotted.length > 1) {
    const first = plotted[0].value, end = plotted[plotted.length - 1].value;
    subText += ' · ' + trendWords(first, end, range);
  }
  card.appendChild(make('div', 'sub', subText));

  if (plotted.length) {
    const chart = make('div', 'chart');
    chart.appendChild(drawTrend(plotted, range, unit, card));
    card.appendChild(chart);
  }
  if (skipped) card.appendChild(make('div', 'sub', skipped + ' likely entry error(s) appear in the table only.'));

  card.appendChild(tableView(rows.slice().reverse(), [
    ['When', r => formatWhen(r.measured_at || r.timestamp)],
    ['Value', r => r.value + ' ' + unit],
    ['Result', r => severityTag(r.rule_severity)]
  ]));
  return card;
}

// Plain-language progress: closer to or further from the normal range?
function trendWords(first, end, range) {
  if (!range) return end > first ? 'up since first reading' : end < first ? 'down since first reading' : 'unchanged';
  const dist = x => x < range.low ? range.low - x : x > range.high ? x - range.high : 0;
  const a = dist(first), b = dist(end);
  if (b === 0 && a === 0) return 'stayed in the normal range';
  if (b === 0) return 'now back in the normal range';
  if (b < a) return 'moving toward normal';
  if (b > a) return 'moving away from normal';
  return 'no change in distance from normal';
}

function drawTrend(rows, range, unit, card) {
  const W = 320, H = 150, L = 36, R = 26, T = 10, B = 22;
  const values = rows.map(r => r.value);
  let lo = Math.min(...values), hi = Math.max(...values);
  if (range) { lo = Math.min(lo, range.low); hi = Math.max(hi, range.high); }
  const pad = (hi - lo) * 0.08 || 1;
  const ticks = niceTicks(lo - pad, hi + pad, 4);
  const yMin = ticks[0], yMax = ticks[ticks.length - 1];
  const t0 = rows[0].when.getTime(), t1 = rows[rows.length - 1].when.getTime();
  const x = t => rows.length === 1 || t1 === t0 ? L + (W - L - R) / 2 : L + (t - t0) / (t1 - t0) * (W - L - R);
  const y = v => T + (yMax - v) / (yMax - yMin) * (H - T - B);

  const svg = svgEl('svg', { viewBox: `0 0 ${W} ${H}`, role: 'img',
    'aria-label': `${rows.length} readings from ${shortDate(rows[0].when)} to ${shortDate(rows[rows.length - 1].when)}` });

  if (range) {
    svg.appendChild(svgEl('rect', { x: L, width: W - L - R, y: y(range.high),
                                    height: Math.max(1, y(range.low) - y(range.high)) }, 'band'));
  }
  for (const tv of ticks) {
    svg.appendChild(svgEl('line', { x1: L, x2: W - R, y1: y(tv), y2: y(tv) }, tv === yMin ? 'baseline' : 'gridline'));
    const label = svgEl('text', { x: L - 6, y: y(tv) + 4, 'text-anchor': 'end' });
    label.textContent = tv;
    svg.appendChild(label);
  }
  // First and last date under the axis
  const dates = rows.length === 1 ? [rows[0]] : [rows[0], rows[rows.length - 1]];
  dates.forEach((r, i) => {
    const t = svgEl('text', { x: x(r.when.getTime()), y: H - 6,
      'text-anchor': rows.length === 1 ? 'middle' : (i === 0 ? 'start' : 'end') });
    t.textContent = shortDate(r.when);
    svg.appendChild(t);
  });

  if (rows.length > 1) {
    const d = rows.map((r, i) => (i ? 'L' : 'M') + x(r.when.getTime()).toFixed(1) + ' ' + y(r.value).toFixed(1)).join(' ');
    svg.appendChild(svgEl('path', { d }, 'series'));
  }
  const dots = rows.map(r => {
    const c = svgEl('circle', { cx: x(r.when.getTime()), cy: y(r.value), r: 4.5 },
                    'pt ' + (r.rule_severity === 'ok' ? '' : r.rule_severity));
    svg.appendChild(c);
    return c;
  });
  // Direct label on the latest point only
  const lastRow = rows[rows.length - 1];
  const endLabel = svgEl('text', { x: x(lastRow.when.getTime()) + 7, y: y(lastRow.value) - 7 });
  endLabel.textContent = lastRow.value;
  endLabel.style.fill = 'var(--ink)';
  endLabel.style.fontWeight = '600';
  svg.appendChild(endLabel);

  // Hover and keyboard layer: snaps to the nearest reading in time
  const cross = svgEl('line', { y1: T, y2: H - B, visibility: 'hidden' }, 'crosshair');
  svg.insertBefore(cross, svg.firstChild.nextSibling);
  const hit = svgEl('rect', { x: L - 10, y: 0, width: W - L - R + 20, height: H, fill: 'transparent', tabindex: 0 });
  hit.setAttribute('aria-label', 'Readings. Use left and right arrow keys to step through them.');
  svg.appendChild(hit);
  const tip = makeTip(card);
  let current = rows.length - 1;

  function showPoint(i) {
    current = i;
    const r = rows[i];
    const px = x(r.when.getTime());
    cross.setAttribute('x1', px); cross.setAttribute('x2', px);
    cross.setAttribute('visibility', 'visible');
    dots.forEach((d, j) => d.setAttribute('r', j === i ? 6 : 4.5));
    const box = svg.getBoundingClientRect(), cardBox = card.getBoundingClientRect();
    const scale = box.width / W;
    const lines = [r.value + ' ' + unit, formatWhen(r.measured_at || r.timestamp), SEVERITY_LABELS[r.rule_severity] || r.rule_severity];
    if (r.entered_by_name) lines.push('Entered by ' + r.entered_by_name);
    if (r.corrects_event_id) lines.push('Corrected value');
    tip.show(lines, box.left - cardBox.left + px * scale, box.top - cardBox.top + y(r.value) * scale);
  }
  function hideAll() {
    cross.setAttribute('visibility', 'hidden');
    dots.forEach(d => d.setAttribute('r', 4.5));
    tip.hide();
  }
  hit.addEventListener('pointermove', e => {
    const box = svg.getBoundingClientRect();
    const sx = (e.clientX - box.left) / box.width * W;
    let best = 0;
    rows.forEach((r, i) => { if (Math.abs(x(r.when.getTime()) - sx) < Math.abs(x(rows[best].when.getTime()) - sx)) best = i; });
    showPoint(best);
  });
  hit.addEventListener('pointerleave', hideAll);
  hit.addEventListener('focus', () => showPoint(current));
  hit.addEventListener('blur', hideAll);
  hit.addEventListener('keydown', e => {
    if (e.key === 'ArrowLeft') { showPoint(Math.max(0, current - 1)); e.preventDefault(); }
    if (e.key === 'ArrowRight') { showPoint(Math.min(rows.length - 1, current + 1)); e.preventDefault(); }
  });
  return svg;
}

function trendLegend() {
  const lg = make('div', 'legend');
  const items = [['line', 'Reading'], ['band', 'Normal range'], ['warning dot', 'Outside normal'], ['critical dot', 'Critical']];
  for (const [cls, text] of items) {
    const s = make('span'); s.appendChild(make('span', 'sw ' + cls)); s.appendChild(document.createTextNode(text));
    lg.appendChild(s);
  }
  return lg;
}

// stacked alert charts
function alertLegend() {
  const lg = make('div', 'legend');
  for (const k of ALERT_KINDS) {
    const s = make('span'); s.appendChild(make('span', 'sw ' + k.key)); s.appendChild(document.createTextNode(k.label));
    lg.appendChild(s);
  }
  return lg;
}

// Rect with only the far end rounded (4px): square at the baseline
function roundedEnd(x, y, w, h, r, vertical) {
  r = Math.min(r, vertical ? h : w, (vertical ? w : h) / 2);
  if (vertical) {
    return `M${x} ${y + h} V${y + r} Q${x} ${y} ${x + r} ${y} H${x + w - r} Q${x + w} ${y} ${x + w} ${y + r} V${y + h} Z`;
  }
  return `M${x} ${y} H${x + w - r} Q${x + w} ${y} ${x + w} ${y + r} V${y + h - r} Q${x + w} ${y + h} ${x + w - r} ${y + h} H${x} Z`;
}

// days: [{day: "2026-11-08", warning, critical, implausible, ...}]
function stackedColumns(card, days) {
  const W = Math.max(320, card.clientWidth - 32 || 640), H = 220, L = 34, R = 8, T = 12, B = 24, GAP = 2;
  const totals = days.map(d => ALERT_KINDS.reduce((s, k) => s + (d[k.key] || 0), 0));
  const ticks = niceTicks(0, Math.max(4, ...totals), 4);
  const yMax = ticks[ticks.length - 1];
  const y = v => T + (yMax - v) / yMax * (H - T - B);
  const slot = (W - L - R) / days.length;
  const bw = Math.min(24, slot * 0.6);

  const chart = make('div', 'chart');
  const svg = svgEl('svg', { viewBox: `0 0 ${W} ${H}`, role: 'img', 'aria-label': 'Alerts per day, stacked by kind' });
  for (const tv of ticks) {
    svg.appendChild(svgEl('line', { x1: L, x2: W - R, y1: y(tv), y2: y(tv) }, tv === 0 ? 'baseline' : 'gridline'));
    const t = svgEl('text', { x: L - 6, y: y(tv) + 4, 'text-anchor': 'end' }); t.textContent = tv; svg.appendChild(t);
  }
  const tip = makeTip(card);
  days.forEach((d, i) => {
    const cx = L + slot * i + slot / 2;
    const date = new Date(d.day + 'T00:00:00');
    if (i % Math.ceil(days.length / 7) === 0 || i === days.length - 1) {
      const t = svgEl('text', { x: cx, y: H - 6, 'text-anchor': 'middle' }); t.textContent = shortDate(date); svg.appendChild(t);
    }
    let base = 0;
    const present = ALERT_KINDS.filter(k => d[k.key] > 0);
    present.forEach((k, j) => {
      const v = d[k.key];
      const top = y(base + v), bottom = y(base);
      const isTop = j === present.length - 1;
      // The top segment gets the rounded end; each lower one leaves a 2px gap above itself
      const shape = isTop
        ? svgEl('path', { d: roundedEnd(cx - bw / 2, top, bw, bottom - top, 4, true) }, 'bar ' + k.key)
        : svgEl('rect', { x: cx - bw / 2, y: top + GAP, width: bw, height: Math.max(1, bottom - top - GAP) }, 'bar ' + k.key);
      shape.setAttribute('tabindex', 0);
      const lines = [totals[i] + ' alert' + (totals[i] === 1 ? '' : 's'), date.toLocaleDateString([], { dateStyle: 'medium' }),
                     ...ALERT_KINDS.map(kk => kk.label + ': ' + (d[kk.key] || 0))];
      const show = () => {
        const box = svg.getBoundingClientRect(), cb = card.getBoundingClientRect(), s = box.width / W;
        tip.show(lines, box.left - cb.left + cx * s, box.top - cb.top + top * s);
      };
      shape.addEventListener('pointerenter', show); shape.addEventListener('focus', show);
      shape.addEventListener('pointerleave', tip.hide); shape.addEventListener('blur', tip.hide);
      svg.appendChild(shape);
      base += v;
    });
  });
  chart.appendChild(svg);
  card.appendChild(alertLegend());
  card.appendChild(chart);
  card.appendChild(tableView(days.slice().reverse(), [
    ['Day', d => new Date(d.day + 'T00:00:00').toLocaleDateString([], { dateStyle: 'medium' })],
    ...ALERT_KINDS.map(k => [k.label, d => d[k.key] || 0]),
    ['Normal', d => d.ok || 0]
  ]));
}

// byField: {systolic_bp: {ok, warning, critical, implausible, unknown}, ...}
function stackedBars(card, byField) {
  const rows = VITALS.filter(v => byField[v.key]).map(v => ({ key: v.key, label: v.short, ...byField[v.key] }));
  if (!rows.length) { card.appendChild(make('p', 'empty', 'No readings yet.')); return; }
  const totals = rows.map(r => ALERT_KINDS.reduce((s, k) => s + (r[k.key] || 0), 0));
  const W = Math.max(320, card.clientWidth - 32 || 640), rowH = 34, L = 120, R = 40, T = 4;
  const H = T + rows.length * rowH + 22;
  const ticks = niceTicks(0, Math.max(4, ...totals), 5);
  const xMax = ticks[ticks.length - 1];
  const x = v => L + v / xMax * (W - L - R);
  const bh = 18;

  const chart = make('div', 'chart');
  const svg = svgEl('svg', { viewBox: `0 0 ${W} ${H}`, role: 'img', 'aria-label': 'Alerts by vital sign, stacked by kind' });
  for (const tv of ticks) {
    svg.appendChild(svgEl('line', { x1: x(tv), x2: x(tv), y1: T, y2: H - 20 }, tv === 0 ? 'baseline' : 'gridline'));
    const t = svgEl('text', { x: x(tv), y: H - 6, 'text-anchor': 'middle' }); t.textContent = tv; svg.appendChild(t);
  }
  const tip = makeTip(card);
  rows.forEach((r, i) => {
    const cy = T + i * rowH + rowH / 2;
    const name = svgEl('text', { x: L - 8, y: cy + 4, 'text-anchor': 'end' }); name.textContent = r.label;
    name.style.fill = 'var(--ink)'; svg.appendChild(name);
    let base = 0;
    const present = ALERT_KINDS.filter(k => r[k.key] > 0);
    present.forEach((k, j) => {
      const v = r[k.key];
      const x0 = x(base) + (j > 0 ? 2 : 0), x1 = x(base + v);
      const isEnd = j === present.length - 1;
      const shape = isEnd ? svgEl('path', { d: roundedEnd(x0, cy - bh / 2, Math.max(1, x1 - x0), bh, 4, false) }, 'bar ' + k.key)
                          : svgEl('rect', { x: x0, y: cy - bh / 2, width: Math.max(1, x1 - x0), height: bh }, 'bar ' + k.key);
      shape.setAttribute('tabindex', 0);
      const lines = [totals[i] + ' alert' + (totals[i] === 1 ? '' : 's'), r.label,
                     ...ALERT_KINDS.map(kk => kk.label + ': ' + (r[kk.key] || 0)), 'Normal: ' + (r.ok || 0)];
      const show = () => {
        const box = svg.getBoundingClientRect(), cb = card.getBoundingClientRect(), s = box.width / W;
        tip.show(lines, box.left - cb.left + x1 * s, box.top - cb.top + (cy - bh / 2) * s);
      };
      shape.addEventListener('pointerenter', show); shape.addEventListener('focus', show);
      shape.addEventListener('pointerleave', tip.hide); shape.addEventListener('blur', tip.hide);
      svg.appendChild(shape);
      base += v;
    });
    const total = svgEl('text', { x: x(totals[i]) + 6, y: cy + 4 }); total.textContent = totals[i];
    total.style.fill = 'var(--ink)'; svg.appendChild(total);
  });
  chart.appendChild(svg);
  card.appendChild(alertLegend());
  card.appendChild(chart);
  card.appendChild(tableView(rows, [
    ['Vital sign', r => r.label], ...ALERT_KINDS.map(k => [k.label, r => r[k.key] || 0]), ['Normal', r => r.ok || 0]
  ]));
}
