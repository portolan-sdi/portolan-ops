#!/usr/bin/env python3
"""Validate sync/manifest.yml.

Checks that the manifest parses, every src path exists in this repo, every
target has a well-formed owner/name repo and a non-empty dest, modes are
known, block-mode sources carry the ops-sync markers, no two entries
write the same (repo, dest) pair, every auto_merge repo and
extra_branches repo is one the sync writes to, and no retired path is one
the sync still writes.

    python3 scripts/check_manifest.py
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
MANIFEST = ROOT / "sync" / "manifest.yml"
REPO_RE = re.compile(r"^[\w.-]+/[\w.-]+$")
MODES = {"copy", "block", "block-end", "merge-json"}


def main() -> int:
    errors: list[str] = []
    try:
        data = yaml.safe_load(MANIFEST.read_text(encoding="utf-8"))
    except yaml.YAMLError as e:
        print(f"manifest does not parse: {e}", file=sys.stderr)
        return 1

    entries = (data or {}).get("sync")
    if not isinstance(entries, list) or not entries:
        print("manifest has no 'sync' entry list", file=sys.stderr)
        return 1

    seen: set[tuple[str, str]] = set()
    for i, entry in enumerate(entries):
        where = f"sync[{i}]"
        src = entry.get("src")
        if not src or not (ROOT / src).is_file():
            errors.append(f"{where}: src missing on disk: {src!r}")
        mode = entry.get("mode", "copy")
        if mode not in MODES:
            errors.append(f"{where}: unknown mode {mode!r}")
        if mode in ("block", "block-end") and src and (ROOT / src).is_file():
            text = (ROOT / src).read_text(encoding="utf-8")
            if "ops-sync:begin" not in text or "ops-sync:end" not in text:
                errors.append(f"{where}: block src lacks ops-sync markers")
        targets = entry.get("targets")
        if not isinstance(targets, list) or not targets:
            errors.append(f"{where}: no targets")
            continue
        for j, target in enumerate(targets):
            twhere = f"{where}.targets[{j}]"
            repo = target.get("repo", "")
            dest = target.get("dest", "")
            if not REPO_RE.match(repo):
                errors.append(f"{twhere}: bad repo {repo!r}")
            if not dest or dest.startswith("/") or ".." in dest:
                errors.append(f"{twhere}: bad dest {dest!r}")
            key = (repo, dest)
            if key in seen:
                errors.append(f"{twhere}: duplicate write to {repo}:{dest}")
            seen.add(key)

    # auto_merge names repos whose sync PR merges itself once their checks
    # pass. A name the fan-out never writes to would arm nothing, so it is
    # a typo rather than a preference.
    targets = {repo for repo, _ in seen}
    auto_merge = (data or {}).get("auto_merge", [])
    if not isinstance(auto_merge, list):
        errors.append("auto_merge: expected a list of owner/name repos")
        auto_merge = []
    for i, repo in enumerate(auto_merge):
        where = f"auto_merge[{i}]"
        if not isinstance(repo, str) or not REPO_RE.match(repo):
            errors.append(f"{where}: bad repo {repo!r}")
        elif repo not in targets:
            errors.append(f"{where}: {repo} is not a sync target")

    # extra_branches names branches the drift report reads besides each
    # repo's default branch. A repo the fan-out never writes to would be
    # reported against nothing, so it is a typo.
    extra = (data or {}).get("extra_branches", {})
    branch_count = 0
    if not isinstance(extra, dict):
        errors.append("extra_branches: expected a map of owner/name to branches")
        extra = {}
    for repo, branches in extra.items():
        where = f"extra_branches[{repo!r}]"
        if not isinstance(repo, str) or not REPO_RE.match(repo):
            errors.append(f"{where}: bad repo {repo!r}")
        elif repo not in targets:
            errors.append(f"{where}: {repo} is not a sync target")
        if not isinstance(branches, list) or not branches:
            errors.append(f"{where}: expected a non-empty list of branches")
            continue
        for i, branch in enumerate(branches):
            if not isinstance(branch, str) or not branch.strip():
                errors.append(f"{where}[{i}]: bad branch {branch!r}")
        branch_count += len(branches)

    # retired names paths ops no longer ships. Sync deletes each one from
    # the repos listed. A path the sync also writes there would be copied
    # and deleted in one run, so that is a mistake in one of the two lists.
    retired = (data or {}).get("retired") or []
    deletes = 0
    if not isinstance(retired, list):
        errors.append("retired: expected a list of {path, repos} entries")
        retired = []
    for i, entry in enumerate(retired):
        where = f"retired[{i}]"
        path = entry.get("path", "") if isinstance(entry, dict) else ""
        repos = entry.get("repos") if isinstance(entry, dict) else None
        if not path or path.startswith("/") or ".." in path:
            errors.append(f"{where}: bad path {path!r}")
        if not isinstance(repos, list) or not repos:
            errors.append(f"{where}: expected a non-empty list of repos")
            continue
        for j, repo in enumerate(repos):
            if not isinstance(repo, str) or not REPO_RE.match(repo):
                errors.append(f"{where}.repos[{j}]: bad repo {repo!r}")
            elif (repo, path) in seen:
                errors.append(f"{where}.repos[{j}]: sync still writes {repo}:{path}")
        deletes += len(repos)

    if errors:
        print("\n".join(errors), file=sys.stderr)
        return 1
    print(
        f"manifest ok: {len(entries)} entries, {len(seen)} writes, "
        f"{deletes} retired, "
        f"{len(auto_merge)} auto-merge repos, "
        f"{branch_count} extra branches"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
