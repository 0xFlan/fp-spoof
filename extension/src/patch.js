(function () {
'use strict';
if (globalThis.__FPS_APPLY__) {
if (globalThis.__FPS_PERSONA__) globalThis.__FPS_APPLY__(globalThis.__FPS_PERSONA__);
return;
}
var realToString = Function.prototype.toString;
var disguised = new WeakMap();
var asNative = typeof globalThis.__fpsAsNative === 'function'
? globalThis.__fpsAsNative
: function (fn) { return fn; };
function hide(fn) {
try { disguised.set(fn, true); } catch (e) { /* non-function */ }
return fn;
}
if (!globalThis.__fpsAsNative) {
var toStringReplacement = function toString() {
if (disguised.has(this)) {
return 'function ' + (this.name || '') + '() { [native code] }';
}
return realToString.call(this);
};
hide(toStringReplacement);
try {
Object.defineProperty(Function.prototype, 'toString', {
value: toStringReplacement, writable: true, configurable: true
});
} catch (e) { /* locked down page */ }
}
function hasOwn(object, name) {
try { return Object.prototype.hasOwnProperty.call(object, name); } catch (e) { return false; }
}
// A native member is not a constructor: calling `new` on it throws. Blink's
// WebIDL operations also carry an own `prototype`, and an accessor getter is
// named `get <prop>`. A plain function expression has the opposite shape, which
// is what `failed "prototype" in function` and a bare `function ()` toString
// report. Copy the original's shape instead of guessing.
function nativeShape(impl, name, arity, wantsPrototype) {
var holder = { invoke() { return impl.apply(this, arguments); } };
var shaped = holder.invoke;
try { Object.defineProperty(shaped, 'name', { value: name, configurable: true }); } catch (e) { /* ignore */ }
try { Object.defineProperty(shaped, 'length', { value: arity, configurable: true }); } catch (e) { /* ignore */ }
if (wantsPrototype) {
try {
Object.defineProperty(shaped, 'prototype', { value: {}, writable: false, enumerable: false, configurable: false });
} catch (e) { /* ignore */ }
}
return shaped;
}
function getterFor(name, value, original) {
return hide(nativeShape(function () { return value; }, 'get ' + name, 0,
original ? hasOwn(original, 'prototype') : false));
}
function patch(object, name, value) {
if (!object) return;
var getter = getterFor(name, value, null);
try {
Object.defineProperty(object, name, {
get: getter, configurable: true, enumerable: false
});
} catch (e) { /* ignore */ }
}
function patchOn(protos, name, value) {
for (var i = 0; i < protos.length; i++) {
var desc = null;
try { desc = Object.getOwnPropertyDescriptor(protos[i], name); } catch (e) { desc = null; }
if (desc) {
var getter = getterFor(name, value, desc.get || null);
try {
Object.defineProperty(protos[i], name, {
get: getter, configurable: true, enumerable: desc.enumerable
});
return true;
} catch (e) { /* try next */ }
}
}
patch(globalThis, name, value);
return false;
}
// Wrapped functions are tracked in a WeakMap, never on the function. CreepJS's
// `failed own property names` check requires a native method's own keys to be
// exactly ['length','name']; a `fn.__fpsOriginal__` marker tripped three of its
// tests at once.
var originals = typeof WeakMap === 'function' ? new WeakMap() : null;
function ownerOf(object, name) {
var current = object;
for (var depth = 0; current && depth < 8; depth++) {
if (hasOwn(current, name)) return current;
try { current = Object.getPrototypeOf(current); } catch (e) { return null; }
}
return null;
}
function wrapMethod(object, name, factory) {
// Wrap the prototype that actually owns the member. Defining an inherited one
// on a subclass prototype (addEventListener on RTCPeerConnection.prototype)
// leaves an own property that no stock browser has.
var target = ownerOf(object, name);
if (!target || typeof target[name] !== 'function') return;
var current = target[name];
var original = current;
if (originals) {
var previous = null;
try { previous = originals.get(current); } catch (e) { previous = null; }
if (previous) original = previous;
}
var built = factory(original);
var replacement = hide(nativeShape(built, built.name || name, original.length,
hasOwn(original, 'prototype')));
if (originals) {
try { originals.set(replacement, original); } catch (e) { /* ignore */ }
}
var desc = null;
try { desc = Object.getOwnPropertyDescriptor(target, name); } catch (e) { desc = null; }
// Reinstall with the original's own descriptor flags. Assigning through
// `object[name] =` left whatever flags happened to be there and an own
// property on the wrong object.
try {
Object.defineProperty(target, name, {
value: replacement, writable: true, configurable: true,
enumerable: desc ? desc.enumerable : false
});
} catch (e) {
try { target[name] = replacement; } catch (ignore) { /* ignore */ }
}
}
function mulberry32(seed) {
var a = seed >>> 0;
return function () {
a = (a + 0x6D2B79F5) | 0;
var t = Math.imul(a ^ (a >>> 15), 1 | a);
t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
};
}
function pluginArray(names) {
var list = [];
for (var i = 0; i < names.length; i++) {
var mime = {
type: 'application/pdf', suffixes: 'pdf',
description: 'Portable Document Format', enabledPlugin: null, length: 1
};
var plugin = {
name: names[i], filename: 'internal-pdf-viewer',
description: 'Portable Document Format', length: 1
};
plugin[0] = mime;
mime.enabledPlugin = plugin;
list.push(plugin);
}
var array = Object.create(PluginArray.prototype);
for (var j = 0; j < list.length; j++) array[j] = list[j];
Object.defineProperty(array, 'length', { get: hide(function () { return list.length; }), configurable: true });
Object.defineProperty(array, 'item', {
value: hide(function item(index) { return list[index] || null; }), configurable: true
});
Object.defineProperty(array, 'namedItem', {
value: hide(function namedItem(name) {
for (var k = 0; k < list.length; k++) if (list[k].name === name) return list[k];
return null;
}),
configurable: true
});
Object.defineProperty(array, Symbol.iterator, {
value: hide(function () { return list[Symbol.iterator](); }), configurable: true
});
return array;
}
function mimeTypeArray(plugins) {
var items = [];
for (var i = 0; i < plugins.length; i++) items.push(plugins[i][0]);
var array = Object.create(MimeTypeArray.prototype);
for (var j = 0; j < items.length; j++) array[j] = items[j];
Object.defineProperty(array, 'length', { get: hide(function () { return items.length; }), configurable: true });
Object.defineProperty(array, 'item', {
value: hide(function item(index) { return items[index] || null; }), configurable: true
});
Object.defineProperty(array, 'namedItem', {
value: hide(function namedItem(name) {
for (var k = 0; k < items.length; k++) if (items[k].type === name) return items[k];
return null;
}),
configurable: true
});
return array;
}
function applyTimeAndDate(scope, persona, hide, wrapMethod) {
var timezone = (persona && persona.timezone) || 'UTC';
var IntlCtor = scope.Intl;
var DateCtor = scope.Date;
if (!IntlCtor || typeof IntlCtor.DateTimeFormat !== 'function' || !DateCtor) return;
var RealDateTimeFormat = IntlCtor.DateTimeFormat;
var realGetTimezoneOffset = DateCtor.prototype.getTimezoneOffset;
function partsFor(date, options) {
var parts = new RealDateTimeFormat('en-US', options).formatToParts(date);
var map = {};
for (var i = 0; i < parts.length; i++) map[parts[i].type] = parts[i].value;
return map;
}
var numericOptions = {
timeZone: timezone, hourCycle: 'h23',
year: 'numeric', month: '2-digit', day: '2-digit',
hour: '2-digit', minute: '2-digit', second: '2-digit'
};
function numericParts(date) {
var map = partsFor(date, numericOptions);
if (map.hour === '24') map.hour = '00';
return map;
}
function offsetMinutes(date) {
try {
var map = numericParts(date);
var asUTC = DateCtor.UTC(
parseInt(map.year, 10), parseInt(map.month, 10) - 1, parseInt(map.day, 10),
parseInt(map.hour, 10), parseInt(map.minute, 10), parseInt(map.second, 10)
);
return Math.round((asUTC - date.getTime()) / 60000);
} catch (e) {
return -realGetTimezoneOffset.call(date);
}
}
function offsetText(date) {
var minutes = offsetMinutes(date);
var sign = minutes < 0 ? '-' : '+';
var absolute = Math.abs(minutes);
var hours = Math.floor(absolute / 60);
var rest = absolute % 60;
return 'GMT' + sign + (hours < 10 ? '0' : '') + hours + (rest < 10 ? '0' : '') + rest;
}
function zoneText(date) {
try {
var map = partsFor(date, {timeZone: timezone, timeZoneName: 'long'});
return map.timeZoneName || timezone;
} catch (e) { return timezone; }
}
function dateParts(date) {
return partsFor(date, {timeZone: timezone, weekday: 'short', month: 'short', day: '2-digit', year: 'numeric'});
}
function dateOnly(date) {
var map = dateParts(date);
return map.weekday + ' ' + map.month + ' ' + map.day + ' ' + map.year;
}
function timeOnly(date) {
var map = numericParts(date);
return map.hour + ':' + map.minute + ':' + map.second + ' ' + offsetText(date) + ' (' + zoneText(date) + ')';
}
var defaultZoneInstances = typeof scope.WeakSet === 'function' ? new scope.WeakSet() : null;
if (RealDateTimeFormat.prototype) {
wrapMethod(RealDateTimeFormat.prototype, 'resolvedOptions', function (original) {
return function resolvedOptions() {
var options = original.call(this);
try {
if (!defaultZoneInstances || defaultZoneInstances.has(this)) {
options.timeZone = timezone;
if (persona.languagesZ && persona.languagesZ.length) {
options.locale = persona.languagesZ[0];
}
}
} catch (e) { /* ignore */ }
return options;
};
});
}
var DateTimeFormat = function DateTimeFormat(locales, options) {
var next = options && typeof options === 'object' ? Object.assign({}, options) : {};
var implicit = !next.timeZone;
if (implicit) next.timeZone = timezone;
try {
var instance = new RealDateTimeFormat(locales, next);
if (implicit && defaultZoneInstances) defaultZoneInstances.add(instance);
return instance;
} catch (e) {
return new RealDateTimeFormat(locales, options);
}
};
try {
DateTimeFormat.prototype = RealDateTimeFormat.prototype;
DateTimeFormat.supportedLocalesOf = RealDateTimeFormat.supportedLocalesOf;
} catch (e) { /* ignore */ }
hide(DateTimeFormat);
try {
Object.defineProperty(IntlCtor, 'DateTimeFormat', {
value: DateTimeFormat, writable: true, configurable: true
});
} catch (e) { /* ignore */ }
wrapMethod(DateCtor.prototype, 'getTimezoneOffset', function () {
return function getTimezoneOffset() {
return -offsetMinutes(new DateCtor(this.getTime()));
};
});
['getFullYear', 'getMonth', 'getDate', 'getDay', 'getHours', 'getMinutes', 'getSeconds', 'getMilliseconds'].forEach(function (name) {
wrapMethod(DateCtor.prototype, name, function () {
return function () {
var map = numericParts(new DateCtor(this.getTime()));
if (name === 'getFullYear') return parseInt(map.year, 10);
if (name === 'getMonth') return parseInt(map.month, 10) - 1;
if (name === 'getDate') return parseInt(map.day, 10);
if (name === 'getDay') return new DateCtor(DateCtor.UTC(parseInt(map.year, 10), parseInt(map.month, 10) - 1, parseInt(map.day, 10))).getUTCDay();
if (name === 'getHours') return parseInt(map.hour, 10);
if (name === 'getMinutes') return parseInt(map.minute, 10);
if (name === 'getSeconds') return parseInt(map.second, 10);
return this.getUTCMilliseconds();
};
});
});
wrapMethod(DateCtor.prototype, 'getYear', function () {
return function getYear() {
return parseInt(numericParts(new DateCtor(this.getTime())).year, 10) - 1900;
};
});
wrapMethod(DateCtor.prototype, 'toDateString', function () {
return function toDateString() { return dateOnly(this); };
});
wrapMethod(DateCtor.prototype, 'toTimeString', function () {
return function toTimeString() { return timeOnly(this); };
});
wrapMethod(DateCtor.prototype, 'toString', function () {
return function toString() { return dateOnly(this) + ' ' + timeOnly(this); };
});
['toLocaleString', 'toLocaleDateString', 'toLocaleTimeString'].forEach(function (name) {
wrapMethod(DateCtor.prototype, name, function (original) {
return function () {
var args = Array.prototype.slice.call(arguments);
var options = args[1] && typeof args[1] === 'object' ? Object.assign({}, args[1]) : {};
if (!options.timeZone) options.timeZone = timezone;
args[1] = options;
return original.apply(this, args);
};
});
});
}
function workerContext(scope, persona, applyTimeAndDate) {
if (!scope || !persona || scope.__FPS_WORKER_APPLIED__) return;
scope.__FPS_WORKER_APPLIED__ = persona.seed;
var realToString = Function.prototype.toString;
var disguised = new WeakMap();
function hide(fn) {
try { disguised.set(fn, true); } catch (e) { /* non-function */ }
return fn;
}
var toStringReplacement = function toString() {
if (disguised.has(this)) {
return 'function ' + (this.name || '') + '() { [native code] }';
}
return realToString.call(this);
};
hide(toStringReplacement);
try {
Object.defineProperty(Function.prototype, 'toString', {
value: toStringReplacement, writable: true, configurable: true
});
} catch (e) { /* locked down worker */ }
function hasOwn(object, name) {
try { return Object.prototype.hasOwnProperty.call(object, name); } catch (e) { return false; }
}
// A native member is not a constructor: calling `new` on it throws. Blink's
// WebIDL operations also carry an own `prototype`, and an accessor getter is
// named `get <prop>`. A plain function expression has the opposite shape, which
// is what `failed "prototype" in function` and a bare `function ()` toString
// report. Copy the original's shape instead of guessing.
function nativeShape(impl, name, arity, wantsPrototype) {
var holder = { invoke() { return impl.apply(this, arguments); } };
var shaped = holder.invoke;
try { Object.defineProperty(shaped, 'name', { value: name, configurable: true }); } catch (e) { /* ignore */ }
try { Object.defineProperty(shaped, 'length', { value: arity, configurable: true }); } catch (e) { /* ignore */ }
if (wantsPrototype) {
try {
Object.defineProperty(shaped, 'prototype', { value: {}, writable: false, enumerable: false, configurable: false });
} catch (e) { /* ignore */ }
}
return shaped;
}
function getterFor(name, value, original) {
return hide(nativeShape(function () { return value; }, 'get ' + name, 0,
original ? hasOwn(original, 'prototype') : false));
}
function patch(object, name, value) {
if (!object) return;
var getter = getterFor(name, value, null);
try {
Object.defineProperty(object, name, {
get: getter, configurable: true, enumerable: false
});
} catch (e) { /* ignore */ }
}
function patchOn(protos, name, value) {
for (var i = 0; i < protos.length; i++) {
var desc = null;
try { desc = Object.getOwnPropertyDescriptor(protos[i], name); } catch (e) { desc = null; }
if (desc) {
var getter = getterFor(name, value, desc.get || null);
try {
Object.defineProperty(protos[i], name, {
get: getter, configurable: true, enumerable: desc.enumerable
});
return true;
} catch (e) { /* try next */ }
}
}
// No prototype owns this property. An own accessor on the navigator instance
// would itself be the tell, so publish it on the worker's navigator prototype:
// the worker agreeing with the page matters more than hiding the value.
try {
if (scope.WorkerNavigator && scope.WorkerNavigator.prototype) {
Object.defineProperty(scope.WorkerNavigator.prototype, name, {
get: getterFor(name, value, null), configurable: true, enumerable: false
});
return true;
}
} catch (e) { /* ignore */ }
return false;
}
var originals = typeof WeakMap === 'function' ? new WeakMap() : null;
function ownerOf(object, name) {
var current = object;
for (var depth = 0; current && depth < 8; depth++) {
if (hasOwn(current, name)) return current;
try { current = Object.getPrototypeOf(current); } catch (e) { return null; }
}
return null;
}
function wrapMethod(object, name, factory) {
// Wrap the prototype that actually owns the member. Defining an inherited one
// on a subclass prototype (addEventListener on RTCPeerConnection.prototype)
// leaves an own property that no stock browser has.
var target = ownerOf(object, name);
if (!target || typeof target[name] !== 'function') return;
var current = target[name];
var original = current;
if (originals) {
var previous = null;
try { previous = originals.get(current); } catch (e) { previous = null; }
if (previous) original = previous;
}
var built = factory(original);
var replacement = hide(nativeShape(built, built.name || name, original.length,
hasOwn(original, 'prototype')));
if (originals) {
try { originals.set(replacement, original); } catch (e) { /* ignore */ }
}
var desc = null;
try { desc = Object.getOwnPropertyDescriptor(target, name); } catch (e) { desc = null; }
try {
Object.defineProperty(target, name, {
value: replacement, writable: true, configurable: true,
enumerable: desc ? desc.enumerable : false
});
} catch (e) {
try { target[name] = replacement; } catch (ignore) { /* ignore */ }
}
}
var canvasSeed = (persona.canvasSeed | 0) || ((((persona.seed | 0) ^ 0x5BF03635) >>> 0)) || 1;
function mulberry32(seed) {
var a = seed >>> 0;
return function () {
a = (a + 0x6D2B79F5) | 0;
var t = Math.imul(a ^ (a >>> 15), 1 | a);
t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
};
}
function hasContent(data) {
// A low-palette image carries no fingerprint to protect, and detectors require
// a cleared canvas to come back transparent and a solid or few-colour draw to
// keep the engine's own values (CreepJS: "canvas masking detected"), so only a
// draw with real content is perturbed. Four colours covers the 2x2 whitelist
// draws without touching a render that has anything to hide.
var palette = [-1, -1, -1, -1, -1];
var distinct = 0;
for (var i = 0; i < data.length; i += 4) {
var colour = (data[i] << 16) | (data[i + 1] << 8) | data[i + 2];
var known = false;
for (var k = 0; k < distinct; k++) { if (palette[k] === colour) { known = true; break; } }
if (known) continue;
if (distinct === 5) return true;
palette[distinct] = colour;
distinct++;
}
return false;
}
function noiseImageData(image) {
if (!image || !image.data) return image;
var data = image.data;
if (!hasContent(data)) return image;
var random = mulberry32((canvasSeed ^ data.length) >>> 0);
for (var i = 0; i < data.length; i += 4) {
if (random() < 0.35) {
data[i] ^= (random() < 0.5 ? 1 : 0);
data[i + 1] ^= (random() < 0.5 ? 1 : 0);
data[i + 2] ^= (random() < 0.5 ? 1 : 0);
}
}
return image;
}
var protos = [];
try {
if (scope.WorkerNavigator && scope.WorkerNavigator.prototype) protos.push(scope.WorkerNavigator.prototype);
} catch (e) { /* ignore */ }
try {
var navProto = Object.getPrototypeOf(scope.navigator);
if (navProto && protos.indexOf(navProto) < 0) protos.push(navProto);
} catch (e) { /* ignore */ }
patchOn(protos, 'userAgent', persona.ua);
patchOn(protos, 'appVersion', String(persona.ua || '').replace(/^Mozilla\//, ''));
patchOn(protos, 'platform', persona.platformKey);
patchOn(protos, 'vendor', persona.vendor);
patchOn(protos, 'vendorSub', '');
patchOn(protos, 'productSub', '20030107');
patchOn(protos, 'hardwareConcurrency', persona.hardwareConcurrency);
patchOn(protos, 'maxTouchPoints', persona.maxTouchPoints || 0);
patchOn(protos, 'webdriver', false);
patchOn(protos, 'languages', Object.freeze((persona.languagesZ || ['en-US']).slice()));
patchOn(protos, 'language', (persona.languagesZ || ['en-US'])[0]);
patchOn(protos, 'doNotTrack', null);
if (persona.deviceMemory === null || persona.deviceMemory === undefined) {
for (var d = 0; d < protos.length; d++) {
try { delete protos[d].deviceMemory; } catch (e) { /* ignore */ }
}
} else {
patchOn(protos, 'deviceMemory', persona.deviceMemory);
}
var hintsBrowser = persona.browser === 'chrome' || persona.browser === 'edge';
var uaData = hintsBrowser ? (persona.userAgentData || null) : null;
if (uaData) {
var data = Object.create(null);
patch(data, 'brands', Object.freeze((uaData.brands || []).map(function (b) {
return Object.freeze({ brand: b.brand, version: String(b.version) });
})));
patch(data, 'mobile', !!uaData.mobile);
patch(data, 'platform', uaData.platform === 'ios' ? 'iOS'
: uaData.platform === 'mac' ? 'macOS'
: uaData.platform === 'linux' ? 'Linux' : 'Windows');
Object.defineProperty(data, 'getHighEntropyValues', {
value: hide(function getHighEntropyValues() {
return Promise.resolve({
architecture: uaData.architecture || 'x86',
bitness: uaData.bitness || '64',
brands: data.brands,
fullVersionList: (uaData.brands || []).map(function (b) {
return { brand: b.brand, version: persona.version || '' };
}),
mobile: !!uaData.mobile,
model: '',
platform: data.platform,
platformVersion: uaData.platformVersion || '10.0.0',
uaFullVersion: persona.version || '',
wow64: false
});
}),
configurable: true
});
patchOn(protos, 'userAgentData', data);
} else {
// Safari and Firefox expose no navigator.userAgentData at all, so a persona
// claiming either engine must not inherit this Chrome's.
for (var u = 0; u < protos.length; u++) {
try { delete protos[u].userAgentData; } catch (e) { /* ignore */ }
}
}
var connection = persona.connection || null;
if (connection) {
var network = {
effectiveType: connection.effectiveType || '4g',
downlink: connection.downlink == null ? 10 : connection.downlink,
rtt: connection.rtt == null ? 50 : connection.rtt,
saveData: !!connection.saveData,
type: 'wifi',
onchange: null,
addEventListener: hide(function () {}),
removeEventListener: hide(function () {}),
dispatchEvent: hide(function () { return true; })
};
patchOn(protos, 'connection', network);
}
applyTimeAndDate(scope, persona, hide, wrapMethod);
var contextCtor = scope.OffscreenCanvasRenderingContext2D;
var realGetImageData = contextCtor && contextCtor.prototype && contextCtor.prototype.getImageData;
if (realGetImageData) {
wrapMethod(contextCtor.prototype, 'getImageData', function (original) {
return function getImageData() {
return noiseImageData(original.apply(this, arguments));
};
});
}
var canvasCtor = scope.OffscreenCanvas;
if (canvasCtor && canvasCtor.prototype && realGetImageData) {
wrapMethod(canvasCtor.prototype, 'convertToBlob', function (original) {
return function convertToBlob() {
var context = null;
var saved = null;
var copy = null;
try {
context = this.getContext('2d');
if (!context) return original.apply(this, arguments);
saved = realGetImageData.call(context, 0, 0, this.width, this.height);
copy = new scope.ImageData(new scope.Uint8ClampedArray(saved.data), saved.width, saved.height);
noiseImageData(saved);
context.putImageData(saved, 0, 0);
} catch (e) {
return original.apply(this, arguments);
}
var restore = function () {
try { context.putImageData(copy, 0, 0); } catch (e) { /* ignore */ }
};
try {
var result = original.apply(this, arguments);
if (result && typeof result.then === 'function') {
return result.then(function (value) { restore(); return value; }, function (error) { restore(); throw error; });
}
restore();
return result;
} catch (e) {
restore();
throw e;
}
};
});
}
// A worker's WebGL is the same interface on an OffscreenCanvas, so the two
// unmasked queries a GPU block reads have to answer from the persona here too.
// CreepJS read the physical adapter (`ANGLE Metal Renderer: Apple M4`) in its
// worker block while the page frame held the persona's M2, which is this gap.
var glVendor = persona.webglVendor || '';
var glRenderer = persona.webglRenderer || '';
[scope.WebGLRenderingContext, scope.WebGL2RenderingContext].forEach(function (ctor) {
if (!ctor) return;
wrapMethod(ctor.prototype, 'getParameter', function (original) {
return function getParameter(parameter) {
if (parameter === 37445) return glVendor;
if (parameter === 37446) return glRenderer;
return original.call(this, parameter);
};
});
});
scope.__FPS_APPLIED__ = persona.seed;
}
function installWorkerShim(persona, hide) {
if (!globalThis.Worker && !globalThis.SharedWorker) return;
globalThis.__FPS_WORKER_PERSONA__ = persona;
globalThis.__FPS_WORKER_TIME_SOURCE__ = applyTimeAndDate.toString();
globalThis.__FPS_WORKER_CONTEXT_SOURCE__ = workerContext.toString();
if (globalThis.__FPS_WORKER_SHIM__) return;
function makeURL(url, type) {
var payload = JSON.stringify(globalThis.__FPS_WORKER_PERSONA__);
var target = String(url);
try { target = new URL(target, globalThis.location.href).href; } catch (e) { /* keep the original */ }
var body = 'self.__FPS_PERSONA__ = ' + payload + ';\n' +
'(' + globalThis.__FPS_WORKER_CONTEXT_SOURCE__ + ')(self, self.__FPS_PERSONA__, ' + globalThis.__FPS_WORKER_TIME_SOURCE__ + ');\n';
if (type === 'module') body += 'import(' + JSON.stringify(target) + ');\n';
else body += 'importScripts(' + JSON.stringify(target) + ');\n';
var blob = new Blob([body], {type: 'text/javascript'});
return URL.createObjectURL(blob);
}
function wrapConstructor(real) {
var Wrapped = function (url, options) {
var next = options && typeof options === 'object' ? Object.assign({}, options) : options;
var type = next && next.type === 'module' ? 'module' : 'classic';
var wrapped = null;
try {
wrapped = makeURL(url, type);
return new real(wrapped, next);
} catch (e) {
if (wrapped) {
try { URL.revokeObjectURL(wrapped); } catch (ignore) { /* ignore */ }
}
return new real(url, options);
}
finally {
if (wrapped) setTimeout(function () {
try { URL.revokeObjectURL(wrapped); } catch (ignore) { /* ignore */ }
}, 30000);
}
};
try { Wrapped.prototype = real.prototype; } catch (e) { /* ignore */ }
return hide(Wrapped);
}
try {
if (globalThis.Worker) {
Object.defineProperty(globalThis, 'Worker', {
value: wrapConstructor(globalThis.Worker), writable: true, configurable: true
});
}
if (globalThis.SharedWorker) {
Object.defineProperty(globalThis, 'SharedWorker', {
value: wrapConstructor(globalThis.SharedWorker), writable: true, configurable: true
});
}
globalThis.__FPS_WORKER_SHIM__ = true;
} catch (e) { /* worker constructor is locked down */ }
}
function applyPersona(persona) {
if (!persona) return;
globalThis.__FPS_APPLIED__ = persona.seed;
var canvasSeed = (persona.canvasSeed | 0) || (((persona.seed | 0) ^ 0x5BF03635) >>> 0) || 1;
var audioSeed = (persona.audioSeed | 0) || ((((persona.seed | 0) >>> 3) ^ 0x9E3779B9) >>> 0) || 2;
var canvasRRandom = mulberry32(canvasSeed);
var audioRandom = mulberry32(audioSeed);
var timezone = persona.timezone || 'UTC';
var navProto = [Navigator.prototype, Object.getPrototypeOf(navigator) || Navigator.prototype];
patchOn(navProto, 'userAgent', persona.ua);
patchOn(navProto, 'appVersion', String(persona.ua || '').replace(/^Mozilla\//, ''));
patchOn(navProto, 'platform', persona.platformKey);
patchOn(navProto, 'vendor', persona.vendor);
patchOn(navProto, 'vendorSub', '');
patchOn(navProto, 'productSub', '20030107');
patchOn(navProto, 'hardwareConcurrency', persona.hardwareConcurrency);
patchOn(navProto, 'maxTouchPoints', persona.maxTouchPoints || 0);
patchOn(navProto, 'webdriver', false);
patchOn(navProto, 'languages', Object.freeze((persona.languagesZ || ['en-US']).slice()));
patchOn(navProto, 'language', (persona.languagesZ || ['en-US'])[0]);
patchOn(navProto, 'doNotTrack', null);
if (persona.deviceMemory === null || persona.deviceMemory === undefined) {
try { delete Navigator.prototype.deviceMemory; } catch (e) { /* ignore */ }
try { delete navigator.deviceMemory; } catch (e) { /* ignore */ }
} else {
patchOn(navProto, 'deviceMemory', persona.deviceMemory);
}
var plugins = pluginArray(persona.plugins || []);
patchOn(navProto, 'plugins', plugins);
patchOn(navProto, 'mimeTypes', mimeTypeArray(persona.plugins || []));
patchOn(navProto, 'pdfViewerEnabled', (persona.plugins || []).length > 0);
var hintsBrowser = persona.browser === 'chrome' || persona.browser === 'edge';
var uaData = hintsBrowser ? (persona.userAgentData || null) : null;
if (uaData) {
var proto = null;
try {
proto = navigator.userAgentData ? Object.getPrototypeOf(navigator.userAgentData) : null;
} catch (e) { proto = null; }
var data = Object.create(proto || Object.prototype);
patch(data, 'brands', Object.freeze((uaData.brands || []).map(function (b) {
return Object.freeze({ brand: b.brand, version: String(b.version) });
})));
patch(data, 'mobile', !!uaData.mobile);
patch(data, 'platform', uaData.platform === 'ios' ? 'iOS'
: uaData.platform === 'mac' ? 'macOS'
: uaData.platform === 'linux' ? 'Linux' : 'Windows');
Object.defineProperty(data, 'getHighEntropyValues', {
value: hide(function getHighEntropyValues() {
return Promise.resolve({
architecture: uaData.architecture || 'x86',
bitness: uaData.bitness || '64',
brands: data.brands,
fullVersionList: (uaData.brands || []).map(function (b) {
return { brand: b.brand, version: persona.version || '' };
}),
mobile: !!uaData.mobile,
model: '',
platform: data.platform,
platformVersion: uaData.platformVersion || '10.0.0',
uaFullVersion: persona.version || '',
wow64: false
});
}),
configurable: true
});
patchOn(navProto, 'userAgentData', data);
} else {
for (var w = 0; w < navProto.length; w++) {
try { delete navProto[w].userAgentData; } catch (e) { /* ignore */ }
}
}
var screenProto = [Screen.prototype];
patchOn(screenProto, 'width', persona.screenX);
patchOn(screenProto, 'height', persona.screenY);
patchOn(screenProto, 'availWidth', persona.availX || persona.screenX);
patchOn(screenProto, 'availHeight', persona.availY || persona.screenY);
patchOn(screenProto, 'colorDepth', persona.colorDepth || 24);
patchOn(screenProto, 'pixelDepth', persona.colorDepth || 24);
patchOn([Window.prototype], 'devicePixelRatio', persona.pixelRatio || 1);
patchOn([Window.prototype], 'outerWidth', persona.screenX);
patchOn([Window.prototype], 'outerHeight', persona.screenY);
applyTimeAndDate(globalThis, persona, hide, wrapMethod);
var geo = persona.geo || null;
var watchCounter = 1;
if (geo && globalThis.Geolocation) {
var position = {
coords: {
latitude: Number(geo.latitude),
longitude: Number(geo.longitude),
accuracy: Number(geo.accuracy) || 50,
altitude: null, altitudeAccuracy: null, heading: null, speed: null
},
timestamp: Date.now()
};
wrapMethod(Geolocation.prototype, 'getCurrentPosition', function () {
return function getCurrentPosition(success) {
if (typeof success === 'function') setTimeout(function () { success(position); }, 0);
};
});
wrapMethod(Geolocation.prototype, 'watchPosition', function () {
return function watchPosition(success) {
var id = watchCounter++;
if (typeof success === 'function') setTimeout(function () { success(position); }, 0);
return id;
};
});
wrapMethod(Geolocation.prototype, 'clearWatch', function () {
return function clearWatch() { /* watch ids are never reused */ };
});
if (globalThis.Permissions && Permissions.prototype.query) {
wrapMethod(Permissions.prototype, 'query', function (original) {
return function query(descriptor) {
if (descriptor && descriptor.name === 'geolocation') {
return Promise.resolve({ state: 'granted', onchange: null });
}
return original.apply(this, arguments);
};
});
}
}
var network = persona.connection || null;
if (network) {
var connection = {
effectiveType: network.effectiveType || '4g',
downlink: network.downlink == null ? 10 : network.downlink,
rtt: network.rtt == null ? 50 : network.rtt,
saveData: !!network.saveData,
type: 'wifi',
onchange: null,
addEventListener: hide(function () {}),
removeEventListener: hide(function () {}),
dispatchEvent: hide(function () { return true; })
};
patchOn(navProto, 'connection', connection);
patchOn(navProto, 'mozConnection', connection);
patchOn(navProto, 'webkitConnection', connection);
}
if (globalThis.ScreenOrientation) {
var landscape = Number(persona.screenX) >= Number(persona.screenY);
patchOn([ScreenOrientation.prototype], 'type', landscape ? 'landscape-primary' : 'portrait-primary');
patchOn([ScreenOrientation.prototype], 'angle', 0);
}
if (globalThis.RTCPeerConnection && persona.webrtcPolicy !== 'off') {
var PRIVATE = /(^|[^0-9])(10\.|127\.|169\.254\.|172\.(1[6-9]|2[0-9]|3[01])\.|192\.168\.|fe80:|fc[0-9a-f]{2}:|fd[0-9a-f]{2}:)/i;
// Any candidate the page can read names a network this machine is on. The rule
// here used to filter only private addresses and mDNS names, so the public
// srflx candidate -- the one a detector actually wants -- reached page script:
// creepjs read the host's real IPv4 and IPv6 out of a Safari persona. Relay
// candidates stay, because their address belongs to the relay, not to us.
var ADDRESS = /(\d{1,3}(\.\d{1,3}){3}|([0-9a-f]{1,4}:){2,}[0-9a-f]{0,4})/i;
function leaks(candidate) {
if (!candidate) return false;
var text = typeof candidate === 'string' ? candidate : (candidate.candidate || '');
if (!text) return false;
if (/ typ relay\b/i.test(text)) return false;
return /\.local\b/i.test(text) || PRIVATE.test(text) || ADDRESS.test(text);
}
function guard(handler) {
return hide(function (event) {
if (event && 'candidate' in event && leaks(event.candidate)) return undefined;
return handler.call(this, event);
});
}
wrapMethod(RTCPeerConnection.prototype, 'addEventListener', function (original) {
return function addEventListener(type, listener, options) {
if (type === 'icecandidate' && typeof listener === 'function') {
return original.call(this, type, guard(listener), options);
}
return original.apply(this, arguments);
};
});
var iceDescriptor = null;
try {
iceDescriptor = Object.getOwnPropertyDescriptor(RTCPeerConnection.prototype, 'onicecandidate');
} catch (e) { iceDescriptor = null; }
if (iceDescriptor && iceDescriptor.set) {
try {
Object.defineProperty(RTCPeerConnection.prototype, 'onicecandidate', {
configurable: true, enumerable: iceDescriptor.enumerable,
get: iceDescriptor.get,
set: function (handler) {
iceDescriptor.set.call(this, typeof handler === 'function' ? guard(handler) : handler);
}
});
} catch (e) { /* ignore */ }
}
}
var webglVendor = persona.webglVendor || '';
var webglRenderer = persona.webglRenderer || '';
[globalThis.WebGLRenderingContext, globalThis.WebGL2RenderingContext].forEach(function (ctor) {
if (!ctor) return;
wrapMethod(ctor.prototype, 'getParameter', function (original) {
return function getParameter(parameter) {
if (parameter === 37445) return webglVendor;
if (parameter === 37446) return webglRenderer;
return original.call(this, parameter);
};
});
});
var realGetImageData = globalThis.CanvasRenderingContext2D
&& CanvasRenderingContext2D.prototype.getImageData;
if (realGetImageData) {
wrapMethod(CanvasRenderingContext2D.prototype, 'getImageData', function (original) {
return function getImageData() {
var image = original.apply(this, arguments);
try {
var data = image.data;
// A low-palette image carries no fingerprint to protect, and detectors require
// a cleared canvas to come back transparent and a solid or few-colour draw to
// keep the engine's own values (CreepJS: "canvas masking detected"), so only a
// draw with real content is perturbed. The test is inlined here: this wrapper
// runs in the page, the worker body is serialised separately, and a helper out
// of scope would throw into the catch below and silently disable the noise.
var palette = [-1, -1, -1, -1, -1];
var distinct = 0;
for (var u = 0; u < data.length; u += 4) {
var colour = (data[u] << 16) | (data[u + 1] << 8) | data[u + 2];
var known = false;
for (var k = 0; k < distinct; k++) { if (palette[k] === colour) { known = true; break; } }
if (known) continue;
if (distinct === 5) { distinct = 6; break; }
palette[distinct] = colour;
distinct++;
}
if (distinct <= 4) return image;
var random = mulberry32((canvasSeed ^ data.length) >>> 0);
for (var i = 0; i < data.length; i += 4) {
if (random() < 0.35) {
data[i] ^= (random() < 0.5 ? 1 : 0);
data[i + 1] ^= (random() < 0.5 ? 1 : 0);
data[i + 2] ^= (random() < 0.5 ? 1 : 0);
}
}
} catch (e) { /* ignore */ }
return image;
};
});
wrapMethod(HTMLCanvasElement.prototype, 'toDataURL', function (original) {
return function toDataURL() {
var context = null;
try { context = this.getContext('2d'); } catch (e) { context = null; }
if (!context) return original.apply(this, arguments);
var saved = null;
var copy = null;
try {
saved = realGetImageData.call(context, 0, 0, 1, 1);
copy = new ImageData(new Uint8ClampedArray(saved.data), 1, 1);
var data = saved.data;
data[0] ^= (canvasSeed & 1);
data[1] ^= ((canvasSeed >> 1) & 1);
data[2] ^= ((canvasSeed >> 2) & 1);
context.putImageData(saved, 0, 0);
return original.apply(this, arguments);
} catch (e) {
return original.apply(this, arguments);
} finally {
if (copy) {
try { context.putImageData(copy, 0, 0); } catch (e) { /* ignore */ }
}
}
};
});
}
function addAudioNoise(buffer, scale) {
if (!buffer) return;
var random = mulberry32(audioSeed);
for (var i = 0; i < buffer.length; i++) {
buffer[i] = buffer[i] + (random() - 0.5) * scale;
}
}
[globalThis.AnalyserNode].forEach(function (ctor) {
if (!ctor) return;
wrapMethod(ctor.prototype, 'getFloatFrequencyData', function (original) {
return function getFloatFrequencyData(array) {
original.apply(this, arguments);
addAudioNoise(array, 1e-7);
};
});
wrapMethod(ctor.prototype, 'getByteFrequencyData', function (original) {
return function getByteFrequencyData(array) {
original.apply(this, arguments);
var random = mulberry32(audioSeed);
for (var i = 0; i < array.length; i++) {
if (random() < 0.3) array[i] = (array[i] + (random() < 0.5 ? 1 : -1) + 256) % 256;
}
};
});
});
if (globalThis.AudioBuffer) {
// Rendered audio is the channel a fingerprint actually reads: an
// OfflineAudioContext graph summed through getChannelData. The analyser noise
// above never reached it, so the rendered graph stayed the real one. The noise
// is applied once per buffer and channel -- getChannelData returns the same
// array on every call, so re-noising a repeat read would drift -- and a
// silent buffer keeps its exact zeros, which detectors check for.
var noisedBuffers = new WeakMap();
wrapMethod(AudioBuffer.prototype, 'getChannelData', function (original) {
return function getChannelData() {
var data = original.apply(this, arguments);
try {
var channel = arguments[0] === undefined ? 0 : Number(arguments[0]) || 0;
var marks = noisedBuffers.get(this);
if (marks && marks[channel] === data) return data;
if (!marks) { marks = {}; noisedBuffers.set(this, marks); }
var silent = true;
for (var z = 0; z < data.length; z++) { if (data[z] !== 0) { silent = false; break; } }
if (!silent) {
var random = mulberry32((audioSeed ^ data.length ^ (channel * 0x9E3779B9)) >>> 0);
for (var i = 0; i < data.length; i++) {
data[i] = data[i] + (random() - 0.5) * 1e-5;
}
}
marks[channel] = data;
} catch (e) { /* ignore */ }
return data;
};
});
}
installWorkerShim(persona, hide);
}
globalThis.__FPS_APPLY__ = applyPersona;
if (globalThis.__FPS_PERSONA__) {
try {
applyPersona(globalThis.__FPS_PERSONA__);
} catch (e) {
if (typeof console !== 'undefined' && console.warn) console.warn('fp-spoof: apply failed', e);
}
}
})();
