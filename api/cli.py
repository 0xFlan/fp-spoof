"""``fps`` command line interface."""

from __future__ import annotations

import argparse
import json
import math
import os
import random
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple
from urllib.parse import urlsplit

from fix.reconcile import describe, reconcile
from fix.redact import redact_persona
from fpr import assets, catalog, egress, geo as geodata, net, proxypool, vpn
from fpr.fingerprint import entropy_bits, gen, mean_distance
from fpr.socks import Socks5Relay, SocksRelayError
from fpr.version import version as package_version
from models import store, workspace as workspace_store
from verify.fingerprintjs_vX import fingerprint
from verify.score import score as acceptance

def extension_dir() -> Path:
    """Writable extension directory, resolved by :mod:`fpr.assets`.

    Overridable with ``FPSPOOF_EXTENSION`` so tests cannot clobber the
    mirror inside the working tree.  Installed packages resolve to a
    user-owned copy under ``FPSPOOF_HOME``.
    """
    return assets.extension_dir()


# --------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------

def _redacted_row(row: Dict[str, Any]) -> Dict[str, Any]:
    """A store row safe for JSON output (proxy credentials removed)."""
    safe = dict(row)
    safe["persona"] = redact_persona(row.get("persona") or {})
    return safe


def _combo_error(browser: str, platform: str) -> Optional[str]:
    """Return a user-facing error for an unsupported browser/platform pair."""
    try:
        supported = catalog.platforms_for(browser)
    except catalog.CatalogError as exc:
        return str(exc)
    if platform not in supported:
        return ("browser %r is not available on %r; supported: %s"
                % (browser, platform, ", ".join(supported)))
    return None


def _persona_line(row: Dict[str, Any]) -> str:
    persona = row.get("persona") or {}
    return "%-24s %-6s %-8s %5sx%-5s dpr %-4s mem %-4s cores %-2s %6.1f bits %4.2f score" % (
        row.get("name", "?"),
        row.get("browser", "?"),
        row.get("platform", "?"),
        persona.get("screenX", "?"),
        persona.get("screenY", "?"),
        persona.get("pixelRatio", "?"),
        persona.get("deviceMemory", "-"),
        persona.get("hardwareConcurrency", "?"),
        float(row.get("entropy_bits") or 0.0),
        float(row.get("score") or 0.0),
    )




def write_geo_mirror() -> Path:
    """Publish the location table next to the extension.

    The advanced editor warns about coordinates that disagree with the timezone,
    so it needs the same city table the generator used. Copying it keeps one
    source of truth instead of a second, drifting list in JavaScript.
    """
    path = extension_dir() / "geo.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        previous = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        previous = {}
    cities = geodata.cities()
    # Keep the stamp from the run that last changed the table. Otherwise every
    # clean gate would dirty a tracked file just by regenerating it.
    unchanged = previous.get("cities") == cities and isinstance(previous.get("updated"), str)
    payload = {
        "updated": previous["updated"] if unchanged else
        datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "cities": cities,
    }
    text = json.dumps(payload, indent=2, sort_keys=True)
    if not path.exists() or path.read_text(encoding="utf-8") != text:
        path.write_text(text, encoding="utf-8")
    return path


def mirror_path() -> Path:
    return extension_dir() / "personas.json"


def write_mirror(extra: Optional[Dict[str, Dict[str, Any]]] = None,
                 default_name: Optional[str] = None) -> Path:
    """Publish stored personas to the extension.

    The extension service worker reads this file so ``fps gen`` in a terminal is
    immediately visible in the popup, without a network round trip.
    """
    rows = store.list_profiles()
    personas: Dict[str, Dict[str, Any]] = {}
    for row in rows:
        persona = row.get("persona") or {}
        shown = redact_persona(persona)
        # The popup and the proxy hook key on the stored name; the baked file
        # always carried it, but a rolled persona is generated without one.
        shown["name"] = row["name"]
        personas[row["name"]] = shown
    if extra:
        personas.update({name: redact_persona(persona) for name, persona in extra.items()})
    write_geo_mirror()
    path = mirror_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        previous = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        previous = {}
    # Keep the shipped default across regenerations when it still exists.
    # Store iteration order follows row ids, which a clean gate can recreate
    # differently; that must not rewrite a tracked file. An import names the
    # persona it activated, so the popup shows the workspace it just applied.
    if default_name in personas:
        default = default_name
    else:
        default = (previous.get("default")
                   if previous.get("default") in personas
                   else next(iter(personas), None))
    unchanged = (previous.get("default") == default and
                 previous.get("personas") == personas and
                 isinstance(previous.get("updated"), str))
    payload = {
        "updated": previous["updated"] if unchanged else
        datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "default": default,
        "personas": personas,
    }
    text = json.dumps(payload, separators=(",", ":"), sort_keys=True, default=str)
    if not path.exists() or path.read_text(encoding="utf-8") != text:
        path.write_text(text, encoding="utf-8")

    # The static MAIN-world content script reads this synchronously at
    # document_start, before any page script runs. Rewriting it on every
    # `fps gen` is what makes early application possible without storage I/O.
    default_persona = redact_persona(personas.get(payload["default"])) if payload["default"] else None
    bomb = extension_dir() / "src" / "persona.js"
    bomb.parent.mkdir(parents=True, exist_ok=True)
    bomb_text = (
        "/* Generated by `fps gen`; applied at document_start. */\n"
        "window.__FPS_PERSONA__ = window.__FPS_PERSONA__ || %s;\n"
        % json.dumps(default_persona, sort_keys=True, default=str)
    )
    if not bomb.exists() or bomb.read_text(encoding="utf-8") != bomb_text:
        bomb.write_text(bomb_text, encoding="utf-8")
    return path


# --------------------------------------------------------------------------
# commands
# --------------------------------------------------------------------------

def cmd_gen(args: argparse.Namespace) -> int:
    if args.count < 1:
        print("error: --count must be at least 1", file=sys.stderr)
        return 2
    if args.name and (args.all or args.count != 1):
        print("error: --name needs exactly one profile; drop --all or use --count 1",
              file=sys.stderr)
        return 2
    combos: List[tuple] = []
    if args.all:
        combos = catalog.combos()
    else:
        combos = [(args.browser, args.platform)]
        if args.platform not in catalog.platforms_for(args.browser):
            print(
                "error: %r is not available on %r (supported: %s)"
                % (args.browser, args.platform, ", ".join(catalog.platforms_for(args.browser))),
                file=sys.stderr,
            )
            return 2

    created: List[Dict[str, Any]] = []
    rejected: List[tuple] = []
    used_screens: Dict[str, Set[Tuple[int, int, float]]] = {}
    for browser, platform in combos:
        # `--all` must leave the popup's screen bundle with a real desktop
        # choice. One seed per pair used to select the same 1600x900 tuple for
        # every pair. Generate a second whole persona, never a patched screen,
        # so UA/platform/touch/DPR/location still come from one coherent draw.
        variants = max(args.count, 2) if args.all and platform != "ios" else args.count
        for index in range(variants):
            seed = args.seed + index
            named = args.name if (args.name and args.count == 1 and len(combos) == 1) else None
            if not named:
                # `--count 1` twice used to draw seed 0 twice and overwrite the
                # first profile: a pool could not grow by one.  Walk to the
                # first free name instead.
                while store.get("%s-%s-%04d" % (browser, platform, seed)) is not None:
                    seed += 1
            persona = gen(
                random.Random(seed), browser, platform,
                avoid_screens=used_screens.get(platform),
            )
            ok, details = acceptance(persona)
            if not ok:
                rejected.append(("%s/%s seed=%d" % (browser, platform, seed), details.get("reason")))
                continue
            used_screens.setdefault(platform, set()).add(
                (int(persona["screenX"]), int(persona["screenY"]), float(persona["pixelRatio"]))
            )
            name = args.name if (args.name and args.count == 1 and len(combos) == 1) else "%s-%s-%04d" % (browser, platform, seed)
            persona["name"] = name
            if getattr(args, "route", True):
                # Only when the pool has a free, verified entry: a persona is
                # still usable without one, it just keeps the host's exit.
                proxypool.take(persona)
            store.upsert(
                name=name,
                pool=args.pool,
                browser=browser,
                platform=platform,
                entropy=details["bits"],
                fpjs=details["fpjs"],
                persona=persona,
            )
            created.append(
                {
                    "name": name,
                    "browser": browser,
                    "platform": platform,
                    "entropy_bits": details["bits"],
                    "score": details["fpjs"],
                    "persona": persona,
                }
            )

    if args.json:
        print(json.dumps([{**item, "persona": redact_persona(item.get("persona") or {})}
                          for item in created], indent=2, default=str))
    else:
        for row in created:
            print(_persona_line(row))
        print(
            "%d profile(s) written to %s"
            % (len(created), store.db_path())
        )
    for name, reason in rejected:
        print("rejected %s: %s" % (name, ", ".join(reason or [])), file=sys.stderr)

    if created and not args.no_sync:
        path = write_mirror()
        if not args.json:
            print("extension mirror updated: %s" % path)
    return 0 if not rejected else 1


def cmd_list(args: argparse.Namespace) -> int:
    rows = store.list_profiles(args.pool)
    if args.json:
        print(json.dumps([_redacted_row(row) for row in rows], indent=2, default=str))
        return 0
    if not rows:
        print("no profiles yet — run: fps gen")
        return 0
    for row in rows:
        print(_persona_line(row))
    print("%d profile(s) in %s" % (len(rows), store.db_path()))
    return 0


def cmd_show(args: argparse.Namespace) -> int:
    row = store.get(args.name)
    if row is None:
        print("error: no profile named %r" % args.name, file=sys.stderr)
        return 1
    if args.json:
        safe = dict(row)
        safe["persona"] = redact_persona(row.get("persona") or {})
        print(json.dumps(safe, indent=2, default=str))
        return 0
    persona = row.get("persona") or {}
    print("name        %s" % row["name"])
    print("pool        %s" % row["pool"])
    print("browser     %s %s" % (row["browser"], persona.get("version", "")))
    print("platform    %s (%s, %s)" % (row["platform"], persona.get("platformKey"), persona.get("architecture")))
    print("screen      %sx%s @ %sx (avail %sx%s)" % (
        persona.get("screenX"), persona.get("screenY"), persona.get("pixelRatio"),
        persona.get("availX"), persona.get("availY")))
    memory = persona.get("deviceMemory")
    print("hardware    %s cores, %s, %s touch" % (
        persona.get("hardwareConcurrency"),
        "n/a" if memory is None else "%s GB" % memory,
        persona.get("maxTouchPoints")))
    print("locale      %s / %s" % (",".join(persona.get("languagesZ") or []), persona.get("timezone")))
    print("gpu         %s" % persona.get("webglRenderer"))
    print("ua          %s" % persona.get("ua"))
    print("entropy     %.1f bits" % (row.get("entropy_bits") or 0))
    print("score       %.2f" % (row.get("score") or 0))
    print("consistency %s" % describe(persona))
    return 0


def cmd_validate(args: argparse.Namespace) -> int:
    rows = store.list_profiles()
    if args.name:
        row = store.get(args.name)
        if row is None:
            print("error: no profile named %r" % args.name, file=sys.stderr)
            return 1
        rows = [row]
    if not rows:
        print("no profiles to validate — run: fps gen", file=sys.stderr)
        return 1

    failures = 0
    report = []
    for row in rows:
        persona = row.get("persona") or {}
        problems = reconcile(persona)
        ok, details = acceptance(persona)
        if not ok:
            failures += 1
        entry = {
            "name": row["name"],
            "ok": ok,
            "errors": problems,
            "score": details["fpjs"],
            "bits": details["bits"],
            "reason": details.get("reason"),
        }
        report.append(entry)
        if not args.json:
            print("%-24s %-4s %4.2f score %5.1f bits %s" % (
                row["name"], "ok" if ok else "FAIL", details["fpjs"], details["bits"],
                ", ".join(problems) or "-"))
    if args.json:
        print(json.dumps(report, indent=2))
        return 0 if failures == 0 else 1
    print("%d/%d valid" % (len(rows) - failures, len(rows)))
    return 0 if failures == 0 else 1


def cmd_delete(args: argparse.Namespace) -> int:
    if not store.delete(args.name):
        print("error: no profile named %r" % args.name, file=sys.stderr)
        return 1
    write_mirror()
    print("deleted %s" % args.name)
    return 0


def cmd_export(args: argparse.Namespace) -> int:
    rows = store.list_profiles(args.pool)
    if not rows:
        print("no profiles to export — run: fps gen", file=sys.stderr)
        return 1
    payload = {
        "version": 1,
        "redacted": True,
        "exported": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "default": rows[0]["name"],
        "personas": {row["name"]: redact_persona(row.get("persona") or {}) for row in rows},
    }
    if args.out:
        out = Path(args.out).expanduser()
        try:
            store.ensure_parent(out)
            out.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
            store.ensure_private_file(out)
        except OSError as exc:
            print("error: cannot write export: %s" % exc, file=sys.stderr)
            return 1
        print("wrote %s (%d personas)" % (out, len(rows)))
    else:
        print(json.dumps(payload, indent=2, default=str))
    return 0


def cmd_workspace_export(args: argparse.Namespace) -> int:
    payload = workspace_store.build_workspace()
    text = json.dumps(payload, indent=2, sort_keys=True, default=str) + "\n"
    if args.out:
        path = Path(args.out).expanduser()
        try:
            store.ensure_parent(path)
            path.write_text(text, encoding="utf-8")
            store.ensure_private_file(path)
        except OSError as exc:
            print("error: cannot write workspace: %s" % exc, file=sys.stderr)
            return 1
        print("wrote %s (%d personas, %d imported)" % (
            path, len(payload["personas"]), len(payload["imports"])))
    else:
        print(text, end="")
    return 0


def cmd_workspace_import(args: argparse.Namespace) -> int:
    try:
        payload = workspace_store.read_workspace(Path(args.path).expanduser())
        summary = workspace_store.import_workspace(payload, args.mode)
    except (workspace_store.WorkspaceError, OSError) as exc:
        print("error: %s" % exc, file=sys.stderr)
        return 1
    print("%s workspace: %d personas, %d imports, active %s, %d locks, %d overrides" % (
        summary["mode"], summary["personas"], summary["imports"],
        summary["active"] or "none", summary["locks"], summary["overrides"]))
    # Like gen/roll/delete, an import changes what the extension should show;
    # without this the popup keeps a stale mirror until `fps extension --sync`.
    print("extension mirror updated: %s" % write_mirror(default_name=summary["active"]))
    return 0


def cmd_stats(args: argparse.Namespace) -> int:
    rows = store.list_profiles()
    if not rows:
        print("no profiles — run: fps gen")
        return 0
    bits = [float(r.get("entropy_bits") or 0) for r in rows]
    scores = [float(r.get("score") or 0) for r in rows]
    print("profiles        %d" % len(rows))
    print("database        %s" % store.db_path())
    print("entropy bits    min %.1f  mean %.1f  max %.1f" % (min(bits), sum(bits) / len(bits), max(bits)))
    print("coherence score min %.2f  mean %.2f  max %.2f" % (min(scores), sum(scores) / len(scores), max(scores)))
    distinct = len({json.dumps(r.get("persona") or {}, sort_keys=True, default=str) for r in rows})
    print("distinct        %d" % distinct)
    for browser, platform in catalog.combos():
        print("spread %-6s %-8s %.3f" % (browser, platform, mean_distance(n=48, browser=browser, platform=platform)))
    return 0


def cmd_launch(args: argparse.Namespace) -> int:
    from launcher.launch import LaunchError, chrome_path, launch

    row = store.get(args.name) if args.name else None
    if args.name and row is None:
        print("error: no profile named %r" % args.name, file=sys.stderr)
        return 1
    if row is None:
        rows = store.list_profiles()
        if rows:
            row = rows[0]
        else:
            problem = _combo_error(args.browser, args.platform)
            if problem:
                print("error: %s" % problem, file=sys.stderr)
                return 2
            persona = gen(random.Random(0), args.browser, args.platform)
            row = {"name": "(ephemeral)", "persona": persona}

    persona = row.get("persona") or {}
    if not persona:
        print("error: profile %r has no persona payload" % row.get("name"), file=sys.stderr)
        return 1

    proxy = persona.get("proxy") or None
    if getattr(args, "proxy", None):
        try:
            proxy = net.parse(args.proxy)
        except net.ProxyError as exc:
            print("error: %s" % exc, file=sys.stderr)
            return 1

    binary = args.chrome or chrome_path()
    if not binary:
        print("error: no Chrome/Chromium/Brave/Edge found; pass --chrome PATH", file=sys.stderr)
        return 1
    if not Path(binary).exists():
        print("error: browser binary not found: %s" % binary, file=sys.stderr)
        return 1
    if args.dry_run:
        print("chrome   %s" % binary)
        print("profile  %s" % row["name"])
        print("ua       %s" % persona.get("ua"))
        print("screen   %sx%s @ %sx" % (persona.get("screenX"), persona.get("screenY"), persona.get("pixelRatio")))
        print("extension %s" % (extension_dir() if not args.no_extension else "(disabled)"))
        print("proxy    %s" % ("%s://%s:%s" % (proxy["scheme"], proxy["host"], proxy["port"])
                                if proxy else "none (OS route)"))
        if getattr(args, "tls", False):
            from fpr.tlsbridge import TlsBridgeError, fingerprint_for
            print("tls      ja3proxy %s (starts only without --dry-run)"
                  % (args.tls_fingerprint or fingerprint_for(persona)))
            try:
                from fpr.tlsbridge import find_ja3proxy
                binary_tls = find_ja3proxy()
            except (OSError, TlsBridgeError):
                binary_tls = None
            print("bridge   %s" % (binary_tls or "not installed; go install github.com/LyleMi/ja3proxy/cmd/ja3proxy@latest"))
        return 0

    extension = None if args.no_extension else str(extension_dir())
    if extension and not (extension_dir() / "manifest.json").exists():
        print("warning: %s has no manifest.json; launching without the extension" % extension_dir(), file=sys.stderr)
        extension = None

    print("launching %s as %s ..." % (Path(binary).name, row.get("name")))
    try:
        session = launch(
            persona,
            url=args.url,
            headless=args.headless,
            extension=extension,
            chrome=binary,
            proxy=proxy,
            tls=getattr(args, "tls", False),
            tls_fingerprint=getattr(args, "tls_fingerprint", None),
        )
    except LaunchError as exc:
        print("error: %s" % exc, file=sys.stderr)
        return 1

    if session.bridge is not None:
        print("tls bridge  127.0.0.1:%d (%s; leaf SPKI pinned)"
              % (session.bridge.port, session.bridge.fingerprint))
    if session.relay is not None:
        print("socks relay 127.0.0.1:%d -> %s:%d (authenticated upstream)"
              % (session.relay.port, session.relay.upstream_host, session.relay.upstream_port))
    if session.extension_id:
        print("extension   %s" % session.extension_id)
    elif extension:
        print("warning: extension did not mount (%s)" % (session.extension_error or "unknown"),
              file=sys.stderr)
    print("profile dir %s" % session.profile_dir)
    print("browser is running — close it to exit")
    status = 0
    try:
        status = session.wait()
    except KeyboardInterrupt:
        pass
    finally:
        session.close()
    if status not in (0, None):
        print("error: browser exited with status %s" % status, file=sys.stderr)
        return 1
    return 0


def cmd_brief(args: argparse.Namespace) -> int:
    """Print the mission, the done gates and the current audit state."""
    from api.brief import brief_payload, brief_text

    if getattr(args, "json", False):
        print(json.dumps(brief_payload(), indent=2))
    else:
        print(brief_text())
    return 0


def cmd_verify(args: argparse.Namespace) -> int:
    from launcher.launch import LaunchError, chrome_path, verify_persona

    binary = args.chrome or chrome_path()
    if not binary:
        print("error: no Chrome/Chromium/Brave/Edge found; pass --chrome PATH", file=sys.stderr)
        return 1

    restore_mirror: Optional[str] = None
    if args.extension:
        try:
            mirror = json.loads((extension_dir() / "personas.json").read_text())
        except (OSError, ValueError):
            mirror = {}
        if not isinstance(mirror, dict) or not isinstance(mirror.get("personas"), dict):
            print("error: extension/personas.json has no valid personas object — run: fps gen",
                  file=sys.stderr)
            return 1
        name = getattr(args, "name", None) or mirror.get("default")
        persona = mirror["personas"].get(name) if name else None
        if not isinstance(persona, dict) or not persona:
            print("error: extension/personas.json has no personas — run: fps gen", file=sys.stderr)
            return 1
        other = None
        if getattr(args, "name", None):
            mirror_file = extension_dir() / "personas.json"
            restore_mirror = mirror_file.read_text(encoding="utf-8")
            mirror["default"] = name
            mirror_file.write_text(
                json.dumps(mirror, separators=(",", ":"), sort_keys=True),
                encoding="utf-8")
        if not getattr(args, "json", False):
            print("using the extension's persona: %s" % name)
    else:
        problem = _combo_error(args.browser, args.platform)
        if problem:
            print("error: %s" % problem, file=sys.stderr)
            return 2
        persona = gen(random.Random(args.seed), args.browser, args.platform)
        other = gen(random.Random(args.seed + 1), args.browser, args.platform)

    if not getattr(args, "json", False):
        # With --extension the persona decides the pair; printing the parser's
        # defaults would describe a device the browser never emulated.
        print("verifying %s on %s in %s" % (
            persona.get("browser") or args.browser,
            persona.get("platform") or args.platform,
            Path(binary).name))
    try:
        result = verify_persona(
            persona,
            chrome=binary,
            headless=not args.headful,
            other_persona=other,
            extension=str(extension_dir()) if args.extension else None,
            tls=getattr(args, "tls", False),
            tls_fingerprint=getattr(args, "tls_fingerprint", None),
        )
    except LaunchError as exc:
        print("error: %s" % exc, file=sys.stderr)
        return 1
    finally:
        # Verification picks a persona; it must not leave the shipped default
        # rewritten, or a clean green run would dirty the tree it just checked.
        if restore_mirror is not None:
            (extension_dir() / "personas.json").write_text(
                restore_mirror, encoding="utf-8")

    if args.json:
        print(json.dumps(result, indent=2, default=str))
    else:
        print("%-22s %-14s %-40s %s" % ("CHECK", "EXPECTED", "ACTUAL", "RESULT"))
        for check in result["checks"]:
            print("%-22s %-14s %-40s %s" % (
                check["name"],
                str(check["expected"])[:14],
                str(check["actual"])[:40],
                "ok" if check["ok"] else "FAIL",
            ))
        rules = result.get("plausibility") or []
        if rules:
            print("")
            print("%-22s %-14s %-40s %s" % ("PLAUSIBILITY", "EXPECTED", "OBSERVED", "RESULT"))
            for rule in rules:
                print("%-22s %-14s %-40s %s" % (
                    rule["name"],
                    str(rule["expected"])[:14],
                    str(rule["actual"])[:40],
                    "ok" if rule["ok"] else "FAIL",
                ))
    passed = sum(1 for c in result["checks"] if c["ok"])
    total = len(result["checks"])
    if not getattr(args, "json", False):
        print("%d/%d checks passed" % (passed, total))
        rules = result.get("plausibility") or []
        if rules:
            held = sum(1 for rule in rules if rule["ok"])
            print("%d/%d plausibility rules held" % (held, len(rules)))
    return 0 if result.get("passed", passed == total) else 1


def cmd_relay(args: argparse.Namespace) -> int:
    """Keep a no-auth loopback SOCKS5 relay alive for the extension."""
    if not 0 <= args.port <= 65535:
        print("error: port must be between 0 and 65535", file=sys.stderr)
        return 2
    row = store.get(args.name)
    if row is None:
        print("error: no profile named %r" % args.name, file=sys.stderr)
        return 1
    persona = row.get("persona") or {}
    proxy = persona.get("proxy") if isinstance(persona, dict) else None
    if not isinstance(proxy, dict) or str(proxy.get("scheme") or "").lower() != "socks5":
        print("error: %s has no SOCKS5 proxy" % args.name, file=sys.stderr)
        return 1
    try:
        relay = Socks5Relay.from_proxy(proxy, listen_port=args.port).start()
    except (SocksRelayError, OSError) as exc:
        print("error: %s" % exc, file=sys.stderr)
        return 1
    upstream = "%s:%d" % (relay.upstream_host, relay.upstream_port)
    print("SOCKS5 relay  socks5://127.0.0.1:%d" % relay.port)
    print("upstream      %s%s" % (upstream, " (authenticated)" if relay.has_credentials else ""))
    print("Set this local address in the extension, or use fps launch %s." % args.name)
    print("Chrome cannot send SOCKS credentials; keep this command running. Ctrl-C stops it.")
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        pass
    finally:
        relay.close()
    return 0


def cmd_extension(args: argparse.Namespace) -> int:
    print(extension_dir())
    if not (extension_dir() / "manifest.json").exists():
        print("warning: no manifest.json found", file=sys.stderr)
        return 1
    if args.sync:
        path = write_mirror()
        print("personas synced: %s" % path)
    return 0


def cmd_geo(args: argparse.Namespace) -> int:
    if args.lat is not None or args.lon is not None:
        if args.lat is None or args.lon is None:
            print("error: pass both --lat and --lon", file=sys.stderr)
            return 1
        if not math.isfinite(args.lat) or not math.isfinite(args.lon):
            print("error: coordinates must be finite numbers", file=sys.stderr)
            return 2
        if not (-90.0 <= args.lat <= 90.0) or not (-180.0 <= args.lon <= 180.0):
            print("error: latitude must be -90..90 and longitude -180..180", file=sys.stderr)
            return 2
        found = geodata.nearest(args.lat, args.lon)
        if not found:
            print("error: the location table is empty", file=sys.stderr)
            return 1
        zone, entry, span = found
        if args.json:
            print(json.dumps({"timezone": zone, "city": entry, "distance_km": span}, indent=2))
        else:
            print("%s, %s" % (entry.get("city"), entry.get("country")))
            print("timezone   %s" % zone)
            print("coords     %.4f, %.4f" % (entry["latitude"], entry["longitude"]))
            print("distance   %.0f km from the point you gave" % span)
        return 0

    if not args.timezone:
        print("error: pass a timezone, or --lat/--lon", file=sys.stderr)
        return 1
    entry = geodata.city(args.timezone)
    if entry is None:
        print("error: no city for %r; known zones: %s"
              % (args.timezone, ", ".join(sorted(geodata.cities()))), file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps(entry, indent=2, sort_keys=True))
    else:
        print("%-22s %s, %s  %.4f, %.4f" % (args.timezone, entry.get("city"),
                                            entry.get("country"), entry["latitude"],
                                            entry["longitude"]))
    return 0


def cmd_proxy(args: argparse.Namespace) -> int:
    row = store.get(args.name)
    if row is None:
        print("error: no profile named %r" % args.name, file=sys.stderr)
        return 1
    persona = dict(row.get("persona") or {})
    if args.clear or args.system or args.direct:
        persona["proxy"] = None if args.clear else (net.system() if args.system else net.direct())
        persona.pop("proxyUrl", None)
        persona.pop("proxyMeta", None)
    else:
        raw = args.url
        if raw is None:
            if not args.host or args.port is None:
                print("error: pass --url, --host/--port, --system, --direct or --clear",
                      file=sys.stderr)
                return 1
            raw = {"scheme": args.scheme, "host": args.host, "port": args.port}
        if args.bypass:
            raw = dict(raw) if isinstance(raw, dict) else raw
            bypass = [item.strip() for item in args.bypass.split(",") if item.strip()]
            if isinstance(raw, dict):
                raw["bypass"] = bypass
        try:
            proxy = net.parse(raw)
        except net.ProxyError as exc:
            print("error: %s" % exc, file=sys.stderr)
            return 1
        if isinstance(raw, str) and args.bypass:
            proxy["bypass"] = [item.strip() for item in args.bypass.split(",") if item.strip()]
        if args.username:
            proxy["username"] = args.username
            proxy["password"] = args.password or ""
        problems = net.problems(proxy)
        if problems:
            print("error: %s" % ", ".join(problems), file=sys.stderr)
            return 1
        persona["proxy"] = proxy
        try:
            persona["proxyUrl"] = proxypool.to_url(proxy)
        except proxypool.PoolError as exc:
            print("error: %s" % exc, file=sys.stderr)
            return 1
        persona.pop("proxyMeta", None)
        if not getattr(args, "no_check", False):
            try:
                result = proxypool.probe(persona["proxyUrl"])
            except proxypool.PoolError as exc:
                print("warning: route did not answer (%s); kept unverified" % exc,
                      file=sys.stderr)
                proxypool._record(persona["proxyUrl"], {"ok": False, "error": str(exc)})
            else:
                proxypool._record(persona["proxyUrl"], {"ok": True, **result})
                persona["proxyMeta"] = {"ip": result["ip"], "country": result.get("country"),
                                        "city": result.get("city"),
                                        "checked": result.get("checked")}

    store.upsert(
        name=args.name,
        pool=row.get("pool") or "default",
        browser=row.get("browser") or "chrome",
        platform=row.get("platform") or "windows",
        entropy=float(row.get("entropy_bits") or 0.0),
        fpjs=float(row.get("score") or 0.0),
        persona=persona,
    )
    write_mirror()
    print("%s -> %s" % (args.name, net.describe(persona.get("proxy"))))
    return 0


def cmd_vpn(args: argparse.Namespace) -> int:
    payload = vpn.summary()
    if getattr(args, "sync", False):
        target = extension_dir() / "data" / "vpn.json"
        vpn.write_mirror(payload, target)
        if not args.json:
            print("wrote %s" % target)
    if args.json:
        print(json.dumps(payload, indent=2, sort_keys=True))
        return 0
    for tunnel in payload["tunnels"]:
        print("%-12s %-14s %s" % (tunnel["label"], tunnel["state"], tunnel["detail"]))
    print("tunnel interfaces: %s" % (", ".join(payload["interfaces"]) or "none"))
    print("A tunnel is started by its own client; this only reads what it reports.")
    return 0


def cmd_egress(args: argparse.Namespace) -> int:
    row = store.get(args.name)
    if row is None:
        print("error: no profile named %r" % args.name, file=sys.stderr)
        return 1
    persona = row.get("persona") or {}
    if args.browser:
        from launcher import browse

        try:
            cdp, _ = browse._connect(args.browser)
        except browse.BrowseError as exc:
            print("error: %s" % exc, file=sys.stderr)
            return 1
        try:
            result = egress.audit(cdp, persona, endpoint=args.endpoint)
        finally:
            cdp.close()
    else:
        proxy = None if args.direct else persona.get("proxy")
        try:
            result = egress.compare({}, persona, endpoint=args.endpoint, proxy=proxy)
        except egress.EgressError as exc:
            print("error: %s" % exc, file=sys.stderr)
            return 1
    if args.json:
        print(json.dumps(result, indent=2, sort_keys=True))
    else:
        status = result.get("status")
        observed = result["observed"]
        print("status   %s%s" % (status, "  (live browser)" if args.browser else ""))
        print("egress   %s  %s, %s  %s" % (observed["ip"], observed["city"],
                                          observed["country"], observed["org"] or ""))
        persona_view = result["persona"]
        print("persona  %s  %s" % (persona_view["city"], persona_view["timezone"]))
        if result.get("expected_ip"):
            print("expected %s" % result["expected_ip"])
        if result["distance_km"] is not None:
            print("distance %d km" % result["distance_km"])
        for note in result["notes"]:
            print("note     %s" % note)
    return 0 if result.get("status") in ("match", "direct", "unverified") else 1


def cmd_pool(args: argparse.Namespace) -> int:
    command = getattr(args, "pool_command", None)
    if command is None:
        print("error: pass add, list, check, assign, remove, clear or clear-blocks", file=sys.stderr)
        return 2
    if command == "add":
        result = proxypool.add(args.urls, keep_dead=args.keep_dead)
        print("added %d route(s); %d dead, %d invalid, %d duplicate; %d in pool"
              % (result["added"], len(result["dead"]), len(result["invalid"]),
                 len(result["duplicate"]), result["total"]))
        for item in result["dead"]:
            print("dead     %s  %s" % (item["url"], item["error"]))
        for item in result["invalid"]:
            print("invalid  %s  %s" % (item["url"], item["error"]))
        return 0 if result["added"] else 1
    if command == "clear-blocks":
        proxypool.clear_blocks()
        print("cleared per-host route cooldowns")
        return 0
    if command == "list":
        entries = proxypool.entries()
        if args.json:
            view = [{key: entry[key] for key in ("display", "claimed_by")}
                    | entry["meta"] for entry in entries]
            print(json.dumps(view, indent=2, sort_keys=True))
            return 0
        if not entries:
            print("pool is empty; add provider URLs with `fps pool add URL`")
            return 0
        for entry in entries:
            meta = entry["meta"]
            detail = ("%s %s" % (meta.get("ip"), meta.get("country") or "")
                      if meta.get("status") in ("ok", "stale") else meta.get("status"))
            holder = (" -> %s" % entry["claimed_by"]) if entry["claimed_by"] else ""
            print("%-52s %-22s%s" % (entry["display"], detail, holder))
        return 0
    if command == "check":
        results = proxypool.recheck()
        bad = [item for item in results if item["status"] != "ok"]
        if args.json:
            print(json.dumps(results, indent=2, sort_keys=True))
        else:
            for item in results:
                print("%-8s %s%s" % (item["status"], item["url"],
                                     ("  (held by %s)" % item["claimed_by"])
                                     if item.get("claimed_by") else ""))
                if item["status"] == "changed":
                    print("         was %s, now %s" % (item.get("previous"), item.get("ip")))
                if item.get("error"):
                    print("         %s" % item["error"])
        return 1 if bad else 0
    if command == "assign":
        names = list(args.names)
        if args.all:
            names += [str(row.get("name")) for row in store.list_profiles()
                      if not (row.get("persona") or {}).get("proxy")
                      and str(row.get("name")) not in names]
        if not names:
            print("error: pass persona names or --all", file=sys.stderr)
            return 2
        assigned = 0
        for name in names:
            row = store.get(name)
            if row is None:
                print("error: no profile named %r" % name, file=sys.stderr)
                continue
            persona = dict(row.get("persona") or {})
            if persona.get("proxy") and not args.force:
                print("%s has a route already (use --force)" % name, file=sys.stderr)
                continue
            old = persona.get("proxyUrl")
            entry = proxypool.take(persona, avoid={old} if old else ())
            if entry is None:
                print("%s: no free route left in the pool" % name, file=sys.stderr)
                continue
            store.upsert(name=name, pool=row.get("pool") or "default",
                         browser=row.get("browser") or "chrome",
                         platform=row.get("platform") or "windows",
                         entropy=float(row.get("entropy_bits") or 0.0),
                         fpjs=float(row.get("score") or 0.0), persona=persona)
            assigned += 1
            print("%s -> %s (%s)" % (name, entry["display"],
                                     entry["meta"].get("ip") or "unverified"))
        if assigned:
            write_mirror()
        return 0 if assigned else 1
    if command == "remove":
        print("removed %d route(s)" % proxypool.prune(args.urls))
        return 0
    if command == "clear":
        proxypool.clear()
        print("pool cleared")
        return 0
    print("error: unknown pool command %r" % command, file=sys.stderr)
    return 2


def _agent_render(args: argparse.Namespace, fetcher: Any, persona: Dict[str, Any],
                  proxy: Any, out_dir: Optional[Path],
                  report: List[Dict[str, Any]]) -> int:
    """Render each URL in a real browser carrying ``persona``.

    Returns the command's exit status: 2 when the URL or the browser cannot be
    used, 1 when a page was refused or blocked, 0 otherwise.
    """
    from fpr.agent import looks_blocked
    from launcher.browse import EVADABLE as ROUTE_BLOCK_KINDS, classify_block
    from launcher.launch import LaunchError, render

    failed = False
    for index, url in enumerate(args.urls):
        parts = urlsplit(url)
        if parts.scheme.lower() not in ("http", "https") or not parts.netloc:
            print("error: only absolute http(s) URLs can be rendered: %r" % url,
                  file=sys.stderr)
            return 2
        path = parts.path or "/"
        if parts.query:
            path += "?" + parts.query
        if fetcher.respect_robots:
            rules = fetcher.robots_for(url)
            if not rules.allows(path, fetcher.user_agent):
                failed = True
                report.append({
                    "url": url, "status": "robots-disallowed", "ok": False,
                    "blocked": False, "attempts": 0, "bytes": 0, "waited": 0.0,
                    "reason": "robots.txt disallows %s for this client" % path,
                    "notes": ["Nothing was fetched. --ignore-robots skips this check."],
                })
                if not args.json:
                    print("       %s" % report[-1]["reason"])
                continue
        attempts: List[str] = []
        route_label = persona.get("proxyUrl") or "direct"
        tries = 1
        blocked = False
        while True:
            try:
                rendered = render(
                    persona, url, headless=not args.headful, chrome=args.chrome,
                    proxy=proxy, wait=args.wait, timeout=args.timeout,
                )
            except LaunchError as exc:
                print("error: %s" % exc, file=sys.stderr)
                return 2
            html = str(rendered.get("html") or "")
            status = rendered.get("status")
            blocked = bool(html) and looks_blocked(html)
            numeric = int(status) if isinstance(status, int) else None
            route_kind = None
            if blocked:
                kind = classify_block({"status": numeric, "title": rendered.get("title"),
                                       "text": html[:20000]}) or {}
                route_kind = kind.get("kind")
            refused = blocked and (route_kind in ROUTE_BLOCK_KINDS or numeric is not None)
            if not (args.evade and refused and tries < 3):
                break
            person = str(persona.get("name") or "")
            row = store.get(person) if person else None
            if row is None or not (persona.get("proxyUrl") or args.proxy):
                break
            from fpr import proxypool
            host = (parts.hostname or "").lower()
            current = persona.get("proxyUrl")
            if current:
                proxypool.cool(host, current)
            held = ({current} if current else set()) | set(proxypool.cooled(host))
            entry = proxypool.take(persona, avoid=held)
            if entry is None:
                break
            attempts.append("%s -> %s" % (route_label, net.proxy_url(entry["proxy"])))
            route_label = entry["url"]
            proxy = net.parse(entry["url"])
            tries += 1

        ok = not blocked and (numeric is None or 200 <= numeric < 300)
        notes: List[str] = []
        if blocked:
            notes.append("The browser reached a challenge page; it was reported, not solved.")
        if len(rendered.get("html") or "") == 0:
            notes.append("The page had no document markup after load.")
        if out_dir is not None and html:
            slug = "%02d-%s%s" % (index, parts.netloc.replace(":", "_"), ".html")
            try:
                out_dir.mkdir(parents=True, exist_ok=True)
                target = out_dir / slug
                target.write_text(html, encoding="utf-8")
                notes.append("saved %s" % target)
            except OSError as exc:
                print("error: cannot write %s: %s" % (out_dir / slug, exc), file=sys.stderr)
                return 2
        report.append({
            "url": url,
            "status": numeric,
            "ok": ok,
            "blocked": blocked,
            "attempts": tries,
            "routes": attempts,
            "bytes": len(html.encode("utf-8")),
            "waited": 0.0,
            "from_cache": False,
            "revalidated": False,
            "content_type": "text/html",
            "title": rendered.get("title"),
            "final_url": rendered.get("url"),
            "identity": {
                "persona": persona.get("name"),
                "browser": persona.get("browser"),
                "platform": persona.get("platform"),
                "proxy": net.describe(proxy) if proxy else net.describe(persona.get("proxy")),
            },
            "reason": ("the page still reads like a challenge or block page after %d route(s)"
                       % tries) if blocked else None,
            "notes": notes,
        })
        if not args.json:
            print("%-6s %7.1f KB  %-8s  %s" % (
                numeric if numeric is not None else "?",
                report[-1]["bytes"] / 1024.0, "rendered", url))
            if report[-1]["title"]:
                print("       title: %s" % report[-1]["title"])
            for note in notes:
                print("       note: %s" % note)
        if not ok:
            failed = True
    return 1 if failed else 0


def cmd_agent(args: argparse.Namespace) -> int:
    """Fetch URLs with an automated client.

    Two identities are available. By default the client declares itself with a
    contact URL, which is what a site can allow on its own terms. With
    ``--persona NAME`` it sends the same user agent, client hints, language
    list and proxy route the extension or the launcher would, and ``--render``
    executes the page in a real browser carrying that persona for sites that
    serve nothing without JavaScript.

    Either way the request is shaped politely: ``robots.txt``, per-host
    spacing, ``Retry-After``, and a stop at a challenge page.
    """
    from fpr import net
    from fpr.agent import AgentError, Fetcher

    if args.delay < 0:
        print("error: --delay cannot be negative", file=sys.stderr)
        return 2
    if args.max_bytes < 1:
        print("error: --max-bytes must be at least 1", file=sys.stderr)
        return 2

    persona = None
    if args.persona:
        row = store.get(args.persona)
        if row is None:
            print("error: no profile named %r" % args.persona, file=sys.stderr)
            return 1
        persona = dict(row.get("persona") or {})
        persona.setdefault("name", row.get("name"))
    if args.render and persona is None:
        print("error: --render needs a persona; add --persona NAME", file=sys.stderr)
        return 2

    try:
        proxy = net.parse(args.proxy)
    except net.ProxyError as exc:
        print("error: %s" % exc, file=sys.stderr)
        return 2

    home = Path(os.environ.get("FPSPOOF_HOME") or (Path.home() / ".fp-spoof")).expanduser()
    cache_dir = None if args.no_cache else Path(args.cache).expanduser() if args.cache else home / "agent-cache"
    try:
        fetcher = Fetcher(
            user_agent=args.user_agent,
            delay=args.delay,
            timeout=args.timeout,
            max_bytes=args.max_bytes,
            respect_robots=not args.ignore_robots,
            cache_dir=cache_dir,
            persona=persona,
            proxy=proxy,
        )
    except AgentError as exc:
        print("error: %s" % exc, file=sys.stderr)
        return 2

    out_dir = Path(args.out).expanduser() if args.out else None
    report: List[Dict[str, Any]] = []
    status = 0

    if args.render:
        status = _agent_render(args, fetcher, persona, proxy, out_dir, report)
    else:
        failed = False
        for index, url in enumerate(args.urls):
            before = fetcher.waited
            try:
                result = fetcher.fetch(url)
            except AgentError as exc:
                print("error: %s" % exc, file=sys.stderr)
                return 2
            result["waited"] = round(fetcher.waited - before, 3)
            if not result["ok"]:
                failed = True
            if out_dir is not None and result["body"]:
                parts = urlsplit(url)
                slug = "%02d-%s%s" % (index, parts.netloc.replace(":", "_"),
                                       Path(parts.path).suffix or ".html")
                try:
                    out_dir.mkdir(parents=True, exist_ok=True)
                    target = out_dir / slug
                    target.write_bytes(result["body"])
                    result.setdefault("notes", []).append("saved %s" % target)
                except OSError as exc:
                    print("error: cannot write %s: %s" % (out_dir / slug, exc), file=sys.stderr)
                    return 1
            report.append({key: value for key, value in result.items()
                           if key not in ("body", "text")})
            if not args.json:
                state = "cached" if result["from_cache"] else "fresh"
                print("%-6s %7.1f KB  %-6s  %s" % (
                    result["status"], result["bytes"] / 1024.0, state, url))
                if result["reason"]:
                    print("       reason: %s" % result["reason"])
                for note in result["notes"]:
                    print("       note: %s" % note)
        status = 1 if failed else 0

    if args.json:
        print(json.dumps(report, indent=2, default=str))
    return status


def cmd_browse(args: argparse.Namespace) -> int:
    """Drive one persona browser, one command at a time.

    The browser outlives the command: each verb attaches to it, does one thing
    and exits, so an agent loops on plain shell calls instead of holding a
    protocol session open.  Chrome is the only process kept alive; an optional
    login job runs the supervisor loop, and nothing needs an account.
    """
    from launcher import browse

    try:
        result = browse.run(args)
    except browse.BrowseError as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, default=str))
        return 2
    print(json.dumps(result, indent=2, default=str))
    return 0 if result.get("ok", True) else 1


def cmd_diff(args: argparse.Namespace) -> int:
    left = store.get(args.left)
    right = store.get(args.right)
    for label, row in ((args.left, left), (args.right, right)):
        if row is None:
            print("error: no profile named %r" % label, file=sys.stderr)
            return 1
    a = redact_persona(left.get("persona") or {})
    b = redact_persona(right.get("persona") or {})
    keys = sorted(set(a) | set(b))
    differing = [key for key in keys if json.dumps(a.get(key), sort_keys=True, default=str) !=
                 json.dumps(b.get(key), sort_keys=True, default=str)]
    if args.json:
        print(json.dumps({key: {"left": a.get(key), "right": b.get(key)} for key in differing},
                         indent=2, default=str))
        return 0
    print("%-22s %-34s %-34s" % ("FIELD", args.left, args.right))
    for key in differing:
        print("%-22s %-34s %-34s" % (key, str(a.get(key))[:34], str(b.get(key))[:34]))
    print("%d field(s) differ of %d" % (len(differing), len(keys)))
    return 0


def _next_profile_name(browser: str, platform: str) -> str:
    """Next free ``browser-platform-NNNN`` name, so rolls never overwrite."""
    prefix = "%s-%s-" % (browser, platform)
    highest = -1
    for row in store.list_profiles():
        name = str(row.get("name") or "")
        if name.startswith(prefix) and name[len(prefix):].isdigit():
            highest = max(highest, int(name[len(prefix):]))
    return "%s%04d" % (prefix, highest + 1)


def cmd_autostart(args: argparse.Namespace) -> int:
    """Install, remove or inspect the login job that owns the supervisor."""
    from launcher import autostart

    try:
        if args.autostart_command == "install":
            result = autostart.install()
        elif args.autostart_command == "remove":
            result = autostart.remove()
        else:
            result = autostart.status()
    except autostart.AutostartError as exc:
        print("error: %s" % exc, file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2, default=str))
    return 0 if result.get("ok", True) else 1


def cmd_roll(args: argparse.Namespace) -> int:
    """Generate one whole new identity.

    The point is that every field is drawn together by the generator and then
    validated before it is stored: a roll can never be a mix of two devices.
    """
    problem = _combo_error(args.browser, args.platform)
    if problem:
        print("error: %s" % problem, file=sys.stderr)
        return 2
    rng = random.Random(args.seed) if args.seed is not None else random.SystemRandom()
    persona = gen(rng, args.browser, args.platform)
    problems = reconcile(persona)
    if problems:
        print("error: generated persona is incoherent: %s" % ", ".join(problems), file=sys.stderr)
        return 1

    name = args.name or _next_profile_name(args.browser, args.platform)
    if store.get(name):
        print("error: profile %r already exists; omit --name to roll the next one" % name,
              file=sys.stderr)
        return 1

    accepted, details = acceptance(persona)
    store.upsert(
        name=name,
        pool=args.pool,
        browser=args.browser,
        platform=args.platform,
        entropy=float(details.get("bits") or 0.0),
        fpjs=float(details.get("fpjs") or 0.0),
        persona=persona,
    )
    if not args.no_sync:
        write_mirror()

    geo = persona.get("geo") or {}
    if args.json:
        print(json.dumps({"name": name, "persona": redact_persona(persona),
                          "accepted": accepted}, indent=2, default=str))
    else:
        print("%-22s %s %s  %sx%s  %s  %.4f, %.4f" % (
            name, persona["browser"], persona["platform"],
            persona["screenX"], persona["screenY"], persona["timezone"],
            geo.get("latitude", 0.0), geo.get("longitude", 0.0)))
        print("whole identity regenerated (%s) and stored" % ("accepted" if accepted else "with warnings"))
    return 0


# --------------------------------------------------------------------------
# parser
# --------------------------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="fps",
        description="Facet: generate and apply coherent browser personas offline.",
    )
    sub = parser.add_subparsers(dest="command")

    gen = sub.add_parser("gen", help="generate and store personas")
    gen.add_argument("-n", "--count", type=int, default=1)
    gen.add_argument("-b", "--browser", default="chrome", choices=sorted(catalog.browsers()))
    gen.add_argument("-p", "--platform", default="windows", choices=["windows", "mac", "linux", "ios"])
    gen.add_argument("--all", action="store_true",
                     help="one persona per supported browser/platform pair, with two screen variants per desktop pair")
    gen.add_argument("--seed", type=int, default=0)
    gen.add_argument("--pool", default="default")
    gen.add_argument("--name", default=None)
    gen.add_argument("--json", action="store_true")
    gen.add_argument("--no-route", dest="route", action="store_false",
                     help="do not claim an egress route from the pool")
    gen.add_argument("--no-sync", action="store_true", help="do not refresh extension/personas.json")
    gen.set_defaults(handler=cmd_gen)

    lst = sub.add_parser("list", help="list stored personas")
    lst.add_argument("--pool", default=None)
    lst.add_argument("--json", action="store_true")
    lst.set_defaults(handler=cmd_list)

    show = sub.add_parser("show", help="show one persona in detail")
    show.add_argument("name")
    show.add_argument("--json", action="store_true")
    show.set_defaults(handler=cmd_show)

    val = sub.add_parser("validate", help="re-check stored personas")
    val.add_argument("name", nargs="?")
    val.add_argument("--json", action="store_true")
    val.set_defaults(handler=cmd_validate)

    delete = sub.add_parser("delete", help="remove a persona")
    delete.add_argument("name")
    delete.set_defaults(handler=cmd_delete)

    export = sub.add_parser("export", help="export personas as JSON")
    export.add_argument("--out", default=None)
    export.add_argument("--pool", default=None)
    export.set_defaults(handler=cmd_export)

    stats = sub.add_parser("stats", help="entropy and diversity summary")
    stats.set_defaults(handler=cmd_stats)

    launch = sub.add_parser("launch", help="start Chrome with a persona applied")
    launch.add_argument("name", nargs="?")
    launch.add_argument("--url", default="about:blank")
    launch.add_argument("--chrome", default=None)
    launch.add_argument("--browser", default="chrome")
    launch.add_argument("--platform", default="windows")
    launch.add_argument("--headless", action="store_true")
    launch.add_argument("--no-extension", action="store_true")
    launch.add_argument("--dry-run", action="store_true")
    launch.add_argument("--proxy", default=None, metavar="HOST:PORT",
                        help="override the persona's proxy for this launch")
    launch.add_argument("--tls", action="store_true",
                        help="start the local ja3proxy TLS bridge (requires ja3proxy)")
    launch.add_argument("--tls-fingerprint", default=None,
                        help="override the ja3proxy profile, e.g. chrome@131")
    launch.set_defaults(handler=cmd_launch)

    verify = sub.add_parser("verify", help="apply a persona in a real browser and check it")
    verify.add_argument("--browser", default="chrome")
    verify.add_argument("--platform", default="windows")
    verify.add_argument("--chrome", default=None)
    verify.add_argument("--seed", type=int, default=111)
    verify.add_argument("--headful", action="store_true")
    verify.add_argument("--name", default=None, help="persona to load when --extension is used")
    verify.add_argument("--extension", action="store_true",
                        help="also load the unpacked extension and check document_start injection")
    verify.add_argument("--tls", action="store_true",
                        help="run through the local ja3proxy TLS bridge")
    verify.add_argument("--tls-fingerprint", default=None,
                        help="override the ja3proxy profile, e.g. chrome@131")
    verify.add_argument("--json", action="store_true")
    verify.set_defaults(handler=cmd_verify)

    roll = sub.add_parser("roll", help="generate one whole new identity and store it")
    roll.add_argument("-b", "--browser", default="chrome", choices=sorted(catalog.browsers()))
    roll.add_argument("-p", "--platform", default="windows", choices=["windows", "mac", "linux", "ios"])
    roll.add_argument("--seed", type=int, default=None)
    roll.add_argument("--name", default=None)
    roll.add_argument("--pool", default="default")
    roll.add_argument("--no-sync", action="store_true")
    roll.add_argument("--json", action="store_true")
    roll.set_defaults(handler=cmd_roll)

    geo_cmd = sub.add_parser("geo", help="resolve a timezone to the city a persona carries")
    geo_cmd.add_argument("timezone", nargs="?")
    geo_cmd.add_argument("--lat", type=float, default=None)
    geo_cmd.add_argument("--lon", type=float, default=None)
    geo_cmd.add_argument("--json", action="store_true")
    geo_cmd.set_defaults(handler=cmd_geo)

    proxy_cmd = sub.add_parser("proxy", help="attach or clear a persona's egress proxy")
    proxy_cmd.add_argument("name")
    proxy_cmd.add_argument("--scheme", default="http", choices=["http", "https", "socks4", "socks5"])
    proxy_cmd.add_argument("--host", default=None)
    proxy_cmd.add_argument("--port", type=int, default=None)
    proxy_cmd.add_argument("--bypass", default=None, help="comma-separated hosts that skip the proxy")
    proxy_cmd.add_argument("--url", default=None,
                           help="provider URL: scheme://[user:pass@]host:port")
    proxy_cmd.add_argument("--username", default=None)
    proxy_cmd.add_argument("--password", default=None)
    proxy_cmd.add_argument("--system", action="store_true",
                           help="route like the OS does (this is what lets an OS VPN apply)")
    proxy_cmd.add_argument("--direct", action="store_true", help="ignore the system proxy")
    proxy_cmd.add_argument("--clear", action="store_true", help="remove the proxy entirely")
    proxy_cmd.add_argument("--no-check", action="store_true",
                           help="do not probe the route before storing it")
    proxy_cmd.set_defaults(handler=cmd_proxy)

    vpn_cmd = sub.add_parser("vpn", help="report VPN clients detected on this machine")
    vpn_cmd.add_argument("--json", action="store_true")
    vpn_cmd.add_argument("--sync", action="store_true",
                         help="write extension/data/vpn.json for the editor")
    vpn_cmd.set_defaults(handler=cmd_vpn)

    egress_cmd = sub.add_parser("egress", help="check the observed public IP against a persona")
    egress_cmd.add_argument("name")
    egress_cmd.add_argument("--json", action="store_true")
    egress_cmd.add_argument("--endpoint", default=egress.ENDPOINT)
    egress_cmd.add_argument("--browser", default=None, metavar="SESSION",
                            help="ask the running browser what IP it actually exits from "
                                 "and gather ICE candidates (default: probe through the route)")
    egress_cmd.add_argument("--direct", action="store_true",
                            help="ignore the route and measure the host's own IP")
    egress_cmd.set_defaults(handler=cmd_egress)

    pool_cmd = sub.add_parser("pool", help="manage the egress route pool")
    pool_sub = pool_cmd.add_subparsers(dest="pool_command")
    pool_add = pool_sub.add_parser("add", help="add provider URLs and probe them")
    pool_add.add_argument("urls", nargs="+", metavar="URL")
    pool_add.add_argument("--keep-dead", action="store_true",
                          help="store a route even when its probe fails")
    pool_add.set_defaults(handler=cmd_pool)
    pool_list = pool_sub.add_parser("list", help="routes, their status and holder")
    pool_list.add_argument("--json", action="store_true")
    pool_list.set_defaults(handler=cmd_pool)
    pool_check = pool_sub.add_parser("check", help="probe routes again (claimed ones included)")
    pool_check.add_argument("--json", action="store_true")
    pool_check.set_defaults(handler=cmd_pool)
    pool_assign = pool_sub.add_parser("assign", help="claim a route for stored personas")
    pool_assign.add_argument("names", nargs="*", metavar="NAME")
    pool_assign.add_argument("--all", action="store_true", help="every persona without a route")
    pool_assign.add_argument("--force", action="store_true", help="replace an existing route")
    pool_assign.set_defaults(handler=cmd_pool)
    pool_rm = pool_sub.add_parser("remove", help="drop routes from the pool")
    pool_rm.add_argument("urls", nargs="+", metavar="URL")
    pool_rm.set_defaults(handler=cmd_pool)
    pool_clear = pool_sub.add_parser("clear", help="empty the pool")
    pool_sub.add_parser("clear-blocks", help="forget per-host route cooldowns")
    pool_clear.set_defaults(handler=cmd_pool)
    pool_cmd.set_defaults(handler=cmd_pool)

    agent_cmd = sub.add_parser("agent", help="fetch URLs with an automated client")
    agent_cmd.add_argument("urls", nargs="+", metavar="URL")
    agent_cmd.add_argument("--delay", type=float, default=1.0,
                           help="minimum seconds between requests to one host (default 1)")
    agent_cmd.add_argument("--timeout", type=float, default=15.0)
    agent_cmd.add_argument("--max-bytes", type=int, default=4_000_000)
    agent_cmd.add_argument("--user-agent", default=None,
                           help="override the client identifier")
    agent_cmd.add_argument("--no-cache", action="store_true",
                           help="keep cached bodies in memory only")
    agent_cmd.add_argument("--cache", default=None, help="cache directory")
    agent_cmd.add_argument("--ignore-robots", action="store_true",
                           help="skip robots.txt checks")
    agent_cmd.add_argument("--out", default=None, help="write fetched bodies to this directory")
    agent_cmd.add_argument("--persona", default=None,
                           help="send this persona's user agent, client hints, languages and proxy")
    agent_cmd.add_argument("--render", action="store_true",
                           help="execute each page in a real browser with --persona applied")
    agent_cmd.add_argument("--headful", action="store_true",
                           help="with --render, show the browser window")
    agent_cmd.add_argument("--wait", type=float, default=0.0,
                           help="with --render, seconds to wait after load for late content")
    agent_cmd.add_argument("--chrome", default=None,
                           help="with --render, browser binary (default: the installed one)")
    agent_cmd.add_argument("--proxy", default=None,
                           help="override the persona's route: scheme://[user:pass@]host:port")
    agent_cmd.add_argument("--evade", action="store_true",
                           help="on a 403/429 or a challenge, retry on the next free route (needs --persona)")
    agent_cmd.add_argument("--json", action="store_true")
    agent_cmd.set_defaults(handler=cmd_agent)

    brief_cmd = sub.add_parser("brief",
                              help="print the mission, done gates and current audit state")
    brief_cmd.add_argument("--json", action="store_true")
    brief_cmd.set_defaults(handler=cmd_brief)

    diff_cmd = sub.add_parser("diff", help="show which fields differ between two personas")
    diff_cmd.add_argument("left")
    diff_cmd.add_argument("right")
    diff_cmd.add_argument("--json", action="store_true")
    diff_cmd.set_defaults(handler=cmd_diff)

    relay = sub.add_parser("relay", help="run a local no-auth relay for a SOCKS5 persona")
    relay.add_argument("name")
    relay.add_argument("--port", type=int, default=1080,
                       help="local relay port (default 1080)")
    relay.set_defaults(handler=cmd_relay)

    extension = sub.add_parser("extension", help="print the extension path")
    extension.add_argument("--sync", action="store_true", help="refresh personas.json first")
    extension.set_defaults(handler=cmd_extension)

    workspace_cmd = sub.add_parser("workspace", help="export or import a portable workspace")
    workspace_sub = workspace_cmd.add_subparsers(dest="workspace_command", required=True)
    workspace_export = workspace_sub.add_parser("export", help="export workspace JSON")
    workspace_export.add_argument("--out", default=None, help="write to this file instead of stdout")
    workspace_export.set_defaults(handler=cmd_workspace_export)
    workspace_import = workspace_sub.add_parser("import", help="import workspace JSON")
    workspace_import.add_argument("path")
    workspace_import.add_argument("--mode", choices=("merge", "replace"), default="merge")
    workspace_import.set_defaults(handler=cmd_workspace_import)

    def _session_flag(parser_: argparse.ArgumentParser) -> None:
        parser_.add_argument("--session", default="default",
                             help="which browsing session (default: default)")

    browse_cmd = sub.add_parser("browse", help="drive a persona browser one command at a time")
    browse_sub = browse_cmd.add_subparsers(dest="browse_command", required=True)

    browse_open = browse_sub.add_parser("open", help="start a persona browser and keep it running")
    browse_open.add_argument("--persona",
                             help="stored persona to open (default: --fresh draws one)")
    browse_open.add_argument("--fresh", action="store_true",
                             help="draw, score and store a new persona in one step")
    browse_open.add_argument("--browser", default=None,
                             help="with --fresh: browser family (default chrome)")
    browse_open.add_argument("--platform", default=None,
                             help="with --fresh: platform (default mac)")
    _session_flag(browse_open)
    browse_open.add_argument("--url", default="about:blank")
    browse_open.add_argument("--headless", action="store_true",
                             help="hide the window; visible is the default because headless is a signal")
    browse_open.add_argument("--chrome", default=None)
    browse_open.add_argument("--proxy", default=None,
                             help="override the persona route: scheme://host:port")
    browse_open.add_argument("--no-route", action="store_true",
                             help="with --fresh: do not claim a route from the pool")
    browse_open.add_argument("--check-route", dest="check_route", action="store_true",
                             default=True, help="verify the exit IP after opening (default)")
    browse_open.add_argument("--no-check-route", dest="check_route", action="store_false")
    browse_open.add_argument("--timeout", type=float, default=30.0)
    browse_open.set_defaults(handler=cmd_browse)

    browse_state = browse_sub.add_parser(
        "state", help="list running sessions; exits 1 when a keeper is failing")
    browse_state.set_defaults(handler=cmd_browse)

    browse_endings = browse_sub.add_parser(
        "endings", help="the endings this session recorded, newest last")
    _session_flag(browse_endings)
    browse_endings.set_defaults(handler=cmd_browse)

    browse_restart = browse_sub.add_parser(
        "restart", help="replace a session's keeper without closing the browser")
    _session_flag(browse_restart)
    browse_restart.set_defaults(handler=cmd_browse)

    browse_watch = browse_sub.add_parser(
        "watch", help="block until the session's keeper holds a clean reading")
    _session_flag(browse_watch)
    browse_watch.add_argument("--timeout", type=float, default=60.0,
                              help="give up after this many seconds (default 60)")
    browse_watch.set_defaults(handler=cmd_browse)

    browse_supervise = browse_sub.add_parser(
        "supervise", help="restart keepers that die or stay wedged; browsers are untouched")
    browse_supervise.add_argument("--session", action="append", default=None,
                                  help="watch this session (repeatable); default: every running session")
    browse_supervise.add_argument("--interval", type=float, default=2.0,
                                  help="seconds between checks (default 2)")
    browse_supervise.add_argument("--grace", type=float, default=3.0,
                                  help="seconds a wedged keeper may try to recover before it is replaced")
    browse_supervise.add_argument("--wait", action="store_true",
                                  help="keep running when no session exists yet (for autostart)")
    browse_supervise.add_argument("--for", dest="duration", type=float, default=0.0,
                                  help="stop after this many seconds (default: run until no session is left)")
    browse_supervise.set_defaults(handler=cmd_browse)

    browse_go = browse_sub.add_parser("go", help="navigate the session")
    browse_go.add_argument("url")
    _session_flag(browse_go)
    browse_go.add_argument("--timeout", type=float, default=30.0)
    browse_go.add_argument("--evade", action="store_true",
                           help="on a 403/429, move to another exit and retry once")
    browse_go.set_defaults(handler=cmd_browse)

    browse_snapshot = browse_sub.add_parser("snapshot", help="the text, elements and refs on screen")
    _session_flag(browse_snapshot)
    browse_snapshot.add_argument("--html", action="store_true", help="include the page HTML")
    browse_snapshot.set_defaults(handler=cmd_browse)

    browse_read = browse_sub.add_parser("read", help="the visible text only")
    _session_flag(browse_read)
    browse_read.set_defaults(handler=cmd_browse)

    browse_click = browse_sub.add_parser("click", help="click an element ref or selector")
    browse_click.add_argument("ref", help="snapshot ref (e3) or a CSS selector")
    _session_flag(browse_click)
    browse_click.add_argument("--wait", type=float, default=0.0)
    browse_click.set_defaults(handler=cmd_browse)

    browse_type = browse_sub.add_parser("type", help="focus a field and type into it")
    browse_type.add_argument("ref")
    browse_type.add_argument("text")
    _session_flag(browse_type)
    browse_type.add_argument("--submit", action="store_true", help="press Enter afterwards")
    browse_type.set_defaults(handler=cmd_browse)

    browse_find = browse_sub.add_parser("find", help="elements whose label, value or href matches")
    browse_find.add_argument("query")
    browse_find.add_argument("--limit", type=int, default=10)
    _session_flag(browse_find)
    browse_find.set_defaults(handler=cmd_browse)

    browse_select = browse_sub.add_parser("select", help="choose an option in a <select>")
    browse_select.add_argument("ref", help="snapshot ref (e3) or a CSS selector")
    browse_select.add_argument("value", help="the option's value or its visible label")
    _session_flag(browse_select)
    browse_select.set_defaults(handler=cmd_browse)

    browse_back = browse_sub.add_parser("back", help="one page back in the tab's history")
    _session_flag(browse_back)
    browse_back.add_argument("--steps", type=int, default=1)
    browse_back.set_defaults(handler=cmd_browse)

    browse_key = browse_sub.add_parser("key", help="press one key")
    browse_key.add_argument("key")
    _session_flag(browse_key)
    browse_key.set_defaults(handler=cmd_browse)

    browse_scroll = browse_sub.add_parser("scroll", help="scroll the page by a pixel delta")
    browse_scroll.add_argument("delta", type=int)
    _session_flag(browse_scroll)
    browse_scroll.set_defaults(handler=cmd_browse)

    browse_eval = browse_sub.add_parser("eval", help="evaluate one expression in the page")
    browse_eval.add_argument("expression")
    _session_flag(browse_eval)
    browse_eval.set_defaults(handler=cmd_browse)

    browse_shot = browse_sub.add_parser("shot", help="write a screenshot")
    browse_shot.add_argument("path")
    _session_flag(browse_shot)
    browse_shot.set_defaults(handler=cmd_browse)

    browse_wait = browse_sub.add_parser("wait", help="wait for a challenge to clear or an element to appear")
    _session_flag(browse_wait)
    browse_wait.add_argument("--until", choices=("free", "selector"), default="free")
    browse_wait.add_argument("--selector", default=None)
    browse_wait.add_argument("--timeout", type=float, default=30.0)
    browse_wait.set_defaults(handler=cmd_browse)

    browse_close = browse_sub.add_parser("close", help="stop the session")
    _session_flag(browse_close)
    browse_close.add_argument("--purge", action="store_true", help="delete the profile too")
    browse_close.add_argument("--timeout", type=float, default=5.0,
                              help="seconds to wait for the browser to close before signalling it")
    browse_close.set_defaults(handler=cmd_browse)

    browse_wipe = browse_sub.add_parser(
        "wipe", help="drop cookies, storage and cache of the open page's sites")
    _session_flag(browse_wipe)
    browse_wipe.add_argument("--origin", action="append",
                             help="origin to clear as well (repeatable); default: every loaded origin")
    browse_wipe.set_defaults(handler=cmd_browse)

    browse_solve = browse_sub.add_parser("solve", help="clear a captcha on the current page")
    _session_flag(browse_solve)
    browse_solve.add_argument("--timeout", type=float, default=20.0,
                              help="seconds to watch for a click to take (default 20)")
    browse_solve.add_argument("--service", dest="provider",
                              choices=("2captcha", "capsolver", "anticaptcha"),
                              help="solving service for image grids (default: $FPS_CAPTCHA_PROVIDER or 2captcha)")
    browse_solve.add_argument("--key", help="service API key (default: $FPS_CAPTCHA_KEY)")
    browse_solve.add_argument("--no-service", action="store_true",
                              help="only click or hold; never call a service")
    browse_solve.add_argument("--service-timeout", type=float, default=120.0,
                              help="seconds to wait on the service (default 120)")
    browse_solve.set_defaults(handler=cmd_browse)

    browse_swap = browse_sub.add_parser(
        "swap", help="different persona, fresh profile, same page")
    _session_flag(browse_swap)
    browse_swap.add_argument("--persona", help="persona to move to (default: an unused one, least used first)")
    browse_swap.add_argument("--exclude", action="append",
                             help="persona name another session is about to use (repeatable)")
    browse_swap.add_argument("--keep-profile", action="store_true",
                             help="keep the old profile instead of deleting it")
    browse_swap.add_argument("--blank", action="store_true",
                             help="open about:blank instead of the page that was up")
    browse_swap.add_argument("--headless", dest="headless", action="store_true", default=None,
                             help="run the new browser headless")
    browse_swap.add_argument("--visible", dest="headless", action="store_false",
                             help="run the new browser with its window")
    browse_swap.add_argument("--chrome", help="Chrome binary to use for the new browser")
    browse_swap.add_argument("--proxy", help="proxy for the new browser (overrides the route pool)")
    browse_swap.add_argument("--keep-route", action="store_true",
                             help="keep the old exit IP (default: claim a new route from the pool)")
    browse_swap.add_argument("--reroute", action="store_true",
                             help="also replace a route the incoming persona carries")
    browse_swap.add_argument("--timeout", type=float, default=30.0,
                             help="seconds to wait for the old browser to close and the new one to start")
    browse_swap.set_defaults(handler=cmd_browse)

    browse_stream = browse_sub.add_parser(
        "stream", help="list the page's media streams; --play opens the first in a player")
    _session_flag(browse_stream)
    browse_stream.add_argument("--seconds", type=float, default=20.0,
                               help="seconds to watch the page's network requests (default 20)")
    browse_stream.add_argument("--play", action="store_true",
                               help="start the first stream in mpv/ffplay/vlc through the session route")
    browse_stream.add_argument("--player", help="player binary (default: mpv, ffplay or vlc found)")
    browse_stream.set_defaults(handler=cmd_browse)

    browse_evade = browse_sub.add_parser(
        "evade", help="move the same session to another exit and retry the page")
    _session_flag(browse_evade)
    browse_evade.add_argument("--force", action="store_true",
                              help="move even when the page is not a 403/429 or a challenge")
    browse_evade.add_argument("--chrome", help="Chrome binary to use for the retry")
    browse_evade.add_argument("--timeout", type=float, default=30.0,
                              help="seconds to wait for the close and the new browser (default 30)")
    browse_evade.set_defaults(handler=cmd_browse)

    autostart_cmd = sub.add_parser(
        "autostart", help="start the supervisor at login (launchd / systemd user unit)")
    autostart_sub = autostart_cmd.add_subparsers(dest="autostart_command", required=True)
    for action, text in (("install", "write and load the login job"),
                         ("remove", "unload and delete the login job"),
                         ("status", "report whether the job is installed and running")):
        job = autostart_sub.add_parser(action, help=text)
        job.set_defaults(handler=cmd_autostart, autostart_command=action)

    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    parser.add_argument("--version", action="version",
                        version="fps %s" % package_version())
    args = parser.parse_args(argv)
    handler = getattr(args, "handler", None)
    if handler is None:
        parser.print_help()
        return 2
    try:
        return handler(args) or 0
    finally:
        store.close()


if __name__ == "__main__":
    sys.exit(main())
