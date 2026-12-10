---
name: build-jira
description: >-
  Turn a reviewed usability session into a series of Jira ticket drafts using
  pm-skills:new-issue, then create approved tickets with connected Atlassian tools.
  Usually invoked by the start skill once review is complete; use directly when the
  user asks to build tickets or send reviewed issues to Jira. Use build-html for an
  explicitly requested HTML report.
argument-hint: "<session>"
allowed-tools:
  - Bash(python "${CLAUDE_PLUGIN_ROOT}/jira_export.py" *)
  - Bash(python3 "${CLAUDE_PLUGIN_ROOT}/jira_export.py" *)
  - Bash(python "${CLAUDE_PLUGIN_ROOT}/status.py" *)
  - Bash(python3 "${CLAUDE_PLUGIN_ROOT}/status.py" *)
  - Bash(python "${CLAUDE_PLUGIN_ROOT}/export_images.py" *)
  - Bash(python3 "${CLAUDE_PLUGIN_ROOT}/export_images.py" *)
---

# Build Jira tickets

Follow `${CLAUDE_PLUGIN_ROOT}/JIRA_WORKFLOW.md`, and read it in full first. Run
every command from the working folder (the folder that holds `projects/`). Where
the workflow shows `python jira_export.py`, run
`python "${CLAUDE_PLUGIN_ROOT}/jira_export.py"` instead.

Use the session named by the user or established by the current run. If neither
is known, run `python "${CLAUDE_PLUGIN_ROOT}/status.py" --all` and ask.

**Sync first.** If `projects/<session>/review_artifact.json` exists, the hosted
review page may hold decisions newer than `issues.json`. Run the
`video-to-jira:review` skill in sync mode before preparing evidence.

**Jira site.** Use `jira_site` from `projects/<session>/config.json`, defaulting
to `https://logile.atlassian.net`. Use `jira_project_key` as the proposed
destination when it is set, and still confirm it with the user.

Read the installed `pm-skills:new-issue` skill. It owns content standards, live
field mapping, preview and confirmation, creation, and read-back. If it is
unavailable, report the missing dependency (`/plugin install pm-skills@logile-pm-tools`)
and keep the prepared evidence for continuation.

Steps:
1. Prepare `jira-source.json`.
2. Write `jira-drafts.json` with one ticket per accepted issue.
3. Run `jira_export.py --drafts` to validate and render the series.
4. Present the complete drafts in chat. A draft-only request ends here.

For a write, follow the new-issue preview and confirmation workflow. Record the
returned keys on the source issues, so a retry continues existing work instead of
creating duplicates.

**Screenshots.** After the keys are recorded, run
`python "${CLAUDE_PLUGIN_ROOT}/export_images.py" --project <session>`. It puts
every selected screenshot (crops and pen marks applied) in
`jira-images/<session>/`, named `<KEY>_<NN>_<caption>.jpg`. Finish by giving the
full folder path and, per ticket, its link and the files to drag onto it. Never
paste local file paths into Jira.
