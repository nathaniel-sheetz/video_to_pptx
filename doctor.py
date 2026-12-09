#!/usr/bin/env python3
"""doctor.py — preflight check for the video-to-jira toolchain.

Checks what the local scripts need, prints one line per check with the fix for
anything missing, and exits non-zero if a required check fails:

    python doctor.py                 # human-readable
    python doctor.py --json          # machine-readable (used by the start skill)
    python doctor.py --project p     # also honours that project's ffmpeg_path

Connector checks (Atlassian, artifacts, pm-skills) cannot run from Python; the
start skill performs those itself.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile

import config

MIN_PYTHON = (3, 10)


def check_python():
    ok = sys.version_info[:2] >= MIN_PYTHON
    ver = ".".join(map(str, sys.version_info[:3]))
    return {
        "name": "python", "required": True, "ok": ok,
        "detail": f"{ver} at {sys.executable}",
        "fix": None if ok else
        f"Install Python {MIN_PYTHON[0]}.{MIN_PYTHON[1]}+ from https://www.python.org/downloads/",
    }


def check_pillow():
    try:
        import PIL                                   # noqa: F401
        return {"name": "pillow", "required": True, "ok": True,
                "detail": f"Pillow {PIL.__version__}", "fix": None}
    except ImportError:
        return {"name": "pillow", "required": True, "ok": False,
                "detail": "not installed",
                "fix": f'"{sys.executable}" -m pip install Pillow'}


def _ffmpeg_fix():
    if sys.platform == "win32":
        return "winget install Gyan.FFmpeg  (or choco install ffmpeg), then reopen the terminal"
    if sys.platform == "darwin":
        return "brew install ffmpeg"
    return "sudo apt install ffmpeg  (or your distro's package manager)"


def check_ffmpeg(cfg=None, *, which=shutil.which, run=subprocess.run):
    configured = (cfg or {}).get("ffmpeg_path") or "ffmpeg"
    exe = configured if os.path.isfile(configured) else which(configured)
    if not exe:
        return {"name": "ffmpeg", "required": True, "ok": False,
                "detail": f"'{configured}' not found on PATH", "fix": _ffmpeg_fix()}
    try:
        out = run([exe, "-version"], capture_output=True, text=True, timeout=15)
        first = (out.stdout or "").splitlines()[0] if out.stdout else "ffmpeg"
        return {"name": "ffmpeg", "required": True, "ok": out.returncode == 0,
                "detail": first[:80], "fix": None if out.returncode == 0 else _ffmpeg_fix()}
    except (OSError, subprocess.SubprocessError) as e:
        return {"name": "ffmpeg", "required": True, "ok": False,
                "detail": str(e), "fix": _ffmpeg_fix()}


def check_workspace(root="."):
    root = os.path.abspath(root)
    try:
        os.makedirs(os.path.join(root, "projects"), exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=os.path.join(root, "projects")):
            pass
        return {"name": "workspace", "required": True, "ok": True,
                "detail": f"{root} (projects/ writable)", "fix": None}
    except OSError as e:
        return {"name": "workspace", "required": True, "ok": False,
                "detail": f"{root}: {e}",
                "fix": "Open Claude Code in a folder you can write to (e.g. ~/usability-sessions)"}


def run_checks(cfg=None):
    return [check_python(), check_pillow(), check_ffmpeg(cfg), check_workspace()]


def main(argv=None):
    p = argparse.ArgumentParser(description="Preflight check for video-to-jira.")
    p.add_argument("--project", help="also use projects/<name>/config.json (ffmpeg_path)")
    p.add_argument("--json", action="store_true", help="print JSON")
    args = p.parse_args(argv)

    cfg, _ = config.load_config(project=args.project) if args.project else ({}, None)
    checks = run_checks(cfg)
    ok = all(c["ok"] for c in checks if c["required"])

    if args.json:
        print(json.dumps({"ok": ok, "checks": checks}, indent=2))
    else:
        for c in checks:
            mark = "OK  " if c["ok"] else "FAIL"
            print(f"[{mark}] {c['name']:<10} {c['detail']}")
            if not c["ok"] and c["fix"]:
                print(f"         fix: {c['fix']}")
        print("Ready." if ok else "Fix the items above, then re-run.")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
