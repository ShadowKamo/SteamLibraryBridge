# Steam Library Bridge

A dependency-free Windows CLI for inspecting locally cached Steam game metadata. It reads the Steam cache and installed application manifests without modifying Steam, requesting an API key, or contacting a network service.

## Requirements
Python 3.10+ and a Windows Steam installation (or a compatible cache supplied with --steam-root).

## Usage
```sh
python steam_library.py --self-test
python steam_library.py
python steam_library.py --share --limit 10
python steam_library.py --share --search Half-Life
```
The default output is aggregate counts. Use --share to emit selected game records. If multiple cached users exist, select your numeric userdata directory with --account. Output can be retained by your terminal or calling application.

## Design
A bounded KeyValues parser reads localconfig.vdf, merges machine-wide app manifests, and filters known hidden/private flags. No third-party packages are needed. The self-test creates synthetic fixtures in a temporary directory; it does not read your Steam account.

## Limitations
Local cache coverage is incomplete and installed manifests do not prove ownership. Names or playtime can be missing. Hidden/private flags are not guaranteed to reflect current Steam settings. Do not publish personal output without checking it.

Status: 0.1.0 experimental release. This repository contains source and synthetic tests only, not personal inventory data. No open-source license has been selected yet.
