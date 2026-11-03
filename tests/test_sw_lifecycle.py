"""Execute the service worker against a fake Chrome storage lifecycle."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
SRC = REPO / "extension" / "src"
MIRROR = REPO / "extension" / "personas.json"

HARNESS = r"""
import fs from 'node:fs';
import { pathToFileURL } from 'node:url';

const src = __SRC__;
const mirror = JSON.parse(fs.readFileSync(__MIRROR__, 'utf8'));
const data = {};
const listeners = { startup: [], installed: [], changed: [] };
const calls = [];
const storage = {
  local: {
    get: async () => ({ ...data }),
    set: async (patch) => {
      const changes = {};
      for (const [key, value] of Object.entries(patch)) {
        changes[key] = { oldValue: data[key], newValue: value };
        data[key] = value;
      }
      calls.push(['storage.set', Object.keys(patch).sort()]);
      queueMicrotask(() => listeners.changed.forEach((fn) => fn(changes, 'local')));
    },
    remove: async (keys) => { for (const key of [].concat(keys)) delete data[key]; }
  },
  onChanged: { addListener: (fn) => listeners.changed.push(fn) }
};
globalThis.self = globalThis;
globalThis.chrome = {
  runtime: {
    getURL: (path) => 'file://' + src + '/' + path,
    onInstalled: { addListener: (fn) => listeners.installed.push(fn) },
    onStartup: { addListener: (fn) => listeners.startup.push(fn) },
    onMessage: { addListener: () => {} }
  },
  storage,
  declarativeNetRequest: {
    updateDynamicRules: async (arg) => calls.push([
      'headers', arg.removeRuleIds || [], arg.addRules ? 'add' : 'remove'
    ])
  },
  action: { setBadgeText: async () => {}, setBadgeBackgroundColor: async () => {} },
  webNavigation: { onCommitted: { addListener: () => {} } },
  tabs: { query: async () => [] },
  scripting: { executeScript: async () => {} },
  proxy: {
    settings: {
      set: async (arg) => calls.push(['proxy.set', arg.value && arg.value.mode]),
      clear: async () => calls.push(['proxy.clear'])
    }
  },
  privacy: { network: { webRTCIPHandlingPolicy: { set: async (arg) => calls.push(['webrtc', arg.value]) } } }
};
globalThis.fetch = async (url) => ({
  json: async () => url.endsWith('personas.json') ? mirror : { cities: {} }
});
await import(pathToFileURL(src + '/background.js').href + '?test=' + Date.now());
await new Promise((resolve) => setTimeout(resolve, 20));

for (const fn of listeners.startup) fn();
await new Promise((resolve) => setTimeout(resolve, 150));
const clean = {
  data: { ...data },
  clears: calls.filter((call) => call[0] === 'proxy.clear').length,
  headerAdds: calls.filter((call) => call[0] === 'headers' && call[2] === 'add').length
};

calls.length = 0;
for (const fn of listeners.installed) fn();
for (const fn of listeners.startup) fn();
await new Promise((resolve) => setTimeout(resolve, 150));
const race = {
  clears: calls.filter((call) => call[0] === 'proxy.clear').length,
  headerAdds: calls.filter((call) => call[0] === 'headers' && call[2] === 'add').length
};

Object.assign(data, {
  schemaVersion: 'old',
  active: { bad: true },
  locks: '',
  imports: [],
  overrides: null,
  workspacePersonas: 'bad',
  enabled: 'no'
});
calls.length = 0;
for (const fn of listeners.startup) fn();
await new Promise((resolve) => setTimeout(resolve, 150));
const corrupt = {
  active: data.active,
  locks: data.locks,
  imports: data.imports,
  overrides: data.overrides,
  workspacePersonas: data.workspacePersonas,
  enabled: data.enabled,
  schemaVersion: data.schemaVersion
};

console.log(JSON.stringify({ clean, race, corrupt }));
"""


@pytest.mark.skipif(
    not __import__("shutil").which("node"),
    reason="node not installed",
)
def test_startup_is_single_and_corrupt_storage_is_normalized():
    script = HARNESS.replace("__SRC__", json.dumps(str(SRC))).replace(
        "__MIRROR__", json.dumps(str(MIRROR))
    )
    result = subprocess.run(
        ["node", "--input-type=module", "-e", script],
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    payload = json.loads(result.stdout.strip().splitlines()[-1])
    assert payload["clean"]["data"]["schemaVersion"] == 3
    assert set(payload["clean"]["data"]) == {"schemaVersion"}
    assert payload["clean"]["clears"] == 1
    assert payload["clean"]["headerAdds"] == 1
    assert payload["race"]["clears"] == 1
    assert payload["race"]["headerAdds"] == 1
    assert payload["corrupt"]["active"] is None
    assert payload["corrupt"]["locks"] == []
    assert payload["corrupt"]["imports"] == {}
    assert payload["corrupt"]["overrides"] == {}
    assert payload["corrupt"]["workspacePersonas"] == {}
    assert payload["corrupt"]["enabled"] is True
    assert payload["corrupt"]["schemaVersion"] == 3
