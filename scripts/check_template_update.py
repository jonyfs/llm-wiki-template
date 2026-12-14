#!/usr/bin/env python3
"""Tell a notebook whether the LLM Wiki Template has a newer release, and what changed.

    check_template_update.py                 report: your release, the newest one, and the changelog in between
    check_template_update.py --quiet         print only when a newer release exists (for session start and hooks)
    check_template_update.py --format json   the same facts for a program or an assistant
    check_template_update.py --format markdown --exit-code   for the scheduled workflow that opens an issue

It reads `.agents/template.lock` to learn which template commit this notebook started from, clones the template's
history (no file contents) into a temporary folder with `git`, and compares that commit with the template's release
tags. A copy without a lock file is placed by looking for the release commits in its own git history. It changes
nothing in the notebook: the only file it writes is a small cache inside `.git/`, so a session start does not reach
the network more than once a day. It sends nothing about the notebook anywhere; it only downloads from the template.

Applying an update is a separate step: `bash scripts/update-llm-wiki.sh` (dry run first) or the `wiki-update` skill.

Environment: TEMPLATE_URL overrides where the template comes from (the lock file's `template=` line is the default).
LLM_WIKI_NO_UPDATE_CHECK=1 turns the `--quiet` check off. Needs git and Python 3.9 or newer.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path

DEFAULT_TEMPLATE_URL = "https://github.com/jonyfs/llm-wiki-template.git"
LOCK = ".agents/template.lock"
CACHE_NAME = "llm-wiki-template-check.json"
CACHE_VERSION = 1
FAILURE_MAX_AGE_HOURS = 1.0
TAG_RE = re.compile(r"^v(\d+)\.(\d+)\.(\d+)$")
HEADING_RE = re.compile(r"^## \[(\d+\.\d+\.\d+)\](?:\s*-\s*(\S+))?\s*$")
CONTROL_RE = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")
TEXT_CHANGELOG_LINES = 120


class CheckFailed(Exception):
    """The template could not be reached or read."""


def git(cwd: Path | None, *args: str, timeout: int = 120) -> str:
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}
    try:
        done = subprocess.run(["git", *args], cwd=cwd, env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)
    except FileNotFoundError as exc:
        raise CheckFailed("git is required") from exc
    except subprocess.TimeoutExpired as exc:
        raise CheckFailed("git took too long to answer") from exc
    if done.returncode != 0:
        raise CheckFailed((done.stderr or done.stdout).strip().splitlines()[-1] if (done.stderr or done.stdout).strip() else f"git {args[0]} failed")
    return done.stdout.strip()


def git_ok(cwd: Path | None, *args: str) -> bool:
    try:
        git(cwd, *args)
    except CheckFailed:
        return False
    return True


def read_lock(root: Path) -> dict[str, str]:
    path = root / LOCK
    if not path.is_file():
        return {}
    values: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        key, sep, value = line.strip().partition("=")
        if sep and key not in values:
            values[key] = value.strip()
    return values


def version_tuple(version: str) -> tuple[int, int, int]:
    major, minor, patch = version.split(".")
    return int(major), int(minor), int(patch)


def clean(text: str) -> str:
    """Changelog text comes from the network and ends up in a terminal or an assistant's context."""
    return CONTROL_RE.sub("", text)


def changelog_sections(text: str) -> dict[str, dict[str, str]]:
    sections: dict[str, dict[str, str]] = {}
    current: str | None = None
    lines: list[str] = []
    for line in clean(text).splitlines():
        heading = HEADING_RE.match(line)
        if line.startswith("## "):
            if current is not None:
                sections[current]["body"] = "\n".join(lines).strip()
            current, lines = None, []
            if heading:
                current = heading.group(1)
                sections[current] = {"date": heading.group(2) or "", "body": ""}
            continue
        if current is not None:
            lines.append(line.rstrip())
    if current is not None:
        sections[current]["body"] = "\n".join(lines).strip()
    return sections


def web_base(url: str) -> str:
    match = re.match(r"^(?:https://github\.com/|git@github\.com:)([\w.-]+/[\w.-]+?)(?:\.git)?/?$", url)
    return f"https://github.com/{match.group(1)}" if match else ""


def remove_tree(path: Path) -> None:
    def retry(func, target, _exc):  # git marks pack files read-only, which stops rmtree on Windows
        try:
            os.chmod(target, stat.S_IWRITE)
            func(target)
        except OSError:
            pass

    if sys.version_info >= (3, 12):
        shutil.rmtree(path, onexc=retry)
    else:
        shutil.rmtree(path, onerror=retry)


def fetch_template(url: str, tmp: Path) -> Path:
    clone = tmp / "t"
    try:
        git(None, "clone", "--quiet", "--bare", "--filter=blob:none", "--", url, str(clone))
    except CheckFailed:
        if clone.exists():
            remove_tree(clone)
        git(None, "clone", "--quiet", "--bare", "--", url, str(clone))
    return clone


def release_tags(clone: Path) -> list[tuple[tuple[int, int, int], str, str]]:
    """Release tags as (version tuple, tag name, commit), newest first."""
    found = []
    for name in git(clone, "tag", "--list", "v*").splitlines():
        name = name.strip()
        if not TAG_RE.match(name):
            continue
        try:
            commit = git(clone, "rev-parse", "--verify", "--quiet", f"{name}^{{commit}}")
        except CheckFailed:
            continue
        found.append((version_tuple(name[1:]), name, commit))
    return sorted(found, reverse=True)


def check(root: Path, url: str, lock_ref: str) -> dict:
    """Compare this notebook's base with the template's releases. Reaches the network."""
    tmp = Path(tempfile.mkdtemp(prefix="llm-wiki-check-"))
    try:
        clone = fetch_template(url, tmp)
        tags = release_tags(clone)
        result: dict = {
            "template": url,
            "base_ref": lock_ref,
            "base_known": False,
            "current": None,
            "latest": tags[0][1][1:] if tags else None,
            "latest_tag": tags[0][1] if tags else None,
            "update_available": False,
            "releases": [],
            "unreleased_commits": None,
            "changelog_url": "",
        }
        if not tags:
            return result

        if lock_ref and git_ok(clone, "cat-file", "-e", f"{lock_ref}^{{commit}}"):
            result["base_known"] = True
            for version, _name, commit in tags:
                if git_ok(clone, "merge-base", "--is-ancestor", commit, lock_ref):
                    result["current"] = ".".join(map(str, version))
                    break
            try:
                default = git(clone, "rev-parse", "--verify", "--quiet", "HEAD^{commit}")
                result["unreleased_commits"] = int(git(clone, "rev-list", "--count", f"{lock_ref}..{default}"))
            except (CheckFailed, ValueError):
                pass
        elif not lock_ref and git_ok(root, "rev-parse", "--verify", "--quiet", "HEAD^{commit}"):
            # A clone or fork without a lock file: its own history holds the template's release commits.
            for version, _name, commit in tags:
                if git_ok(root, "merge-base", "--is-ancestor", commit, "HEAD"):
                    result["base_known"] = True
                    result["current"] = ".".join(map(str, version))
                    break

        current = version_tuple(result["current"]) if result["current"] else None
        if result["base_known"]:
            newer = [t for t in tags if current is None or t[0] > current]
        else:
            newer = tags[:1]
        result["update_available"] = bool(newer)

        sections: dict[str, dict[str, str]] = {}
        try:
            sections = changelog_sections(git(clone, "show", f"{tags[0][1]}:CHANGELOG.md"))
        except CheckFailed:
            pass
        for version, name, _commit in newer:
            number = ".".join(map(str, version))
            section = sections.get(number, {})
            result["releases"].append({"version": number, "tag": name, "date": section.get("date", ""), "changes": section.get("body", "")})
        base = web_base(url)
        if base:
            result["changelog_url"] = f"{base}/blob/{tags[0][1]}/CHANGELOG.md"
        return result
    finally:
        remove_tree(tmp)


def cache_path(root: Path) -> Path | None:
    try:
        path = Path(git(root, "rev-parse", "--git-path", CACHE_NAME))
    except CheckFailed:
        return None
    return path if path.is_absolute() else root / path


def load_cache(path: Path | None, key: dict, max_age_hours: float) -> dict | None:
    if path is None or max_age_hours <= 0 or not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or data.get("key") != key:
        return None
    limit = min(max_age_hours, FAILURE_MAX_AGE_HOURS) if data.get("error") else max_age_hours
    age = time.time() - float(data.get("checked_at", 0))
    if age < 0 or age > limit * 3600:
        return None
    return data


def save_cache(path: Path | None, data: dict) -> None:
    if path is None:
        return
    try:
        path.write_text(json.dumps(data), encoding="utf-8")
    except OSError:
        pass


def headline(result: dict) -> str:
    latest = result["latest"]
    if result["current"]:
        return f"LLM Wiki Template {latest} is available. This notebook is on {result['current']}."
    if result["base_known"]:
        return f"LLM Wiki Template {latest} is available. This notebook started before the first numbered release."
    return f"The newest LLM Wiki Template release is {latest}. This notebook does not record which version it started from."


def how_to_update(result: dict) -> list[str]:
    return [
        "To see what would change here, without changing anything:",
        f"  bash scripts/update-llm-wiki.sh --ref {result['latest_tag']}",
        "Or ask your assistant to run /wiki-update. It shows the plan and asks before it applies anything.",
    ]


def render_text(result: dict, quiet: bool) -> str:
    if not result["latest"]:
        return "" if quiet else "The template has no numbered release yet."
    if not result["update_available"]:
        if quiet:
            return ""
        lines = [f"This notebook is on the newest LLM Wiki Template release ({result['latest']})."]
        if result["unreleased_commits"]:
            lines.append(f"The template has {result['unreleased_commits']} newer commits that are not in a release yet.")
        return "\n".join(lines)
    if quiet:
        return "\n".join([
            headline(result),
            "Run `python3 scripts/check_template_update.py` to read what changed, or ask your assistant to run /wiki-update.",
        ])
    lines = [headline(result), ""]
    body: list[str] = []
    for release in result["releases"]:
        body.append(f"## {release['version']}" + (f" ({release['date']})" if release["date"] else ""))
        body.extend((release["changes"] or "No changelog entry.").splitlines())
        body.append("")
    if len(body) > TEXT_CHANGELOG_LINES:
        body = body[:TEXT_CHANGELOG_LINES] + ["[...]", ""]
        if result["changelog_url"]:
            body[-2] = f"[...] The rest is at {result['changelog_url']}"
    lines.extend(body)
    lines.extend(how_to_update(result))
    return "\n".join(lines)


def render_markdown(result: dict) -> str:
    """First line is a title, for the workflow that opens an issue. Empty when there is nothing new."""
    if not result["update_available"]:
        return ""
    lines = [f"LLM Wiki Template {result['latest']} is available", "", headline(result), ""]
    for release in result["releases"]:
        lines.append(f"## {release['version']}" + (f" ({release['date']})" if release["date"] else ""))
        lines.append("")
        lines.append(release["changes"] or "No changelog entry.")
        lines.append("")
    lines.append("## How to update")
    lines.append("")
    lines.append("Open this notebook with your assistant and ask it to run `/wiki-update`. It shows the plan first, never touches `raw/` or your wiki pages, and asks before it applies anything. By hand, the dry run is:")
    lines.append("")
    lines.append("```sh")
    lines.append(f"bash scripts/update-llm-wiki.sh --ref {result['latest_tag']}")
    lines.append("```")
    lines.append("")
    if result["changelog_url"]:
        lines.append(f"Full changelog: {result['changelog_url']}")
        lines.append("")
    lines.append("Close this issue if you do not want this release. It is not opened again for the same version.")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Report whether the LLM Wiki Template has a newer release than this notebook.")
    parser.add_argument("--root", default=".", help="notebook folder (default: the current folder)")
    parser.add_argument("--quiet", action="store_true", help="print only when a newer release exists; stay silent when the check cannot run")
    parser.add_argument("--format", choices=("text", "json", "markdown"), default="text")
    parser.add_argument("--exit-code", action="store_true", help="exit with status 1 when a newer release exists")
    parser.add_argument("--max-age-hours", type=float, default=24.0, help="reuse the last answer when it is newer than this (default: 24)")
    parser.add_argument("--no-cache", action="store_true", help="always ask the template, and do not save the answer")
    parser.add_argument("--template-url", default=None, help="where the template comes from (default: the lock file, then GitHub)")
    args = parser.parse_args(argv)

    if args.quiet and os.environ.get("LLM_WIKI_NO_UPDATE_CHECK"):
        return 0
    root = Path(args.root).resolve()
    if not (root / "AGENTS.md").is_file() or not (root / "wiki").is_dir():
        if args.quiet:
            return 0
        print("error: this does not look like an LLM wiki notebook (AGENTS.md and wiki/ are expected)", file=sys.stderr)
        return 2

    lock = read_lock(root)
    url = args.template_url or os.environ.get("TEMPLATE_URL") or lock.get("template") or DEFAULT_TEMPLATE_URL
    lock_ref = lock.get("ref", "")
    if not re.fullmatch(r"[0-9a-fA-F]{7,64}", lock_ref):
        lock_ref = ""

    if not lock:
        try:
            origin = git(root, "remote", "get-url", "origin")
        except CheckFailed:
            origin = ""
        if "jonyfs/llm-wiki-template" in origin:
            if not args.quiet:
                print("This is the template repository itself, not a notebook made from it.")
            return 0

    key = {"version": CACHE_VERSION, "template": url, "base": lock_ref or "no-lock"}
    path = None if args.no_cache else cache_path(root)
    cached = load_cache(path, key, args.max_age_hours)
    if cached is not None:
        data = cached
    else:
        try:
            data = {"key": key, "checked_at": time.time(), "result": check(root, url, lock_ref)}
        except CheckFailed as exc:
            data = {"key": key, "checked_at": time.time(), "error": clean(str(exc))}
        save_cache(path, data)

    if data.get("error"):
        if args.quiet:
            return 0
        print(f"error: could not check the template at {url}: {data['error']}", file=sys.stderr)
        return 2

    result = data["result"]
    result["checked_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(data["checked_at"]))
    result["from_cache"] = cached is not None
    if args.format == "json":
        out = json.dumps(result, indent=2)
    elif args.format == "markdown":
        out = render_markdown(result)
    else:
        out = render_text(result, args.quiet)
        if out and cached is not None and not args.quiet:
            out += f"\n\n(Checked at {result['checked_at']}. Pass --no-cache to ask the template again.)"
    if out:
        print(out)
    return 1 if args.exit_code and result["update_available"] else 0


if __name__ == "__main__":
    sys.exit(main())
