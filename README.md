# Video to Jira

Turns a usability-session recording into a series of Jira tickets. The toolchain extracts grounded issues and candidate frames, lets you review findings and annotate screenshots, then drafts one ticket per accepted issue using `pm-skills:new-issue`. The agent maps the approved drafts to live Jira fields and creates them through connected Atlassian tools. HTML reports and PowerPoint decks remain optional outputs.

---

## Prerequisites

- Python 3.11+
- Frame review/HTML: `pip install Pillow`; optional PowerPoint: `pip install python-pptx`
- Project config: `python init_project.py --project <name>` after adding the video
- Pass `--project <name>` to each stage to select its config; the root `config.json` remains a legacy fallback
- Ticket drafting: installed `pm-skills:new-issue`; publishing: connected Atlassian tools

---

## Workflow

### Step 1 — Prepare the video and transcript

Obtain the session recording (`.mp4`) and, optionally, its WebVTT caption file.

**If you have a `.vtt` file**, strip cue IDs and speaker tags before using it as a reference:

```
python clean_vtt.py session.vtt
```

Produces `session.txt` alongside the source file. No prerequisites beyond Python.

---

### Step 2 — Extract issues from the transcript

Run the four-pass extraction workflow to produce `issues.json` from the session transcript. See [EXTRACT_ISSUES.md](EXTRACT_ISSUES.md) for the full runbook.

```
# Preview the overlapping windows you will read:
python extract_issues.py windows projects/<session>/input/<transcript>.txt --text

# After completing passes 1-3 and producing candidates.json, assemble and validate:
python extract_issues.py --project <session> assemble candidates.json projects/<session>/input/<transcript>.txt
```

`assemble` reads `config.json` for `video_path`, `frame_offsets_seconds`, and `issues_path`, validates all candidates against schema v2, and writes `issues.json` atomically. Any ungrounded quote, missing title, or invalid enum aborts the write.

Set `issues_path` in `config.json` to point at the output `issues.json`.

---

### Step 3 — Extract candidate frames

**Prerequisites:** `ffmpeg` on your `PATH` (or set `ffmpeg_path` in `config.json`).

```
python extract_frames.py --project <session>
```

Reads each issue's `ts_seconds` from `issues.json`, seeks to that position in the video, and captures frames at the offsets defined in `frame_offsets_seconds` (default: 0 s, +2 s, +5 s, +10 s, +20 s, +30 s). Skips rejected and merged-out issues. Already-extracted frames are skipped on re-runs; use `--force` to re-extract.

---

### Step 4 — Review and select screenshots

```
python build_review.py --project <session>
```

Starts a local HTTP server (default port 8765) and opens the review UI in your browser. Driven by `issues.json`. For each issue:

1. **Gate 3** — Accept, reject (with reason), or edit the issue.
2. **Gate 5** — For each anchor facet, click a thumbnail to open the lightbox, navigate frames, drag to crop, and pick the best screenshot.

The review console writes all decisions back to `issues.json` atomically. You can re-open the UI at any time to revise earlier picks.

Optionally, export a self-contained HTML report after review:

```
python html_export.py --project <session> -o projects/<session>/output/report.html
```

Embeds all selected screenshots as base64 and renders accepted/edited issues with evidence quotes and timestamps. Issues with incomplete frame selections appear in a warning banner.

---

### Step 5 — Draft and create Jira tickets

After review, use `/build-jira <name>` (or ask the agent to continue with Jira
tickets). The complete workflow is in [JIRA_WORKFLOW.md](JIRA_WORKFLOW.md).

```sh
# Prepare accepted/edited issues and their evidence for the skill:
python jira_export.py --project <name>

# After the agent drafts output/jira-drafts.json using pm-skills:new-issue:
python jira_export.py --project <name> --drafts projects/<name>/output/jira-drafts.json
```

The result is `output/jira-tickets.md` plus `output/jira-tickets.json`, with
Description, Acceptance Criteria and Release Note kept separate for Jira mapping.
Drafts include source IDs, quotes, timestamps and screenshot references. The
exporter rejects incomplete or stale batches and never makes network calls.

The agent presents the drafts and destination field preview, then uses
`pm-skills:new-issue` to create the confirmed batch and verify saved fields.
Returned Jira keys are recorded against source issues for continuation. A reviewed
finding is not automatically approved for publication.

### Optional — Generate the PowerPoint

**Prerequisites:** A `.pptx` template with named shapes matching the schema below (set `template_path` in `config.json`).

```
python generate_pptx.py --project <session>
```

Duplicates the template's first slide once per issue, fills all named shapes, inserts the selected screenshot (applying any crop), then removes the blank template slide. Output is written to `output_pptx`.

**Required named shapes in the template slide:**

| Shape name | Content |
|---|---|
| `issue_id` | VID-NNN |
| `severity_badge` | S0 / S1 / S2 / S3 (colored automatically) |
| `title` | Issue title |
| `observed` | Observed behavior bullets |
| `expected` | Expected behavior bullets |
| `notes` | Notes bullets (optional — shape may be absent) |
| `metadata` | Roles · Area · Timestamps concatenated |
| `screenshot` | Selected frame (cropped/annotated if applicable) |

---

## Adding a new project

1. Create `projects/<project-name>/input/` (the pipeline creates `frames/` and `output/` as needed).
2. Drop the video (`.mp4`) and optional `.vtt` into `input/`.
3. Run `python init_project.py --project <project-name>` to create its config.
4. Pass `--project <project-name>` to each pipeline command.

Everything under `projects/` is gitignored automatically. Select a different project with `--project`; no config copying is needed.

---

## Configuration

Each project's `config.json` controls the scripts invoked with `--project`. Use
`--config <path>` for an explicit config; with neither flag, the root `config.json`
is used. All configured paths are relative to the repo root.

```json
{
  "video_path":             "projects/<name>/input/session.mp4",
  "issues_path":            "projects/<name>/issues.json",
  "frames_root":            "projects/<name>/frames",
  "frame_offsets_seconds":  [0, 2, 5, 10, 20, 30],
  "template_path":          "generic_template.pptx",
  "output_pptx":            "projects/<name>/output/Report.pptx",
  "server_port":            8765,
  "ffmpeg_path":            "ffmpeg"
}
```

`issues_path` points at the schema v2 `issues.json` produced by `extract_issues.py assemble`. `ffmpeg_path` defaults to `"ffmpeg"` (assumes it is on `PATH`). Override with an absolute path if needed.

---

## File layout

```
repo root/
├── config.json                  # legacy fallback project config (gitignored)
├── CHANGELOG.md                 # version history
├── TODOS.md                     # deferred cleanup items
├── EXTRACT_ISSUES.md            # runbook for the four-pass extraction workflow
├── Description_template.md      # legacy issue markdown format reference (tracked)
├── generic_template.pptx        # slide template with named shapes (tracked)
├── issues_store.py              # schema v2 load/save/validate — used by all pipeline stages
├── clean_vtt.py                 # Step 1: strip VTT formatting (tracked)
├── extract_issues.py            # Step 2: transcript → issues.json extraction harness
├── extract_frames.py            # Step 3: extract JPEGs via ffmpeg (tracked)
├── build_review.py              # Step 4: browser-based review UI (tracked)
├── html_export.py               # Step 4b: static self-contained HTML report
├── jira_export.py               # Step 5: prepare evidence and render ticket drafts
├── JIRA_WORKFLOW.md             # pm-skills:new-issue drafting and publishing runbook
├── generate_pptx.py             # optional: assemble the deck (tracked)
└── projects/                    # all project data — entirely gitignored
    └── <project-name>/
        ├── config.json          # project's config (selected with --project)
        ├── issues.json          # schema v2 issue store (written by extract_issues.py)
        ├── input/               # source video, optional .vtt, transcript
        ├── frames/              # extracted frames (created by extract_frames.py)
        └── output/              # Jira source/drafts/tickets; optional PPTX/HTML reports
```
