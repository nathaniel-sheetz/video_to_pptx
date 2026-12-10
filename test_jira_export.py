"""Regression checks for the reviewed-issue → Jira draft boundary."""

import copy
import json
import tempfile
from pathlib import Path

import jira_export as jx
import issues_store as st


def source():
    return {
        "schema_version": 2,
        "session": {"id": "demo", "video": "input/demo.mp4", "transcript": "input/demo.txt"},
        "issues": [{
            "id": "iss_stable", "label": "VID-001", "status": "accepted",
            "title": "Paste drops final line", "severity": "S1", "categories": ["Functional"],
            "observed": ["Four of five lines appear."], "expected": ["All five lines appear."],
            "anchors": [{
                "id": "anc_1", "caption": "Paste result", "quote": "the final line is missing",
                "ts_seconds": 125, "transcript_ref": {"line_start": 8, "line_end": 10},
                "frame_status": "selected", "candidate_frames": [],
                "selected_frame": {"path": "frames/result.jpg", "offset": 2,
                                   "crop": {"left": 1, "top": 2, "right": 100, "bottom": 80}},
            }],
            "jira": {"issue_type": "Bug", "project_key": "", "labels": []},
        }],
    }


def drafts(doc):
    return {"source_fingerprint": jx.prepare(doc)["source_fingerprint"], "tickets": [{
        "source_id": "iss_stable", "title": "Preserve the final pasted line", "issue_type": "Bug",
        "overview": "The editor drops the final pasted line.",
        "pain_point": "Authors must restore missing text manually.",
        "goal": "Preserve all pasted lines.",
        "technical_summary": "Review paste handling; the root cause is unconfirmed.",
        "requirements": ["Retain all pasted lines in order."],
        "acceptance_criteria": [
            {"given": "an empty editor", "when": "five lines are pasted", "then": "all five appear"},
            {"given": "existing text", "when": "lines are inserted", "then": "surrounding text remains"},
        ],
        "release_note": "The editor preserves all pasted lines, reducing manual corrections.",
        "field_proposals": {"Customer Name": "Logile", "related_work": ["EXAMPLE-1"]},
    }]}


def must_fail(fn, message):
    try:
        fn()
    except ValueError as exc:
        assert message in str(exc), str(exc)
    else:
        raise AssertionError("Expected ValueError")


def test_filter_preserves_all_kept_evidence_without_mutation():
    doc = source()
    for n, status in enumerate(("edited", "proposed", "rejected", "merged_out"), 2):
        issue = copy.deepcopy(doc["issues"][0])
        issue.update(id=f"iss_{n}", label=f"VID-{n:03}", status=status)
        doc["issues"].append(issue)
    before = copy.deepcopy(doc)
    packet = jx.prepare(doc)
    assert [i["status"] for i in packet["issues"]] == ["accepted", "edited"]
    assert packet["issues"][0]["anchors"] == doc["issues"][0]["anchors"]
    packet["issues"][0]["anchors"][0]["quote"] = "changed"
    assert doc == before


def test_no_accepted_issues_is_an_error():
    doc = source()
    doc["issues"][0]["status"] = "proposed"
    must_fail(lambda: jx.prepare(doc), "No accepted")


def test_stale_drafts_rejected_after_content_or_review_change():
    for field, value in (("title", "Changed title"), ("status", "edited")):
        doc = source()
        rows = drafts(doc)
        doc["issues"][0][field] = value
        must_fail(lambda: jx.build_tickets(doc, rows), "stale")


def test_missing_duplicate_and_unknown_source_ids_are_rejected():
    doc = source()
    for mode in ("missing", "duplicate", "unknown"):
        rows = drafts(doc)
        if mode == "missing":
            rows["tickets"] = []
        elif mode == "duplicate":
            rows["tickets"] *= 2
        else:
            rows["tickets"][0]["source_id"] = "iss_unknown"
        must_fail(lambda: jx.build_tickets(doc, rows), "exactly once")


def test_complete_batch_preserves_mapping_evidence_and_existing_key():
    doc = source()
    doc["issues"][0]["jira"]["key"] = "EXAMPLE-42"
    rows = drafts(doc)
    before = copy.deepcopy(doc)
    batch = jx.build_tickets(doc, rows)
    ticket = batch["tickets"][0]
    assert ticket["source_jira"]["key"] == "EXAMPLE-42"
    assert ticket["evidence"] == doc["issues"][0]["anchors"]
    assert "*Given*" in ticket["acceptance_criteria"]
    assert "Acceptance criteria" not in ticket["description"]
    assert ticket["release_note"] not in ticket["description"]
    for text in ("iss_stable", "00:02:05", "the final line is missing", "8–10",
                 "Screenshot 01 (attached)", "Observed:", "Expected:"):
        assert text in ticket["description"]
    for text in ("frames/result.jpg", '"left": 1'):
        assert text not in ticket["description"]
    assert doc == before
    assert jx.render_markdown(batch) == jx.render_markdown(jx.build_tickets(doc, rows))


def test_pending_screenshots_disclosed_without_blocking_drafts():
    doc = source()
    doc["issues"][0]["anchors"][0].update(selected_frame=None, frame_status="pending")
    assert "Screenshot: pending" in jx.build_tickets(doc, drafts(doc))["tickets"][0]["description"]


def test_incomplete_content_and_long_release_note_rejected():
    doc = source()
    for key, value, message in (("pain_point", " ", "pain_point"),
                                ("requirements", [], "requirements"),
                                ("acceptance_criteria", [], "2–4"),
                                ("acceptance_criteria", [{}, {}], "given"),
                                ("field_proposals", [], "field_proposals"),
                                ("release_note", "x" * 300, "under 300")):
        rows = drafts(doc)
        rows["tickets"][0][key] = value
        must_fail(lambda: jx.build_tickets(doc, rows), message)


def test_cli_prepare_render_and_invalid_draft_keeps_previous_outputs():
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        doc = source()
        issues = root / "issues.json"
        st.save(issues, doc)
        original = issues.read_bytes()
        jx.main([str(issues)])
        assert json.loads((root / "output/jira-source.json").read_text(encoding="utf-8"))["issues"]
        draft_path = root / "drafts.json"
        draft_path.write_text(json.dumps(drafts(doc)), encoding="utf-8")
        jx.main([str(issues), "--drafts", str(draft_path)])
        output = root / "output/jira-tickets.md"
        previous = output.read_bytes()
        assert "**Release note:**" in output.read_text(encoding="utf-8")
        draft_path.write_text("{}", encoding="utf-8")
        try:
            jx.main([str(issues), "--drafts", str(draft_path)])
        except SystemExit as exc:
            assert exc.code == 1
        else:
            raise AssertionError("Invalid drafts should fail")
        assert output.read_bytes() == previous
        assert issues.read_bytes() == original


def test_explicit_missing_project_does_not_use_root_session():
    try:
        jx.main(["--project", "missing-jira-project-123456"])
    except SystemExit as exc:
        assert exc.code == 2
    else:
        raise AssertionError("Missing project must fail")
