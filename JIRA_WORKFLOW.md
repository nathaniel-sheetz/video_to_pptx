# Reviewed session → Jira tickets

The primary deliverable is a series of tickets written with `pm-skills:new-issue`.
The local scripts preserve evidence and validate the batch; the agent drafts the
content and uses the connected Atlassian tools to create the approved tickets.
Python does not invoke a skill or need a Jira API token. An HTML report remains
an optional supporting output.

## 1. Prepare reviewed evidence

Use the project from the current session, or the project the user named. If neither
is known, establish the local session before processing it. The local folder name
is not a Jira destination project.

```sh
python jira_export.py --project <session>
```

This writes `projects/<session>/output/jira-source.json`, including the session,
all accepted/edited issues, stable IDs, observed and expected behavior, transcript
quotes and lines, timestamps, and selected screenshot paths/crops. Proposed,
rejected, and merged-out issues are excluded. No accepted issues is an error.
Unselected or skipped screenshots remain explicitly identified; they do not block
drafting a ticket with transcript evidence.

## 2. Draft using pm-skills:new-issue

Read the installed `pm-skills:new-issue` skill and apply it to each source issue.
This workflow already requests separate tickets: keep one per accepted issue,
including deliberately grouped facets. Keep source IDs outside the Jira Summary.
Use the reviewed title as the starting point; suggest Bug or Story based on the
evidence and validate it against the destination before writing.

Write `projects/<session>/output/jira-drafts.json` in this shape:

```json
{
  "source_fingerprint": "copy the exact value from jira-source.json",
  "tickets": [
    {
      "source_id": "iss_example",
      "title": "Preserve all lines when pasting into the editor",
      "issue_type": "Bug",
      "overview": "Pasting five lines into the editor retains only four.",
      "pain_point": "Authors lose part of their text and must restore it manually.",
      "goal": "Retain the complete pasted text.",
      "technical_summary": "Review the editor's paste handling and preserve line boundaries. The underlying cause has not been confirmed.",
      "requirements": ["Preserve every line of pasted text, including the last line."],
      "acceptance_criteria": [
        {"given": "an empty editor", "when": "an author pastes five lines", "then": "all five lines appear in order"},
        {"given": "an editor containing text", "when": "an author pastes multiple lines at the cursor", "then": "the pasted and surrounding text remain intact"}
      ],
      "release_note": "The editor now preserves all pasted lines, helping authors enter complete text without manual corrections.",
      "field_proposals": {}
    }
  ]
}
```

Author the overview, pain point, goal, technical summary, requirements, 2–4 concise
Given/when/then acceptance cases, and a release note under 300 characters. Do not
invent root causes, customer impact, reproduction inputs, or tested behavior.
Mark implementation approaches as proposals when the recording establishes only
the symptom. Expected behavior and acceptance criteria are targets, not evidence
that a fix has been tested. Preserve useful source links and related work.

`field_proposals` is an optional object for suggested priority, Customer Name,
Change Scope, components, and explicitly supplied related keys/relationships or
other fields. These are proposals, not API payloads or validated field IDs. Use
the skill's rules to propose them when preparing the Jira field preview; do not
map S0–S4 directly to unverified Jira priorities. The skill is authoritative for
formatting, metadata, field proposals, and publication.

```sh
python jira_export.py --project <session> --drafts projects/<session>/output/jira-drafts.json
```

This validates completeness and source freshness, then writes:

- `output/jira-tickets.md`: the complete ticket series for review.
- `output/jira-tickets.json`: Summary, Description, Acceptance Criteria and Release
  Note separately, plus original evidence and field proposals for skill mapping.

The renderer adds original evidence automatically. It refuses missing, duplicate,
or extraneous source IDs, incomplete content, and drafts based on a changed
review. If the review changes, prepare again and reconcile the drafts. Repeating
the export is deterministic and does not change `issues.json` or publish anything.
The validator checks structure and freshness; the agent remains responsible for
grounding and editorial quality.

## 3. Preview and write through the skill

Present the full ticket drafts in chat. For publication, resolve the Jira site
(`jira_site` in the session config; default `https://logile.atlassian.net`) and the
destination project (`jira_project_key` if set, still confirmed), then inspect
current create metadata by project/work type. Do not infer the destination from
the local session name or a related key.

Follow `pm-skills:new-issue` for the compact field preview, required Customer Name,
Change Scope and component proposals, dedicated Acceptance Criteria and Release
Note mapping, and related-work links. Disclose field fallbacks/omissions and ask
about optional fields together with confirmation of the completed batch. Review
console acceptance approves source findings; it is not Jira publication approval.

Screenshots: the Atlassian connector cannot upload attachments. Collect every
selected screenshot, with its crop and pen marks applied, into one folder:
`python export_images.py --project <session>` writes
`jira-images/<session>/<KEY or label>_<NN>_<caption>.jpg` in the working folder.
`NN` matches "Screenshot NN (attached)" in the ticket Description. Run it before
the preview (files are named by issue label), and again after the tickets are
created so the names carry the Jira keys. If `jira_attach.py --check` passes, the
script uploads the files with the user's own API token and shows each image in
the Description (Jira API v2 wiki markup `!file|thumbnail!`), after a dry run and
the user's yes; it backs up each original Description first and reads it back.
Otherwise give the user the folder path and a per-ticket list of files to drag
onto each ticket. Do not record manual attachment as done; keep it in
`pending_operations` until the user confirms.

After explicit preview approval, use the skill's available Atlassian creation and
link tools. Read back mapped fields and relationships. Record each returned key
immediately in that source issue's `jira` object using `issues_store.save`, with
`key`, `url`, `project_key`, and `exported_at`; retain existing metadata. Record
verification separately as `verified` and any outstanding operations as
`pending_operations`. A created key must survive even if verification/linking fails.

On a subsequent run, inspect `source_jira` and the live issue before creating:
an existing key is a continuation/update candidate, not permission to create a
duplicate or overwrite Jira. Follow the skill's update preview when changes are
requested. If a create response was ambiguous or local recording failed, reconcile
the existing Jira issue using the source ID in Description before retrying. Never
create another ticket to retry failed field/link operations. Report saved tickets
separately from any unresolved work.
