"""Execute the extension workspace module against merge/replace and validation."""

from __future__ import annotations

import subprocess
from pathlib import Path

WORKSPACE = Path(__file__).resolve().parent.parent / "extension" / "src" / "workspace.js"

HARNESS = r"""
import { buildWorkspace, parseWorkspace, applyWorkspace, redactPersona } from '%s';

const assert = (ok, message) => { if (!ok) throw new Error(message); };
const persona = { name: 'one', platform: 'windows', proxy: {
  mode: 'fixed_servers', scheme: 'http', host: '10.0.0.1', port: 8080,
  username: 'alice', password: 's3cret'
}, proxyUrl: 'socks5://bob:hunter2@10.0.0.2:1080',
  note: 'upstream http://carol:pw@example.test/path' };
const built = buildWorkspace({
  personas: { one: persona },
  imports: { two: { ...persona, name: 'two' } },
  overrides: { one: { screenX: 2560, proxy: persona.proxy } },
  locks: ['screen'], active: 'one', settings: { enabled: false }
});
const text = JSON.stringify(built);
assert(!text.includes('alice') && !text.includes('s3cret'), 'credentials leaked');
assert(!text.includes('bob') && !text.includes('hunter2'), 'URL credentials leaked');
assert(!text.includes('carol') && !text.includes('pw@'), 'free-text credentials leaked');
assert(built.personas.one.proxy.authRequired === true, 'auth marker missing');
assert(built.personas.one.proxyUrl === 'socks5://10.0.0.2:1080', 'URL endpoint was not preserved');
assert(built.personas.one.note === 'upstream http://example.test/path', 'free-text URL was not scrubbed');
assert(JSON.stringify(redactPersona(persona)).includes('authRequired'), 'redactPersona failed');
assert(redactPersona('socks5://dave:secret@10.0.0.3:1080') === 'socks5://10.0.0.3:1080',
  'a string proxy was not scrubbed');
assert(redactPersona('socks5://dave@10.0.0.3:1080') === 'socks5://10.0.0.3:1080',
  'a username-only proxy was not scrubbed');
const mixedCase = redactPersona({ proxy: { Host: '10.0.0.4', Port: 1080,
  Username: 'erin', Password: 'topsecret', Credential: 'also-secret' } });
assert(!JSON.stringify(mixedCase).includes('erin') &&
  !JSON.stringify(mixedCase).includes('topsecret') &&
  !JSON.stringify(mixedCase).includes('also-secret'), 'mixed-case credentials leaked');

const parsed = parseWorkspace(text);
assert(parsed.error === null, parsed.error);
const merged = applyWorkspace(parsed.workspace, {
  workspacePersonas: { old: persona }, imports: { keep: persona },
  overrides: { keep: { screenX: 1280 } }, locks: ['gpu'], enabled: true, active: 'keep'
}, 'merge');
assert(merged.overrides.keep.screenX === 1280, 'merge lost old override');
assert(merged.overrides.one.screenX === 2560, 'merge lost workspace override');
assert(merged.locks.includes('gpu') && merged.locks.includes('screen'), 'merge lost lock');
assert(merged.enabled === false, 'merge lost settings');

const replaced = applyWorkspace(parsed.workspace, {
  workspacePersonas: { old: persona }, imports: { keep: persona },
  overrides: { keep: { screenX: 1280 } }, locks: ['gpu'], enabled: true, active: 'keep'
}, 'replace');
assert(!replaced.workspacePersonas.old, 'replace kept old workspace persona');
assert(!replaced.overrides.keep, 'replace kept old override');
assert(replaced.locks.join(',') === 'screen', 'replace kept old lock');
assert(replaced.active === 'one', 'replace active');

const future = JSON.parse(text);
future.version = 999;
assert(parseWorkspace(JSON.stringify(future)).error.includes('newer'), 'future version accepted');
const leaky = JSON.parse(JSON.stringify(built));
leaky.personas.one.proxy.username = 'alice';
assert(parseWorkspace(JSON.stringify(leaky)).error.includes('credentials'), 'credential leak accepted');
assert(parseWorkspace('{nope').error === 'not valid JSON', 'malformed JSON accepted');
console.log('workspace harness ok');
""" % WORKSPACE.as_uri()


def test_workspace_js_round_trip_and_validation():
    result = subprocess.run(
        ["node", "--input-type=module", "-e", HARNESS],
        capture_output=True, text=True, timeout=60,
    )
    assert result.returncode == 0, result.stderr or result.stdout
    assert "workspace harness ok" in result.stdout
