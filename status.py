#!/usr/bin/env python3
"""status.py — where is a session in the pipeline, and what comes next?

    python status.py --project p          # one project
    python status.py --all                # every project in ./projects
    python status.py --project p --json   # machine-readable (start skill)

Stages, in order:

    no-config          projects/<p>/config.json missing      -> init_project.py
    no-transcript      no .vtt/.txt in input/                -> add a VTT
    no-issues          issues.json missing                   -> extraction passes
    no-frames          candidate frames not extracted        -> extract_frames.py
    review-pending     review not finished (local console)   -> review
    review-published   hosted review page live, not synced   -> review sync
    review-complete    every issue triaged + frames resolved -> build-jira
    tickets-pending    drafts rendered, keys not all saved   -> build-jira (continue)
    tickets-created    every kept issue has a Jira key       -> review cleanup
    nothing-accepted   review complete but every issue rejected

The hosted review page keeps decisions in the artifact database until synced,
so `review-published` always means "sync before trusting issues.json".
"""

from __future__ import annotations

import argparse
import glob
import json
import os
import sys

import config
import issues_store as st
from build_review import KEEP_STATUSES, session_progress, visible_issues

REVIEW_ARTIFACT = "review_artifact.json"

NEXT = {
    "no-config": "Scaffold: init_project.py --project <p> --video <mp4> --vtt <vtt>",
    "no-transcript": "Add the session's .vtt (Teams/Zoom: download the transcript) to input/",
    "no-issues": "Run extraction passes 1-4 (process-session steps 1-4)",
    "no-frames": "Run extract_frames.py --project <p>",
    "review-pending": "Publish the hosted review page (review skill) or use the local console",
    "review-published": "Sync decisions from the review page (review skill, sync)",
    "review-complete": "Draft Jira tickets (build-jira)",
    "tickets-pending": "Continue build-jira: preview, confirm, create remaining tickets",
    "tickets-created": "Done. Optionally delete the review page (review skill, cleanup)",
    "nothing-accepted": "Every issue was rejected; nothing to ticket",
}


def project_dir(project):
    return os.path.join("projects", project)


def load_review_artifact(project):
    path = os.path.join(project_dir(project), REVIEW_ARTIFACT)
    if not os.path.isfile(path):
        return None
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def _has_transcript(project):
    base = project_dir(project)
    pats = ("*.vtt", "*.txt")
    for d in (os.path.join(base, "input"), base):
        if any(glob.glob(os.path.join(d, p)) for p in pats):
            return True
    return False


def _frames_missing(doc):
    """True if any issue still in play has an unresolved anchor with no candidate
    frames to pick from. Resolved anchors (picked/skipped) never count."""
    for iss in visible_issues(doc):
        if iss.get("status") == "rejected":
            continue
        for a in iss.get("anchors", []):
            if a.get("frame_status", "pending") == "pending" and not a.get("candidate_frames"):
                return True
    return False


def compute_status(project):
    out = {"project": project, "stage": None, "progress": None, "hosted": None}
    cfg, cfg_path = config.load_config(project=project)
    if not os.path.isfile(cfg_path):
        out["stage"] = "no-config"
        return _finish(out)

    issues_path = config.resolve_issues_path(None, cfg)
    if not os.path.isfile(issues_path):
        out["stage"] = "no-issues" if _has_transcript(project) else "no-transcript"
        return _finish(out)

    doc = st.load(issues_path)
    prog = session_progress(doc)
    out["progress"] = prog
    hosted = load_review_artifact(project)
    if hosted:
        out["hosted"] = {k: hosted.get(k) for k in ("slug", "url", "published_at", "synced_at")}

    if _frames_missing(doc):
        out["stage"] = "no-frames"
    elif not prog["complete"]:
        out["stage"] = "review-published" if hosted else "review-pending"
    else:
        kept = [i for i in doc["issues"] if i.get("status") in KEEP_STATUSES]
        keyed = [i for i in kept if (i.get("jira") or {}).get("key")]
        tickets = os.path.join(os.path.dirname(issues_path), "output", "jira-tickets.json")
        if not kept:
            out["stage"] = "nothing-accepted"
        elif len(keyed) == len(kept):
            out["stage"] = "tickets-created"
        elif keyed or os.path.isfile(tickets):
            out["stage"] = "tickets-pending"
        else:
            out["stage"] = "review-complete"
        out["tickets"] = {"kept": len(kept), "created": len(keyed)}
    return _finish(out)


def _finish(out):
    out["next"] = NEXT[out["stage"]].replace("<p>", out["project"])
    return out


def list_projects():
    if not os.path.isdir("projects"):
        return []
    return sorted(
        d for d in os.listdir("projects")
        if os.path.isdir(os.path.join("projects", d)) and d != "template"
        and (os.path.isdir(os.path.join("projects", d, "input"))
             or os.path.isfile(os.path.join("projects", d, "config.json")))
    )


def _line(s):
    prog = s.get("progress") or {}
    extra = ""
    if prog:
        extra = (f"  triaged {prog['triaged']}/{prog['total']}, "
                 f"frames {prog['frames_done']}/{prog['frames_total']}")
    if s.get("tickets"):
        extra += f", tickets {s['tickets']['created']}/{s['tickets']['kept']}"
    return f"{s['project']:<28} {s['stage']:<17}{extra}\n{'':<28} next: {s['next']}"


def main(argv=None):
    p = argparse.ArgumentParser(description="Report a session's pipeline stage.")
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("--project")
    g.add_argument("--all", action="store_true")
    p.add_argument("--json", action="store_true")
    args = p.parse_args(argv)

    names = list_projects() if args.all else [args.project]
    results = [compute_status(n) for n in names]
    if args.json:
        print(json.dumps(results if args.all else results[0], indent=2))
    elif not results:
        print("No projects yet. Start one with /video-to-jira:start <video> <vtt>.")
    else:
        print("\n".join(_line(s) for s in results))
    return 0


if __name__ == "__main__":
    sys.exit(main())
