---
name: start
description: >-
  Start or resume turning a usability-session recording into Jira tickets. Use
  when the user gives a session video and/or VTT transcript, names a session to
  continue, says "continue", or asks where a session is. Checks setup, finds the
  session's stage, and routes to process-session, review, or build-jira.
argument-hint: "[<video> <vtt> | <session-name>]"
allowed-tools:
  - Bash(python "${CLAUDE_PLUGIN_ROOT}/doctor.py" *)
  - Bash(python3 "${CLAUDE_PLUGIN_ROOT}/doctor.py" *)
  - Bash(python "${CLAUDE_PLUGIN_ROOT}/status.py" *)
  - Bash(python3 "${CLAUDE_PLUGIN_ROOT}/status.py" *)
  - Bash(python "${CLAUDE_PLUGIN_ROOT}/init_project.py" *)
  - Bash(python3 "${CLAUDE_PLUGIN_ROOT}/init_project.py" *)
  - Bash(python "${CLAUDE_PLUGIN_ROOT}/export_images.py" *)
  - Bash(python3 "${CLAUDE_PLUGIN_ROOT}/export_images.py" *)
  - Bash(python "${CLAUDE_PLUGIN_ROOT}/jira_attach.py" --check*)
  - Bash(python3 "${CLAUDE_PLUGIN_ROOT}/jira_attach.py" --check*)
  - Bash(python "${CLAUDE_PLUGIN_ROOT}/jira_attach.py" --project *)
  - Bash(python3 "${CLAUDE_PLUGIN_ROOT}/jira_attach.py" --project *)
---

# video-to-jira: start

One entry point for the whole workflow. Each run works out where the session
is and does the next thing, so the user never has to remember which step comes
next.

**Working folder.** Session data lives in `./projects/<session>/` under the
folder Claude Code was opened in. The plugin's scripts live in
`${CLAUDE_PLUGIN_ROOT}`. Always run scripts from the working folder, never `cd`
into the plugin.

**Python.** Commands below use `python`. If that fails with "not found" (common
on macOS), use `python3` for every command in this session.

## 1. Preflight (every run)

```
python "${CLAUDE_PLUGIN_ROOT}/doctor.py" --json
```

If `ok` is false, show each failed check's `fix` line and stop. Whether or not
it passed, always check the three things Python cannot see:

| Check | How | If missing |
|---|---|---|
| Ticket drafting | `pm-skills:new-issue` appears in your skill list | Tell the user: `/plugin install pm-skills@logile-pm-tools`. Review can continue; ticket drafting cannot. |
| Jira | an Atlassian connector tool such as `atlassianUserInfo` is available | Tell the user to connect Atlassian in claude.ai Settings → Connectors. Needed only for the ticket step. |
| Review page | the `claude-artifacts` tools `publish_files` and `db_list` are available | Use the local review console instead (`review` skill, local mode), and say so. |

Report only what is missing; say nothing when all checks pass.

## 2. Pick the session

- **Video + transcript given** (`/video-to-jira:start <video> <vtt>`): this is a
  new session. Propose a name from the video's file name: lowercase, hyphens,
  plus the date if one is in the name (e.g. `store-walk-20261203`). Confirm it
  in one line, then:
  ```
  python "${CLAUDE_PLUGIN_ROOT}/init_project.py" --project <name> --video "<video>" --vtt "<vtt>"
  ```
  The video is referenced where it is; only the transcript is copied.
- **Video with no transcript**: stop. A VTT transcript is required. Tell the user
  how to get one: Teams → open the recording → Transcript → Download (.vtt);
  Zoom → cloud recording → Audio transcript (.vtt). Then rerun with both files.
- **A session name given**: use it.
- **Nothing given**: run `python "${CLAUDE_PLUGIN_ROOT}/status.py" --all`. If one
  session is unfinished, propose it; if several, ask which; if none, ask for the
  video and VTT.

## 3. Route on the stage

```
python "${CLAUDE_PLUGIN_ROOT}/status.py" --project <name> --json
```

| `stage` | Do this |
|---|---|
| `no-config` | Run `init_project.py` as above (ask for the video and VTT if unknown). |
| `no-transcript` | Ask for the VTT, then `init_project.py --project <name> --vtt "<vtt>" --force --video "<video>"`. |
| `no-issues`, `no-frames` | Invoke the `video-to-jira:process-session` skill for `<name>`. It ends by publishing the review page. |
| `review-pending` | Invoke `video-to-jira:review` in **publish** mode. |
| `review-published` | Invoke `video-to-jira:review` in **sync** mode, then check status again. If the review is still incomplete, report what is left with the page link and stop. |
| `review-complete`, `tickets-pending` | If `hosted` is set, sync first (`video-to-jira:review`, sync), because the page may hold newer decisions. Then invoke `video-to-jira:build-jira`. |
| `tickets-created` | Follow the **Screenshots** steps in `build-jira` (folder, then direct upload if set up), report the created keys, then offer `video-to-jira:review` **cleanup** to delete the review page. |
| `nothing-accepted` | Report that every issue was rejected; nothing to ticket. |

Keep going stage by stage until a step needs the human: reviewing on the page,
or confirming the Jira preview. Then stop and say exactly what they should do
and what to type next (normally `/video-to-jira:start <name>`).

## Reporting

One short status line per completed step. At a stop, give:
1. what is done, with counts;
2. the one thing the user should do now;
3. the command to resume.
