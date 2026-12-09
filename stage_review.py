#!/usr/bin/env python3
"""stage_review.py — build the hosted review page for a session.

Writes projects/<p>/review_site/:

    index.html            the review app with this session's issues embedded
    frames/<iss>/<anc>/+NNs.jpg   downscaled candidate frames (max 960 px)

Claude publishes index.html as a claude.ai artifact (review skill). The frames
never pass through Claude: the reviewer loads the frames/ folder from inside the
page ("Load screenshots"), which uploads them to the artifact's asset store.
Decisions are saved in the artifact's database and brought back to issues.json
by apply_review.py.

    python stage_review.py --project p
    python stage_review.py --project p --json     # machine-readable summary
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

import config
import issues_store as st
from build_review import visible_issues

HERE = Path(__file__).resolve().parent
TEMPLATE = HERE / "review_app" / "index.html"
DATA_TOKEN = "__REVIEW_DATA__"
MAX_SIDE = 960
QUALITY = 72
SITE_DIR = "review_site"

ISSUE_FIELDS = ("id", "label", "status", "reject_reason", "title", "severity",
                "categories", "affected_area", "affected_roles", "observed",
                "expected", "notes")


def frame_key(path):
    """'projects/p/frames/iss_x/anc_1/+05s.jpg' -> 'anc_1/+05s.jpg' (relative to
    the issue). The page matches uploaded files on <iss>/<key>."""
    parts = Path(path).as_posix().split("/")
    return "/".join(parts[-2:])


def page_issue(iss):
    out = {k: iss.get(k) for k in ISSUE_FIELDS if k in iss}
    out["anchors"] = []
    for a in iss.get("anchors", []):
        sel = a.get("selected_frame") or None
        cands = [{"offset": c.get("offset"), "key": frame_key(c["path"])}
                 for c in a.get("candidate_frames", []) if c.get("path")]
        out["anchors"].append({
            "id": a["id"],
            "caption": a.get("caption", ""),
            "quote": a.get("quote", ""),
            "ts_seconds": a.get("ts_seconds", 0),
            "frame_status": a.get("frame_status", "pending"),
            # Prior local selection, if any: the page shows it as already chosen.
            "selected": None if not sel else {
                "offset": sel.get("offset"),
                "key": frame_key(sel["path"]) if sel.get("path") else None,
                "local_only": not any(c["key"] == frame_key(sel.get("path") or "")
                                      for c in cands) or bool(sel.get("crop")),
            },
            "candidates": cands,
        })
    return out


def fingerprint(issues):
    data = json.dumps(issues, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(data).hexdigest()[:16]


def build_data(doc, project):
    issues = [page_issue(i) for i in visible_issues(doc)]
    session = doc.get("session", {})
    return {
        "format_version": 1,
        "project": project,
        "session_id": session.get("id") or project,
        "staged_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "fingerprint": fingerprint(issues),
        "frames_folder": f"projects/{project}/{SITE_DIR}/frames",
        "reasons": sorted(st.REJECT_REASONS),
        "severities": list(st.SEVERITIES),
        "categories": sorted(st.CATEGORIES),
        "issues": issues,
    }


def embed(template_html, data):
    """Inject data as JSON inside <script type=application/json>. Every '<' is
    escaped so transcript text can never close the script element."""
    blob = json.dumps(data, ensure_ascii=False).replace("<", "\\u003c")
    if DATA_TOKEN not in template_html:
        raise ValueError(f"template has no {DATA_TOKEN} placeholder")
    return template_html.replace(DATA_TOKEN, blob)


def downscale(src, dest, *, max_side=MAX_SIDE, quality=QUALITY):
    """Write a reduced JPEG copy. Skips work when dest is newer than src."""
    if dest.exists() and dest.stat().st_mtime >= src.stat().st_mtime:
        return False
    from PIL import Image
    dest.parent.mkdir(parents=True, exist_ok=True)
    with Image.open(src) as img:
        img = img.convert("RGB")
        img.thumbnail((max_side, max_side))
        img.save(dest, "JPEG", quality=quality, optimize=True)
    return True


def stage(project, *, doc=None, issues_path=None, template=TEMPLATE, scaler=downscale):
    if doc is None:
        cfg, _ = config.load_config(project=project)
        issues_path = config.resolve_issues_path(None, cfg)
        if not os.path.isfile(issues_path):
            raise FileNotFoundError(f"issues.json not found: {issues_path}")
        doc = st.load(issues_path)
    st.validate_or_raise(doc)

    site = Path("projects") / project / SITE_DIR
    frames_out = site / "frames"
    data = build_data(doc, project)

    written = skipped = missing = 0
    total_bytes = 0
    for iss in visible_issues(doc):     # rejected too: a reviewer may change their mind
        for a in iss.get("anchors", []):
            for c in a.get("candidate_frames", []):
                src = Path(c["path"])
                dest = frames_out / iss["id"] / frame_key(c["path"])
                if not src.is_file():
                    missing += 1
                    continue
                if scaler(src, dest):
                    written += 1
                else:
                    skipped += 1
                if dest.exists():
                    total_bytes += dest.stat().st_size

    site.mkdir(parents=True, exist_ok=True)
    html = embed(Path(template).read_text(encoding="utf-8"), data)
    index = site / "index.html"
    index.write_text(html, encoding="utf-8", newline="\n")

    return {
        "project": project,
        "index_html": str(index.resolve()),
        "frames_dir": str(frames_out.resolve()),
        "fingerprint": data["fingerprint"],
        "issues": len(data["issues"]),
        "frames_written": written,
        "frames_reused": skipped,
        "frames_missing": missing,
        "frames_mb": round(total_bytes / 1_048_576, 1),
        "index_kb": round(index.stat().st_size / 1024, 1),
    }


def record_publish(project, slug, url=None, *, fingerprint_value=None):
    """Write projects/<p>/review_artifact.json after Claude publishes the page.
    Keeps earlier fields (e.g. synced_at) so a republish doesn't lose them."""
    path = Path("projects") / project / "review_artifact.json"
    rec = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    now = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    rec.update({"slug": slug, "published_at": now})
    if url:
        rec["url"] = url
    if fingerprint_value:
        rec["fingerprint"] = fingerprint_value
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(rec, indent=2) + "\n", encoding="utf-8")
    return rec


def _staged_fingerprint(project):
    index = Path("projects") / project / SITE_DIR / "index.html"
    if not index.is_file():
        return None
    html = index.read_text(encoding="utf-8")
    try:
        blob = html.split('id="review-data">', 1)[1].split("</script>", 1)[0]
        return json.loads(blob).get("fingerprint")
    except (IndexError, ValueError):
        return None


def main(argv=None):
    p = argparse.ArgumentParser(description="Stage the hosted review page.")
    p.add_argument("--project", required=True)
    p.add_argument("--json", action="store_true")
    p.add_argument("--record-slug", help="record the published artifact (no staging)")
    p.add_argument("--record-url", help="its claude.ai URL, with --record-slug")
    args = p.parse_args(argv)
    if args.record_slug:
        rec = record_publish(args.project, args.record_slug, args.record_url,
                             fingerprint_value=_staged_fingerprint(args.project))
        print(json.dumps(rec, indent=2) if args.json else
              f"Recorded review page {rec['slug']} for {args.project}")
        return 0
    try:
        summary = stage(args.project)
    except (FileNotFoundError, ValueError) as e:
        sys.exit(str(e))
    if args.json:
        print(json.dumps(summary, indent=2))
    else:
        print(f"Staged {summary['issues']} issues -> {summary['index_html']} "
              f"({summary['index_kb']} KB)")
        print(f"Frames: {summary['frames_dir']}  ({summary['frames_mb']} MB; "
              f"{summary['frames_written']} new, {summary['frames_reused']} reused, "
              f"{summary['frames_missing']} missing)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
