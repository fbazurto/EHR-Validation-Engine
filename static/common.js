// common.js: helpers shared by every page.
// Everything that comes from the server is put on the page with textContent, never as HTML.

// The rows of the vitals flowsheet, in the order a nurse would usually chart them.
// key matches field_name in the database.
const VITALS = [
  { key: 'systolic_bp',       label: 'BP systolic',  short: 'Systolic BP',      unit: 'mmHg' },
  { key: 'diastolic_bp',      label: 'BP diastolic', short: 'Diastolic BP',     unit: 'mmHg' },
  { key: 'heart_rate',        label: 'Pulse',        short: 'Pulse',            unit: 'bpm' },
  { key: 'respiratory_rate',  label: 'Resp',         short: 'Respiratory rate', unit: 'breaths/min' },
  { key: 'oxygen_saturation', label: 'SpO₂',         short: 'SpO₂',             unit: '%' },
  { key: 'temperature_f',     label: 'Temp',         short: 'Temperature',      unit: 'temp' }
];
const SHORT = Object.fromEntries(VITALS.map(v => [v.key, v.short]));
const UNIT = { systolic_bp: 'mmHg', diastolic_bp: 'mmHg', heart_rate: 'bpm', respiratory_rate: 'breaths/min',
               oxygen_saturation: '%', temperature_f: '°F' };

const DUPLICATE_LABELS = {
  not_checked: 'Not checked', not_duplicate: 'No repeat found', possible_duplicate: 'Possible repeat',
  probable_duplicate: 'Probable repeat', exact_duplicate: 'Exact repeat'
};
const SEVERITY_LABELS = {
  ok: 'Normal', warning: 'Outside normal', critical: 'Critical', implausible: 'Likely entry error', unknown: 'No range'
};
const ROLE_SHORT = { physician: 'Physician/NP/PA', rn: 'RN', lvn: 'LVN', cna: 'CNA', patient: 'Patient', admin: 'Admin' };
const REASON_LABELS = {
  wrong_value: 'Wrong value typed', wrong_unit: 'Wrong unit',
  wrong_vital: 'Wrong vital sign selected', wrong_patient: 'Filed on the wrong patient'
};

function el(id) { return document.getElementById(id); }

function make(tag, cls, text) {
  const node = document.createElement(tag);
  if (cls) node.className = cls;
  if (text !== undefined && text !== null) node.textContent = text;
  return node;
}

// Calls the API. On 401 (not logged in / session expired) goes to the login page.
// Returns the parsed JSON; throws an Error whose message is the server's explanation.
async function api(path, options = {}) {
  const init = { method: options.method || 'GET', headers: {}, credentials: 'same-origin' };
  if (options.body !== undefined) {
    init.headers['Content-Type'] = 'application/json';
    init.body = JSON.stringify(options.body);
  }
  const res = await fetch(path, init);
  if (res.status === 401 && !options.allow401) {
    location.href = '/login?expired=1';
    throw new Error('Your session has ended. Please log in again.');
  }
  let data = null;
  try { data = await res.json(); } catch (e) { /* empty body */ }
  if (!res.ok) {
    const err = new Error(explain(data, res.status));
    err.status = res.status;
    err.detail = data && data.detail;
    throw err;
  }
  return data;
}

// Turns FastAPI error bodies into one readable sentence
function explain(data, status) {
  if (!data || data.detail === undefined) return 'Something went wrong (' + status + ').';
  const d = data.detail;
  if (typeof d === 'string') return d;
  if (Array.isArray(d)) {
    return d.map(e => {
      const field = (e.loc || []).slice(-1)[0];
      return (field ? field.replace(/_/g, ' ') + ': ' : '') + e.msg;
    }).join(' ');
  }
  if (d.message) return d.message;
  return 'Something went wrong (' + status + ').';
}

// Fills the app bar with the logged-in user, a logout button, and links for their role
async function loadUserBar(container) {
  const me = await api('/auth/me');
  container.textContent = '';
  const nav = make('div', 'nav');
  if (me.role === 'admin') {
    for (const [href, text] of [['/', 'Chart'], ['/admin', 'Admin']]) {
      const a = make('a', '', text); a.href = href;
      if (location.pathname === href) a.setAttribute('aria-current', 'page');
      nav.appendChild(a);
    }
  }
  const who = make('div', 'who');
  who.appendChild(nav);
  const name = make('span', '', me.first_name + ' ' + me.last_name);
  name.appendChild(make('span', 'role', ' · ' + (ROLE_SHORT[me.role] || me.role)));
  who.appendChild(name);
  const out = make('button', '', 'Log out');
  out.addEventListener('click', async () => {
    try { await api('/auth/logout', { method: 'POST', allow401: true }); } catch (e) { /* already logged out */ }
    location.href = '/login';
  });
  who.appendChild(out);
  container.appendChild(who);
  return me;
}

// dates and ages
function ageFromDob(dobText) {
  if (!dobText) return null;
  const dob = new Date(dobText + 'T00:00:00');
  const today = new Date();
  if (isNaN(dob) || dob > today) return null;
  let age = today.getFullYear() - dob.getFullYear();
  const passed = (today.getMonth() > dob.getMonth()) ||
                 (today.getMonth() === dob.getMonth() && today.getDate() >= dob.getDate());
  if (!passed) age -= 1;
  return age;
}

function ageLabel(dobText) {
  const age = ageFromDob(dobText);
  if (age === null) return '—';
  if (age >= 2) return age + ' y';
  const days = Math.floor((new Date() - new Date(dobText + 'T00:00:00')) / 86400000);
  if (days < 31) return days + ' d';
  return Math.floor(days / 30.44) + ' mo';
}

function formatDob(dobText) {
  if (!dobText) return '—';
  const [y, m, d] = dobText.split('-');
  return m + '/' + d + '/' + y;
}

// "2026-11-21 14:05:00" (database time) -> Date
function parseDbTime(text) { return new Date(String(text).replace(' ', 'T')); }

function formatWhen(text) {
  const d = parseDbTime(text);
  if (isNaN(d)) return String(text);
  return d.toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' });
}

// A reading's value as typed, e.g. "38.9 °C", falling back to the stored value
function typedValue(r) {
  const v = (r.submitted_value !== null && r.submitted_value !== undefined) ? r.submitted_value : r.value;
  const u = r.submitted_unit ? (r.submitted_unit === 'C' ? '°C' : r.submitted_unit === 'F' ? '°F' : r.submitted_unit)
                             : (UNIT[r.field_name] || '');
  return v + ' ' + u;
}

// Patient banner (name, MRN, DOB, age, sex) shared by the chart and the portal
function fillBanner(p) {
  el('b-name').textContent = p ? p.last_name.toUpperCase() + ', ' + p.first_name : 'No patient selected';
  el('b-initials').textContent = p ? (p.first_name[0] + p.last_name[0]).toUpperCase() : '?';
  el('b-mrn').textContent = p ? p.mrn : '—';
  el('b-dob').textContent = p ? formatDob(p.dob) : '—';
  el('b-age').textContent = p ? ageLabel(p.dob) : '—';
  el('b-sex').textContent = p ? (p.sex === 'F' ? 'Female' : 'Male') : '—';
}

// Simple data table: columns = [[header, row => text], ...]
function simpleTable(rows, columns, cls) {
  const table = make('table', cls || '');
  const thead = make('thead'); const htr = make('tr');
  for (const [h] of columns) htr.appendChild(make('th', '', h));
  thead.appendChild(htr); table.appendChild(thead);
  const tbody = make('tbody');
  for (const r of rows) {
    const tr = make('tr');
    for (const [, fn] of columns) {
      const v = fn(r);
      const td = make('td');
      if (v instanceof Node) td.appendChild(v); else td.textContent = (v === null || v === undefined) ? '—' : v;
      tr.appendChild(td);
    }
    tbody.appendChild(tr);
  }
  table.appendChild(tbody);
  return table;
}

function severityTag(sev) {
  return make('span', 'tag ' + sev, SEVERITY_LABELS[sev] || sev);
}

// latest readings filters
// Builds the "Entered by / From / To" filter bar for a readings feed into container.
// onChange() is called whenever a filter changes.
// options.who = false leaves out "Entered by" (My recent entries is always the viewer's own).
// options.noun = what the rows are called in the status line ("readings" by default).
// Returns:
//   query()        -> the query string for /analytics/recent-alerts ("" when nothing is filtered)
//   describe(rows) -> a sentence saying what is being shown
//   showError(msg) -> shows a message under the filters ("" clears it)
function recentFilters(container, onChange, options = {}) {
  const showWho = options.who !== false;
  const noun = options.noun || 'readings';
  const bar = make('div', 'recent-filters');

  const whoBox = make('div');
  const whoLabel = make('label', '', 'Entered by'); whoLabel.htmlFor = 'rf-who';
  const who = make('select'); who.id = 'rf-who';
  who.appendChild(new Option('Anyone', ''));
  who.appendChild(new Option('Me', 'me'));
  whoBox.appendChild(whoLabel); whoBox.appendChild(who);

  function dateBox(id, text) {
    const box = make('div');
    const label = make('label', '', text); label.htmlFor = id;
    const input = make('input'); input.id = id; input.type = 'datetime-local';
    box.appendChild(label); box.appendChild(input);
    return [box, input];
  }
  const [fromBox, from] = dateBox('rf-from', 'From');
  const [toBox, to] = dateBox('rf-to', 'To');

  const clear = make('button', 'quiet', 'Clear filters'); clear.type = 'button';
  if (showWho) bar.appendChild(whoBox);
  bar.appendChild(fromBox); bar.appendChild(toBox); bar.appendChild(clear);

  const status = make('p', 'hint');
  const error = make('p', 'error'); error.setAttribute('role', 'alert');
  container.appendChild(bar); container.appendChild(status); container.appendChild(error);

  // Everyone who has filed a reading, for the dropdown
  if (showWho) api('/analytics/entered-by').then(people => {
    if (!people.length) return;
    const group = document.createElement('optgroup'); group.label = 'Clinician';
    for (const p of people) group.appendChild(new Option(p.first_name + ' ' + p.last_name + ' (' + (ROLE_SHORT[p.role] || p.role) + ')', String(p.id)));
    who.appendChild(group);
  }).catch(err => console.log('Could not load the list of clinicians', err));

  // datetime-local gives the viewer's local time; send it as UTC so the server can compare
  function asUtc(input) {
    if (!input.value) return '';
    const d = new Date(input.value);
    return isNaN(d) ? '' : d.toISOString();
  }

  function filtered() { return Boolean(who.value || from.value || to.value); }

  for (const input of [who, from, to]) input.addEventListener('change', () => { error.textContent = ''; onChange(); });
  clear.addEventListener('click', () => { who.value = ''; from.value = ''; to.value = ''; error.textContent = ''; onChange(); });

  return {
    query() {
      const q = new URLSearchParams();
      if (who.value) q.set('entered_by', who.value);
      const since = asUtc(from), until = asUtc(to);
      if (since) q.set('since', since);
      if (until) q.set('until', until);
      const s = q.toString();
      return s ? '?' + s : '';
    },
    describe(rows) {
      const one = noun.replace(/s$/, '');
      if (!filtered()) status.textContent = !rows.length ? 'No ' + noun + ' yet.'
        : rows.length < 10 ? rows.length + ' ' + (rows.length === 1 ? one : noun) + '.'
        : 'Newest 10 ' + noun + '. Use the filters to look further back.';
      else if (!rows.length) status.textContent = 'No ' + noun + ' match these filters.';
      else if (rows.length >= 50) status.textContent = 'Showing the newest 50 matching ' + noun + '. Narrow the dates to see older ones.';
      else status.textContent = rows.length + ' matching ' + (rows.length === 1 ? one : noun) + '.';
    },
    showError(msg) { error.textContent = msg || ''; }
  };
}
