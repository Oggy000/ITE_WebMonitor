'use strict';

const byId = id => document.getElementById(id);
const decimal = new Intl.NumberFormat('cs-CZ', {maximumFractionDigits: 2});
const dateTime = new Intl.DateTimeFormat('cs-CZ', {
  timeZone: 'Europe/Prague', dateStyle: 'short', timeStyle: 'medium'
});
const statusText = {online: 'Aktuální', offline: 'Neaktuální', waiting: 'Čeká na data'};

function sensorCard(sensor) {
  const card = byId('sensor-template').content.firstElementChild.cloneNode(true);
  card.dataset.team = sensor.team;
  card.querySelector('h3').textContent = sensor.name;
  card.querySelector('.id').textContent = 'ID: ' + sensor.id;

  const status = card.querySelector('.status');
  status.classList.add(sensor.status);
  status.textContent = statusText[sensor.status];

  const temperature = card.querySelector('.temperature');
  temperature.textContent = sensor.temperature == null ? '—' : decimal.format(sensor.temperature);
  const time = card.querySelector('time');
  time.textContent = 'Zatím žádné';
  if (sensor.last_measured_at) {
    time.dateTime = sensor.last_measured_at;
    time.textContent = dateTime.format(new Date(sensor.last_measured_at));
  }

  const range = card.querySelector('.range');
  const limits = decimal.format(sensor.limits.min) + ' až ' + decimal.format(sensor.limits.max) + ' °C';
  range.textContent = 'Povolený rozsah ' + limits;
  if (sensor.alert) {
    range.textContent = 'Teplota mimo rozsah ' + limits;
    range.classList.add('warning');
    temperature.classList.add('warning');
  }

  const extras = [];
  if (sensor.humidity != null) extras.push('Vlhkost ' + decimal.format(sensor.humidity) + ' %');
  if (sensor.illumination != null) extras.push('Osvětlení ' + decimal.format(sensor.illumination) + ' lx');
  const extraLine = card.querySelector('.extras');
  extraLine.textContent = extras.join(' · ');
  extraLine.hidden = extras.length === 0;

  const stats = sensor.stats_24h;
  card.querySelector('.average').textContent = stats.average == null ? '—' : decimal.format(stats.average) + ' °C';
  card.querySelector('.count').textContent = decimal.format(stats.count);
  card.querySelector('.total').textContent = decimal.format(sensor.total_count);
  return card;
}

function renderOverview(data) {
  const sensors = data.sensors;
  byId('sensors').replaceChildren(...sensors.map(sensorCard));
  byId('online').textContent = sensors.filter(s => s.status === 'online').length + ' / ' + sensors.length;
  byId('valid').textContent = decimal.format(sensors.reduce((sum, s) => sum + s.stats_24h.count, 0));
  byId('alerts').textContent = sensors.filter(s => s.alert).length;
  byId('updated').textContent = 'Aktualizováno ' + dateTime.format(new Date(data.server_time))
    + ' · neaktuální po ' + data.limits.offline_seconds + ' s';
  const connected = data.system.mqtt === 'connected';
  byId('connection').textContent = data.demo ? 'Ukázková data' : (connected ? 'MQTT připojeno' : 'MQTT odpojeno');
  byId('connection').classList.toggle('online', connected);
}

function chartCard(sensor, points, end) {
  const card = byId('chart-template').content.firstElementChild.cloneNode(true);
  card.dataset.team = sensor.team;
  card.querySelector('h3').textContent = sensor.name;
  if (points.length === 0) {
    card.querySelector('figure').hidden = true;
    card.querySelector('.empty').hidden = false;
    return card;
  }

  const values = points.map(p => p.temperature);
  const low = Math.floor(Math.min(...values));
  const high = Math.max(low + 1, Math.ceil(Math.max(...values)));
  card.querySelector('.low').textContent = low + ' °C';
  card.querySelector('.high').textContent = high + ' °C';
  card.querySelector('title').textContent = sensor.name + ' – teplota za 24 hodin';

  // Čas určuje polohu zleva doprava. Vyšší teplota znamená menší SVG souřadnici y.
  const day = 24 * 60 * 60 * 1000;
  let previous = null;
  let path = '';
  for (const point of points) {
    const time = Date.parse(point.timestamp);
    const x = 42 + 354 * Math.max(0, Math.min(1, (time - end + day) / day));
    const y = 95 - 85 * (point.temperature - low) / (high - low);
    // Po prázdném čtyřminutovém úseku začíná nová čára. I jediný bod má stopu.
    if (previous === null || time - previous > 4 * 60 * 1000) path += 'M' + x + ' ' + y + ' ';
    path += 'L' + x + ' ' + y + ' ';
    previous = time;
  }
  card.querySelector('.line').setAttribute('d', path);
  return card;
}

async function getJSON(url) {
  const response = await fetch(url, {cache: 'no-store', signal: AbortSignal.timeout(10000)});
  if (!response.ok) throw new Error('HTTP ' + response.status);
  return response.json();
}

async function refresh() {
  let seconds = 5;
  try {
    const data = await getJSON('/api/dashboard');
    seconds = data.limits.refresh_seconds;
    renderOverview(data);
    byId('error').hidden = true;
    try {
      const history = await getJSON('/api/history?hours=24');
      const charts = data.sensors.map(sensor => chartCard(sensor,
        history.points.filter(p => p.sensor_id === sensor.id), Date.parse(data.server_time)));
      byId('charts').replaceChildren(...charts);
      byId('history-error').hidden = true;
    } catch {
      byId('history-error').hidden = false;
    }
  } catch {
    byId('error').hidden = false;
    byId('connection').classList.remove('online');
    byId('connection').textContent = 'Server nedostupný';
  } finally {
    setTimeout(refresh, seconds * 1000);
  }
}

refresh();
