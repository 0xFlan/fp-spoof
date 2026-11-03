/** Credential-free, versioned workspace format shared by the extension and CLI. */

export const WORKSPACE_SCHEMA = 'fp-spoof.workspace';
export const WORKSPACE_VERSION = 1;
const CREDENTIAL_KEYS = new Set(['username', 'password', 'passwd', 'credential', 'credentials']);
const URL_CREDENTIAL = /\b(?:https?|socks|socks4|socks5|socks5h):\/\/[^\s/:@'"]+(?::[^\s/@'"]*)?@/i;
const URL_CREDENTIAL_PARTS = /\b((?:https?|socks|socks4|socks5|socks5h):\/\/)[^\s/:@'"]+(?::[^\s/@'"]*)?@([^\s"']+)/gi;

const credentialKey = (key) => CREDENTIAL_KEYS.has(String(key).toLowerCase());

export function redactProxy(proxy) {
  if (!proxy || typeof proxy !== 'object' || Array.isArray(proxy)) return redactValue(proxy);
  const hadCredentials = Object.entries(proxy).some(
    ([key, value]) => ['username', 'password'].includes(String(key).toLowerCase()) &&
      value !== undefined && value !== null && value !== ''
  );
  const out = {};
  for (const [key, value] of Object.entries(proxy)) {
    if (credentialKey(key)) continue;
    out[key] = redactValue(value);
  }
  if (hadCredentials) out.authRequired = true;
  return out;
}

export function redactValue(value) {
  if (Array.isArray(value)) return value.map(redactValue);
  if (typeof value === 'string') return value.replace(URL_CREDENTIAL_PARTS, '$1$2');
  if (!value || typeof value !== 'object') return value;
  const out = {};
  for (const [key, child] of Object.entries(value)) {
    if (credentialKey(key)) continue;
    out[key] = String(key).toLowerCase() === 'proxy' ? redactProxy(child) : redactValue(child);
  }
  return out;
}

export function redactPersona(persona) {
  return redactValue(persona);
}

export function hasCredentials(value) {
  if (typeof value === 'string') return URL_CREDENTIAL.test(value);
  if (Array.isArray(value)) return value.some(hasCredentials);
  if (!value || typeof value !== 'object') return false;
  for (const [key, child] of Object.entries(value)) {
    if (credentialKey(key) &&
        child !== undefined && child !== null && child !== '') return true;
    if (hasCredentials(child)) return true;
  }
  return false;
}

export function buildWorkspace(input = {}) {
  const personas = {};
  const imports = {};
  for (const [name, persona] of Object.entries(input.personas || {})) {
    personas[name] = redactPersona(persona);
  }
  for (const [name, persona] of Object.entries(input.imports || {})) {
    imports[name] = redactPersona(persona);
  }
  const overrides = {};
  for (const [name, patch] of Object.entries(input.overrides || {})) {
    overrides[name] = redactValue(patch);
  }
  return {
    schema: WORKSPACE_SCHEMA,
    version: WORKSPACE_VERSION,
    exported: new Date().toISOString(),
    settings: {
      enabled: !input.settings || input.settings.enabled !== false
    },
    active: input.active || null,
    locks: [...new Set((input.locks || []).filter((item) => typeof item === 'string'))],
    overrides,
    personas,
    imports
  };
}

export function validateWorkspace(payload) {
  const errors = [];
  if (!payload || typeof payload !== 'object' || Array.isArray(payload)) {
    return ['workspace must be a JSON object'];
  }
  if (payload.schema !== WORKSPACE_SCHEMA) errors.push('schema must be ' + WORKSPACE_SCHEMA);
  if (!Number.isInteger(payload.version) || payload.version < 1) {
    errors.push('version must be a positive integer');
  } else if (payload.version > WORKSPACE_VERSION) {
    errors.push('workspace version ' + payload.version +
      ' is newer than supported version ' + WORKSPACE_VERSION);
  }
  if (payload.settings !== undefined) {
    if (!payload.settings || typeof payload.settings !== 'object' || Array.isArray(payload.settings)) {
      errors.push('settings must be an object');
    } else if ('enabled' in payload.settings && typeof payload.settings.enabled !== 'boolean') {
      errors.push('settings.enabled must be a boolean');
    }
  }
  if (payload.active !== null && payload.active !== undefined && typeof payload.active !== 'string') {
    errors.push('active must be a string or null');
  }
  if (payload.locks !== undefined &&
      (!Array.isArray(payload.locks) || payload.locks.some((item) => typeof item !== 'string'))) {
    errors.push('locks must be an array of strings');
  }
  for (const key of ['personas', 'imports', 'overrides']) {
    const group = payload[key];
    if (group === undefined) continue;
    if (!group || typeof group !== 'object' || Array.isArray(group)) {
      errors.push(key + ' must be an object');
      continue;
    }
    for (const [name, value] of Object.entries(group)) {
      if (!name) errors.push(key + ' keys must be non-empty strings');
      if (!value || typeof value !== 'object' || Array.isArray(value)) {
        errors.push(key + '.' + name + ' must be an object');
      }
    }
  }
  const names = new Set([
    ...Object.keys(payload.personas || {}),
    ...Object.keys(payload.imports || {})
  ]);
  if (!names.size) errors.push('workspace must contain at least one persona');
  if (payload.active && !names.has(payload.active)) {
    errors.push('active names an unknown persona: ' + payload.active);
  }
  if (hasCredentials(payload)) {
    errors.push('workspace contains credentials; export it again without secrets');
  }
  return errors;
}

export function parseWorkspace(text) {
  let payload;
  try {
    payload = JSON.parse(String(text || ''));
  } catch (error) {
    return { workspace: null, error: 'not valid JSON' };
  }
  const errors = validateWorkspace(payload);
  if (errors.length) return { workspace: null, error: errors.join('; ') };
  return { workspace: payload, error: null };
}

export function applyWorkspace(workspace, current = {}, mode = 'merge') {
  if (!workspace) throw new Error('no workspace');
  if (mode !== 'merge' && mode !== 'replace') throw new Error('mode must be merge or replace');
  const replace = mode === 'replace';
  const state = current || {};
  const workspacePersonas = replace
    ? { ...(workspace.personas || {}) }
    : { ...(state.workspacePersonas || {}), ...(workspace.personas || {}) };
  const imports = replace
    ? { ...(workspace.imports || {}) }
    : { ...(state.imports || {}), ...(workspace.imports || {}) };
  const overrides = replace
    ? { ...(workspace.overrides || {}) }
    : { ...(state.overrides || {}), ...(workspace.overrides || {}) };
  const locks = replace
    ? [...new Set(workspace.locks || [])]
    : [...new Set([...(state.locks || []), ...(workspace.locks || [])])];
  const enabled = workspace.settings && typeof workspace.settings.enabled === 'boolean'
    ? workspace.settings.enabled
    : state.enabled !== false;
  let active = workspace.active || (replace ? null : state.active) || null;
  const available = new Set([
    ...Object.keys(workspacePersonas),
    ...Object.keys(imports)
  ]);
  // A merge preserves the current baked persona even when the workspace does
  // not contain it. An explicit workspace active was already validated.
  if (workspace.active && active && !available.has(active)) active = null;
  return {
    workspacePersonas,
    imports,
    overrides,
    locks,
    enabled,
    active
  };
}
