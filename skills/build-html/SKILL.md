---
name: build-html
description: >-
  Build the self-contained HTML report from a reviewed session's issues.json.
  Use only when the user explicitly asks for an HTML report after review. Acts
  on a session folder under projects/.
argument-hint: "<session>"
allowed-tools:
  - Bash(python "${CLAUDE_PLUGIN_ROOT}/html_export.py" *)
  - Bash(python3 "${CLAUDE_PLUGIN_ROOT}/html_export.py" *)
---

# build-html: reviewed issues.json to report.html

An optional report, built after review. If the session has a hosted review page
(`projects/<session>/review_artifact.json`), sync it first with the
`video-to-jira:review` skill so the report reflects the latest decisions.

From the working folder (the folder that holds `projects/`):

```
python "${CLAUDE_PLUGIN_ROOT}/html_export.py" --project <session> -o "projects/<session>/review_report.html"
```

This reads `projects/<session>/issues.json` and renders one section per
accepted or edited issue, with its evidence and the picked screenshot embedded
as base64. The result is a single portable HTML file. Report the output path.

## Resolving `<session>`
- If the user named a session, use it.
- If they ask for HTML in the same conversation as a prior run, use that session.
  A generic "continue" goes to `video-to-jira:start` instead.
- Otherwise, run `python "${CLAUDE_PLUGIN_ROOT}/status.py" --all` and ask.

## Notes
- Accepted issues whose facets aren't all picked or skipped still export, but
  they appear in a warning banner. Mention it; the report is still produced.
- No review server needs to be running for this step.
