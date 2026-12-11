#!/usr/bin/env python3
"""Fan out synced files to downstream repos as ops-sync pull requests.

Reads sync/manifest.yml, groups entries by target repo, and for each repo:
clones it shallowly, applies the file copies (or block splices), and, when
the result differs from the default branch, force-pushes an `ops-sync`
branch and ensures a single open PR for it. Re-runs update the same branch
and PR. Nothing is ever pushed to a default branch.

Paths listed under `retired` are deleted from their repos in the same PR,
so a file ops stops shipping does not linger downstream.

Repos listed under `auto_merge` in the manifest also get GitHub's
auto-merge armed on that PR, so their own required checks decide when it
lands. See auto_merge_decision for what disqualifies a run.

Usage:

    python3 scripts/sync.py --dry-run          # plan only, no clones pushed
    python3 scripts/sync.py                    # full run (needs gh auth)
    python3 scripts/sync.py --repo portolan-sdi/.github   # one target only

Requires: git, gh (authenticated with repo scope on the org), PyYAML.
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
MANIFEST = ROOT / "sync" / "manifest.yml"
BRANCH = "ops-sync"
# The repo this script syncs from. It holds the originals, so it is
# never a target and never counts as an unmanaged repo.
SOURCE_REPO = "portolan-sdi/portolan-ops"
BLOCK_RE = re.compile(r"<!-- ops-sync:begin.*?-->.*?<!-- ops-sync:end -->", re.DOTALL)

# The command fragment that marks a hook entry as owned by ops. merge-json
# rewrites those and leaves every other entry in place.
OPS_HOOK = "writing_check.py"
PR_TITLE = "chore: sync shared files from portolan-ops"
OPS_COMMIT_URL = "https://github.com/portolan-sdi/portolan-ops/commit"
AUTO_MERGE_ATTEMPTS = 3
AUTO_MERGE_BACKOFF = 5.0
# GitHub refuses auto-merge for two reasons that clear on their own: the
# base branch moved under the PR, and the required checks have not been
# reported yet on a freshly pushed head. Every other refusal, such as a
# repo with allow_auto_merge off, is a standing fact and is reported once.
TRANSIENT_AUTO_MERGE_ERRORS = (
    "base branch was modified",
    "required status checks are expected",
)


class SyncError(Exception):
    """A per-repo failure that is not a subprocess error."""


def run(cmd: list[str], cwd: Path | None = None) -> str:
    result = subprocess.run(cmd, cwd=cwd, check=True, capture_output=True, text=True)
    return result.stdout.strip()


def porcelain_paths(status: str) -> list[str]:
    """Paths out of `git status --porcelain`.

    Slicing a fixed three characters looks right and is not. run() strips its
    output, so the first line loses the leading space that an unstaged
    modification carries, and the first path comes back missing a character.
    Split on the first run of whitespace instead.
    """
    paths = []
    for line in status.splitlines():
        parts = line.strip().split(maxsplit=1)
        if len(parts) != 2:
            continue
        path = parts[1]
        if " -> " in path:  # a rename reports both sides
            path = path.split(" -> ", 1)[1]
        paths.append(path.strip('"'))
    return paths


def ops_sha() -> str:
    """Short SHA of the ops checkout driving this sync, for provenance."""
    try:
        return run(["git", "rev-parse", "--short=12", "HEAD"], cwd=ROOT)
    except (subprocess.CalledProcessError, OSError):
        return "unknown"


def commit_message(sha: str) -> str:
    return f"{PR_TITLE}\n\nsource: portolan-sdi/portolan-ops@{sha}"


def pr_body(sha: str, dests: list[str], removed: list[str] | None = None) -> str:
    """Body for the sync PR, with the pull request template's sections.

    The file list sits in a fenced block, so a repo receiving twenty files
    gets as readable a body as one receiving two.

    The waiver checkbox stays unticked on purpose. Sync sometimes
    delivers workflow files, which do change behavior. The pasted
    manifest and the commit link carry the evidence instead.
    """
    count = len(dests)
    noun = "file" if count == 1 else "files"
    removed = sorted(removed or [])
    files = "\n".join([*sorted(dests), *(f"removed: {path}" for path in removed)])
    removal = ""
    if removed:
        gone = "file" if len(removed) == 1 else "files"
        removal = (
            f"It also removes {len(removed)} {gone} that portolan-ops no longer "
            "ships.\n\n"
        )
    return (
        "## What changed\n\n"
        f"Copies {count} {noun} into this repo from portolan-ops, which holds "
        "the org's shared policies, templates, and CI callers.\n\n"
        f"{removal}"
        "## Why\n\n"
        "These files are org ground truth. Change one by opening a pull "
        "request in portolan-ops. An edit made here is overwritten on the "
        "next run, and re-runs update this same branch.\n\n"
        "## Verification\n\n"
        "```\n"
        f"source: portolan-sdi/portolan-ops@{sha}\n"
        f"{files}\n"
        "```\n\n"
        f"{OPS_COMMIT_URL}/{sha}\n"
    )


def load_manifest() -> dict[str, list[dict]]:
    """Return {repo: [{src, dest, mode}, ...]}.

    A retired path becomes a "delete" item with no src.
    """
    data = yaml.safe_load(MANIFEST.read_text(encoding="utf-8"))
    by_repo: dict[str, list[dict]] = {}
    for entry in data["sync"]:
        src = entry["src"]
        mode = entry.get("mode", "copy")
        for target in entry["targets"]:
            by_repo.setdefault(target["repo"], []).append(
                {"src": src, "dest": target["dest"], "mode": mode}
            )
    for entry in data.get("retired") or []:
        for repo in entry["repos"]:
            by_repo.setdefault(repo, []).append(
                {"src": None, "dest": entry["path"], "mode": "delete"}
            )
    return by_repo


def load_auto_merge() -> set[str]:
    """Return the repos that opted in to auto-merge on their sync PR."""
    data = yaml.safe_load(MANIFEST.read_text(encoding="utf-8"))
    return set((data or {}).get("auto_merge") or [])


def load_extra_branches() -> dict[str, list[str]]:
    """Return {repo: [branch, ...]} for branches the drift report reads.

    Sync writes a repo's default branch alone. A long-lived release
    branch therefore keeps whatever synced files it forked with, and the
    default-branch report calls the repo clean while a half-synced
    release branch fails its own layout check. Naming the branch here
    makes that drift visible. It does not deliver anything to it.
    """
    data = yaml.safe_load(MANIFEST.read_text(encoding="utf-8"))
    branches = (data or {}).get("extra_branches") or {}
    return {repo: list(names) for repo, names in branches.items()}


def auto_merge_decision(
    repo: str,
    auto_merge_repos: set[str],
    required_checks: list[str],
    dry_run: bool,
) -> tuple[bool, str]:
    """Decide whether to arm auto-merge, and say why. Pure; no gh calls.

    A repo that never opted in keeps today's behavior. A dry run pushes
    nothing to merge. The last guard matters most: with no required status checks on the
    base branch, GitHub's auto-merge merges the PR on the spot, which
    throws away the CI signal the PR exists for.
    """
    if repo not in auto_merge_repos:
        return False, "not opted in"
    if dry_run:
        return False, "dry run"
    if not required_checks:
        return False, "base branch has no required status checks"
    return True, f"gated by {', '.join(required_checks)}"


def _gh_api_lines(path: str, jq: str) -> list[str]:
    try:
        out = run(["gh", "api", path, "--jq", jq])
    except subprocess.CalledProcessError:
        return []
    return [line.strip() for line in out.splitlines() if line.strip()]


def required_checks(repo: str, branch: str) -> list[str]:
    """Contexts the branch requires before a merge. Empty when it has none.

    Two places can hold the gate. Classic branch protection answers 404
    on an unprotected branch and needs administration:read to answer at
    all, so an unreadable answer counts as no gate and the caller skips
    auto-merge. Rulesets answer from contents:read, which is what the
    sync token already carries.
    """
    protection = _gh_api_lines(
        f"repos/{repo}/branches/{branch}/protection/required_status_checks",
        "[(.contexts // [])[], ((.checks // [])[] | .context)] | unique | .[]",
    )
    rules = _gh_api_lines(
        f"repos/{repo}/rules/branches/{branch}",
        '[.[] | select(.type == "required_status_checks")'
        " | .parameters.required_status_checks[]?.context] | unique | .[]",
    )
    return sorted(set(protection) | set(rules))


def branch_commit_subjects(repo: str, base: str) -> list[str]:
    """First lines of the commits the ops-sync branch has beyond base.

    Empty when the branch does not exist: the compare endpoint answers
    404 then, which _gh_api_lines reports as no lines.
    """
    return _gh_api_lines(
        f"repos/{repo}/compare/{base}...{BRANCH}",
        '.commits[].commit.message | split("\n")[0]',
    )


def foreign_commit_subjects(subjects: list[str]) -> list[str]:
    """Commit subjects that sync did not write.

    Every sync commit opens with PR_TITLE. Anything else on the branch
    is a person's work, and the force-push that follows would destroy
    it. Pure; no gh calls.
    """
    return [s for s in subjects if not s.startswith(PR_TITLE)]


def is_transient_auto_merge_error(error: str) -> bool:
    """True when a refusal is worth another attempt a few seconds later."""
    lowered = error.lower()
    return any(pattern in lowered for pattern in TRANSIENT_AUTO_MERGE_ERRORS)


def enable_auto_merge(
    repo: str,
    number: str,
    attempts: int = AUTO_MERGE_ATTEMPTS,
    sleep=time.sleep,
) -> str:
    """Arm auto-merge on one PR; return an error string, or "" on success.

    A repo with `allow_auto_merge` off rejects the command. That is one
    repo's setting, not a reason to fail the fan-out, so the error comes
    back as text for the summary line.

    A transient refusal buys a retry with a widening pause, because the
    force-push that precedes this call is what unsettles the base branch
    and the check list in the first place. The last error survives, so a
    run that exhausts its attempts still names what GitHub said.
    """
    error = ""
    for attempt in range(1, attempts + 1):
        try:
            run(["gh", "pr", "merge", "--repo", repo, "--auto", "--squash", number])
        except subprocess.CalledProcessError as e:
            error = (e.stderr or "").strip() or str(e)
            if attempt == attempts or not is_transient_auto_merge_error(error):
                return error
            sleep(AUTO_MERGE_BACKOFF * attempt)
        else:
            return ""
    return error


def extract_block(text: str) -> str:
    m = BLOCK_RE.search(text)
    if not m:
        raise SystemExit("source file has no ops-sync block markers; cannot splice")
    return m.group(0)


def merge_hooks(source: dict, target: dict) -> dict:
    """Splice the ops hooks into a repo's own Claude Code settings.

    A repo may run hooks of its own, so a wholesale copy would delete them.
    Ops owns exactly the entries whose command names OPS_HOOK. Those are
    dropped and rewritten on every run. Everything else is left alone, which
    is what makes a second run produce no diff.
    """
    out = json.loads(json.dumps(target)) if target else {}
    hooks = out.get("hooks", {})

    for event in list(hooks):
        groups = []
        for group in hooks[event]:
            kept = [
                h
                for h in group.get("hooks", [])
                if OPS_HOOK not in h.get("command", "")
            ]
            if kept:
                groups.append({**group, "hooks": kept})
        if groups:
            hooks[event] = groups
        else:
            del hooks[event]

    for event, groups in source.get("hooks", {}).items():
        hooks.setdefault(event, []).extend(json.loads(json.dumps(groups)))

    if hooks:
        out["hooks"] = hooks
    else:
        out.pop("hooks", None)
    return out


def apply_file(item: dict, repo_dir: Path) -> None:
    dest_path = repo_dir / item["dest"]
    if item["mode"] == "delete":
        dest_path.unlink(missing_ok=True)
        return
    src_path = ROOT / item["src"]
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    if item["mode"] == "copy":
        shutil.copyfile(src_path, dest_path)
        return
    if item["mode"] == "merge-json":
        source = json.loads(src_path.read_text(encoding="utf-8"))
        target: dict = {}
        if dest_path.exists():
            existing = dest_path.read_text(encoding="utf-8").strip()
            if existing:
                target = json.loads(existing)
        merged = merge_hooks(source, target)
        dest_path.write_text(
            json.dumps(merged, indent=2, sort_keys=False) + "\n", encoding="utf-8"
        )
        return
    # mode "block" or "block-end": replace the delimited region, keep the
    # rest. A dest without markers gets the block at the top ("block") or
    # the bottom ("block-end"). A missing dest gets the block only, so
    # first sync and re-sync produce the same managed region either way.
    block = extract_block(src_path.read_text(encoding="utf-8"))
    if dest_path.exists():
        dest_text = dest_path.read_text(encoding="utf-8")
        if BLOCK_RE.search(dest_text):
            new_text = BLOCK_RE.sub(lambda _: block, dest_text, count=1)
        elif item["mode"] == "block-end":
            new_text = dest_text.rstrip("\n") + "\n\n" + block + "\n"
        else:
            new_text = block + "\n\n" + dest_text
    else:
        new_text = block + "\n"
    dest_path.write_text(new_text, encoding="utf-8")


def split_dests(items: list[dict]) -> tuple[list[str], list[str]]:
    """The paths a sync writes, then the paths it deletes."""
    written = [item["dest"] for item in items if item["mode"] != "delete"]
    deleted = [item["dest"] for item in items if item["mode"] == "delete"]
    return written, deleted


def ignored_dests(repo_dir: Path, dests: list[str]) -> list[str]:
    """Synced paths that the target repo's .gitignore matches.

    `git add -A` skips an untracked ignored file, so the sync pull request
    leaves it out with no error. rashid ignores .claude/, for example.
    --no-index applies the patterns to tracked files too, because a
    tracked file that matches is lost the day someone deletes it.
    """
    if not dests:
        return []
    result = subprocess.run(
        ["git", "check-ignore", "--no-index", "--", *dests],
        cwd=repo_dir,
        capture_output=True,
        text=True,
        check=False,
    )
    # Exit 1 means no path matched. Anything above 1 is a git error. The
    # check only warns, so a git error warns too and the sync goes on.
    if result.returncode > 1:
        print(
            f"::warning::git check-ignore failed in {repo_dir}: "
            f"{result.stderr.strip()}",
            file=sys.stderr,
        )
        return []
    return [line for line in result.stdout.splitlines() if line.strip()]


def ignore_warning(repo: str, ignored: list[str]) -> str:
    """One summary suffix, and a workflow annotation on stderr."""
    if not ignored:
        return ""
    paths = ", ".join(ignored)
    print(
        f"::warning::{repo}: .gitignore matches synced {paths}. "
        "Sync cannot deliver an ignored file. Add a negation such as "
        "!.claude/hooks/ to that repo's .gitignore.",
        file=sys.stderr,
    )
    return f" (warning: .gitignore drops {paths})"


def open_pr_number(repo: str) -> str:
    """Number of the open ops-sync PR, or "" when there is none."""
    return run(
        [
            "gh",
            "pr",
            "list",
            "--repo",
            repo,
            "--head",
            BRANCH,
            "--state",
            "open",
            "--json",
            "number",
            "--jq",
            ".[0].number // empty",
        ]
    )


def sync_repo(
    repo: str,
    items: list[dict],
    dry_run: bool,
    auto_merge_repos: set[str] | None = None,
) -> str:
    """Sync one repo; return a one-line result for the summary."""
    with tempfile.TemporaryDirectory(prefix="ops-sync-") as tmp:
        repo_dir = Path(tmp) / "repo"
        run(["gh", "repo", "clone", repo, str(repo_dir), "--", "--depth=1"])
        default_branch = run(["git", "rev-parse", "--abbrev-ref", "HEAD"], cwd=repo_dir)
        run(["git", "checkout", "-B", BRANCH], cwd=repo_dir)

        for item in items:
            apply_file(item, repo_dir)

        warning = ignore_warning(repo, ignored_dests(repo_dir, split_dests(items)[0]))
        status = run(["git", "status", "--porcelain"], cwd=repo_dir)
        if not status:
            return f"{repo}: in sync, nothing to do{warning}"
        changed = porcelain_paths(status)
        if dry_run:
            return f"{repo}: would open/update PR ({', '.join(changed)}){warning}"

        # The push below rewrites the branch. Refuse when a person has
        # committed to it, since their fix would vanish without a trace.
        foreign = foreign_commit_subjects(branch_commit_subjects(repo, default_branch))
        if foreign:
            raise SyncError(
                f"ops-sync branch carries commits sync did not write: "
                f"{'; '.join(foreign)}. Land or drop them, then re-run."
            )

        sha = ops_sha()
        run(["git", "add", "-A"], cwd=repo_dir)
        run(
            ["git", "commit", "-m", commit_message(sha)],
            cwd=repo_dir,
        )
        run(["git", "push", "--force", "origin", BRANCH], cwd=repo_dir)

        number = open_pr_number(repo)
        if number:
            # Rewrite the body as well as the branch. A PR opened under an
            # older body format would otherwise carry that text forever,
            # failing a body check it can never pass on its own.
            run(
                [
                    "gh",
                    "pr",
                    "edit",
                    "--repo",
                    repo,
                    number,
                    "--title",
                    PR_TITLE,
                    "--body",
                    pr_body(sha, *split_dests(items)),
                ]
            )
            outcome = "updated existing PR branch and body"
        else:
            run(
                [
                    "gh",
                    "pr",
                    "create",
                    "--repo",
                    repo,
                    "--head",
                    BRANCH,
                    "--base",
                    default_branch,
                    "--title",
                    PR_TITLE,
                    "--body",
                    pr_body(sha, *split_dests(items)),
                ]
            )
            # Ask for the number rather than parsing it out of the URL
            # gh printed, so a warning line on stdout cannot mangle it.
            number = open_pr_number(repo)
            outcome = "opened PR"

    outcome += warning
    opted_in = auto_merge_repos or set()
    if repo not in opted_in:
        return f"{repo}: {outcome}"
    eligible, why = auto_merge_decision(
        repo,
        opted_in,
        required_checks(repo, default_branch),
        dry_run,
    )
    if not eligible:
        return f"{repo}: {outcome}, auto-merge skipped ({why})"
    error = enable_auto_merge(repo, number)
    if error:
        return f"{repo}: {outcome}, auto-merge refused ({error})"
    return f"{repo}: {outcome}, auto-merge armed ({why})"


def unmanaged_repos(managed: set[str]) -> list[str]:
    """Active org repos the manifest sends nothing to.

    A repo created outside the setup flow is invisible to sync until
    someone adds it, and nothing else looks. Private repos the token
    cannot see stay invisible here too; public ones always show up.

    SOURCE_REPO is dropped. Ops holds the files the manifest fans out,
    so it can never be a target of itself, and reporting it would keep
    the weekly run red on a line no edit can clear.
    """
    org = min(managed).split("/", 1)[0] if managed else "portolan-sdi"
    active = _gh_api_lines(
        f"orgs/{org}/repos?per_page=100",
        ".[] | select(.archived | not) | .full_name",
    )
    return sorted(set(active) - managed - {SOURCE_REPO})


def drift_repo(repo: str, items: list[dict], branch: str | None = None) -> str:
    """Report one branch of one repo as a markdown table row.

    branch None reads the default branch, which is the only branch sync
    writes, so that row also reports an open sync pull request. A named
    branch gets no such lookup: sync never opens a pull request there,
    and drift on it is a repo-side fix.
    """
    with tempfile.TemporaryDirectory(prefix="ops-drift-") as tmp:
        repo_dir = Path(tmp) / "repo"
        clone = ["gh", "repo", "clone", repo, str(repo_dir), "--", "--depth=1"]
        if branch:
            clone.append(f"--branch={branch}")
        run(clone)
        for item in items:
            apply_file(item, repo_dir)
        status = run(["git", "status", "--porcelain"], cwd=repo_dir)
    label = f"{repo} ({branch})" if branch else repo
    if not status:
        return f"| {label} | in sync | |"
    changed = ", ".join(porcelain_paths(status))
    if branch:
        return f"| {label} | drifted | {changed} |"
    open_prs = run(
        [
            "gh",
            "pr",
            "list",
            "--repo",
            repo,
            "--head",
            BRANCH,
            "--state",
            "open",
            "--json",
            "number",
            "--jq",
            "length",
        ]
    )
    state = "PR open" if open_prs != "0" else "drifted"
    return f"| {repo} | {state} | {changed} |"


def drift_report(by_repo: dict[str, list[dict]]) -> int:
    """Print the fleet drift table; non-zero when anything is off.

    Drift, a clone error, and an unmanaged repo all count. The exit
    code is what lets the workflow raise a tracking issue instead of
    whispering to a step summary.

    Each repo reports its default branch, then any branch named under
    extra_branches in the manifest.
    """
    extra = load_extra_branches()
    print("| Repo | State | Pending files |")
    print("|---|---|---|")
    problems = 0
    for repo, items in sorted(by_repo.items()):
        for branch in [None, *extra.get(repo, [])]:
            label = f"{repo} ({branch})" if branch else repo
            try:
                row = drift_repo(repo, items, branch)
            except subprocess.CalledProcessError as e:
                problems += 1
                print(f"| {label} | ERROR | {e.stderr.strip() or e} |")
                continue
            if "| in sync |" not in row:
                problems += 1
            print(row)
    missing = unmanaged_repos(set(by_repo))
    if missing:
        problems += 1
        print("\nActive repos the manifest sends nothing to:\n")
        for name in missing:
            print(f"- {name}")
    return 1 if problems else 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument(
        "--plan-only",
        action="store_true",
        help="print the grouped plan without cloning anything",
    )
    parser.add_argument(
        "--drift-report",
        action="store_true",
        help="markdown table of each repo's default branch vs ground truth",
    )
    parser.add_argument("--repo", help="sync only this owner/name target", default=None)
    args = parser.parse_args()

    by_repo = load_manifest()
    if args.drift_report:
        return drift_report(by_repo)
    if args.plan_only:
        for repo, items in sorted(by_repo.items()):
            print(f"{repo}:")
            for item in items:
                if item["mode"] == "delete":
                    print(f"  (removed) {item['dest']} (delete)")
                else:
                    print(f"  {item['src']} -> {item['dest']} ({item['mode']})")
        return 0
    if args.repo:
        if args.repo not in by_repo:
            raise SystemExit(f"{args.repo} is not in sync/manifest.yml")
        by_repo = {args.repo: by_repo[args.repo]}

    auto_merge_repos = load_auto_merge()
    failures = 0
    for repo, items in sorted(by_repo.items()):
        try:
            print(sync_repo(repo, items, args.dry_run, auto_merge_repos))
        except subprocess.CalledProcessError as e:
            failures += 1
            print(f"{repo}: FAILED — {e.stderr.strip() or e}", file=sys.stderr)
        except SyncError as e:
            failures += 1
            print(f"{repo}: FAILED — {e}", file=sys.stderr)
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
