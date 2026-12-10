# Reference

The skills run these scripts for you. This page is for debugging, running a
stage by hand, or changing the pipeline.

**Where to run.** Run every command from the working folder that holds
`projects/`. Under the plugin, the scripts live in `${CLAUDE_PLUGIN_ROOT}`; in a
checkout, they are at the repository root. Every stage takes
`--project <session>`, which resolves `projects/<session>/config.json`.

## Pipeline

| Step | Command | Writes |
|---|---|---|
| Preflight | `python doctor.py [--project p] [--json]` | nothing; exits 1 if a required check fails |
| Where am I | `python status.py --project p` / `--all` | nothing |
| Scaffold | `python init_project.py --project p --video <any path> --vtt <path>` | `projects/p/config.json`, `projects/p/input/<vtt>` |
| Clean VTT | `python clean_vtt.py projects/p/input/s.vtt` | `projects/p/input/s.txt` |
| Read windows | `python extract_issues.py windows <txt> --text` | stdout |
| Passes 1–3 | agent (see [EXTRACT_ISSUES.md](../EXTRACT_ISSUES.md)) | `projects/p/input/extracted_candidates.json` |
| Pass 4 | `python extract_issues.py --project p assemble <candidates> <txt>` | `projects/p/issues.json` (validated, atomic) |
| Frames | `python extract_frames.py --project p [--force]` | `projects/p/frames/<iss>/<anc>/+NNs.jpg` |
| Stage review page | `python stage_review.py --project p [--json]` | `projects/p/review_site/index.html` + downscaled `frames/` |
| Record publish | `python stage_review.py --project p --record-slug <slug> --record-url <url>` | `projects/p/review_artifact.json` |
| Apply review | `python apply_review.py --project p <decisions.jsonl>` | `issues.json`, `annotated-<hash>.jpg` |
| Local console | `python build_review.py --project p` | `issues.json` (live) |
| Jira evidence | `python jira_export.py --project p` | `projects/p/output/jira-source.json` |
| Jira render | `python jira_export.py --project p --drafts <drafts.json>` | `output/jira-tickets.{md,json}` |
| Screenshot folder | `python export_images.py --project p` | `jira-images/p/<KEY>_<NN>_<caption>.jpg`, `manifest.json` |
| Upload to Jira | `python jira_attach.py --project p` (dry run), then `--yes --project p` | attachments + images in Description; `jira-images/p/description-backup/<KEY>.txt` |
| HTML report | `python html_export.py --project p -o <file>` | one self-contained HTML file |

`status.py` stages, in order: `no-config`, `no-transcript`, `no-issues`,
`no-frames`, `review-pending`, `review-published`, `review-complete`,
`tickets-pending`, `tickets-created` (or `nothing-accepted`).

## Hosted review page

- `stage_review.py` embeds the visible issues in `review_app/index.html`.
  Every `<` is escaped, so transcript text cannot break the page.
- It writes 960 px JPEG copies of every candidate frame.
- Claude publishes only `index.html`, then declares the `db`, `user` and
  `assets` capabilities.
- The reviewer uploads the frames folder from inside the page.

The artifact database holds:

| Path | Contents |
|---|---|
| `decisions/<iss_id>` | `{status, reject_reason, fields?, anchors: {anc_N: {frame_status, offset, crop?, strokes?, sw?}}, updated_at, fingerprint}` |
| `frames/<iss_id>` | `{map: {"anc_1/+00s.jpg": "<asset id>"}}` |
| `meta/session` | `{complete, at, fingerprint}` once the reviewer clicks Done |

Coordinates in a decision are fractions of the image:
- `crop` is normalised to the frame.
- `strokes` are normalised to the crop.
- `sw` is the pen width as a fraction of the crop width.

`apply_review.py` re-renders crops and marks from the full-resolution frames.
Its input is the `db_list` output: JSONL, or a JSON object, or a list.
- Unknown ids or invalid edits abort the run with no write.
- A `pending` anchor leaves any earlier local pick alone.
- Re-running the same decisions is a no-op.

## Configuration

`projects/<session>/config.json` is written by `init_project.py`:

```json
{
  "video_path":            "C:/recordings/store-walk.mp4",
  "issues_path":           "projects/<session>/issues.json",
  "frames_root":           "projects/<session>/frames",
  "frame_offsets_seconds": [0, 2, 5, 10, 20, 30],
  "server_port":           8765,
  "ffmpeg_path":           "ffmpeg",
  "jira_site":             "https://logile.atlassian.net"
}
```

- `video_path` may be absolute.
- Other paths are relative to the working folder.
- `jira_project_key` is optional. When set, it is proposed as the destination
  and still confirmed.
- With neither `--project` nor `--config`, the scripts fall back to a root
  `config.json`, a legacy path.

## File layout

```
plugin root (this repository)
├── .claude-plugin/plugin.json   plugin manifest (depends on pm-skills)
├── skills/                      start, process-session, review, build-jira, build-html
├── review_app/index.html        hosted review page template
├── *.py                         pipeline scripts (above) + issues_store.py, config.py
├── EXTRACT_ISSUES.md            extraction runbook (passes 1–4)
├── JIRA_WORKFLOW.md             ticket drafting and publishing runbook
└── test_*.py                    pytest suite

working folder (yours)
└── projects/<session>/
    ├── config.json, issues.json
    ├── input/                   transcript (.vtt/.txt), candidates
    ├── frames/                  full-resolution candidate + annotated frames
    ├── review_site/             staged review page + downscaled frames
    ├── review_artifact.json     published page slug/url, last sync
    └── output/                  Jira source/drafts/tickets, optional HTML
```

## issues.json (schema v2)

Defined and validated in `issues_store.py`. An issue has a stable `id`
(`iss_xxxx`), a display `label` (`VID-NNN`), and:
- `status`: `proposed`, `accepted`, `edited`, `rejected` or `merged_out`;
- `severity`: S0–S4;
- `categories`: 1–2 from the enum;
- `observed`, `expected`, `notes`;
- one or more `anchors`. Each anchor holds the evidence `quote`, `ts_seconds`,
  `candidate_frames`, `selected_frame` and `frame_status`.
