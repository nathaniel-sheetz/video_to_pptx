#!/usr/bin/env python3
"""apply_review.py — bring hosted-review decisions back into issues.json.

The hosted review page (stage_review.py + review_app/index.html) saves one
document per issue in the artifact database, `decisions/<iss_id>`:

    {status, reject_reason, fields?{title, severity, ...},
     anchors: {anc_N: {frame_status, offset, crop?{l,t,r,b}, strokes?[[[x,y],...]], sw?}},
     updated_at, fingerprint}

`crop` is normalised (0..1) to the frame; `strokes` are normalised to the crop
(or the whole frame), `sw` is pen width as a fraction of the crop width. The
page worked on downscaled copies, so crops and marks are re-rendered here from
the full-resolution frames with Pillow.

Claude saves the db_list output for the `decisions` collection to a file and
runs:

    python apply_review.py --project p decisions.json

Accepted input: a JSON object {iss_id: decision}, {"decisions": {...}}, a JSON
list of {"id", "data"} records, or JSONL with one {"id", "data"} per line (the
db_list line format). Unknown issue ids abort the run before anything is written.
Re-running with the same decisions is a no-op apart from timestamps.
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
from build_review import (accept_issue, edit_issue, pick_frame, reject_issue,
                          session_progress, skip_anchor)

REVIEW_ARTIFACT = "review_artifact.json"
PEN_RGB = (239, 68, 68)               # matches the page's #ef4444


# ---------------------------------------------------------------------------
# Input parsing
# ---------------------------------------------------------------------------

def _from_records(records):
    out = {}
    for r in records:
        if not isinstance(r, dict):
            continue
        rid = r.get("id") or (r.get("path") or "").split("/")[-1]
        data = r.get("data", r if "status" in r or "anchors" in r else None)
        if rid and isinstance(data, dict):
            out[rid] = data
    return out


def parse_decisions(text):
    """Return {iss_id: decision} from any of the accepted input shapes."""
    text = text.strip()
    if not text:
        return {}
    try:
        raw = json.loads(text)
    except json.JSONDecodeError:
        records = []
        for line in text.splitlines():
            line = line.strip()
            if line.startswith("{"):
                try:
                    records.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
        return _from_records(records)
    if isinstance(raw, list):
        return _from_records(raw)
    if isinstance(raw, dict):
        if isinstance(raw.get("decisions"), (dict, list)):
            d = raw["decisions"]
            return _from_records(d) if isinstance(d, list) else dict(d)
        if isinstance(raw.get("documents"), list):
            return _from_records(raw["documents"])
        return {k: v for k, v in raw.items() if isinstance(v, dict)}
    raise ValueError("decisions file must hold a JSON object, list, or JSONL")


# ---------------------------------------------------------------------------
# Rendering crops / marks at full resolution
# ---------------------------------------------------------------------------

def crop_to_pixels(crop, size):
    """Normalised {l,t,r,b} -> issues.json pixel crop {left,top,right,bottom}."""
    w, h = size
    left, top = round(crop["l"] * w), round(crop["t"] * h)
    right, bottom = round(crop["r"] * w), round(crop["b"] * h)
    left, top = max(0, min(left, w - 1)), max(0, min(top, h - 1))
    right, bottom = max(left + 1, min(right, w)), max(top + 1, min(bottom, h))
    return {"left": left, "top": top, "right": right, "bottom": bottom}


def annotated_name(offset, crop, strokes, sw):
    key = json.dumps({"o": offset, "c": crop, "s": strokes, "w": sw}, sort_keys=True)
    return f"annotated-{hashlib.sha1(key.encode()).hexdigest()[:10]}.jpg"


def render_annotated(src, dest, crop, strokes, sw):
    """Crop the full-res frame and draw the reviewer's pen strokes onto it."""
    from PIL import Image, ImageDraw
    with Image.open(src) as img:
        img = img.convert("RGB")
        if crop:
            px = crop_to_pixels(crop, img.size)
            img = img.crop((px["left"], px["top"], px["right"], px["bottom"]))
        w, h = img.size
        draw = ImageDraw.Draw(img)
        width = max(2, round((sw or 0.004) * w))
        for stroke in strokes or []:
            pts = [(x * w, y * h) for x, y in stroke]
            if len(pts) < 2:
                continue
            draw.line(pts, fill=PEN_RGB, width=width, joint="curve")
            r = width / 2                       # round caps
            for x, y in (pts[0], pts[-1]):
                draw.ellipse((x - r, y - r, x + r, y + r), fill=PEN_RGB)
        dest.parent.mkdir(parents=True, exist_ok=True)
        img.save(dest, "JPEG", quality=92)


def image_size(path):
    from PIL import Image
    with Image.open(path) as img:
        return img.size


# ---------------------------------------------------------------------------
# Apply
# ---------------------------------------------------------------------------

def _candidate_path(anchor, offset):
    for c in anchor.get("candidate_frames", []):
        if c.get("offset") == offset:
            return c["path"]
    raise ValueError(f"no candidate frame at +{offset}s on {anchor['id']}")


def apply_decisions(doc, decisions, *, render=render_annotated, size_of=image_size):
    """Apply every decision to doc in place. Returns a summary dict.

    Raises ValueError before mutating anything if a decision names an issue or
    anchor that isn't in this session."""
    unknown = [k for k in decisions if st.find_issue(doc, k) is None]
    if unknown:
        raise ValueError(f"decisions name issues not in this session: {unknown}")
    for iid, d in decisions.items():
        iss = st.find_issue(doc, iid)
        known = {a["id"] for a in iss.get("anchors", [])}
        bad = [a for a in (d.get("anchors") or {}) if a not in known]
        if bad:
            raise ValueError(f"{iid}: unknown anchors {bad}")

    counts = {"accepted": 0, "edited": 0, "rejected": 0, "unchanged": 0,
              "picked": 0, "annotated": 0, "skipped": 0}
    for iid, d in decisions.items():
        iss = st.find_issue(doc, iid)
        status = d.get("status")
        fields = d.get("fields")
        if fields:
            edit_issue(doc, iid, fields)
        if status == "rejected":
            reject_issue(doc, iid, d.get("reject_reason") or None)
            counts["rejected"] += 1
        elif status in ("accepted", "edited"):
            accept_issue(doc, iid)
            counts["edited" if iss.get("status") == "edited" else "accepted"] += 1
        else:
            counts["unchanged"] += 1

        for aid, a in (d.get("anchors") or {}).items():
            anc = next(x for x in iss["anchors"] if x["id"] == aid)
            fs = a.get("frame_status")
            if fs == "skipped":
                skip_anchor(doc, iid, aid)
                counts["skipped"] += 1
            elif fs == "selected":
                offset = a.get("offset")
                src = _candidate_path(anc, offset)
                crop, strokes, sw = a.get("crop"), a.get("strokes"), a.get("sw")
                if strokes:
                    dest = Path(src).parent / annotated_name(offset, crop, strokes, sw)
                    if not dest.exists():
                        render(src, dest, crop, strokes, sw)
                    pick_frame(doc, iid, aid, offset=offset, path=dest.as_posix())
                    counts["annotated"] += 1
                elif crop:
                    pick_frame(doc, iid, aid, offset=offset,
                               crop=crop_to_pixels(crop, size_of(src)))
                    counts["picked"] += 1
                else:
                    pick_frame(doc, iid, aid, offset=offset)
                    counts["picked"] += 1
            # 'pending' (or absent): leave any earlier local pick untouched
    return counts


def update_artifact_record(project, **fields):
    path = os.path.join("projects", project, REVIEW_ARTIFACT)
    rec = {}
    if os.path.isfile(path):
        with open(path, encoding="utf-8") as f:
            rec = json.load(f)
    rec.update(fields)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(rec, f, indent=2)
        f.write("\n")
    return rec


def main(argv=None):
    p = argparse.ArgumentParser(description="Apply hosted-review decisions to issues.json.")
    p.add_argument("decisions", help="file with the decisions collection (JSON or JSONL)")
    p.add_argument("--project", required=True)
    p.add_argument("--json", action="store_true")
    args = p.parse_args(argv)

    cfg, _ = config.load_config(project=args.project)
    issues_path = config.resolve_issues_path(None, cfg)
    if not os.path.isfile(issues_path):
        sys.exit(f"issues.json not found: {issues_path}")
    with open(args.decisions, encoding="utf-8") as f:
        decisions = parse_decisions(f.read())

    doc = st.load(issues_path)
    try:
        counts = apply_decisions(doc, decisions)
        st.save(issues_path, doc)            # atomic + schema-validated
    except (ValueError, KeyError) as e:
        sys.exit(f"Not applied: {e}")

    prog = session_progress(doc)
    now = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    if os.path.isfile(os.path.join("projects", args.project, REVIEW_ARTIFACT)):
        update_artifact_record(args.project, synced_at=now, synced_decisions=len(decisions))
    result = {"decisions": len(decisions), **counts, "progress": prog}
    if args.json:
        print(json.dumps(result, indent=2))
    else:
        print(f"Applied {len(decisions)} decisions to {issues_path}: "
              f"{counts['accepted']} accepted, {counts['edited']} edited, "
              f"{counts['rejected']} rejected; {counts['picked']} frames picked, "
              f"{counts['annotated']} annotated, {counts['skipped']} skipped.")
        print(f"Progress: {prog['triaged']}/{prog['total']} triaged, "
              f"{prog['frames_done']}/{prog['frames_total']} frames"
              + (" (complete)" if prog["complete"] else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
