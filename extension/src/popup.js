import {
readState,
mergePersona,
derived,
check,
summarise,
rerollCandidates,
nextIdentity,
nextInCycle,
rotateSeeds,
diffPersona,
describeDevice,
describeScreen,
shortUa,
shortGpu,
ipSummary,
normaliseProxy,
quickProxy,
PLATFORM_LABEL,
BROWSER_LABEL,
LOCKABLE
} from './schema.js';
const el = (id) => document.getElementById(id);
const enabledInput = el('enabled');
const personaSelect = el('personas');
const locksBox = el('locks');
const verdict = el('verdict');
const summary = el('summary');
const status = el('status');
// A write that finishes after a newer one must not win. Every message bumps the
// sequence, so a slow commit() cannot overwrite what a later click said.
let statusSeq = 0;
function say(text) {
statusSeq += 1;
status.textContent = text;
return statusSeq;
}
const quickNote = el('quick-note');
const tuneNote = el('tune-note');
const firstRun = el('first-run');
let mirror = { personas: {}, default: null };
let state = null;
let cities = null;
const send = (message) => new Promise((resolve) => chrome.runtime.sendMessage(message, (r) => resolve(r || {})));
function resolved() {
const name = state && state.active;
if (!name) return null;
return mergePersona(mirror.personas[name], (state.overrides || {})[name]);
}
function labelFor(name) {
const p = mirror.personas[name];
if (!p) return name;
return (PLATFORM_LABEL[p.platform] || p.platform) + ' \u00b7 ' +
(BROWSER_LABEL[p.browser] || p.browser) + (p.version ? ' ' + p.version : '');
}
function renderPersonas() {
const names = Object.keys(mirror.personas);
personaSelect.innerHTML = '';
if (firstRun) firstRun.hidden = !!names.length;
if (!names.length) {
const option = document.createElement('option');
option.value = '';
option.textContent = 'none \u2014 run: fps gen';
personaSelect.appendChild(option);
personaSelect.disabled = true;
return;
}
personaSelect.disabled = false;
const groups = new Map();
for (const name of names) {
const p = mirror.personas[name] || {};
const group = PLATFORM_LABEL[p.platform] || 'other';
if (!groups.has(group)) groups.set(group, []);
groups.get(group).push(name);
}
for (const [group, members] of groups) {
const optgroup = document.createElement('optgroup');
optgroup.label = group;
for (const name of members) {
const option = document.createElement('option');
option.value = name;
option.textContent = labelFor(name);
optgroup.appendChild(option);
}
personaSelect.appendChild(optgroup);
}
if (state.active) personaSelect.value = state.active;
}
function renderLocks() {
const pinned = new Set(state.locks || []);
locksBox.innerHTML = '';
for (const item of LOCKABLE) {
const chip = document.createElement('button');
chip.type = 'button';
chip.className = 'chip' + (pinned.has(item.key) ? ' on' : '');
chip.textContent = item.label;
chip.setAttribute('aria-pressed', pinned.has(item.key) ? 'true' : 'false');
chip.addEventListener('click', () => toggleLock(item.key));
locksBox.appendChild(chip);
}
}
function renderQuick() {
const persona = resolved();
const cityNode = el('quick-city');
if (!cityNode) return;
cityNode.innerHTML = '';
if (cities) {
cityNode.disabled = false;
const entries = Object.entries(cities)
.filter(([, entry]) => entry && entry.city)
.sort((a, b) => String(a[1].city).localeCompare(String(b[1].city)));
for (const [zone, entry] of entries) {
const option = document.createElement('option');
option.value = zone;
option.textContent = entry.city + (entry.country ? ', ' + entry.country : '') + ' \u2014 ' + zone;
cityNode.appendChild(option);
}
if (persona && cities[persona.timezone]) cityNode.value = persona.timezone;
} else {
const option = document.createElement('option');
option.value = '';
option.textContent = 'location table unavailable \u2014 run: fps gen';
cityNode.appendChild(option);
cityNode.disabled = true;
}
const proxy = persona && persona.proxy;
const mode = proxy ? String(proxy.mode || 'fixed_servers') : 'system';
el('quick-route').value = mode;
el('quick-proxy').hidden = mode !== 'fixed_servers';
el('quick-scheme').value = proxy && proxy.scheme ? proxy.scheme : 'http';
el('quick-host').value = proxy && proxy.host ? proxy.host : '';
el('quick-port').value = proxy && proxy.port ? proxy.port : '';
quickNote.textContent = persona ? ipSummary(persona) : '';
}
function fillTuneSelect(node, choices, current) {
if (!node) return;
node.innerHTML = '';
const seen = new Set();
for (const choice of choices) {
if (seen.has(choice.value)) continue;
seen.add(choice.value);
const option = document.createElement('option');
option.value = choice.value;
option.textContent = choice.label;
node.appendChild(option);
}
if (!seen.has(current)) {
const option = document.createElement('option');
option.value = current;
option.textContent = 'Current device';
node.appendChild(option);
}
node.value = current;
node.disabled = !choices.length;
}
function renderTune() {
const persona = resolved();
const screenNode = el('tune-screen');
const hardwareNode = el('tune-hardware');
const gpuNode = el('tune-gpu');
if (!screenNode || !hardwareNode || !gpuNode) return;
if (!persona) {
fillTuneSelect(screenNode, [], '');
fillTuneSelect(hardwareNode, [], '');
fillTuneSelect(gpuNode, [], '');
if (tuneNote) tuneNote.textContent = '';
return;
}
const same = Object.values(mirror.personas).filter((p) => p && p.platform === persona.platform);
const screens = [];
const hardware = [];
const gpus = [];
for (const source of same) {
const screenValue = JSON.stringify([source.screenX, source.screenY, source.pixelRatio]);
screens.push({ value: screenValue, label: describeScreen(source) });
const hardwareValue = JSON.stringify([source.hardwareConcurrency, source.deviceMemory]);
hardware.push({ value: hardwareValue, label: source.hardwareConcurrency + ' cores / ' +
(source.deviceMemory == null ? 'n/a' : source.deviceMemory + ' GB') });
if (source.webglRenderer) gpus.push({ value: source.webglRenderer, label: shortGpu(source) });
}
fillTuneSelect(screenNode, screens, JSON.stringify([persona.screenX, persona.screenY, persona.pixelRatio]));
fillTuneSelect(hardwareNode, hardware, JSON.stringify([persona.hardwareConcurrency, persona.deviceMemory]));
fillTuneSelect(gpuNode, gpus, persona.webglRenderer || '');
if (tuneNote) tuneNote.textContent = 'Bundled picks keep screen, CPU, and GPU coherent.';
}
function renderSummary() {
const persona = resolved();
if (!persona) {
summary.textContent = '';
appendSummaryRow('no persona', 'run: fps gen');
verdict.className = 'verdict';
verdict.textContent = '';
renderTune();
return;
}
const ipNode = document.getElementById('ip-note');
if (ipNode) ipNode.textContent = ipSummary(persona);
const city = cities && cities[persona.timezone] ? cities[persona.timezone].city : null;
const rows = [
['user agent', shortUa(persona)],
['screen', describeScreen(persona)],
['cores / mem', persona.hardwareConcurrency + ' / ' + (persona.deviceMemory == null ? 'n/a' : persona.deviceMemory + ' GB')],
['locale', ((persona.languagesZ || []).join(',') || '?') + ' \u00b7 ' + (persona.timezone || '?') +
(city ? ' \u00b7 ' + city : '')],
['gpu', shortGpu(persona)],
['device', describeDevice(persona)]
];
summary.textContent = '';
for (const [key, value] of rows) appendSummaryRow(key, value);
const problems = check(persona, cities);
const verdictInfo = summarise(problems);
verdict.className = 'verdict ' + verdictInfo.level;
verdict.textContent = verdictInfo.text;
const pinned = (state.locks || []).length;
if (problems.length) {
const details = problems.slice(0, 3).map((p) => p.message).join(' \u00b7 ');
verdict.title = details + (pinned && problems[0].level === 'warn' ? ' (pinned fields are not auto-fixed)' : '');
} else {
verdict.title = '';
}
renderTune();
function appendSummaryRow(key, value) {
const row = document.createElement('div');
const label = document.createElement('span');
label.textContent = key;
const val = document.createElement('b');
val.textContent = String(value);
row.appendChild(label);
row.appendChild(val);
summary.appendChild(row);
}
}
async function toggleLock(key) {
const locks = new Set(state.locks || []);
if (locks.has(key)) locks.delete(key);
else locks.add(key);
await persist({ locks: [...locks] });
renderLocks();
renderSummary();
renderQuick();
status.textContent = 'Pinned: ' + (locks.size ? [...locks].join(', ') : 'none');
}
async function persist(patch) {
const result = await send({ type: 'setState', patch });
state = { ...state, ...(result.state || {}) };
return result;
}
async function commit(next, message) {
const seq = ++statusSeq;
const name = state.active;
const base = mirror.personas[name];
if (!base) return false;
const candidate = derived(next);
const problems = check(candidate, cities);
const info = summarise(problems);
if (info.level === 'error') {
const detail = problems.filter((p) => p.level === 'error')
.slice(0, 3).map((p) => p.field + ': ' + p.message).join(' \u00b7 ');
verdict.className = 'verdict error';
verdict.textContent = 'Not applied: ' + detail;
verdict.title = detail;
status.textContent = 'Not applied \u2014 fix the error first.';
return false;
}
const patch = diffPersona(base, candidate);
const overrides = { ...(state.overrides || {}) };
if (Object.keys(patch).length) overrides[name] = patch;
else delete overrides[name];
await persist({ overrides });
await send({ type: 'applyNow' });
renderSummary();
renderQuick();
if (seq === statusSeq) {
status.textContent = message + (info.level === 'warn' ? ' Warning: ' + info.text + '.' : '');
}
return true;
}
async function applyTune(group, value) {
const persona = resolved();
if (!persona) return;
if ((state.locks || []).includes(group)) {
status.textContent = group + ' is pinned \u2014 unpin it to tune.';
renderTune();
return;
}
let decoded = null;
if (group !== 'gpu') {
try { decoded = JSON.parse(value); } catch (error) { return; }
}
const source = Object.values(mirror.personas).find((p) => {
if (!p || p.platform !== persona.platform) return false;
if (group === 'screen') {
return JSON.stringify([p.screenX, p.screenY, p.pixelRatio]) === value;
}
if (group === 'hardware') {
return JSON.stringify([p.hardwareConcurrency, p.deviceMemory]) === value;
}
return p.webglRenderer === value;
});
if (!source) return;
const next = { ...persona };
if (group === 'screen') {
next.screenX = decoded[0];
next.screenY = decoded[1];
next.pixelRatio = decoded[2];
} else if (group === 'hardware') {
next.hardwareConcurrency = decoded[0];
next.deviceMemory = decoded[1];
} else if (group === 'gpu') {
next.webglRenderer = source.webglRenderer;
next.webglVendor = source.webglVendor;
}
await commit(next, 'Tuned ' + group + '. Reload to apply.');
}
async function copyVerify() {
const command = 'fps verify --extension --name ' + (state.active || 'NAME');
// Speak before the clipboard call: a permission that never settles must not
// leave the popup showing whatever the previous action said.
say('Run: ' + command);
try {
await navigator.clipboard.writeText(command);
say('Copied: ' + command);
} catch (error) {
say('Run: ' + command);
}
}

async function reroll() {
const name = state.active || mirror.default || Object.keys(mirror.personas)[0];
if (!name) return;
const candidates = rerollCandidates(mirror.personas, name, state.locks);
if (!candidates.length) {
status.textContent = 'No persona matches the pinned fields.';
return;
}
const next = nextInCycle(candidates, name);
if (next && next !== name) {
await persist({ active: next });
personaSelect.value = next;
await send({ type: 'applyNow' });
renderSummary();
renderQuick();
status.textContent = 'Rerolled to ' + labelFor(next) + '. Reload to apply.';
} else {
if ((state.locks || []).includes('noise')) {
status.textContent = 'Only one persona matches the pins \u2014 noise is pinned.';
return;
}
const persona = resolved();
const rotated = rotateSeeds(persona);
await commit(rotated, 'Only one persona matches the pins \u2014 reshuffled its noise.');
}
}
async function reshuffle() {
const candidates = rerollCandidates(mirror.personas, state.active, state.locks);
const next = nextInCycle(candidates, state.active);
if (!candidates.length) {
status.textContent = 'No persona matches the pinned fields.';
return;
}
if (!next || next === state.active) {
status.textContent = 'Only one persona matches the pins \u2014 run: fps gen for more.';
return;
}
await persist({ active: next });
personaSelect.value = next;
await send({ type: 'applyNow' });
renderSummary();
renderQuick();
status.textContent = 'New identity: ' + labelFor(next) + '. Applied to this tab.';
}
const SHUFFLE_FIELDS = {
screen: ['screenX', 'screenY', 'pixelRatio'],
hardware: ['hardwareConcurrency', 'deviceMemory'],
gpu: ['webglVendor', 'webglRenderer']
};
async function shuffle(group) {
const persona = resolved();
if (!persona) return;
if ((state.locks || []).includes(group)) {
status.textContent = group + ' is pinned \u2014 unpin it to shuffle.';
return;
}
const next = { ...persona };
if (group === 'noise') {
Object.assign(next, rotateSeeds(persona));
} else {
const same = Object.entries(mirror.personas)
.filter(([name, p]) => p && name !== state.active && p.platform === persona.platform);
const pool = same.length ? same : Object.entries(mirror.personas)
.filter(([name, p]) => p && name !== state.active);
if (!pool.length) {
status.textContent = 'Only one persona \u2014 run: fps gen for more.';
return;
}
const source = pool[Math.floor(Math.random() * pool.length)][1];
for (const field of SHUFFLE_FIELDS[group] || []) {
if (source[field] !== undefined) next[field] = source[field];
}
}
await commit(next, 'Shuffled ' + group + '. Reload to apply.');
}
async function saveQuick() {
const persona = resolved();
if (!persona) return;
const next = { ...persona };
const zone = el('quick-city').value;
if (zone && cities && cities[zone]) {
next.timezone = zone;
next.geo = { ...cities[zone] };
}
const mode = el('quick-route').value;
let result;
if (mode === 'fixed_servers') {
result = quickProxy(persona.proxy, el('quick-host').value.trim(), Number(el('quick-port').value), el('quick-scheme').value);
} else {
result = { proxy: { mode }, error: null };
}
if (result.error) {
quickNote.textContent = 'Proxy: ' + result.error;
return;
}
next.proxy = result.proxy;
await commit(next, 'Saved location and network. Reload to apply the JavaScript side; headers are live.');
}
async function init() {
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
Object.assign(mirror.personas, state.workspacePersonas || {});
Object.assign(mirror.personas, state.imports || {});
if (!state.active) state.active = mirror.default || Object.keys(mirror.personas)[0] || null;
enabledInput.checked = state.enabled !== false;
renderPersonas();
renderLocks();
renderSummary();
renderQuick();
if (!Object.keys(mirror.personas).length) {
status.textContent = 'personas.json is empty \u2014 run: fps gen';
} else if (state.overrides && state.overrides[state.active] &&
Object.keys(state.overrides[state.active]).length) {
status.textContent = 'Customised in Advanced.';
} else {
status.textContent = '';
}
}
enabledInput.addEventListener('change', async () => {
await persist({ enabled: enabledInput.checked });
await send({ type: 'syncNow' });
status.textContent = enabledInput.checked ? 'Spoofing enabled.' : 'Spoofing disabled.';
});
personaSelect.addEventListener('change', async () => {
await persist({ active: personaSelect.value });
await send({ type: 'applyNow' });
renderSummary();
renderQuick();
status.textContent = 'Active: ' + labelFor(personaSelect.value) + '. Reload to apply.';
});
el('reroll').addEventListener('click', reroll);
el('reshuffle').addEventListener('click', reshuffle);
el('quick-route').addEventListener('change', () => {
el('quick-proxy').hidden = el('quick-route').value !== 'fixed_servers';
});
el('quick-save').addEventListener('click', saveQuick);
document.querySelectorAll('[data-shuffle]').forEach((button) => {
button.addEventListener('click', () => shuffle(button.dataset.shuffle));
});
el('tune-screen').addEventListener('change', () => applyTune('screen', el('tune-screen').value));
el('tune-hardware').addEventListener('change', () => applyTune('hardware', el('tune-hardware').value));
el('tune-gpu').addEventListener('change', () => applyTune('gpu', el('tune-gpu').value));
el('tune-noise').addEventListener('click', () => shuffle('noise'));
el('verify').addEventListener('click', copyVerify);
el('network-link').addEventListener('click', () => {
chrome.tabs.create({ url: chrome.runtime.getURL('src/options.html') + '#network' });
});
el('apply').addEventListener('click', async () => {
const result = await send({ type: 'applyNow' });
status.textContent = result.ok
? 'Applied. JavaScript patches need a page reload; headers are already live.'
: 'Could not apply to this tab (restricted page?).';
});
el('advanced').addEventListener('click', () => {
chrome.runtime.openOptionsPage();
});
el('first-run-advanced').addEventListener('click', () => {
chrome.runtime.openOptionsPage();
});
init();
