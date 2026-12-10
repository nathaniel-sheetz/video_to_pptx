"""Prepare reviewed evidence, then validate/render pm-skills:new-issue drafts.

This CLI performs local exports only. Jira metadata, approval, creation and
read-back belong to the new-issue skill through the connected Atlassian tools.
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import json
import os
from pathlib import Path
import tempfile

import config
import issues_store as st


def fingerprint(value):
    data = json.dumps(value, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(data).hexdigest()


def prepare(doc):
    """Snapshot all kept issues, preserving stable IDs and complete evidence."""
    st.validate_or_raise(doc)
    issues = st.active_issues(doc)
    if not issues:
        raise ValueError("No accepted or edited issues. Review the session first.")
    return {
        "format_version": 1,
        "skill": "pm-skills:new-issue",
        "session": copy.deepcopy(doc.get("session", {})),
        "source_fingerprint": fingerprint({
            "session": doc.get("session", {}), "issues": issues,
        }),
        "issues": copy.deepcopy(issues),
    }


def _text(value, name):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be non-empty text")
    return value.strip()


def _items(value, name):
    if not isinstance(value, list) or not value:
        raise ValueError(f"{name} must be a non-empty list")
    return [_text(item, name) for item in value]


def evidence_text(source, session):
    """Preserve observed vs expected and every anchor, including skipped frames."""
    parts = [f"Source issue: {source['id']} ({source.get('label', '')}); "
             f"severity: {source['severity']}."]
    for name in ("video", "transcript"):
        if session.get(name):
            parts.append(f"{name.title()}: {session[name]}")
    for key in ("affected_area", "affected_roles", "observed", "expected", "notes"):
        value = source.get(key)
        if value:
            value = "; ".join(value) if isinstance(value, list) else value
            parts.append(f"{key.replace('_', ' ').title()}: {value}")
    shot = 0
    for anchor in source["anchors"]:
        seconds = anchor["ts_seconds"]
        h, rem = divmod(seconds, 3600)
        m, s = divmod(rem, 60)
        parts.append(f"- {h:02d}:{m:02d}:{s:02d} — {anchor.get('caption', '')}\n"
                     f"  Quote: {anchor['quote']}")
        ref = anchor.get("transcript_ref")
        if ref:
            parts.append(f"  Transcript lines: {ref.get('line_start')}–{ref.get('line_end')}")
        frame = anchor.get("selected_frame")
        if anchor.get("frame_status") == "selected" and frame and frame.get("path"):
            # Numbering matches export_images.py file names (<KEY>_<NN>_...).
            shot += 1
            parts.append(f"  Screenshot {shot:02d} (attached)")
        else:
            parts.append(f"  Screenshot: {anchor['frame_status']}")
    return "\n".join(parts)


def build_tickets(doc, drafts):
    """Require one complete draft per kept issue and reject stale source data.

    Field names here are logical destinations, never unverified Jira field IDs.
    The skill resolves them against the chosen project's live metadata.
    """
    packet = prepare(doc)
    if not isinstance(drafts, dict) or drafts.get("source_fingerprint") != packet["source_fingerprint"]:
        raise ValueError("Draft source is stale or missing. Prepare and draft again.")
    rows = drafts.get("tickets")
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        raise ValueError("tickets must be a list of objects")
    ids = [row.get("source_id") for row in rows]
    expected = [issue["id"] for issue in packet["issues"]]
    if (not all(isinstance(i, str) for i in ids) or len(ids) != len(set(ids))
            or set(ids) != set(expected)):
        raise ValueError("Drafts must cover every accepted/edited source_id exactly once")
    by_id = {row["source_id"]: row for row in rows}
    result = []
    for source in packet["issues"]:
        row = by_id[source["id"]]
        title = _text(row.get("title"), "title")
        issue_type = _text(row.get("issue_type"), "issue_type")
        proposals = row.get("field_proposals", {})
        if not isinstance(proposals, dict):
            raise ValueError("field_proposals must be an object")
        description = []
        for key in ("overview", "pain_point", "goal", "technical_summary"):
            description.append(f"**{key.replace('_', ' ').capitalize()}:** "
                               + _text(row.get(key), key))
        evidence = evidence_text(source, packet["session"])
        description.append("**Reproduction and evidence:**\n\n" + evidence)
        requirements = _items(row.get("requirements"), "requirements")
        description.append("**Requirements:**\n\n" + "\n".join(
            f"{n}. {text}" for n, text in enumerate(requirements, 1)))
        criteria = row.get("acceptance_criteria")
        if not isinstance(criteria, list) or not 2 <= len(criteria) <= 4:
            raise ValueError("acceptance_criteria must contain 2–4 Given/when/then cases")
        ac = []
        for case in criteria:
            if not isinstance(case, dict):
                raise ValueError("Each acceptance criterion must have given, when, then")
            given, when, then = (_text(case.get(k), k) for k in ("given", "when", "then"))
            ac.append(f"- *Given* {given}, *when* {when}, *then* {then}")
        release_note = _text(row.get("release_note"), "release_note")
        if len(release_note) >= 300:
            raise ValueError("release_note must be under 300 characters")
        result.append({
            "source_id": source["id"],
            "source_label": source.get("label", ""),
            "summary": title,
            "issue_type": issue_type,
            "description": "\n\n".join(description),
            "acceptance_criteria": "\n".join(ac),
            "release_note": release_note,
            # Retain proposals/related work without inventing IDs or classifications.
            "field_proposals": copy.deepcopy(proposals),
            "source_jira": copy.deepcopy(source.get("jira", {})),
            "evidence": copy.deepcopy(source["anchors"]),
        })
    return {"format_version": 1, "skill": packet["skill"],
            "source_fingerprint": packet["source_fingerprint"],
            "session": packet["session"], "tickets": result}


def render_markdown(batch):
    parts = ["# Jira ticket drafts", "Prepared for `pm-skills:new-issue`. "
             "Resolve destination fields and preview the batch before creating tickets. "
             "Screenshots are collected by export_images.py into jira-images/<session>/; "
             "\"Screenshot NN\" matches the NN in each file name."]
    for ticket in batch["tickets"]:
        if ticket["source_jira"].get("key"):
            parts.append(f"**Existing Jira issue:** {ticket['source_jira']['key']} "
                         "(inspect before any create or update)")
        parts.extend([
            f"## {ticket['source_label']} — {ticket['summary']}",
            f"**Title:** {ticket['summary']}",
            f"**Type:** {ticket['issue_type']}",
            f"**Source ID:** `{ticket['source_id']}`",
            ticket["description"],
            "**Acceptance criteria:**\n\n" + ticket["acceptance_criteria"],
            "**Release note:** " + ticket["release_note"],
        ])
        if ticket["field_proposals"]:
            parts.append("**Field proposals (unvalidated):**\n\n```json\n"
                         + json.dumps(ticket["field_proposals"], indent=2, ensure_ascii=False)
                         + "\n```")
    return "\n\n".join(parts) + "\n"


def write_atomic(path, text):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".jira-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("issues", nargs="?", help="explicit issues.json")
    parser.add_argument("--project", help="local session folder under projects/")
    parser.add_argument("--config")
    parser.add_argument("--drafts", help="agent-authored ticket drafts JSON; omit to prepare evidence")
    parser.add_argument("--output-dir", help="default: output/ beside issues.json")
    args = parser.parse_args(argv)
    cfg, _ = config.load_config(project=args.project, config=args.config)
    issues_path = args.issues or config.resolve_issues_path(None, cfg)
    # An explicitly named project must not silently read another session.
    if (args.project or args.config) and not cfg.get("issues_path") and not args.issues:
        parser.error("Project config missing issues_path; supply an explicit issues.json")
    out = Path(args.output_dir) if args.output_dir else Path(issues_path).parent / "output"
    try:
        doc = st.load(issues_path)
        if args.drafts:
            batch = build_tickets(doc, st.load(args.drafts))
            outputs = {out / "jira-tickets.json": json.dumps(batch, indent=2, ensure_ascii=False) + "\n",
                       out / "jira-tickets.md": render_markdown(batch)}
        else:
            packet = prepare(doc)
            outputs = {out / "jira-source.json": json.dumps(packet, indent=2, ensure_ascii=False) + "\n"}
        # Never overwrite the source or the agent-authored draft with an export.
        inputs = {Path(issues_path).resolve()}
        if args.drafts:
            inputs.add(Path(args.drafts).resolve())
        if any(path.resolve() in inputs for path in outputs):
            raise ValueError("An output path would overwrite an input file")
        for path, content in outputs.items():
            write_atomic(path, content)
            print(f"Wrote {path}")
    except (OSError, ValueError) as exc:
        parser.exit(1, f"{exc}\n")


if __name__ == "__main__":
    main()
