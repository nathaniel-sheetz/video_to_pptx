"""
Tests for the hosted review round trip: stage_review.py (page + downscaled
frames) and apply_review.py (artifact-db decisions -> issues.json), plus the
status.py stage machine and doctor.py checks that drive the start skill.

    python -m pytest test_hosted_review.py

Builds a throwaway workspace with real JPEG frames (Pillow) under tmp_path.
"""

import json
import os
from pathlib import Path

import pytest
from PIL import Image

import apply_review as ar
import doctor
import issues_store as st
import stage_review as sr
import status


PROJECT = "p1"
OFFSETS = [0, 2]


def _frame(path, size=(1920, 1080), color=(30, 60, 90)):
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", size, color).save(path, "JPEG")


def _anchor(iid, aid, ts):
    cands = []
    for off in OFFSETS:
        p = Path("projects", PROJECT, "frames", iid, aid, f"+{off:02d}s.jpg")
        _frame(p)
        cands.append({"path": p.as_posix(), "offset": off, "rank": 1, "score": None})
    return {"id": aid, "caption": "cap <b>", "quote": "it is broken </script>", "ts_seconds": ts,
            "transcript_ref": {"line_start": 1, "line_end": 2},
            "candidate_frames": cands, "selected_frame": None, "frame_status": "pending"}


def _issue(iid, label, n_anchors=1):
    return {"id": iid, "label": label, "status": "proposed", "severity": "S2",
            "title": f"Title {iid}", "confidence": "High", "categories": ["UI"],
            "affected_area": "Grid", "affected_roles": ["Manager"],
            "observed": ["it broke"], "expected": ["it works"], "notes": [],
            "anchors": [_anchor(iid, f"anc_{k}", 10 * k) for k in range(1, n_anchors + 1)],
            "grouping": {"is_group": False},
            "provenance": {"origin": "test", "audit_added": False, "human_edited": False}}


@pytest.fixture
def ws(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    base = Path("projects", PROJECT)
    (base / "input").mkdir(parents=True)
    (base / "input" / "s.txt").write_text("transcript", encoding="utf-8")
    doc = {"schema_version": 2, "session": {"id": "sess"},
           "issues": [_issue("iss_a", "VID-001", 2), _issue("iss_b", "VID-002")]}
    issues_path = (base / "issues.json").as_posix()
    st.save(issues_path, doc)
    (base / "config.json").write_text(json.dumps({"issues_path": issues_path}), encoding="utf-8")
    return issues_path


# ── stage_review ───────────────────────────────────────────────────────────

def test_stage_writes_page_with_embedded_escaped_data(ws):
    summary = sr.stage(PROJECT)
    html = Path(summary["index_html"]).read_text(encoding="utf-8")
    assert sr.DATA_TOKEN not in html
    assert "</script>\"" not in html and "it is broken \\u003c/script>" in html
    blob = html.split('id="review-data">', 1)[1].split("</script>", 1)[0]
    data = json.loads(blob)
    assert data["project"] == PROJECT and len(data["issues"]) == 2
    a = data["issues"][0]["anchors"][0]
    assert [c["key"] for c in a["candidates"]] == ["anc_1/+00s.jpg", "anc_1/+02s.jpg"]
    assert data["frames_folder"] == f"projects/{PROJECT}/review_site/frames"


def test_stage_downscales_frames_and_reuses_them(ws):
    s1 = sr.stage(PROJECT)
    assert s1["frames_written"] == 6 and s1["frames_missing"] == 0
    out = Path(s1["frames_dir"]) / "iss_a" / "anc_1" / "+00s.jpg"
    with Image.open(out) as img:
        assert max(img.size) == sr.MAX_SIDE
    s2 = sr.stage(PROJECT)
    assert s2["frames_written"] == 0 and s2["frames_reused"] == 6


def test_stage_marks_prior_local_annotation_as_local_only(ws):
    doc = st.load(ws)
    anc = doc["issues"][0]["anchors"][0]
    anc["selected_frame"] = {"path": "projects/p1/frames/iss_a/anc_1/annotated-1.jpg",
                             "offset": None, "crop": None, "caption": ""}
    anc["frame_status"] = "selected"
    st.save(ws, doc)
    data = sr.build_data(st.load(ws), PROJECT)
    assert data["issues"][0]["anchors"][0]["selected"]["local_only"] is True


# ── apply_review: parsing ──────────────────────────────────────────────────

def test_parse_accepts_object_list_and_jsonl():
    d = {"status": "accepted"}
    assert ar.parse_decisions(json.dumps({"iss_a": d})) == {"iss_a": d}
    assert ar.parse_decisions(json.dumps({"decisions": {"iss_a": d}})) == {"iss_a": d}
    assert ar.parse_decisions(json.dumps([{"id": "iss_a", "data": d}])) == {"iss_a": d}
    jsonl = '{"id": "iss_a", "data": {"status": "accepted"}, "version": 3}\n' \
            '{"id": "iss_b", "data": {"status": "rejected"}}\n'
    assert ar.parse_decisions(jsonl) == {"iss_a": d, "iss_b": {"status": "rejected"}}


# ── apply_review: semantics ────────────────────────────────────────────────

def test_apply_triage_edit_and_reject(ws):
    doc = st.load(ws)
    counts = ar.apply_decisions(doc, {
        "iss_a": {"status": "edited", "fields": {"title": "Better title", "severity": "S1"}},
        "iss_b": {"status": "rejected", "reject_reason": "duplicate"},
    })
    a, b = doc["issues"]
    assert a["status"] == "edited" and a["title"] == "Better title"
    assert a["original"]["title"] == "Title iss_a"
    assert b["status"] == "rejected" and b["reject_reason"] == "duplicate"
    assert counts["edited"] == 1 and counts["rejected"] == 1
    st.validate_or_raise(doc)


def test_apply_crop_converts_normalised_to_full_res_pixels(ws):
    doc = st.load(ws)
    ar.apply_decisions(doc, {"iss_a": {"status": "accepted", "anchors": {
        "anc_1": {"frame_status": "selected", "offset": 2,
                  "crop": {"l": 0.25, "t": 0.5, "r": 0.75, "b": 1.0}}}}})
    sel = doc["issues"][0]["anchors"][0]["selected_frame"]
    assert sel["offset"] == 2 and sel["path"].endswith("+02s.jpg")
    assert sel["crop"] == {"left": 480, "top": 540, "right": 1440, "bottom": 1080}


def test_apply_strokes_render_annotated_image_once(ws):
    doc = st.load(ws)
    dec = {"iss_a": {"status": "accepted", "anchors": {
        "anc_1": {"frame_status": "selected", "offset": 0,
                  "crop": {"l": 0.0, "t": 0.0, "r": 0.5, "b": 0.5},
                  "strokes": [[[0.1, 0.5], [0.9, 0.5]]], "sw": 0.01},
        "anc_2": {"frame_status": "skipped"}}}}
    counts = ar.apply_decisions(doc, dec)
    anc1, anc2 = doc["issues"][0]["anchors"]
    out = Path(anc1["selected_frame"]["path"])
    assert out.name.startswith("annotated-") and out.is_file()
    assert anc1["selected_frame"]["crop"] is None
    with Image.open(out) as img:
        assert img.size == (960, 540)
        r, g, b = img.getpixel((480, 270))          # on the stroke
        assert r > 180 and g < 120
    assert anc2["frame_status"] == "skipped" and counts["annotated"] == 1

    calls = []
    doc2 = st.load(ws)
    ar.apply_decisions(doc2, dec, render=lambda *a: calls.append(a))
    assert calls == []                               # same decision -> same file, not re-rendered
    assert doc2["issues"][0]["anchors"][0]["selected_frame"]["path"] == out.as_posix()


def test_apply_is_idempotent(ws):
    dec = {"iss_a": {"status": "accepted", "anchors": {"anc_1": {"frame_status": "selected", "offset": 0}}}}
    doc = st.load(ws)
    ar.apply_decisions(doc, dec)
    once = json.dumps(doc, sort_keys=True)
    ar.apply_decisions(doc, dec)
    assert json.dumps(doc, sort_keys=True) == once


def test_apply_pending_leaves_existing_local_pick(ws):
    doc = st.load(ws)
    anc = doc["issues"][0]["anchors"][0]
    anc["selected_frame"] = {"path": "x.jpg", "offset": None, "crop": None, "caption": ""}
    anc["frame_status"] = "selected"
    ar.apply_decisions(doc, {"iss_a": {"status": "accepted", "anchors": {"anc_1": {"frame_status": "pending"}}}})
    assert doc["issues"][0]["anchors"][0]["selected_frame"]["path"] == "x.jpg"


def test_apply_refuses_unknown_ids_without_mutating(ws):
    doc = st.load(ws)
    before = json.dumps(doc, sort_keys=True)
    with pytest.raises(ValueError, match="not in this session"):
        ar.apply_decisions(doc, {"iss_a": {"status": "accepted"}, "iss_zzz": {"status": "accepted"}})
    with pytest.raises(ValueError, match="unknown anchors"):
        ar.apply_decisions(doc, {"iss_a": {"status": "accepted", "anchors": {"anc_9": {"frame_status": "skipped"}}}})
    assert json.dumps(doc, sort_keys=True) == before


def test_cli_rejects_invalid_edit_and_keeps_file(ws, tmp_path):
    before = Path(ws).read_text(encoding="utf-8")
    f = tmp_path / "dec.json"
    f.write_text(json.dumps({"iss_a": {"status": "edited", "fields": {"severity": "S9"}}}), encoding="utf-8")
    with pytest.raises(SystemExit, match="Not applied"):
        ar.main(["--project", PROJECT, str(f)])
    assert Path(ws).read_text(encoding="utf-8") == before


def test_cli_records_sync_time(ws, tmp_path):
    rec = Path("projects", PROJECT, ar.REVIEW_ARTIFACT)
    rec.write_text(json.dumps({"slug": "abc"}), encoding="utf-8")
    f = tmp_path / "dec.json"
    f.write_text(json.dumps({"iss_b": {"status": "rejected"}}), encoding="utf-8")
    assert ar.main(["--project", PROJECT, str(f)]) == 0
    saved = json.loads(rec.read_text(encoding="utf-8"))
    assert saved["slug"] == "abc" and saved["synced_at"] and saved["synced_decisions"] == 1


# ── status ────────────────────────────────────────────────────────────────

def test_status_walks_the_pipeline(ws):
    assert status.compute_status("nope")["stage"] == "no-config"
    assert status.compute_status(PROJECT)["stage"] == "review-pending"
    Path("projects", PROJECT, status.REVIEW_ARTIFACT).write_text(json.dumps({"slug": "s"}), encoding="utf-8")
    assert status.compute_status(PROJECT)["stage"] == "review-published"

    doc = st.load(ws)
    ar.apply_decisions(doc, {
        "iss_a": {"status": "accepted", "anchors": {"anc_1": {"frame_status": "skipped"},
                                                      "anc_2": {"frame_status": "skipped"}}},
        "iss_b": {"status": "rejected"}})
    st.save(ws, doc)
    assert status.compute_status(PROJECT)["stage"] == "review-complete"

    doc["issues"][0]["jira"] = {"key": "ABC-1"}
    st.save(ws, doc)
    s = status.compute_status(PROJECT)
    assert s["stage"] == "tickets-created" and s["tickets"] == {"kept": 1, "created": 1}


def test_status_no_frames_and_no_transcript(ws):
    doc = st.load(ws)
    doc["issues"][1]["anchors"][0]["candidate_frames"] = []
    st.save(ws, doc)
    assert status.compute_status(PROJECT)["stage"] == "no-frames"
    os.remove(ws)
    assert status.compute_status(PROJECT)["stage"] == "no-issues"
    os.remove(os.path.join("projects", PROJECT, "input", "s.txt"))
    assert status.compute_status(PROJECT)["stage"] == "no-transcript"


# ── doctor ────────────────────────────────────────────────────────────────

def test_doctor_reports_missing_ffmpeg_with_fix():
    c = doctor.check_ffmpeg({"ffmpeg_path": "definitely-not-ffmpeg"}, which=lambda _: None)
    assert c["ok"] is False and c["fix"]


def test_doctor_core_checks_pass_here(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert doctor.check_python()["ok"] and doctor.check_pillow()["ok"]
    assert doctor.check_workspace()["ok"]


def test_record_publish_keeps_sync_fields(ws):
    sr.stage(PROJECT)
    rec_path = Path("projects", PROJECT, "review_artifact.json")
    rec_path.write_text(json.dumps({"slug": "old", "synced_at": "t0"}), encoding="utf-8")
    assert sr.main(["--project", PROJECT, "--record-slug", "new", "--record-url", "https://claude.ai/x"]) == 0
    rec = json.loads(rec_path.read_text(encoding="utf-8"))
    assert rec["slug"] == "new" and rec["url"] == "https://claude.ai/x"
    assert rec["synced_at"] == "t0" and rec["fingerprint"] and rec["published_at"]


# ── export_images ──────────────────────────────────────────────────────────

import export_images as ei
import jira_export as je


def _reviewed(ws):
    doc = st.load(ws)
    ar.apply_decisions(doc, {
        "iss_a": {"status": "accepted", "anchors": {
            "anc_1": {"frame_status": "selected", "offset": 2,
                      "crop": {"l": 0.25, "t": 0.5, "r": 0.75, "b": 1.0}},
            "anc_2": {"frame_status": "selected", "offset": 0,
                      "crop": {"l": 0, "t": 0, "r": 0.5, "b": 0.5},
                      "strokes": [[[0.1, 0.1], [0.9, 0.9]]], "sw": 0.01}}},
        "iss_b": {"status": "rejected", "reject_reason": "wont-fix"},
    })
    doc["issues"][0]["anchors"][0]["selected_frame"]["caption"] = "Grid shows 'Error!' on save"
    st.save(ws, doc)
    return doc


def test_export_collects_every_pick_cropped_and_named(ws):
    doc = _reviewed(ws)
    res = ei.export(doc, "jira-images/p1")
    assert res["written"] == 2 and res["missing"] == []
    names = sorted(os.listdir("jira-images/p1"))
    assert names == ["VID-001_01_grid-shows-error-on-save.jpg",
                     "VID-001_02_cap-b.jpg", "manifest.json"]
    with Image.open("jira-images/p1/VID-001_01_grid-shows-error-on-save.jpg") as img:
        assert img.size == (960, 540)          # crop applied at full resolution
    with Image.open("jira-images/p1/VID-001_02_cap-b.jpg") as img:
        assert img.size == (960, 540)          # annotated render, already cropped
    # rejected issue contributes nothing; description numbering matches files
    text = je.evidence_text(doc["issues"][0], doc["session"])
    assert "Screenshot 01 (attached)" in text and "Screenshot 02 (attached)" in text
    assert "projects/" not in text


def test_export_renames_to_ticket_key_and_keeps_other_files(ws):
    doc = _reviewed(ws)
    ei.export(doc, "jira-images/p1")
    Path("jira-images/p1/my-notes.txt").write_text("keep", encoding="utf-8")
    doc["issues"][0]["jira"] = {"key": "MTX-9"}
    res = ei.export(doc, "jira-images/p1")
    names = sorted(os.listdir("jira-images/p1"))
    assert names == ["MTX-9_01_grid-shows-error-on-save.jpg", "MTX-9_02_cap-b.jpg",
                     "manifest.json", "my-notes.txt"]
    manifest = json.loads(Path("jira-images/p1/manifest.json").read_text("utf-8"))
    assert [m["jira_key"] for m in manifest["images"]] == ["MTX-9", "MTX-9"]
    assert res["images"] == names[:2]


def test_export_skipped_anchor_is_not_numbered(ws):
    doc = st.load(ws)
    ar.apply_decisions(doc, {"iss_a": {"status": "accepted", "anchors": {
        "anc_1": {"frame_status": "skipped"},
        "anc_2": {"frame_status": "selected", "offset": 0}}}})
    rows = ei.plan(doc)
    assert [(r["anchor_id"], r["number"]) for r in rows] == [("anc_2", 1)]
    assert ei.slug("A" * 80 + " tail").startswith("a") and len(ei.slug("x-" * 60)) <= 50


# ── jira_attach ────────────────────────────────────────────────────────────

import io
import urllib.error

import jira_attach as ja

ENV = {"JIRA_EMAIL": "me@example.com", "JIRA_API_TOKEN": "tok-secret"}


class FakeJira:
    """Records requests; serves myself, attachment lists and uploads."""

    def __init__(self, attached=None, fail=None, desc=None):
        self.attached = {k: set(v) for k, v in (attached or {}).items()}
        self.desc = dict(desc or {})
        self.fail = fail or {}          # key -> HTTP status for POST
        self.calls = []

    def __call__(self, req):
        url, method = req.full_url, req.get_method()
        self.calls.append((method, url, dict(req.header_items()), req.data))
        path = url.split("atlassian.net", 1)[1]
        if path == "/rest/api/3/myself":
            return self._ok({"displayName": "Test User"})
        key = path.split("/issue/", 1)[1].split("?")[0].split("/")[0]
        if "/rest/api/2/" in path:
            if method == "PUT":
                self.desc[key] = json.loads(req.data)["fields"]["description"]
                return io.BytesIO(b"")
            return self._ok({"fields": {"description": self.desc.get(key)}})
        if method == "GET":
            return self._ok({"fields": {"attachment": [{"filename": n}
                                                       for n in self.attached.get(key, ())]}})
        if key in self.fail:
            raise urllib.error.HTTPError(url, self.fail[key], "err", {}, io.BytesIO(b"{}"))
        name = req.data.split(b'filename="', 1)[1].split(b'"', 1)[0].decode()
        self.attached.setdefault(key, set()).add(name)
        return self._ok([{"filename": name}])

    @staticmethod
    def _ok(obj):
        return io.BytesIO(json.dumps(obj).encode())


def _ticketed(ws):
    doc = _reviewed(ws)
    doc["issues"][0]["jira"] = {"key": "MTX-9", "pending_operations":
                                ["Paste selected screenshots into Description by hand", "Link epic"]}
    st.save(ws, doc)
    return doc


def test_attach_dry_run_uploads_nothing_and_refreshes_names(ws, capsys):
    _ticketed(ws)
    fake = FakeJira(attached={"MTX-9": {"MTX-9_02_cap-b.jpg"}})
    rc = ja.main(["--project", PROJECT, "--json"], opener=fake, env=ENV)
    out = json.loads(capsys.readouterr().out)
    assert rc == 0 and out["dry_run"] is True
    t = out["tickets"][0]
    assert t["upload"] == ["MTX-9_01_grid-shows-error-on-save.jpg"]
    assert t["already"] == ["MTX-9_02_cap-b.jpg"]
    assert not [c for c in fake.calls if c[0] == "POST"]
    assert "tok-secret" not in json.dumps(out)


def test_attach_uploads_records_and_is_idempotent(ws, capsys):
    _ticketed(ws)
    fake = FakeJira()
    assert ja.main(["--project", PROJECT, "--yes"], opener=fake, env=ENV) == 0
    posts = [c for c in fake.calls if c[0] == "POST"]
    assert len(posts) == 2
    headers = posts[0][2]
    assert headers["X-atlassian-token"] == "no-check"
    assert headers["Authorization"].startswith("Basic ")
    assert headers["Content-type"].startswith("multipart/form-data; boundary=")
    jira = st.load(ws)["issues"][0]["jira"]
    assert jira["attachments"] == ["MTX-9_01_grid-shows-error-on-save.jpg", "MTX-9_02_cap-b.jpg"]
    assert jira["pending_operations"] == ["Link epic"]
    assert "tok-secret" not in capsys.readouterr().out
    # second run: nothing new to upload
    assert ja.main(["--project", PROJECT, "--yes"], opener=fake, env=ENV) == 0
    assert len([c for c in fake.calls if c[0] == "POST"]) == 2


def test_attach_reports_permission_error_and_keeps_pending(ws, capsys):
    _ticketed(ws)
    fake = FakeJira(fail={"MTX-9": 403})
    assert ja.main(["--project", PROJECT, "--yes"], opener=fake, env=ENV) == 1
    text = capsys.readouterr().out
    assert "HTTP 403" in text and "skipped after error" in text
    assert len([c for c in fake.calls if c[0] == "POST"]) == 1
    jira = st.load(ws)["issues"][0]["jira"]
    assert jira["attachments"] == [] and len(jira["pending_operations"]) == 2


def test_attach_missing_credentials_and_unticketed(ws, capsys):
    _reviewed(ws)
    assert ja.main(["--check"], opener=FakeJira(), env={}) == 1
    assert "JIRA_API_TOKEN" in capsys.readouterr().out
    rc = ja.main(["--project", PROJECT, "--json"], opener=FakeJira(), env=ENV)
    out = json.loads(capsys.readouterr().out)
    assert rc == 0 and out["tickets"] == [] and len(out["no_key"]) == 2


def test_attach_rejects_non_https_site():
    with pytest.raises(ja.JiraError):
        ja.site_url({"jira_site": "http://logile.atlassian.net"})


DESC = ("h2. Evidence\n* 00:00:10 - cap\n  Quote: x\n  Screenshot 01 (attached)\n"
        "* 00:00:20 - cap\n  Screenshot 02 (attached)\n")


def test_attach_embeds_images_in_description_with_backup(ws, capsys):
    _ticketed(ws)
    fake = FakeJira(desc={"MTX-9": DESC})
    assert ja.main(["--project", PROJECT, "--yes"], opener=fake, env=ENV) == 0
    new = fake.desc["MTX-9"]
    assert "Screenshot 01: !MTX-9_01_grid-shows-error-on-save.jpg|thumbnail!" in new
    assert "Screenshot 02: !MTX-9_02_cap-b.jpg|thumbnail!" in new
    assert "(attached)" not in new and new.startswith("h2. Evidence")
    assert Path("jira-images/p1/description-backup/MTX-9.txt").read_text("utf-8") == DESC
    jira = st.load(ws)["issues"][0]["jira"]
    assert jira["embedded_screenshots"] == ["MTX-9_01_grid-shows-error-on-save.jpg",
                                            "MTX-9_02_cap-b.jpg"]
    puts = len([c for c in fake.calls if c[0] == "PUT"])
    assert ja.main(["--project", PROJECT, "--yes"], opener=fake, env=ENV) == 0
    assert len([c for c in fake.calls if c[0] == "PUT"]) == puts      # idempotent
    assert "description shows" in capsys.readouterr().out


def test_embed_dry_run_and_no_embed_leave_description(ws, capsys):
    _ticketed(ws)
    fake = FakeJira(desc={"MTX-9": DESC})
    assert ja.main(["--project", PROJECT], opener=fake, env=ENV) == 0
    assert "description would show: 2 inline" in capsys.readouterr().out
    assert ja.main(["--project", PROJECT, "--yes", "--no-embed"], opener=fake, env=ENV) == 0
    assert fake.desc["MTX-9"] == DESC
    assert not [c for c in fake.calls if c[0] == "PUT"]


def test_embed_description_legacy_path_and_append():
    images = [{"name": "K-1_01_a.jpg", "number": 1, "caption": "A",
               "src": "projects/p/frames/iss_x/anc_1/annotated-1.jpg"},
              {"name": "K-1_02_b.jpg", "number": 2, "caption": "B",
               "src": "projects/p/frames/iss_x/anc_2/+00s.jpg"}]
    old = ("Overview\n  Selected screenshot (local): projects/p/frames/iss\\_x/anc\\_1/"
           "annotated-1.jpg; crop: null\nRequirements")
    text, changed, how = ja.embed_description(old, images)
    assert "Screenshot 01: !K-1_01_a.jpg|thumbnail!" in text and "Selected screenshot" not in text
    assert text.rstrip().endswith("Screenshot 02 — B\n!K-1_02_b.jpg|thumbnail!")
    assert how == {"K-1_01_a.jpg": "inline", "K-1_02_b.jpg": "appended"}
    again, changed2, _ = ja.embed_description(text, images)
    assert again == text and changed2 == []


def test_attach_only_limits_files(ws, capsys):
    _ticketed(ws)
    fake = FakeJira()
    assert ja.main(["--project", PROJECT, "--yes", "--no-embed", "--only", "MTX-9_02_cap-b.jpg"],
                   opener=fake, env=ENV) == 0
    assert fake.attached["MTX-9"] == {"MTX-9_02_cap-b.jpg"}
    assert ja.main(["--project", PROJECT, "--only", "nope.jpg"], opener=fake, env=ENV) == 1
    assert "Not in" in capsys.readouterr().out
