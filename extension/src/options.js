import {
readState,
mergePersona,
derived,
check,
summarise,
diffPersona,
rotateSeeds,
LOCKABLE,
PLATFORM_LABEL,
BROWSER_LABEL,
nearestCity,
memoryRungs,
normaliseProxy,
parseProxyUrl,
ipSummary
} from './schema.js';
import { buildWorkspace, parseWorkspace, redactPersona } from './workspace.js';
const el = (id) => document.getElementById(id);
const send = (message) => new Promise((resolve) => chrome.runtime.sendMessage(message, (r) => resolve(r || {})));
const DPR_CHOICES = [1, 1.25, 1.5, 2, 3];
const CORE_CHOICES = [2, 4, 6, 8, 12, 16];

let mirror = { personas: {} };
let cities = null;
let state = null;
let name = null;
let draft = null;
let bakedPersonas = {};
let history = [];
let historyIndex = -1;
const baked = () => mirror.personas[name] || null;
const savedPatch = () => (state.overrides || {})[name] || {};
const clone = (value) => JSON.parse(JSON.stringify(value));
function baseline() {
return mergePersona(baked(), savedPatch());
}
function isDirty() {
return !!draft && !!baseline() && JSON.stringify(draft) !== JSON.stringify(baseline());
}
function syncDirty() {
const dirty = isDirty();
const badge = el('dirty');
if (badge) {
badge.hidden = !dirty;
badge.textContent = dirty ? 'Unsaved changes' : '';
}
const undo = el('undo');
const redo = el('redo');
const discard = el('discard');
if (undo) undo.disabled = historyIndex <= 0;
if (redo) redo.disabled = historyIndex < 0 || historyIndex >= history.length - 1;
if (discard) discard.disabled = !dirty;
}
function resetHistory() {
history = draft ? [clone(draft)] : [];
historyIndex = history.length - 1;
syncDirty();
}
function setDraft(next) {
if (!next) return;
if (!history.length) {
history = [clone(draft)];
historyIndex = 0;
}
if (JSON.stringify(next) === JSON.stringify(history[historyIndex])) return;
history = history.slice(0, historyIndex + 1);
history.push(clone(next));
historyIndex = history.length - 1;
draft = next;
syncDirty();
}
function confirmDiscard() {
return typeof window === 'undefined' || typeof window.confirm !== 'function'
? true
: window.confirm('Discard unsaved changes?');
}
function downloadJSON(filename, value) {
const blob = new Blob([JSON.stringify(value, null, 2)], { type: 'application/json' });
const url = URL.createObjectURL(blob);
const anchor = document.createElement('a');
anchor.href = url;
anchor.download = filename;
anchor.click();
URL.revokeObjectURL(url);
}
function option(value, label) {
const node = document.createElement('option');
node.value = value == null ? '' : String(value);
node.textContent = label;
return node;
}
function fillSelect(node, choices) {
const previous = node.value;
node.innerHTML = '';
for (const choice of choices) {
node.appendChild(option(choice.value, choice.label));
}
if (previous) node.value = previous;
}
function unique(values) {
const out = [];
for (const value of values) if (value != null && !out.includes(value)) out.push(value);
return out;
}
function renderDevices() {
const list = el('devices');
list.innerHTML = '';
const names = Object.keys(mirror.personas);
if (!names.length) {
const note = document.createElement('p');
note.className = 'rail-note';
note.textContent = 'No devices yet — run: fps gen';
list.appendChild(note);
return;
}
for (const id of names) {
const persona = mirror.personas[id];
const button = document.createElement('button');
button.type = 'button';
button.className = 'device';
button.setAttribute('aria-current', id === name ? 'true' : 'false');
button.textContent = (PLATFORM_LABEL[persona.platform] || persona.platform) + ' \u00b7 ' +
(BROWSER_LABEL[persona.browser] || persona.browser);
const small = document.createElement('small');
const customised = (state.overrides || {})[id];
const active = id === state.active;
small.textContent = (active ? 'active \u00b7 ' : '') +
(customised ? 'customised \u00b7 ' : '') + id;
button.appendChild(small);
button.addEventListener('click', () => pick(id));
list.appendChild(button);
}
renderActive();
}
function renderActive() {
const button = el('activate');
const note = el('active-note');
if (!button) return;
if (!name) {
button.disabled = true;
button.textContent = 'Use for spoofing';
if (note) note.textContent = 'No device selected.';
return;
}
const active = name === state.active;
button.disabled = active;
button.textContent = active ? 'Active for spoofing' : 'Use for spoofing';
if (note) note.textContent = active
? 'Active device: ' + name
: 'Selected for editing: ' + name + '. Use the button to make it active.';
}
function renderLocks() {
const box = el('locks');
box.innerHTML = '';
const pinned = new Set(state.locks || []);
for (const item of LOCKABLE) {
const chip = document.createElement('button');
chip.type = 'button';
chip.className = 'chip';
chip.textContent = item.label;
chip.setAttribute('aria-pressed', pinned.has(item.key) ? 'true' : 'false');
chip.addEventListener('click', () => toggleLock(item.key));
box.appendChild(chip);
}
}
function renderPins() {
const pinned = new Set(state.locks || []);
document.querySelectorAll('[data-lock]').forEach((button) => {
const on = pinned.has(button.dataset.lock);
button.setAttribute('aria-pressed', on ? 'true' : 'false');
button.textContent = on ? 'Pinned' : 'Pin';
});
}
async function toggleLock(key) {
const next = new Set(state.locks || []);
if (next.has(key)) next.delete(key);
else next.add(key);
const response = await send({ type: 'setState', patch: { locks: [...next] } });
state = { ...state, ...(response.state || {}) };
renderLocks();
renderPins();
setStatus(next.has(key) ? 'Pinned ' + key + ' \u2014 rerolls will keep it.' : 'Unpinned ' + key + '.');
}
function renderLanguages() {
const list = el('languages');
list.innerHTML = '';
const languages = draft.languagesZ || [];
languages.forEach((tag, index) => {
const item = document.createElement('li');
const label = document.createElement('button');
label.type = 'button';
label.className = 'tag-button';
label.textContent = tag;
if (index > 0) {
label.title = 'Make ' + tag + ' the primary language';
label.addEventListener('click', () => {
update('languagesZ', [tag, ...languages.filter((other) => other !== tag)]);
renderLanguages();
});
} else {
label.title = 'Primary language \u2014 sent as navigator.language';
label.disabled = true;
}
item.appendChild(label);
if (index === 0) {
const mark = document.createElement('span');
mark.className = 'primary-mark';
mark.textContent = 'primary';
item.appendChild(mark);
}
const remove = document.createElement('button');
remove.type = 'button';
remove.className = 'remove';
remove.textContent = '\u00d7';
remove.setAttribute('aria-label', 'Remove ' + tag);
remove.addEventListener('click', () => {
update('languagesZ', languages.filter((_, i) => i !== index));
renderLanguages();
});
item.appendChild(remove);
list.appendChild(item);
});
}
function renderTimezoneOptions() {
const node = el('timezone');
let zones = [];
try {
zones = typeof Intl.supportedValuesOf === 'function' ? Intl.supportedValuesOf('timeZone') : [];
} catch (error) {
zones = [];
}
if (!zones.length) zones = [draft.timezone || 'UTC'];
if (draft.timezone && !zones.includes(draft.timezone)) zones = [draft.timezone, ...zones];
node.innerHTML = '';
for (const zone of zones) node.appendChild(option(zone, zone));
}
function renderScreenOptions() {
const node = el('screen');
const combos = unique(Object.values(mirror.personas).map((p) => p.screenX + 'x' + p.screenY));
node.innerHTML = '';
for (const combo of combos) node.appendChild(option(combo, combo.replace('x', ' \u00d7 ')));
node.appendChild(option('custom', 'custom\u2026'));
const current = draft.screenX + 'x' + draft.screenY;
node.value = combos.includes(current) ? current : 'custom';
}
function renderGpuOptions() {
const node = el('webglRenderer');
const platform = draft.platform;
const sameOs = Object.values(mirror.personas)
.filter((p) => p.platform === platform && p.webglRenderer)
.map((p) => p.webglRenderer);
const choices = unique([draft.webglRenderer, ...sameOs]);
node.innerHTML = '';
for (const renderer of choices) node.appendChild(option(renderer, renderer));
}
function renderMemoryOptions() {
// Only the rungs this build can report, so a saved persona never carries a
// value Chrome would not have produced; Safari reports no memory at all.
const choices = memoryRungs(draft).concat([null]);
const node = el('deviceMemory');
node.innerHTML = '';
for (const value of choices) {
node.appendChild(option(value == null ? '' : value, value == null ? 'not reported' : value + ' GB'));
}
node.value = draft.deviceMemory == null ? '' : String(draft.deviceMemory);
}
function renderPlaceOptions() {
const node = el('geo-place');
node.innerHTML = '';
if (!cities) {
node.appendChild(option('', 'location table unavailable \u2014 run: fps gen'));
node.disabled = true;
return;
}
node.disabled = false;
const entries = Object.entries(cities)
.filter(([, entry]) => entry && entry.city)
.sort((a, b) => String(a[1].city).localeCompare(String(b[1].city)));
for (const [timezone, entry] of entries) {
node.appendChild(option(timezone, entry.city + (entry.country ? ', ' + entry.country : '') +
' \u2014 ' + timezone));
}
if (draft.timezone) node.value = draft.timezone;
}
function renderGeo() {
const geo = draft.geo || {};
el('geo-lat').value = geo.latitude == null ? '' : geo.latitude;
el('geo-lon').value = geo.longitude == null ? '' : geo.longitude;
const near = nearestCity(cities, Number(geo.latitude), Number(geo.longitude));
let label = geo.city ? geo.city + (geo.country ? ', ' + geo.country : '') : '-';
if (near && near.timezone !== draft.timezone) {
label += ' \u00b7 ' + Math.round(near.distance) + ' km from ' + near.timezone;
}
el('geo-city').textContent = label;
if (cities && draft.timezone) el('geo-place').value = draft.timezone;
const problems = check(draft, cities).filter((problem) => problem.field === 'geo');
if (problems.length) {
el('geo-status').className = 'note warn-text';
el('geo-status').textContent = problems[0].message + ' \u2014 flagged, not blocked.';
} else if (geo.city) {
el('geo-status').className = 'note';
el('geo-status').textContent = 'Coordinates match ' + geo.city + ' in ' + draft.timezone + '.';
} else {
el('geo-status').className = 'note';
el('geo-status').textContent = 'No coordinates set.';
}
}
function describeProxy(proxy) {
if (!proxy) return 'none \u2014 the OS route decides egress';
const mode = String(proxy.mode || 'fixed_servers');
if (mode === 'system') return 'system / VPN \u2014 no proxy configured';
if (mode === 'direct') return 'direct \u2014 system proxy ignored';
const socks = String(proxy.scheme || '').indexOf('socks') === 0;
return proxy.scheme + '://' + proxy.host + ':' + proxy.port +
(proxy.username ? (socks ? ' (auth \u2014 use fps relay)' : ' (auth)') : '');
}
function renderProxy() {
const proxy = draft.proxy || null;
const mode = proxy ? String(proxy.mode || 'fixed_servers') : 'system';
const guard = String(draft.webrtcPolicy || 'filter') !== 'off';
el('proxy-mode').value = mode;
el('webrtc-policy').value = guard ? 'filter' : 'off';
el('proxy-scheme').value = proxy && proxy.scheme ? proxy.scheme : 'http';
el('proxy-host').value = proxy && proxy.host ? proxy.host : '';
el('proxy-port').value = proxy && proxy.port ? proxy.port : '';
el('proxy-username').value = proxy && proxy.username ? proxy.username : '';
el('proxy-password').value = proxy && proxy.password ? proxy.password : '';
el('ro-ip').textContent = ipSummary(draft);
el('ro-proxy').textContent = describeProxy(proxy);
el('ro-bypass').textContent = proxy && proxy.bypass && proxy.bypass.length
? proxy.bypass.join(', ')
: '\u2014';
const socksRelay = proxy && String(proxy.scheme || '').indexOf('socks') === 0 && proxy.username;
el('ro-launch').textContent = proxy && String(proxy.mode || 'fixed_servers') === 'fixed_servers'
? 'fps launch ' + (name || 'NAME') + (socksRelay ? ' (relay automatic)' :
' --proxy ' + proxy.scheme + '://' + proxy.host + ':' + proxy.port)
: 'fps launch ' + (name || 'NAME');
if (!guard) {
el('ro-webrtc').textContent = 'guard off \u2014 local/private ICE candidates and non-proxied UDP are not filtered; STUN may reveal a public IP';
} else if (mode === 'fixed_servers' && proxy && proxy.host && proxy.port) {
el('ro-webrtc').textContent = 'local/private host candidates filtered; non-proxied UDP blocked with this proxy; STUN may reveal a public IP';
} else {
el('ro-webrtc').textContent = 'local/private host candidates filtered; no proxy configured, so UDP is not additionally blocked; STUN may reveal a public IP';
}
}
function renderForm() {
if (!draft) return;
renderTimezoneOptions();
el('timezone').value = draft.timezone || 'UTC';
renderPlaceOptions();
const addChoices = unique([...(draft.languagesZ || []), 'en-US', 'en-GB', 'de-DE', 'fr-FR', 'es-ES', 'ja-JP', 'zh-CN']);
el('language-add').innerHTML = '';
for (const tag of addChoices) el('language-add').appendChild(option(tag, tag));
renderLanguages();
renderScreenOptions();
el('screenX').value = draft.screenX;
el('screenY').value = draft.screenY;
const dpr = el('pixelRatio');
dpr.innerHTML = '';
for (const value of DPR_CHOICES) dpr.appendChild(option(value, value + '\u00d7'));
dpr.value = String(draft.pixelRatio);
const cores = el('hardwareConcurrency');
cores.innerHTML = '';
for (const value of CORE_CHOICES) cores.appendChild(option(value, value + ' cores'));
cores.value = String(draft.hardwareConcurrency);
renderMemoryOptions();
renderGpuOptions();
el('webglRenderer').value = draft.webglRenderer || '';
el('webglRenderer').title = draft.webglRenderer || '';
el('canvasSeed').value = draft.canvasSeed == null ? '' : draft.canvasSeed;
el('audioSeed').value = draft.audioSeed == null ? '' : draft.audioSeed;
refresh();
}
function refresh() {
if (!draft) return;
el('ro-ua').textContent = draft.ua || '-';
const brands = ((draft.userAgentData || {}).brands || [])
.map((b) => b.brand + ' ' + b.version).join(', ');
el('ro-brands').textContent = brands || '-';
el('ro-platform').textContent = (draft.platformKey || draft.platform || '-') +
(draft.userAgentData && draft.userAgentData.platformVersion
? ' \u00b7 platformVersion ' + draft.userAgentData.platformVersion : '');
el('ro-touch').textContent = String(draft.touchPoints == null ? 0 : draft.touchPoints);
el('ro-avail').textContent = draft.availX + ' \u00d7 ' + draft.availY;
const problems = check(draft, cities);
const verdict = summarise(problems);
const hits = problems.filter((p) => p.level !== 'ok');
const banner = el('banner');
const editable = !!(state.overrides || {})[name];
if (verdict.level === 'error') {
banner.className = 'banner error';
const first = hits.slice(0, 2).map((p) => p.field + ': ' + p.message).join('; ');
banner.textContent = verdict.text + ' \u2014 ' + first + '. Fix before saving.';
} else if (verdict.level === 'warn') {
banner.className = 'banner warn';
banner.textContent = verdict.text + ' \u2014 allowed, but a detector may notice.';
} else {
banner.className = 'banner ok';
banner.textContent = editable
? 'Coherent. Customised over the baked persona.'
: 'Coherent \u2014 exactly as generated.';
}
const list = el('checks');
list.innerHTML = '';
if (!hits.length) {
const item = document.createElement('li');
item.className = 'ok';
item.textContent = 'No contradictions between OS, screen, hardware, locale and GPU';
list.appendChild(item);
}
for (const problem of hits) {
const item = document.createElement('li');
item.className = problem.level;
item.textContent = problem.field + ': ' + problem.message;
list.appendChild(item);
}
el('coherence-count').textContent = verdict.level === 'ok' ? 'none' : verdict.text;
const patches = (state.overrides || {})[name] || {};
const patchCount = Object.keys(patches).length;
el('ap-name').textContent = name || '-';
el('ap-seeds').textContent = draft.canvasSeed + ' / ' + draft.audioSeed;
el('ap-overrides').textContent = patchCount
? patchCount + ' field' + (patchCount === 1 ? '' : 's') + ' over the baked persona'
: 'none \u2014 exactly as generated';
const appliedProxy = draft.proxy &&
String(draft.proxy.mode || 'fixed_servers') === 'fixed_servers' &&
draft.proxy.host && draft.proxy.port;
el('ap-egress').textContent = appliedProxy
? draft.proxy.scheme + '://' + draft.proxy.host + ':' + draft.proxy.port + ' (via proxy)'
: 'OS route (no project proxy)';
renderGeo();
renderProxy();
el('save').disabled = verdict.level === 'error';
syncDirty();
}
function update(key, value) {
setDraft(derived({ ...draft, [key]: value }));
if (key === 'deviceMemory') renderMemoryOptions();
refresh();
}
function setTimezone(zone) {
if (!draft) return;
const entry = cities && cities[zone];
const next = { ...draft, timezone: zone };
if (entry) {
next.geo = { ...entry, accuracy: (draft.geo && draft.geo.accuracy) || entry.accuracy };
}
setDraft(derived(next));
if (entry) el('geo-place').value = zone;
renderGeo();
refresh();
setStatus(entry
? 'Timezone ' + zone + '; coordinates moved to ' + entry.city + '.'
: 'Timezone ' + zone + '; no catalog city, coordinates left unchanged.');
}
function pick(id, force = false) {
if (!force && id !== name && isDirty() && !confirmDiscard()) return false;
name = id;
draft = mergePersona(baked(), savedPatch());
history = [];
resetHistory();
renderDevices();
renderForm();
setStatus('');
return true;
}
const SHUFFLE_GROUPS = {
screen: ['screenX', 'screenY', 'pixelRatio'],
hardware: ['hardwareConcurrency', 'deviceMemory'],
gpu: ['webglRenderer']
};
function setRandomize(text) {
const node = el('randomize-status');
if (node) node.textContent = text;
setStatus(text);
}
function applyShuffle(groups) {
if (!draft) return;
const pinned = new Set(state.locks || []);
const wanted = groups.filter((group) => !pinned.has(group));
if (!wanted.length) {
setRandomize('Those sections are pinned \u2014 unpin one to shuffle it.');
return;
}
let source = null;
if (wanted.some((group) => group !== 'noise')) {
const same = Object.entries(mirror.personas)
.filter(([id, p]) => id !== name && p.platform === draft.platform);
const pool = same.length ? same : Object.entries(mirror.personas).filter(([id]) => id !== name);
if (!pool.length) {
setRandomize('Only one persona \u2014 run: fps gen for more.');
return;
}
source = pool[Math.floor(Math.random() * pool.length)][1];
}
let next = { ...draft };
for (const group of wanted) {
if (group === 'noise') {
next = rotateSeeds(next);
continue;
}
for (const field of SHUFFLE_GROUPS[group]) {
if (source[field] !== undefined) next[field] = source[field];
}
}
setDraft(derived(next));
renderForm();
setRandomize('Shuffled ' + wanted.join(', ') + '. Not saved until you press Save.');
}
async function persist(patch) {
const response = await send({ type: 'setState', patch });
state = { ...state, ...(response.state || {}) };
return response;
}
function setStatus(text) {
el('status').textContent = text;
}
el('section-jump').addEventListener('change', (event) => {
const target = document.querySelector(event.target.value);
if (!target) return;
const group = target.closest('details.group');
if (group) group.open = true;
target.scrollIntoView({ block: 'start' });
event.target.value = '';
});
el('timezone').addEventListener('change', (event) => setTimezone(event.target.value));
el('language-push').addEventListener('click', () => {
const tag = el('language-add').value;
const languages = draft.languagesZ || [];
if (!tag || languages.includes(tag)) return;
update('languagesZ', [...languages, tag]);
renderLanguages();
});
el('screen').addEventListener('change', (event) => {
if (event.target.value === 'custom') return;
const [width, height] = event.target.value.split('x').map(Number);
setDraft(derived({ ...draft, screenX: width, screenY: height }));
el('screenX').value = width;
el('screenY').value = height;
refresh();
});
el('screenX').addEventListener('change', (event) => update('screenX', Number(event.target.value) || 320));
el('screenY').addEventListener('change', (event) => update('screenY', Number(event.target.value) || 320));
el('pixelRatio').addEventListener('change', (event) => update('pixelRatio', Number(event.target.value)));
el('hardwareConcurrency').addEventListener('change', (event) => update('hardwareConcurrency', Number(event.target.value)));
el('deviceMemory').addEventListener('change', (event) => {
const raw = event.target.value;
update('deviceMemory', raw === '' ? null : Number(raw));
});
el('webglRenderer').addEventListener('change', (event) => update('webglRenderer', event.target.value));
el('canvasSeed').addEventListener('change', (event) => update('canvasSeed', Number(event.target.value) || 1));
el('audioSeed').addEventListener('change', (event) => update('audioSeed', Number(event.target.value) || 2));
function applyGeo(latitude, longitude) {
const accuracy = (draft.geo && draft.geo.accuracy) || 50;
update('geo', { ...(draft.geo || {}), latitude, longitude, accuracy });
}
el('geo-lat').addEventListener('change', (event) => {
applyGeo(Number(event.target.value), Number((draft.geo || {}).longitude));
});
el('geo-lon').addEventListener('change', (event) => {
applyGeo(Number((draft.geo || {}).latitude), Number(event.target.value));
});
el('geo-place').addEventListener('change', (event) => {
const zone = event.target.value;
const entry = cities && cities[zone];
if (!entry) return;
setDraft(derived({ ...draft, timezone: zone, geo: { ...entry } }));
el('timezone').value = zone;
renderGeo();
refresh();
setStatus('Location set to ' + entry.city + ' (' + zone + ') \u2014 coordinates moved with it.');
});
el('geo-snap').addEventListener('click', () => {
const geo = draft.geo || {};
const near = nearestCity(cities, Number(geo.latitude), Number(geo.longitude));
if (!near) {
setStatus('No location table loaded \u2014 run: fps gen, then reload this page.');
return;
}
setDraft(derived({
...draft,
timezone: near.timezone,
geo: { ...near.entry, accuracy: geo.accuracy || near.entry.accuracy }
}));
el('timezone').value = near.timezone;
renderGeo();
refresh();
setStatus('Snapped to ' + near.entry.city + ' (' + near.timezone + ').');
});
el('webrtc-policy').addEventListener('change', (event) => {
update('webrtcPolicy', event.target.value);
setStatus(event.target.value === 'off'
? 'WebRTC leak guard off in this draft \u2014 Save to write it. Local/private candidates may be exposed.'
: 'WebRTC leak guard on in this draft \u2014 Save to write it.');
});
el('proxy-mode').addEventListener('change', () => {
const mode = el('proxy-mode').value;
if (mode === 'fixed_servers') {
setStatus('Fill in the proxy fields or paste a provider URL, then save.');
return;
}
update('proxy', { mode });
setStatus(mode === 'direct'
? 'Direct routing selected \u2014 Save to write it. Chrome then ignores the system proxy.'
: 'System routing selected \u2014 Save to write it. An OS-level VPN then applies.');
});
el('proxy-paste').addEventListener('click', () => {
const result = parseProxyUrl(el('proxy-url').value);
if (result.error) {
setStatus('Proxy URL: ' + result.error);
return;
}
update('proxy', result.proxy);
el('proxy-url').value = '';
setStatus('Proxy set from URL \u2014 Save to write it. Credentials stay in this browser profile.');
});
el('proxy-apply').addEventListener('click', () => {
const result = normaliseProxy({
scheme: el('proxy-scheme').value,
host: el('proxy-host').value,
port: Number(el('proxy-port').value),
username: el('proxy-username').value || null,
password: el('proxy-password').value
});
if (result.error) {
setStatus('Proxy: ' + result.error);
return;
}
update('proxy', result.proxy);
setStatus('Proxy set in this draft \u2014 Save to write it. Reload pages to re-route them.');
});
el('proxy-clear').addEventListener('click', () => {
update('proxy', { mode: 'system' });
setStatus('System routing selected \u2014 Save to write it. Your OS route, including any VPN, then applies.');
});
el('proxy-forget').addEventListener('click', () => {
const proxy = draft && draft.proxy ? { ...draft.proxy } : null;
if (!proxy || (!proxy.username && !proxy.password && !proxy.authRequired)) {
setStatus('There are no stored proxy credentials to forget.');
return;
}
delete proxy.username;
delete proxy.password;
delete proxy.authRequired;
setDraft(derived({ ...draft, proxy }));
renderForm();
setStatus('Proxy credentials removed. Save to write the change.');
});
el('canvas-dice').addEventListener('click', () => {
setDraft(rotateSeeds(draft));
el('canvasSeed').value = draft.canvasSeed;
el('audioSeed').value = draft.audioSeed;
refresh();
});
el('audio-dice').addEventListener('click', () => {
setDraft(rotateSeeds(draft));
el('canvasSeed').value = draft.canvasSeed;
el('audioSeed').value = draft.audioSeed;
refresh();
});
el('save').addEventListener('click', async () => {
if (!name) return;
const patch = diffPersona(baked(), draft);
const overrides = { ...(state.overrides || {}) };
if (Object.keys(patch).length) overrides[name] = patch;
else delete overrides[name];
await persist({ overrides });
renderDevices();
renderForm();
resetHistory();
chrome.tabs.query({ url: ['http://*/*', 'https://*/*'] }, (tabs) => {
const count = (tabs || []).length;
const saved = Object.keys(patch).length
? 'Saved. '
: 'Saved \u2014 this device matches the generated persona. ';
setStatus(saved + (count
? 'Reload your ' + count + ' open http(s) tab to apply the JavaScript side.'
: 'JavaScript patches apply on the next page load; headers are already live.'));
});
});
el('reset-persona').addEventListener('click', async () => {
const overrides = { ...(state.overrides || {}) };
delete overrides[name];
await persist({ overrides });
pick(name, true);
setStatus('Reverted ' + name + ' to the generated persona.');
});
el('reset-all').addEventListener('click', async () => {
await persist({ overrides: {}, locks: [] });
renderLocks();
renderPins();
pick(name, true);
setStatus('Removed all edits and pins.');
});
el('undo').addEventListener('click', () => {
if (historyIndex <= 0) return;
historyIndex -= 1;
draft = clone(history[historyIndex]);
renderForm();
setStatus('Undid the last edit.');
});
el('redo').addEventListener('click', () => {
if (historyIndex < 0 || historyIndex >= history.length - 1) return;
historyIndex += 1;
draft = clone(history[historyIndex]);
renderForm();
setStatus('Redid the last edit.');
});
el('discard').addEventListener('click', () => {
if (!isDirty()) return;
draft = baseline();
history = [];
resetHistory();
renderForm();
setStatus('Discarded unsaved edits.');
});
document.querySelectorAll('[data-lock]').forEach((button) => {
button.addEventListener('click', () => toggleLock(button.dataset.lock));
});
el('activate').addEventListener('click', async () => {
if (!name || name === state.active) return;
await persist({ active: name });
await send({ type: 'applyNow' });
renderDevices();
setStatus(name + ' is now the active persona. Headers are live; reload pages for the JavaScript side.');
});
function selectedRollGroups() {
return ['screen', 'hardware', 'gpu', 'noise'].filter((group) => {
const node = el('roll-' + group);
return !node || node.checked;
});
}
el('roll-selected').addEventListener('click', () => applyShuffle(selectedRollGroups()));
el('reroll-fields').addEventListener('click', () => applyShuffle(['screen', 'hardware', 'gpu', 'noise']));
el('shuffle-screen').addEventListener('click', () => applyShuffle(['screen']));
el('shuffle-hardware').addEventListener('click', () => applyShuffle(['hardware']));
el('shuffle-graphics').addEventListener('click', () => applyShuffle(['gpu']));
el('shuffle-noise').addEventListener('click', () => applyShuffle(['noise']));
el('export').addEventListener('click', () => {
downloadJSON(name + '.json', redactPersona(draft));
setStatus('Exported ' + name + '.json without credentials.');
});
el('workspace-export').addEventListener('click', () => {
if (isDirty()) {
 el('workspace-status').textContent = 'Save or discard unsaved edits before exporting a workspace.';
 return;
}
const payload = buildWorkspace({
 personas: { ...bakedPersonas, ...(state.workspacePersonas || {}) },
 imports: state.imports || {},
 overrides: state.overrides || {},
 locks: state.locks || [],
 active: state.active,
 settings: { enabled: state.enabled !== false }
});
const text = JSON.stringify(payload, null, 2);
el('workspace-text').value = text;
downloadJSON('fp-spoof-workspace.json', payload);
 el('workspace-status').textContent = 'Exported a credential-free workspace.';
});
el('workspace-pick').addEventListener('click', () => el('workspace-file').click());
el('workspace-file').addEventListener('change', async () => {
const file = el('workspace-file').files && el('workspace-file').files[0];
if (!file) return;
el('workspace-text').value = await file.text();
el('workspace-status').textContent = 'Loaded ' + file.name + ' — press Import workspace.';
});
el('workspace-import').addEventListener('click', async () => {
const parsed = parseWorkspace(el('workspace-text').value.trim());
if (parsed.error) {
el('workspace-status').textContent = 'Import failed: ' + parsed.error;
return;
}
if (isDirty() && !confirmDiscard()) return;
const result = await send({
 type: 'importWorkspace',
 workspace: parsed.workspace,
 mode: el('workspace-mode').value
});
if (!result.ok) {
el('workspace-status').textContent = 'Import failed: ' + result.error;
return;
}
state = await readState();
mirror.personas = { ...bakedPersonas, ...(state.workspacePersonas || {}), ...(state.imports || {}) };
renderDevices();
renderLocks();
renderPins();
pick(state.active || mirror.default || Object.keys(mirror.personas)[0] || null, true);
el('workspace-status').textContent = 'Imported workspace (' + el('workspace-mode').value + ').';
});
function wireCopy(buttonId, resolve) {
const button = el(buttonId);
if (!button) return;
button.addEventListener('click', async () => {
const label = button.textContent;
let target = '';
try { target = String(resolve() || ''); } catch (error) { target = ''; }
if (!target) {
button.textContent = 'Nothing to copy';
} else {
try {
await navigator.clipboard.writeText(target);
button.textContent = 'Copied';
} catch (error) {
button.textContent = 'Select and copy';
}
}
setTimeout(() => { button.textContent = label; }, 1600);
});
}
wireCopy('audit-copy', () => el('audit-command') && el('audit-command').textContent);
wireCopy('ai-copy', () => el('ai-brief') && el('ai-brief').textContent);
wireCopy('ai-skill-copy', () => el('ai-skill') && el('ai-skill').textContent);
wireCopy('ai-browse-copy', () => el('ai-browse') && el('ai-browse').textContent);
async function loadAudit() {
const badge = el('audit-score');
if (!badge) return;
try {
const response = await fetch('../data/audit.json');
if (!response.ok) return;
const data = await response.json();
const total = Number(data.total) || 0;
const failed = Number(data.failed) || 0;
badge.textContent = String(data.score) + '% ' + (total - failed) + '/' + total;
const rows = el('audit-rows');
if (!rows) return;
const failures = Array.isArray(data.failures) ? data.failures : [];
rows.textContent = failures.length
? 'failing: ' + failures.map((row) => row.id + ' (' + row.actual + ')').join(', ')
: 'no failed checks — ' + (data.persona || 'persona') + ' — ' + (data.when || '');
} catch (error) {
}
}
loadAudit();
async function boot() {
const response = await fetch(chrome.runtime.getURL('personas.json'));
mirror = await response.json();
if (!mirror.personas) mirror.personas = {};
try {
const table = await (await fetch(chrome.runtime.getURL('geo.json'))).json();
cities = table.cities || null;
} catch (error) {
cities = null;
}
state = await readState();
// Generated personas live in personas.json; imported/workspace personas live
// in storage. Keep the baked set separate for workspace export.
bakedPersonas = { ...mirror.personas };
Object.assign(mirror.personas, state.workspacePersonas || {});
Object.assign(mirror.personas, state.imports || {});
if (!state.active) state.active = mirror.default || Object.keys(mirror.personas)[0] || null;
renderLocks();
renderPins();
pick(state.active);
if (!Object.keys(mirror.personas).length) {
setStatus('personas.json is empty — run: fps gen, then reload this page.');
}
}
boot();
async function loadTunnels() {
const target = el('vpn-list');
if (!target) return;
try {
const response = await fetch('../data/vpn.json');
if (!response.ok) return;
const data = await response.json();
const seen = (data.tunnels || []).filter((entry) => entry.installed);
const parts = seen.map((entry) => entry.label + ': ' + entry.state);
if (!seen.length && !(data.interfaces || []).length) {
target.textContent = 'No VPN client detected on this machine.';
} else {
target.textContent = parts.concat(
(data.interfaces || []).length ? ['interfaces: ' + data.interfaces.join(', ')] : []
).join(' \u00b7 ');
}
} catch (error) {
}
}
loadTunnels();
function profileNames() {
return Object.keys(mirror.personas || {});
}
function resolved(name) {
return mergePersona(mirror.personas[name], (state.overrides || {})[name]);
}
el('import-pick').addEventListener('click', () => el('import-file').click());
el('import-file').addEventListener('change', async () => {
const file = el('import-file').files && el('import-file').files[0];
if (!file) return;
el('import-text').value = await file.text();
el('import-status').textContent = 'Loaded ' + file.name + ' — press Import.';
});
el('import-apply').addEventListener('click', async () => {
const text = el('import-text').value.trim();
if (!text) {
el('import-status').textContent = 'Import failed: paste a profile or choose a file.';
return;
}
if (isDirty() && !confirmDiscard()) return;
const result = await send({ type: 'importProfile', text, name });
if (!result.ok) {
el('import-status').textContent = 'Import failed: ' + result.error;
return;
}
const stored = await readState();
Object.assign(mirror.personas, stored.workspacePersonas || {});
Object.assign(mirror.personas, stored.imports || {});
if (stored.active) state.active = stored.active;
renderDevices();
pick(stored.active || Object.keys(stored.imports || {}).pop());
el('import-status').textContent = 'Imported ' + result.accepted.join(', ') +
(result.rejected.length ? ' — rejected: ' + result.rejected.join('; ') : '');
});
el('stats-run').addEventListener('click', () => {
const names = profileNames();
const overrides = state.overrides || {};
const edited = names.filter((name) => overrides[name]).length;
const locks = (state.locks || []).length;
el('stats-out').textContent = [
'baked personas   ' + Object.keys(bakedPersonas).length,
'workspace        ' + Object.keys(state.workspacePersonas || {}).length,
'imported         ' + Object.keys(state.imports || {}).length,
'edited           ' + edited,
'pins             ' + locks,
'active           ' + (state.active || 'none'),
'schema           v' + state.schemaVersion
].join('\n');
});
el('diff-run').addEventListener('click', () => {
const names = profileNames();
if (names.length < 2) {
el('diff-out').textContent = 'Need two personas to compare.';
return;
}
const select = (id, fallback) => {
const node = el(id);
if (!node.options.length) {
names.sort().forEach((name) => node.add(new Option(name, name)));
}
if (!node.value) node.value = names[fallback] || names[0];
return node.value;
};
const left = resolved(select('diff-a', 0));
const right = resolved(select('diff-b', 1));
const keys = [...new Set([...Object.keys(left), ...Object.keys(right)])].sort();
const lines = keys.filter((key) => JSON.stringify(left[key]) !== JSON.stringify(right[key]))
.map((key) => key.padEnd(20) + String(JSON.stringify(left[key])).slice(0, 30) +
'  ->  ' + String(JSON.stringify(right[key])).slice(0, 30));
el('diff-out').textContent = lines.length ? lines.join('\n') : 'no differences';
});
let confirmingDelete = false;
el('delete').addEventListener('click', async () => {
if (isDirty() && !confirmDiscard()) return;
if (!confirmingDelete) {
confirmingDelete = true;
el('delete').textContent = 'Confirm delete';
el('delete-status').textContent = 'Press again to delete ' + name + '.';
return;
}
confirmingDelete = false;
el('delete').textContent = 'Delete this persona';
const result = await send({ type: 'deleteImported', name });
if (!result.ok) {
el('delete-status').textContent = result.error;
return;
}
delete mirror.personas[name];
renderDevices();
delete (state.workspacePersonas || {})[name];
delete (state.imports || {})[name];
const remaining = Object.keys(mirror.personas);
pick(remaining[0] || null, true);
el('delete-status').textContent = 'Deleted ' + name + '.';
});
el('clear-local').addEventListener('click', async () => {
if (!window.confirm('Clear edits, pins, imported personas and extension state? Generated personas remain.')) return;
const result = await send({ type: 'clearLocalData' });
if (!result.ok) {
setStatus('Clear failed: ' + (result.error || 'unknown error'));
return;
}
state = await readState();
mirror.personas = { ...bakedPersonas };
name = null;
renderDevices();
renderLocks();
renderPins();
pick(state.active || mirror.default || Object.keys(mirror.personas)[0] || null, true);
setStatus('Cleared local edits, pins, imports and extension state. Generated personas remain.');
});
window.addEventListener('beforeunload', (event) => {
if (!isDirty()) return;
event.preventDefault();
event.returnValue = '';
});
