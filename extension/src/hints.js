// Which browsers send UA client hints, and how a persona becomes request headers.
export const HINT_BROWSERS = ['chrome', 'edge'];
// Chromium's client-hint request headers. Safari and Firefox implement none of
// them, so a persona claiming either engine has to have them removed rather than
// rewritten: this Chrome sends its own hints, and a Safari user agent arriving
// with Sec-CH-UA saying "Google Chrome" is visible on the first request, before
// a byte of JavaScript runs.
export const HINT_HEADERS = [
'sec-ch-ua',
'sec-ch-ua-mobile',
'sec-ch-ua-platform',
'sec-ch-ua-platform-version',
'sec-ch-ua-arch',
'sec-ch-ua-bitness',
'sec-ch-ua-model',
'sec-ch-ua-full-version',
'sec-ch-ua-full-version-list',
'sec-ch-ua-wow64',
'sec-ch-ua-form-factors',
// The rest of Chromium's hints. These are not the identity trio: Chrome sends
// some by default and the others once a site opts in with `Accept-CH`, which is
// how a fingerprint test asks for them. A browserleaks reading of a Safari
// persona still arrived with Sec-CH-Prefers-Color-Scheme, Sec-CH-DPR,
// Sec-CH-Viewport-Width, Sec-CH-Device-Memory and RTT while every Sec-CH-UA*
// header was gone. Safari sends none of them, so each one is Chromium telling a
// site what it is. Chromium's flags do not suppress this set -- disabling every
// ClientHints* feature left the headers on the wire -- so they are removed here.
'sec-ch-prefers-color-scheme',
'sec-ch-prefers-reduced-motion',
'sec-ch-prefers-reduced-transparency',
'sec-ch-prefers-contrast',
'sec-ch-forced-colors',
'sec-ch-viewport-width',
'sec-ch-viewport-height',
'sec-ch-width',
'sec-ch-dpr',
'sec-ch-device-memory',
'sec-ch-lang',
'sec-ch-save-data',
// Chrome still emits these names without the `sec-ch-` prefix when a site asks
// for the older spellings; browserleaks reads both.
'viewport-width',
'viewport-height',
'dpr',
'device-memory',
'rtt',
'downlink',
'ect',
'save-data'
];
export const PLATFORM_NAMES = {
windows: 'Windows',
mac: 'macOS',
linux: 'Linux',
ios: 'iOS'
};
export function sendsHints(persona) {
return !!persona && HINT_BROWSERS.indexOf(String(persona.browser)) >= 0;
}
export function quoteBrand(brand, version) {
return '"' + brand + '";v="' + version + '"';
}
export function secChUa(persona) {
const brands = (persona.userAgentData && persona.userAgentData.brands) || [];
const parts = brands.map((entry) => quoteBrand(entry.brand, entry.version));
if (!parts.some((part) => part.indexOf('"Chromium') === 0)) {
const major = String(persona.version || '0').split('.')[0];
parts.push(quoteBrand('Chromium', major));
}
if (!parts.some((part) => part.indexOf('"Not_A Brand') === 0 || part.indexOf('"Not.A Brand') === 0)) {
parts.push(quoteBrand('Not_A Brand', '24'));
}
return parts.join(', ');
}
export function headerRules(persona, names) {
const platforms = names || PLATFORM_NAMES;
const headers = [
{ header: 'user-agent', operation: 'set', value: String(persona.ua || '') },
{ header: 'accept-language', operation: 'set', value: (persona.languagesZ || ['en-US']).join(',') }
];
if (!sendsHints(persona)) {
HINT_HEADERS.forEach((header) => headers.push({ header: header, operation: 'remove' }));
return headers;
}
const uad = persona.userAgentData || {};
const full = String(persona.version || '');
headers.push({ header: 'sec-ch-ua', operation: 'set', value: secChUa(persona) });
headers.push({ header: 'sec-ch-ua-mobile', operation: 'set', value: uad.mobile ? '?1' : '?0' });
headers.push({ header: 'sec-ch-ua-platform', operation: 'set', value: '"' + (platforms[persona.platform] || 'Windows') + '"' });
if (uad.platformVersion) {
headers.push({ header: 'sec-ch-ua-platform-version', operation: 'set', value: '"' + uad.platformVersion + '"' });
}
if (uad.architecture) {
headers.push({ header: 'sec-ch-ua-arch', operation: 'set', value: '"' + uad.architecture + '"' });
headers.push({ header: 'sec-ch-ua-bitness', operation: 'set', value: '"' + (uad.bitness || '64') + '"' });
}
if (full) {
const brands = (uad.brands || []).map((entry) => quoteBrand(entry.brand, full));
if (brands.length) {
headers.push({ header: 'sec-ch-ua-full-version-list', operation: 'set', value: brands.join(', ') });
}
}
return headers;
}
