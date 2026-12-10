#!/usr/bin/env python3
"""jira_attach.py — upload a session's screenshot folder to its Jira tickets.

The Atlassian connector cannot upload attachments, so this script calls Jira
Cloud's REST API directly with the user's own Atlassian API token:

    JIRA_EMAIL       the Atlassian account email
    JIRA_API_TOKEN   an API token from https://id.atlassian.com/manage-profile/security/api-tokens

Both are read from the environment and never printed or written anywhere. The
site comes from the session config (`jira_site`, default logile.atlassian.net).

Input is the folder written by export_images.py (`jira-images/<session>/` and
its manifest.json). Each image goes to the ticket in its manifest row. A file
whose name is already attached to that ticket is skipped, so re-running is safe.

    python jira_attach.py --check                      # credentials only
    python jira_attach.py --project p                  # dry run: show the plan
    python jira_attach.py --project p --yes            # upload and embed
    python jira_attach.py --project p --yes --no-embed # upload only
    python jira_attach.py --project p --yes --only K-1_02_x.jpg   # just these files

Embedding: Jira shows an attached image inside the description when the
description (API v2 wiki markup) contains !<file name>|thumbnail!. Each image
replaces its "Screenshot NN (attached)" line, or the old local-path line on
tickets created before this change; otherwise it goes under a Screenshots
heading at the end. The original description is saved to
<folder>/description-backup/<KEY>.txt before the first change.

After uploading, each issue's `jira.attachments` in issues.json lists the files
on the ticket, and the manual-screenshot pending operation is cleared.
"""

from __future__ import annotations

import argparse
import base64
import json
import mimetypes
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

import config
import export_images
import issues_store as st

OUT_ROOT = "jira-images"
MANIFEST = "manifest.json"
TIMEOUT = 60
TOKEN_URL = "https://id.atlassian.com/manage-profile/security/api-tokens"

HTTP_HINTS = {
    401: "Jira rejected the email/token. Check JIRA_EMAIL and JIRA_API_TOKEN; "
         "your organisation may also block API tokens.",
    403: "Your account can't add attachments to this ticket (or attachments are "
         "disabled in this project).",
    404: "Ticket not found, or your account can't see it.",
    413: "File is larger than this Jira site allows.",
}


class JiraError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


# ---------------------------------------------------------------------------
# HTTP
# ---------------------------------------------------------------------------

def credentials(env=None):
    env = os.environ if env is None else env
    email, token = env.get("JIRA_EMAIL", "").strip(), env.get("JIRA_API_TOKEN", "").strip()
    missing = [n for n, v in (("JIRA_EMAIL", email), ("JIRA_API_TOKEN", token)) if not v]
    if missing:
        raise JiraError(None, f"Missing {', '.join(missing)}. Create a token at {TOKEN_URL}, "
                              "set both as user environment variables, then restart Claude.")
    return email, token


def site_url(cfg):
    site = (cfg.get("jira_site") or config.DEFAULT_JIRA_SITE).rstrip("/")
    if urllib.parse.urlparse(site).scheme != "https":
        raise JiraError(None, f"jira_site must be an https URL, got {site!r}")
    return site


class Jira:
    """Minimal Jira Cloud client. `opener` is injectable for tests."""

    def __init__(self, site, email, token, opener=None):
        self.site = site
        raw = f"{email}:{token}".encode()
        self._auth = "Basic " + base64.b64encode(raw).decode()
        self._open = opener or (lambda req: urllib.request.urlopen(req, timeout=TIMEOUT))

    def _call(self, method, path, body=None, headers=None):
        req = urllib.request.Request(self.site + path, data=body, method=method)
        req.add_header("Authorization", self._auth)
        req.add_header("Accept", "application/json")
        for k, v in (headers or {}).items():
            req.add_header(k, v)
        try:
            with self._open(req) as resp:
                data = resp.read()
        except urllib.error.HTTPError as e:
            hint = HTTP_HINTS.get(e.code, "")
            raise JiraError(e.code, f"HTTP {e.code} on {method} {path}. {hint}".strip()) from None
        except urllib.error.URLError as e:
            raise JiraError(None, f"Could not reach {self.site}: {e.reason}") from None
        return json.loads(data or b"null")

    def myself(self):
        return self._call("GET", "/rest/api/3/myself")

    def attachment_names(self, key):
        data = self._call("GET", f"/rest/api/3/issue/{urllib.parse.quote(key)}?fields=attachment")
        return {a.get("filename") for a in (data.get("fields") or {}).get("attachment") or []}

    def description_wiki(self, key):
        """Description as wiki markup (API v2), where !file! embeds an attachment."""
        data = self._call("GET", f"/rest/api/2/issue/{urllib.parse.quote(key)}?fields=description")
        return (data.get("fields") or {}).get("description") or ""

    def set_description_wiki(self, key, text):
        body = json.dumps({"fields": {"description": text}}).encode()
        return self._call("PUT", f"/rest/api/2/issue/{urllib.parse.quote(key)}", body=body,
                          headers={"Content-Type": "application/json"})

    def attach(self, key, path):
        body, ctype = multipart(path)
        return self._call("POST", f"/rest/api/3/issue/{urllib.parse.quote(key)}/attachments",
                          body=body, headers={"Content-Type": ctype,
                                              "X-Atlassian-Token": "no-check"})


def multipart(path):
    path = Path(path)
    boundary = uuid.uuid4().hex
    mime = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    head = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; "
            f"filename=\"{path.name}\"\r\nContent-Type: {mime}\r\n\r\n").encode()
    body = head + path.read_bytes() + f"\r\n--{boundary}--\r\n".encode()
    return body, f"multipart/form-data; boundary={boundary}"


# ---------------------------------------------------------------------------
# Plan / upload
# ---------------------------------------------------------------------------

def load_manifest(folder):
    path = Path(folder) / MANIFEST
    if not path.is_file():
        raise JiraError(None, f"No {MANIFEST} in {folder}. Run export_images.py first.")
    return json.loads(path.read_text("utf-8"))["images"]


def build_plan(client, folder, images):
    """Group images by ticket; mark ones already attached. Images with no key are listed apart."""
    plan, no_key = {}, []
    for img in images:
        if not img.get("jira_key"):
            no_key.append(img["name"])
            continue
        plan.setdefault(img["jira_key"], []).append(img)
    tickets = []
    for key, imgs in plan.items():
        existing = client.attachment_names(key)
        tickets.append({
            "key": key,
            "issue_id": imgs[0]["issue_id"],
            "upload": [i["name"] for i in imgs if i["name"] not in existing],
            "already": [i["name"] for i in imgs if i["name"] in existing],
            "missing": [i["name"] for i in imgs if not (Path(folder) / i["name"]).is_file()],
            "images": [{k: i.get(k) for k in ("name", "number", "caption", "src")} for i in imgs],
        })
    return {"tickets": tickets, "no_key": no_key}


def upload(client, folder, plan):
    for t in plan["tickets"]:
        t["uploaded"], t["failed"] = [], []
        for name in t["upload"]:
            if name in t["missing"]:
                t["failed"].append({"name": name, "error": "file missing from folder"})
                continue
            try:
                client.attach(t["key"], Path(folder) / name)
                t["uploaded"].append(name)
            except JiraError as e:
                t["failed"].append({"name": name, "error": str(e)})
                if e.status in (401, 403, 404):
                    # Same answer for the rest of this ticket; don't hammer it.
                    for rest in t["upload"][t["upload"].index(name) + 1:]:
                        t["failed"].append({"name": rest, "error": "skipped after error"})
                    break
    return plan


SHOT_MARK = "Screenshot {n:02d} (attached)"
LEGACY_MARK = "Selected screenshot (local)"
SECTION = "h3. Screenshots"


def embed_markup(name):
    return f"!{name}|thumbnail!"


def embed_description(desc, images):
    """Return (new_text, embedded_names, how) placing each image in the description.

    An image goes where its evidence line says "Screenshot NN (attached)", or on
    an older ticket where the line names its local file path. Anything without a
    marker is listed under a Screenshots heading at the end. Images already shown
    are left alone, so running twice changes nothing."""
    text, how, rest = desc or "", {}, []
    for img in images:
        tag = embed_markup(img["name"])
        if f"!{img['name']}" in text:
            how[img["name"]] = "already"
            continue
        mark = SHOT_MARK.format(n=img["number"])
        if mark in text:
            text = text.replace(mark, f"Screenshot {img['number']:02d}: {tag}", 1)
            how[img["name"]] = "inline"
            continue
        rest.append(img)
    if rest:
        lines, left = text.split("\n"), []
        for img in rest:
            src = (img.get("src") or "").replace("\\", "/")
            for i, line in enumerate(lines):
                at = line.find(LEGACY_MARK)
                if at >= 0 and src and src in line.replace("\\", ""):
                    lines[i] = line[:at] + f"Screenshot {img['number']:02d}: {embed_markup(img['name'])}"
                    how[img["name"]] = "inline"
                    break
            else:
                left.append(img)
        text = "\n".join(lines)
        if left:
            block = [SECTION] if SECTION not in text else []
            for img in left:
                block.append(f"Screenshot {img['number']:02d} — {img.get('caption') or ''}".rstrip(" —"))
                block.append(embed_markup(img["name"]))
                how[img["name"]] = "appended"
            text = text.rstrip() + "\n\n" + "\n".join(block) + "\n"
    return text, [n for n, h in how.items() if h != "already"], how


def embed(client, folder, plan, *, write):
    """Show attached screenshots inside each ticket's description.

    Saves the original description to <folder>/description-backup/<KEY>.txt
    before the first change, then reads it back to confirm."""
    backup_dir = Path(folder) / "description-backup"
    for t in plan["tickets"]:
        attached = set(t["already"]) | set(t.get("uploaded", t["upload"] if not write else []))
        images = [i for i in t["images"] if i["name"] in attached]
        t["embed"] = {"placed": {}, "changed": False, "verified": None}
        if not images:
            continue
        try:
            before = client.description_wiki(t["key"])
            after, changed, how = embed_description(before, images)
            t["embed"].update(placed=how, changed=bool(changed))
            if not (write and changed):
                continue
            backup_dir.mkdir(parents=True, exist_ok=True)
            backup = backup_dir / f"{t['key']}.txt"
            if not backup.exists():
                backup.write_text(before, "utf-8")
            client.set_description_wiki(t["key"], after)
            now = client.description_wiki(t["key"])
            t["embed"]["verified"] = all(i["name"] in now for i in images)
        except JiraError as e:
            t["embed"]["error"] = str(e)
    return plan


def record(doc, plan):
    """Write attachment names onto each issue's jira block; clear the manual-paste note."""
    for t in plan["tickets"]:
        iss = st.find_issue(doc, t["issue_id"])
        if iss is None:
            continue
        jira = iss.setdefault("jira", {})
        on_ticket = sorted(set(jira.get("attachments", [])) | set(t["already"])
                           | set(t.get("uploaded", [])))
        jira["attachments"] = on_ticket
        emb = t.get("embed") or {}
        if emb.get("verified"):
            jira["embedded_screenshots"] = sorted(emb["placed"])
        if not t.get("failed") and not emb.get("error") and emb.get("verified") is not False:
            ops = [o for o in jira.get("pending_operations", [])
                   if "screenshot" not in str(o).lower()]
            if ops:
                jira["pending_operations"] = ops
            else:
                jira.pop("pending_operations", None)
    return doc


def main(argv=None, *, opener=None, env=None):
    p = argparse.ArgumentParser(description="Upload a session's screenshots to its Jira tickets.")
    p.add_argument("--project", help="session under projects/")
    p.add_argument("--folder", help=f"default: {OUT_ROOT}/<project>/")
    p.add_argument("--check", action="store_true", help="verify credentials and exit")
    p.add_argument("--yes", action="store_true", help="upload and embed (default is a dry run)")
    p.add_argument("--no-embed", action="store_true",
                   help="attach only; leave ticket descriptions unchanged")
    p.add_argument("--only", nargs="+", metavar="FILE",
                   help="limit to these file names from the folder")
    p.add_argument("--json", action="store_true")
    args = p.parse_args(argv)
    if not args.check and not args.project:
        p.error("--project is required unless --check")

    cfg = config.load_config(project=args.project)[0] if args.project else {}
    out = {}
    try:
        email, token = credentials(env)
        client = Jira(site_url(cfg), email, token, opener=opener)
        me = client.myself()
        out["account"] = me.get("displayName") or me.get("emailAddress") or "ok"
        out["site"] = client.site
        if args.check:
            return _emit(args, out, f"Jira upload ready: {out['account']} on {out['site']}")
        folder = Path(args.folder) if args.folder else Path(OUT_ROOT) / args.project
        issues_path = config.resolve_issues_path(None, cfg)
        # Refresh the folder so file names carry the ticket keys recorded so far.
        export_images.export(st.load(issues_path), folder)
        images = load_manifest(folder)
        if args.only:
            unknown = sorted(set(args.only) - {i["name"] for i in images})
            if unknown:
                raise JiraError(None, f"Not in {folder}: {', '.join(unknown)}")
            images = [i for i in images if i["name"] in set(args.only)]
        plan = build_plan(client, folder, images)
        out.update(plan, folder=str(folder.resolve()), dry_run=not args.yes,
                   no_embed=args.no_embed)
        if args.yes:
            upload(client, folder, plan)
        if not args.no_embed:
            embed(client, folder, plan, write=args.yes)
        if args.yes:
            st.save(issues_path, record(st.load(issues_path), plan))
    except (JiraError, OSError) as e:
        out["error"] = str(e)
        _emit(args, out, f"Error: {e}")
        return 1
    failed = sum(len(t.get("failed", [])) + bool((t.get("embed") or {}).get("error"))
                 + ((t.get("embed") or {}).get("verified") is False) for t in out["tickets"])
    _emit(args, out, _summary(out))
    return 1 if failed else 0


def _summary(out):
    lines = [f"{'Dry run' if out['dry_run'] else 'Uploaded'} — {out['account']} on {out['site']}"]
    for t in out["tickets"]:
        done = t.get("uploaded", t["upload"])
        lines.append(f"  {t['key']}: {len(done)} {'to upload' if out['dry_run'] else 'uploaded'}, "
                     f"{len(t['already'])} already attached")
        for f in t.get("failed", []):
            lines.append(f"    FAILED {f['name']}: {f['error']}")
        emb = t.get("embed")
        if emb:
            counts = {}
            for h in emb["placed"].values():
                counts[h] = counts.get(h, 0) + 1
            if counts:
                verb = "would show" if out["dry_run"] else "shows"
                lines.append(f"    description {verb}: " + ", ".join(
                    f"{v} {k}" for k, v in sorted(counts.items())))
            if emb.get("verified") is False:
                lines.append("    FAILED description check: images not found on read-back")
            if emb.get("error"):
                lines.append(f"    FAILED description: {emb['error']}")
    if out["no_key"]:
        lines.append(f"  No ticket yet (skipped): {', '.join(out['no_key'])}")
    if out["dry_run"]:
        lines.append("Re-run with --yes to upload" + ("." if out.get("no_embed") else
                                                     " and place images in descriptions."))
    return "\n".join(lines)


def _emit(args, out, text):
    print(json.dumps(out, indent=2) if args.json else text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
