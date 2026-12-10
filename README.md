# Video to Jira

Turns a usability-session recording and its VTT transcript into reviewed,
evidence-backed Jira tickets. Claude extracts grounded issues and candidate
screenshots. A person reviews them on a private claude.ai page. Claude then
drafts one ticket per accepted issue with `pm-skills:new-issue` and creates the
approved tickets in Jira.

## Quickstart

1. **Install** (once), in Claude Code:
   ```
   /plugin marketplace add nathaniel-sheetz/pm-skills-marketplace
   /plugin install video-to-jira@logile-pm-tools
   ```
   `pm-skills` installs with it. You also need Python 3.10+, `pip install Pillow`,
   and `ffmpeg` on your PATH. The first run checks all three and prints the fix
   for anything missing.
2. **Connect** the Atlassian connector in claude.ai (Settings → Connectors). It is
   needed only for the ticket step. Optional: to have screenshots uploaded and
   shown in each ticket's description, create an
   [Atlassian API token](https://id.atlassian.com/manage-profile/security/api-tokens)
   and set `JIRA_EMAIL` and `JIRA_API_TOKEN` as user environment variables
   (Windows: `setx JIRA_EMAIL "you@logile.com"`, `setx JIRA_API_TOKEN "<token>"`),
   then restart Claude. Without it, screenshots land in `jira-images/<session>/`
   for you to drag onto each ticket.
3. **Run**: open Claude Code in any folder you keep sessions in (for example
   `~/usability-sessions`), then:
   ```
   /video-to-jira:start "C:/recordings/store-walk.mp4" "C:/recordings/store-walk.vtt"
   ```
4. **Review**: Claude gives you a claude.ai link and a folder path. Open the link,
   click **Load screenshots** and choose that folder. Then accept, reject or edit
   each issue, pick a screenshot per facet, and click **Done**.
5. **Resume**: `/video-to-jira:start store-walk`. Claude syncs your decisions,
   drafts the tickets, shows a preview, and creates them only after you confirm.

Run `/video-to-jira:start` with no arguments at any time to see every session and
what comes next.

**No transcript?** A VTT file is required.
- Teams: open the recording → Transcript → Download.
- Zoom: cloud recording → Audio transcript.

## What happens to your data

| Data | Where it is stored |
|---|---|
| Video | Stays where it is. It is never copied or uploaded. |
| Transcript, issues, frames, drafts | `./projects/<session>/` on your machine |
| Issue text, quotes, screenshots you load, review decisions | The review page, a claude.ai artifact that is **private to you** until you share it from claude.ai |
| Approved tickets | Jira, created with your Atlassian connection after you confirm the preview |
| Screenshots for tickets | `./jira-images/<session>/`; uploaded to the tickets with your API token only if you set one up and confirm |

When the tickets are created, Claude offers to delete the review page.

## Working offline

If claude.ai artifacts aren't available, the review runs on a local console
instead: `video-to-jira:review <session> local`, served on localhost from port
8765 upward. Decisions save straight to `issues.json`.

## Skills

| Skill | Use |
|---|---|
| `/video-to-jira:start` | The entry point. Checks setup, finds the session's stage, does the next step. |
| `video-to-jira:process-session` | Cleans the transcript, extracts issues (four passes), extracts frames, and publishes the review page. |
| `video-to-jira:review` | Publishes, syncs or cleans up the review page; `local` runs the offline console. |
| `video-to-jira:build-jira` | Drafts tickets with `pm-skills:new-issue`, then previews, confirms and creates them. |
| `video-to-jira:build-html` | An optional self-contained HTML report. |

Script-level reference, configuration and the file layout:
[docs/REFERENCE.md](docs/REFERENCE.md). Development and tests: see below.

## Development

```
pip install -r requirements-dev.txt
python -m pytest
claude --plugin-dir .        # load the plugin from this checkout for one session
claude plugin validate .
```

The repository root is the plugin root. Python scripts sit at the top level and
skills sit in `skills/`. Scripts resolve session data relative to the working
folder, so they run from wherever `projects/` lives, never from the plugin
folder.
