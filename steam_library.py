"""Steam Library Bridge — local, read-only, dependency-free."""
import argparse
import json
import os
import re
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

VERSION = "0.1.0"
TOKEN = re.compile(r'\s+|//[^\r\n]*|"(?:\\.|[^"\\])*"|[{}]|[^\s{}"]+')
MAX_BYTES = 32 * 1024 * 1024

def vdf(text):
    tokens = []
    for m in TOKEN.finditer(text.lstrip("\ufeff")):
        t = m.group()
        if t.isspace() or t.startswith("//"):
            continue
        if t.startswith('"'):
            t = re.sub(r'\\(["\\])', r'\1', t[1:-1])
        tokens.append(t)
    def obj(i, nested=False):
        out = {}
        while i < len(tokens):
            k = tokens[i]
            i += 1
            if k == "}" and nested:
                return out, i
            if k in ("{", "}") or i >= len(tokens):
                raise ValueError("Invalid KeyValues structure")
            t = tokens[i]
            i += 1
            if t == "{":
                t, i = obj(i, True)
            elif t == "}":
                raise ValueError("Unexpected closing brace")
            out[k.casefold()] = t
        if nested:
            raise ValueError("Unclosed KeyValues object")
        return out, i
    return obj(0)[0]

def read_vdf(path):
    with path.open("rb") as f:
        data = f.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise ValueError("KeyValues input exceeds size limit")
    return vdf(data.decode("utf-8-sig", errors="replace"))

def branch(o, *keys):
    for key in keys:
        if not isinstance(o, dict):
            return {}
        o = o.get(key, {})
    return o if isinstance(o, dict) else {}

def number(value):
    try:
        n = int(value)
        return n if n >= 0 else None
    except (TypeError, ValueError):
        return None

def date(value):
    n = number(value)
    if not n:
        return None
    try:
        return datetime.fromtimestamp(n, timezone.utc).isoformat()
    except (ValueError, OverflowError, OSError):
        return None

def flag(value):
    return str(value).casefold() in ("1", "true", "yes")

def steam_root():
    if os.name == "nt":
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as k:
                return Path(winreg.QueryValueEx(k, "SteamPath")[0])
        except OSError:
            pass
    return Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "Steam"

def collect(root, account=None, include_flagged=False):
    root = root.resolve(strict=True)
    warnings = []
    accounts = sorted(p for p in (root / "userdata").glob("*")
                      if p.name.isdecimal() and p.is_dir()
                      and (p / "config" / "localconfig.vdf").is_file())
    if account:
        if not account.isdecimal():
            raise ValueError("Account selector must be numeric.")
        accounts = [p for p in accounts if p.name == account]
    if len(accounts) != 1:
        raise ValueError("Expected one cached account; choose its numeric userdata folder with --account.")
    account_dir = accounts[0]
    apps = branch(read_vdf(account_dir / "config" / "localconfig.vdf"),
                  "userlocalconfigstore", "software", "valve", "steam", "apps")
    games = {}
    blocked = set()
    for appid, a in apps.items():
        if not appid.isdecimal() or not isinstance(a, dict):
            continue
        if any(flag(a.get(key)) for key in ("hidden", "private", "isprivate")):
            blocked.add(appid)
        if not any(key in a for key in ("playtime", "lastplayed", "playtime2weeks", "name")):
            continue
        games[appid] = {
            "appid": appid, "name": a.get("name") if isinstance(a.get("name"), str) else None,
            "minutes": number(a.get("playtime")), "last_played_utc": date(a.get("lastplayed")),
            "installed_manifest": False, "source": "localconfig"
        }
    # Optional Steam library flags, when exposed in legacy sharedconfig.
    shared = account_dir / "7" / "remote" / "sharedconfig.vdf"
    if shared.is_file():
        try:
            s = branch(read_vdf(shared), "userroamingconfigstore", "software", "valve", "steam", "apps")
            for appid, a in s.items():
                if isinstance(a, dict) and any(flag(a.get(k)) for k in ("hidden", "private", "isprivate")):
                    blocked.add(appid)
        except (OSError, ValueError):
            warnings.append("Some legacy privacy flags could not be read.")
    libraries = {root}
    try:
        folders = branch(read_vdf(root / "steamapps" / "libraryfolders.vdf"), "libraryfolders")
        for key, val in folders.items():
            if not key.isdecimal():
                continue
            path = val.get("path") if isinstance(val, dict) else val
            if isinstance(path, str) and Path(path).is_absolute():
                libraries.add(Path(path))
    except (OSError, ValueError):
        warnings.append("Additional library folders could not be read.")
    for folder in sorted(libraries, key=str):
        try:
            if not (folder / "steamapps").is_dir():
                warnings.append("A configured Steam library is unavailable.")
                continue
            for manifest in (folder / "steamapps").glob("appmanifest_*.acf"):
                try:
                    a = branch(read_vdf(manifest), "appstate")
                    appid = a.get("appid")
                    if not isinstance(appid, str) or not appid.isdecimal() or manifest.name != f"appmanifest_{appid}.acf":
                        continue
                    # Installed manifests are machine-wide, not ownership proof.
                    g = games.setdefault(appid, {"appid": appid, "name": None,
                        "minutes": None, "last_played_utc": None, "installed_manifest": False,
                        "source": "machine_manifest_only"})
                    if isinstance(a.get("name"), str):
                        g["name"] = a["name"]
                    g["installed_manifest"] = True
                except (OSError, ValueError):
                    warnings.append("An installed app manifest could not be read.")
        except OSError:
            warnings.append("A configured Steam library could not be scanned.")
    if not include_flagged:
        for appid in blocked:
            games.pop(appid, None)
    rows = sorted(games.values(), key=lambda g: (-(g["minutes"] if g["minutes"] is not None else -1), int(g["appid"])))
    return rows, sorted(set(warnings))

def self_test():
    with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as td:
        root = Path(td)
        config = root / "userdata" / "123" / "config"
        config.mkdir(parents=True)
        (config / "localconfig.vdf").write_text(
            '"UserLocalConfigStore" {"Software" {"Valve" {"Steam" {"apps" {'
            '"10" {"Playtime" "120" "LastPlayed" "1700000000"} '
            '"11" {"Playtime" "99" "hidden" "1"} '
            '"12" {"Playtime" "0"} }}}}}', encoding="utf-8")
        (root / "steamapps").mkdir()
        (root / "steamapps" / "libraryfolders.vdf").write_text('"libraryfolders" {}', encoding="utf-8")
        for appid, name in [(10, "Fixture Game"), (11, "Hidden Fixture"), (13, "Machine-only")]:
            (root / "steamapps" / f"appmanifest_{appid}.acf").write_text(
                f'"AppState" {{"appid" "{appid}" "name" "{name}"}}', encoding="utf-8")
        rows, warnings = collect(root)
        assert not warnings
        assert [r["appid"] for r in rows] == ["10", "12", "13"]
        assert rows[0]["minutes"] == 120 and rows[0]["name"] == "Fixture Game"
        assert rows[1]["minutes"] == 0 and rows[1]["name"] is None
        assert rows[2]["source"] == "machine_manifest_only" and rows[2]["minutes"] is None
        assert len(collect(root, include_flagged=True)[0]) == 4
        assert vdf(r'"a" {"path" "C:\\Steam" "name" "A \"B\""}')["a"]["name"] == 'A "B"'
        assert date("0") is None
    print("PASS: parser, cache, manifest merge, hidden filtering, null/zero, date, fixture isolation")

def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--steam-root", type=Path)
    p.add_argument("--account", help="Numeric userdata folder, only if multiple accounts exist.")
    p.add_argument("--self-test", action="store_true")
    p.add_argument("--share", action="store_true", help="Print selected game metadata; output may be logged by the calling tool.")
    p.add_argument("--include-flagged", action="store_true", help="Include games flagged hidden/private in available cache.")
    p.add_argument("--offset", type=int, default=0)
    p.add_argument("--limit", type=int, default=25)
    p.add_argument("--search", default="")
    args = p.parse_args()
    if args.self_test:
        self_test()
        return
    if args.offset < 0 or not 1 <= args.limit <= 200:
        p.error("offset must be nonnegative and limit must be 1-200")
    if args.include_flagged and not args.share:
        p.error("--include-flagged requires --share")
    try:
        rows, warnings = collect(args.steam_root or steam_root(), args.account, args.include_flagged)
        if args.search:
            query = args.search.casefold()
            rows = [g for g in rows if query in g["appid"] or query in (g["name"] or "").casefold()]
        result = {"version": VERSION, "coverage": "partial_local_cache_not_owned_library",
                  "privacy": "known hidden/private flags excluded by default; Steam private status is not fully available locally",
                  "matched_records": len(rows), "known_names": sum(bool(g["name"]) for g in rows),
                  "known_playtime": sum(g["minutes"] is not None for g in rows),
                  "machine_manifests": sum(g["installed_manifest"] for g in rows),
                  "warnings": warnings}
        if args.share:
            result["offset"] = args.offset
            result["games"] = rows[args.offset:args.offset + args.limit]
        print(json.dumps(result, ensure_ascii=True, separators=(",", ":")))
    except (OSError, ValueError) as exc:
        # Avoid emitting usernames, paths, account IDs or unrelated config contents.
        print(json.dumps({"error": str(exc) if isinstance(exc, ValueError) else "Steam cache inaccessible"}))
        sys.exit(1)

if __name__ == "__main__":
    main()
