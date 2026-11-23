'use strict';

// One dashboard request every few seconds. History is fetched only in its tab.
const $ = selector => document.querySelector(selector);
const $$ = selector => [...document.querySelectorAll(selector)];
const state = {
  data: null, points: [], view: 'overview', sensor: '', hours: 24, offset: 0,
  limit: 10, hidden: new Set(), busy: false, connected: false,
  lastFetch: 0, timer: null, historyRequest: 0
};
const teams = {
  blue: {color: '#4f78e8', soft: '#edf2ff'},
  red: {color: '#d78079', soft: '#fdf0ee'},
  green: {color: '#62a98b', soft: '#eef8f2'},
  white: {color: '#a096ba', soft: '#f3f0f9'}
};
const fmt = (value, digits = 1) => value == null ? '—' : Number(value).toLocaleString('cs-CZ', {minimumFractionDigits: digits, maximumFractionDigits: digits});
const count = value => fmt(value, 0);
const escape = value => String(value ?? '').replace(/[&<>"']/g, char => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[char]));
const icon = name => `<svg aria-hidden="true"><use href="#i-${name}"/></svg>`;
const teamOf = sensor => teams[sensor?.team] || teams.blue;
const timestamp = (date, options) => new Date(date).toLocaleString('cs-CZ', {timeZone: 'Europe/Prague', ...options});
const clock = (date, seconds = true) => timestamp(date, {hour:'2-digit', minute:'2-digit', ...(seconds ? {second:'2-digit'} : {})});
const day = date => timestamp(date, {day:'numeric', month:'numeric'});
const fullDate = date => timestamp(date, {day:'numeric', month:'numeric', year:'numeric', hour:'2-digit', minute:'2-digit', second:'2-digit'});
const limitsOf = sensor => sensor?.limits || state.data.limits;
const historyURL = sensor => '#history' + (sensor ? '?sensor=' + encodeURIComponent(sensor) : '');

function relative(date) {
  if (!date) return 'Čeká na první měření';
  const serverNow = new Date(state.data.server_time).getTime() + Date.now() - state.lastFetch;
  const seconds = Math.max(0, Math.floor((serverNow - new Date(date).getTime()) / 1000));
  if (seconds < 5) return 'právě teď';
  if (seconds < 60) return `před ${seconds} s`;
  if (seconds < 3600) return `před ${Math.floor(seconds / 60)} min`;
  if (seconds < 86400) return `před ${Math.floor(seconds / 3600)} h`;
  return `před ${Math.floor(seconds / 86400)} d`;
}

async function getJSON(url) {
  const response = await fetch(url, {cache:'no-store', signal:AbortSignal.timeout(12000)});
  if (!response.ok) throw new Error(`HTTP ${response.status}`);
  return response.json();
}

function setView() {
  const [route, query = ''] = location.hash.slice(1).split('?');
  state.view = ['overview', 'history', 'system'].includes(route) ? route : 'overview';
  if (state.view === 'history') {
    state.sensor = new URLSearchParams(query).get('sensor') || '';
    if (state.data && !state.data.sensors.some(s => s.id === state.sensor)) state.sensor = '';
    state.offset = 0;
    $('#history-sensor').value = state.sensor;
  }
  const pages = {
    overview: ['Přehled senzorů', 'Aktuální teploty a statistiky za posledních 24 hodin.'],
    history: ['Historie měření', 'Vyberte senzor a období. Data si můžete stáhnout do CSV.'],
    system: ['Stav systému', 'Připojení, uložená data a export zákazníkovi.']
  };
  $('#page-title').textContent = pages[state.view][0];
  $('#page-subtitle').textContent = pages[state.view][1];
  document.title = pages[state.view][0] + ' · Tým Blue';
  $$('[data-views]').forEach(el => {el.hidden = !el.dataset.views.split(' ').includes(state.view);});
  $$('[data-nav]').forEach(el => {
    const active = el.dataset.nav === state.view;
    el.classList.toggle('active', active);
    if (active) el.setAttribute('aria-current', 'page'); else el.removeAttribute('aria-current');
  });
  if (state.data && state.view === 'history') loadHistory().catch(historyError);
}

function alertItems() {
  return state.data.sensors.flatMap(sensor => {
    const items = [];
    if (sensor.status !== 'online') items.push({sensor, type:sensor.status,
      title:sensor.status === 'waiting' ? 'Čeká na první měření' : 'Data nejsou aktuální',
      message:sensor.status === 'waiting' ? 'Od spuštění sběru ještě nepřišla platná hodnota.' : `Poslední platné měření ${relative(sensor.last_measured_at)}. Limit je ${state.data.limits.offline_seconds} s.`});
    if (sensor.alert) items.push({sensor, type:'temperature', title:'Teplota mimo rozsah',
      message:`${fmt(sensor.temperature, 2)} °C. Nastavený rozsah je ${fmt(limitsOf(sensor).min, 1)} až ${fmt(limitsOf(sensor).max, 1)} °C.${sensor.status === 'offline' ? ' Jde o poslední známou, neaktuální hodnotu.' : ''}`});
    return items;
  });
}

function renderOverview() {
  const d = state.data;
  const online = d.sensors.filter(s => s.status === 'online').length;
  const readings = d.sensors.reduce((n, s) => n + s.stats_24h.count, 0);
  const alerts = alertItems();
  const cards = [
    {value:count(online), suffix:`/ ${d.sensors.length}`, label:'Senzory s aktuálními daty', icon:'sensor'},
    {value:count(readings), suffix:'', label:'Platná měření za 24 hodin', icon:'chart'},
    {value:count(alerts.length), suffix:'', label:'Aktuální upozornění', icon:'alert'}
  ];
  $('#summary').innerHTML = cards.map(c => `<article class="summary-card"><span class="summary-icon">${icon(c.icon)}</span><div><div class="summary-value">${c.value}<span class="value-suffix">${c.suffix}</span></div><div class="summary-label">${c.label}</div></div></article>`).join('');
  $('#sensor-count').textContent = d.sensors.length;
  $('#monitoring-rules').textContent = `Neaktuální po ${d.limits.offline_seconds} s · teplotní limity u každého senzoru · obnova ${d.limits.refresh_seconds} s`;
  renderSensors();
  $('#alert-count').textContent = alerts.length;
  $('#alerts-content').innerHTML = alerts.length ? alerts.map(a => `<div class="alert-row ${a.type}">${icon(a.type === 'waiting' ? 'clock' : 'alert')}<div><strong>${escape(a.sensor.name)} · ${a.title}</strong><p>${escape(a.message)}</p></div><a href="${historyURL(a.sensor.id)}">Historie</a></div>`).join('') : `<div class="all-clear">${icon('check')}Všechny senzory mají aktuální data a teploty jsou v nastaveném rozsahu.</div>`;
}

function renderSensors() {
  $('#sensor-grid').innerHTML = state.data.sensors.map(s => {
    const team = teamOf(s);
    const status = {online:'Aktuální', offline:'Neaktuální', waiting:'Čeká na data'}[s.status];
    const limits = limitsOf(s);
    const range = s.temperature == null ? 'Zatím bez platného měření' : s.alert === 'high' ? 'Nad horním teplotním limitem' : s.alert === 'low' ? 'Pod dolním teplotním limitem' : 'V nastaveném rozsahu';
    const extras = [];
    if (s.humidity != null) extras.push(`Vlhkost ${fmt(s.humidity)} %`);
    if (s.illumination != null) extras.push(`Osvětlení ${count(s.illumination)}`);
    return `<article class="sensor-card ${s.team === 'blue' ? 'own' : ''}" data-sensor="${escape(s.id)}" style="--team-color:${team.color};--team-soft:${team.soft}">
      <div class="sensor-top"><span class="sensor-icon">${icon('sensor')}</span><div><div class="sensor-name">${escape(s.name)}</div><div class="sensor-id">ID: ${escape(s.id)}${s.team === 'blue' ? ' · náš tým' : ''}</div></div><span class="sensor-status ${s.status}"><span class="dot"></span>${status}</span></div>
      <div class="sensor-reading"><div><div class="sensor-temperature ${s.alert ? 'warning' : ''}">${fmt(s.temperature, 2)}<span>°C</span></div><div class="sensor-range ${s.alert ? 'warning' : s.temperature == null ? 'neutral' : ''}">${icon(s.alert ? 'alert' : s.temperature == null ? 'clock' : 'check')}${range}<span class="sensor-limit">${fmt(limits.min, 1)} až ${fmt(limits.max, 1)} °C</span></div></div><div class="sensor-last">Poslední měření<strong>${s.last_measured_at ? escape(fullDate(s.last_measured_at)) : 'Zatím žádné'}</strong><time data-relative="${escape(s.last_measured_at || '')}">${relative(s.last_measured_at)}</time></div></div>
      ${extras.length ? `<div class="sensor-extras">${extras.map(text => `<span>${text}</span>`).join('')}</div>` : ''}
      <div class="sensor-stats"><div>Průměr za 24 h<strong>${fmt(s.stats_24h.average, 2)} <span>°C</span></strong></div><div>Platná měření za 24 h<strong>${count(s.stats_24h.count)} <span>měření</span></strong></div><div>Platná měření celkem<strong>${count(s.total_count)} <span>měření</span></strong></div></div>
      <a class="sensor-history" href="${historyURL(s.id)}" aria-label="Historie senzoru ${escape(s.name)}">Historie senzoru ${icon('chevron')}</a></article>`;
  }).join('');
}

function renderSystem() {
  const d = state.data;
  const mqtt = {connected:'Připojeno', connecting:'Připojování…', subscribing:'Přihlášení témat…', disconnected:'Odpojeno', not_configured:'Nenastaveno', demo:'Simulace', error:'Chyba připojení'}[d.system.mqtt] || d.system.mqtt;
  const cards = [
    {icon:'pulse', title:'MQTT sběr dat', value:mqtt, detail:d.demo ? 'Běží pouze ukázková data.' : 'Při výpadku se spojení obnovuje automaticky.', tag:`${d.system.topics.length} témata · perioda měření 60 s`},
    {icon:'server', title:'Uložená měření', value:count(d.counters.valid), detail:`Odmítnuté zprávy: ${count(d.counters.invalid)}. Duplicity: ${count(d.counters.duplicates)}.`, tag:'SQLite · data zůstanou i po restartu'},
    {icon:'link', title:'Export Blue do Aimtec', value:d.demo ? 'V ukázce vypnuto' : d.export.configured ? `${count(d.export.pending)} ve frontě` : 'Čeká na nastavení', detail:d.demo ? 'Simulovaná data se neposílají zákazníkovi.' : d.export.configured ? `Odesláno zpráv Blue: ${count(d.counters.exported)}. Neúspěšné pokusy celkem: ${count(d.counters.export_errors)}.` : `Vizualizace funguje samostatně. ${count(d.export.pending)} měření čeká na doplnění zákaznického API.`, tag:d.export.last_success ? `Poslední úspěch: ${fullDate(d.export.last_success)}` : 'Fronta se zachová i při výpadku'}
  ];
  $('#system-grid').innerHTML = cards.map(c => `<article class="panel system-card">${icon(c.icon)}<h2>${c.title}</h2><div class="system-value">${escape(c.value)}</div><p>${escape(c.detail)}</p><span class="subtle-badge">${escape(c.tag)}</span></article>`).join('');
  const rules = [
    ...d.sensors.map(s => ['Teplotní rozsah · ' + s.name, `${fmt(limitsOf(s).min)} až ${fmt(limitsOf(s).max)} °C`]),
    ['Limit neaktuálních dat', `${d.limits.offline_seconds} s od měření`],
    ['Obnova zobrazení', `Každých ${d.limits.refresh_seconds} sekund`],
    ['MQTT témata', d.system.topics.join(', ')],
    ['Čas na webu', 'Europe/Prague; vstup a uložení v UTC'],
    ['Běh aplikace', `${Math.floor(d.system.uptime_seconds / 3600)} h ${Math.floor(d.system.uptime_seconds / 60) % 60} min`]
  ];
  $('#config-details').innerHTML = rules.map(([title, value]) => `<dl><dt>${title}</dt><dd>${escape(value)}</dd></dl>`).join('');
  const mapping = d.export.sensor_mapping || {};
  const quantities = {temperature:'Teplota', humidity:'Vlhkost', illumination:'Osvětlení'};
  $('#customer-mapping').innerHTML = Object.entries(mapping).flatMap(([source, fields]) => Object.entries(fields).map(([q, uuid]) => `<dl><dt>${escape(source)} · ${escape(quantities[q] || q)}</dt><dd>${uuid ? escape(uuid) : 'Chybí přiřazení — export čeká ve frontě'}</dd></dl>`)).join('') || '<p>V tomto režimu není přiřazení Aimtec nastavené.</p>';
  $('.config-note').textContent = `Offline limit je ${d.limits.offline_seconds} s. Teplotní limity jsou nastavené samostatně pro každý zdroj. Do Aimtec se exportuje pouze Blue. Export používá původní zákaznické senzory; během příjmu MQTT žádné nevytváří.`;
  $('#event-count').textContent = d.events.length;
  $('#event-list').innerHTML = d.events.length ? d.events.map(e => `<div class="event-row ${escape(e.level)}">${icon(e.level === 'info' ? 'check' : 'alert')}<div><div class="event-category">${escape(e.category)}</div><div class="event-message">${escape(e.message)}</div></div><time>${day(e.timestamp)} · ${clock(e.timestamp)}</time></div>`).join('') : '<p class="empty-message">Zatím žádné provozní události.</p>';
}

function renderConnection() {
  const indicator = $('#connection-indicator');
  const mqtt = state.data?.system.mqtt;
  indicator.className = 'connection-indicator';
  let text = 'Server není dostupný';
  if (state.connected) {
    if (state.data.demo) text = 'Ukázková data';
    else if (mqtt === 'connected') {text = 'Živá data z MQTT'; indicator.classList.add('online');}
    else {text = mqtt === 'connecting' || mqtt === 'subscribing' ? 'Připojování k MQTT…' : 'MQTT není připojeno'; indicator.classList.add('warning');}
  } else indicator.classList.add('warning');
  indicator.innerHTML = `<span class="dot"></span><span>${text}</span>`;
}

function renderLegend() {
  const sensors = state.data.sensors.filter(s => !state.sensor || s.id === state.sensor);
  $('#chart-legend').innerHTML = sensors.map(s => `<button class="legend-button ${state.hidden.has(s.id) ? 'inactive' : ''}" data-series="${escape(s.id)}" aria-pressed="${!state.hidden.has(s.id)}"><span class="dot" style="color:${teamOf(s).color}"></span>${escape(s.name)}</button>`).join('');
  $$('[data-series]').forEach(button => button.addEventListener('click', () => {
    const id = button.dataset.series;
    if (state.hidden.has(id)) state.hidden.delete(id); else state.hidden.add(id);
    renderLegend(); drawChart();
  }));
}
function drawChart() {
  if (!state.data || state.view !== 'history') return;
  const svg = $('#temperature-chart');
  const width = 800, height = 255, left = 50, right = 20, top = 15, bottom = 32;
  const end = new Date(state.data.server_time).getTime();
  const start = end - state.hours * 3600000;
  const visible = state.data.sensors.filter(s=>(!state.sensor || s.id === state.sensor) && !state.hidden.has(s.id));
  const points = state.points.filter(p=>!state.hidden.has(p.sensor_id));
  const ranges = visible.map(limitsOf);
  const low = ranges.length ? Math.min(...ranges.map(r=>r.min)) : state.data.limits.min;
  const high = ranges.length ? Math.max(...ranges.map(r=>r.max)) : state.data.limits.max;
  const values = points.flatMap(p=>[p.minimum,p.maximum]);
  const min = Math.floor((Math.min(low,...values)-2)/5)*5;
  const max = Math.ceil((Math.max(high,...values)+2)/5)*5;
  const x = (t) => left + (new Date(t).getTime()-start)/(end-start)*(width-left-right);
  const y = (v) => top + (max-v)/(max-min)*(height-top-bottom);
  let html = `<defs><clipPath id="plot-clip"><rect x="${left}" y="${top}" width="${width-left-right}" height="${height-top-bottom}"/></clipPath></defs>`;
  html += `<rect x="${left}" y="${y(high)}" width="${width-left-right}" height="${y(low)-y(high)}" fill="#f5f8ff" opacity=".7"/>`;
  for(let i=0;i<=4;i++) {
    const value = min+(max-min)*i/4;
    html += `<line x1="${left}" y1="${y(value)}" x2="${width-right}" y2="${y(value)}" class="chart-grid"/><text x="${left-10}" y="${y(value)+3}" text-anchor="end" class="chart-axis-label">${fmt(value,0)}°</text>`;
  }
  for(let i=0;i<=6;i++) {
    const date = new Date(start+(end-start)*i/6);
    const label = state.hours>24 ? day(date) : clock(date,false);
    html += `<text x="${left+(width-left-right)*i/6}" y="${height-10}" text-anchor="${i===0?'start':i===6?'end':'middle'}" class="chart-axis-label">${label}</text>`;
  }
  for(const value of [...new Set(ranges.flatMap(r=>[r.min,r.max]))])html+=`<line x1="${left}" y1="${y(value)}" x2="${width-right}" y2="${y(value)}" class="chart-threshold"/>`;
  html+='<g clip-path="url(#plot-clip)">';
  for(const sensor of visible) {
    const series = points.filter(p=>p.sensor_id===sensor.id);
    const bucket = Math.max(10,Math.floor(state.hours*3600/360));
    const maxGap = Math.max(bucket*2, state.data.limits.offline_seconds)*1000;
    const d = series.map((p,i)=>`${i===0||new Date(p.timestamp)-new Date(series[i-1].timestamp)>maxGap?'M':'L'}${x(p.timestamp).toFixed(2)},${y(p.temperature).toFixed(2)}`).join(' ');
    html+=`<path d="${d}" class="chart-line" stroke="${teamOf(sensor).color}"/>`;
    if(series.length===1)html+=`<circle cx="${x(series[0].timestamp)}" cy="${y(series[0].temperature)}" r="3" fill="${teamOf(sensor).color}"/>`;
  }
  html+='</g>';
  svg.innerHTML=html;
  $('#chart-empty').hidden=points.length>0;
  $('#chart-empty').textContent=visible.length?'V tomto období nejsou žádná měření.':'Vyberte alespoň jeden senzor v legendě.';
  $('#chart-limit-label').textContent=ranges.length === 1 ? `Teplotní rozsah ${fmt(low,1)}–${fmt(high,1)} °C` : 'Teplotní limity jednotlivých senzorů';
  svg.onpointermove=(event)=>{
    if(!points.length)return;
    const box=svg.getBoundingClientRect();
    const fraction=Math.max(0,Math.min(1,((event.clientX-box.left)/box.width*width-left)/(width-left-right)));
    const target=start+fraction*(end-start);
    const nearest=points.reduce((a,b)=>Math.abs(new Date(a.timestamp)-target)<Math.abs(new Date(b.timestamp)-target)?a:b);
    const sensor=state.data.sensors.find(s=>s.id===nearest.sensor_id);
    const tooltip=$('#chart-tooltip');
    tooltip.innerHTML=`<strong>${escape(sensor?.name||nearest.sensor_id)} · ${fmt(nearest.temperature)} °C</strong><br>${day(nearest.timestamp)} · ${clock(nearest.timestamp,false)} · ${count(nearest.count)} měření`;
    tooltip.style.left=`${Math.max(5,Math.min(box.width-190,event.clientX-box.left+12))}px`;
    tooltip.style.top=`${Math.max(5,event.clientY-box.top-55)}px`;
    tooltip.hidden=false;
  };
  svg.onpointerleave=()=>{$('#chart-tooltip').hidden=true;};
}

function renderTable(result) {
  $('#measurement-rows').innerHTML = result.rows.length ? result.rows.map(row => {
    const sensor = state.data.sensors.find(s => s.id === row.sensor_id);
    const limits = limitsOf(sensor);
    const alert = row.temperature < limits.min || row.temperature > limits.max;
    return `<tr><td><span class="table-sensor"><span class="dot" style="color:${teamOf(sensor).color}"></span>${escape(sensor?.name || row.sensor_id)}</span></td><td class="table-temp">${fmt(row.temperature, 2)} <small>°C</small></td><td class="table-time">${clock(row.measured_at)}<span>${timestamp(row.measured_at, {day:'numeric',month:'numeric',year:'numeric'})}</span></td><td>${row.humidity == null ? '—' : `${fmt(row.humidity)} %`}</td><td>${row.illumination == null ? '—' : count(row.illumination)}</td><td><span class="table-badge ${alert ? 'warning' : ''}">${icon(alert ? 'alert' : 'check')}${alert ? 'Mimo rozsah' : 'V rozsahu'}</span></td></tr>`;
  }).join('') : '<tr><td colspan="6" class="empty-cell">Ve vybraném období nejsou žádná platná měření.</td></tr>';
  $('#table-pagination').textContent = result.total ? `${count(state.offset + 1)}–${count(state.offset + result.rows.length)} z ${count(result.total)} měření` : '0 měření';
  $('#previous-page').disabled = state.offset === 0;
  $('#next-page').disabled = state.offset + state.limit >= result.total;
  const period = {1:'poslední hodinu', 6:'posledních 6 hodin', 24:'posledních 24 hodin', 168:'posledních 7 dní'}[state.hours];
  $('#table-description').textContent = `Platná měření za ${period}. Čas je zobrazen v pásmu Europe/Prague.`;
}

function historyError(error) {
  console.error('History request failed', error);
  $('#history-error').hidden = false;
}

async function loadHistory() {
  if (!state.data || state.view !== 'history') return;
  const request = ++state.historyRequest;
  const params = new URLSearchParams({hours:state.hours});
  if (state.sensor) params.set('sensor', state.sensor);
  $('.export-link').href = '/api/export.csv?' + params;
  const tableParams = new URLSearchParams(params);
  tableParams.set('limit', state.limit);
  tableParams.set('offset', state.offset);
  const [history, table] = await Promise.all([
    getJSON('/api/history?' + params), getJSON('/api/measurements?' + tableParams)
  ]);
  if (request !== state.historyRequest || state.view !== 'history') return;
  state.points = history.points;
  $('#history-error').hidden = true;
  renderLegend(); drawChart(); renderTable(table);
}

async function refresh() {
  if (state.busy) return;
  clearTimeout(state.timer);
  state.busy = true;
  $('#refresh-button').disabled = true;
  try {
    state.data = await getJSON('/api/dashboard');
    state.lastFetch = Date.now();
    state.connected = true;
    $('#connection-error').hidden = true;
    $('#mode-notice').hidden = !state.data.demo;
    const select = $('#history-sensor');
    const options = '<option value="">Všechny senzory</option>' + state.data.sensors.map(s => `<option value="${escape(s.id)}">${escape(s.name)}</option>`).join('');
    if (select.innerHTML !== options) {select.innerHTML = options; select.value = state.sensor;}
    renderOverview(); renderSystem();
    if (state.view === 'history') await loadHistory().catch(historyError);
  } catch (error) {
    console.error('Dashboard request failed', error);
    state.connected = false;
    $('#connection-error').hidden = false;
  } finally {
    state.busy = false;
    $('#refresh-button').disabled = false;
    renderConnection(); updateRelative();
    state.timer = setTimeout(refresh, (state.data?.limits.refresh_seconds || 5) * 1000);
  }
}

function updateRelative() {
  if (!state.data) return;
  $$('[data-relative]').forEach(el => {el.textContent = relative(el.dataset.relative || null);});
  $('#last-updated').textContent = state.connected ? `Aktualizováno ${clock(state.data.server_time)} · automaticky po ${state.data.limits.refresh_seconds} s` : 'Spojení přerušeno · zobrazené hodnoty nemusí být aktuální';
}

$('#refresh-button').addEventListener('click', refresh);
$('#retry-button').addEventListener('click', refresh);
$('#history-sensor').addEventListener('change', event => {
  state.hidden.clear();
  location.hash = historyURL(event.target.value);
});
$$('[data-hours]').forEach(button => button.addEventListener('click', () => {
  state.hours = Number(button.dataset.hours); state.offset = 0;
  $$('[data-hours]').forEach(b => {b.classList.toggle('selected', b === button); b.setAttribute('aria-pressed', String(b === button));});
  loadHistory().catch(historyError);
}));
$('#previous-page').addEventListener('click', () => {state.offset = Math.max(0, state.offset - state.limit); loadHistory().catch(historyError);});
$('#next-page').addEventListener('click', () => {state.offset += state.limit; loadHistory().catch(historyError);});
window.addEventListener('hashchange', setView);
window.addEventListener('online', refresh);
setInterval(updateRelative, 1000);
setView(); refresh();
