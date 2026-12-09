---
name: build-jira
description: >-
  Turn a reviewed usability session into a series of Jira ticket drafts using
  pm-skills:new-issue, then create approved tickets with connected Atlassian tools.
  Use after process-session when the user says continue, build tickets, or send
  reviewed issues to Jira. Use build-html for an explicitly requested HTML report.
---

# Build Jira tickets

Follow [JIRA_WORKFLOW.md](../../../JIRA_WORKFLOW.md) from the repository root.
Use the project named by the user or established by the current process-session.
If neither is known, establish it before reading project data.

Read the installed `pm-skills:new-issue` skill; it owns content standards, live
field mapping, preview/confirmation, creation, and read-back. If unavailable,
report the missing dependency and retain the prepared evidence for continuation.

Prepare `jira-source.json`, author `jira-drafts.json` with one ticket per accepted
issue, then run `jira_export.py --drafts` to validate and render the series.
Present the complete drafts in chat. Draft-only requests end there. For a write,
follow the new-issue preview and confirmation workflow and record returned keys
on the source issues so retries continue existing work.
