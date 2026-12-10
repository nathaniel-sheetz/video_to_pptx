#!/usr/bin/env python3
"""export_images.py — put every selected screenshot of a session in one folder.

Writes `jira-images/<session>/` under the working folder (beside `projects/`),
one JPEG per selected screenshot on every accepted or edited issue, with the
reviewer's crop and pen marks applied:

    MTX-231_01_inbox-shows-transaction-failed.jpg
    VID-002_01_submit-shows-please-select-receive-role.jpg   (no ticket yet)

The prefix is the Jira key once the ticket exists, otherwise the issue label.
The number is the screenshot's position on that issue (evidence order), so it
matches "Screenshot 01" in the ticket description.

Re-running is safe: files this script wrote earlier (listed in manifest.json)
are replaced, so names follow newly created ticket keys. Nothing else in the
folder is touched.

    python export_images.py --project modern-1 [--out DIR] [--json]
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sys
from pathlib import Path

import config
import issues_store as st

OUT_ROOT = "jira-images"
MANIFEST = "manifest.json"
SLUG_MAX = 50


def slug(text, limit=SLUG_MAX):
    s = re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")
    if len(s) > limit:
        s = s[:limit].rsplit("-", 1)[0] or s[:limit]
    return s or "screenshot"


def screenshot_number(issue, anchor_id):
    """1-based position of anchor_id among the issue's selected screenshots."""
    n = 0
    for a in issue.get("anchors", []):
        if a.get("frame_status") == "selected" and a.get("selected_frame"):
            n += 1
            if a["id"] == anchor_id:
                return n
    return None


def plan(doc):
    """Return [{issue_id, key, label, number, caption, src, crop, name}] for kept issues."""
    rows = []
    for iss in st.active_issues(doc):
        prefix = (iss.get("jira") or {}).get("key") or iss.get("label") or iss["id"]
        for a in iss.get("anchors", []):
            frame = a.get("selected_frame")
            if a.get("frame_status") != "selected" or not frame or not frame.get("path"):
                continue
            n = screenshot_number(iss, a["id"])
            caption = frame.get("caption") or a.get("caption") or ""
            rows.append({
                "issue_id": iss["id"],
                "jira_key": (iss.get("jira") or {}).get("key"),
                "label": iss.get("label", ""),
                "anchor_id": a["id"],
                "number": n,
                "caption": caption,
                "ts_seconds": a.get("ts_seconds"),
                "src": frame["path"],
                "crop": frame.get("crop"),
                "name": f"{prefix}_{n:02d}_{slug(caption)}.jpg",
            })
    return rows


def write_image(src, dest, crop):
    """Copy src to dest, applying a pixel crop {left,top,right,bottom} if given."""
    if not crop:
        shutil.copy2(src, dest)
        return
    from PIL import Image
    with Image.open(src) as img:
        img = img.convert("RGB")
        img.crop((crop["left"], crop["top"], crop["right"], crop["bottom"])).save(
            dest, "JPEG", quality=92)


def export(doc, out_dir, *, writer=write_image):
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = out_dir / MANIFEST
    previous = []
    if manifest_path.is_file():
        try:
            previous = [r["name"] for r in json.loads(manifest_path.read_text("utf-8"))["images"]]
        except (ValueError, KeyError, TypeError):
            previous = []
    rows = plan(doc)
    missing = [r for r in rows if not os.path.isfile(r["src"])]
    rows = [r for r in rows if os.path.isfile(r["src"])]
    for name in previous:                       # only files this script wrote
        p = out_dir / name
        if p.is_file() and name not in {r["name"] for r in rows}:
            p.unlink()
    for r in rows:
        writer(r["src"], out_dir / r["name"], r["crop"])
    manifest = {"session": doc.get("session", {}).get("id") or "",
                "images": [{k: r[k] for k in ("name", "jira_key", "label", "issue_id",
                                              "anchor_id", "number", "caption",
                                              "ts_seconds", "src")} for r in rows]}
    manifest_path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", "utf-8")
    return {"folder": str(out_dir.resolve()), "written": len(rows),
            "missing": [r["src"] for r in missing],
            "images": [r["name"] for r in rows]}


def main(argv=None):
    p = argparse.ArgumentParser(description="Collect a session's selected screenshots into one folder.")
    p.add_argument("--project", required=True)
    p.add_argument("--out", help=f"default: {OUT_ROOT}/<project>/ in the working folder")
    p.add_argument("--json", action="store_true")
    args = p.parse_args(argv)

    cfg, _ = config.load_config(project=args.project)
    issues_path = config.resolve_issues_path(None, cfg)
    if not os.path.isfile(issues_path):
        sys.exit(f"issues.json not found: {issues_path}")
    doc = st.load(issues_path)
    out = Path(args.out) if args.out else Path(OUT_ROOT) / args.project
    try:
        result = export(doc, out)
    except OSError as e:
        sys.exit(f"Export failed: {e}")
    if args.json:
        print(json.dumps(result, indent=2))
    else:
        print(f"{result['written']} screenshots in {result['folder']}")
        for name in result["images"]:
            print(f"  {name}")
        for src in result["missing"]:
            print(f"  MISSING source frame: {src}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
