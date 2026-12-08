#!/usr/bin/env python3
"""Audit the fleet's merge gates and Dependabot settings against sync/protection.yml.

Prints one markdown row per protected branch and exits non-zero when any
branch differs from the record, or when the token cannot read it. A row
covers the required checks and the number of approving reviews a merge
waits for.

A second table has one row per repo for the Dependabot settings: security
updates, vulnerability alerts, and the dependency graph. A repo whose
settings differ from the record, or that the token cannot read, also makes
the exit non-zero. Each of the three reads needs administration:read.

GitHub holds the gate in one of two places, and they do not share state.
Classic branch protection answers `branches/{branch}/protection`, and
reading it needs administration:read. A repository ruleset answers
`rules/branches/{branch}` from contents:read. A repo that moves from one
to the other keeps none of its old contexts.

This script never writes. See docs/maintaining-ci.md, "Branch protection".

    python3 scripts/check_protection.py
    python3 scripts/check_protection.py --repo portolan-sdi/portolan-cli
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path
from typing import NamedTuple

import yaml

ROOT = Path(__file__).resolve().parent.parent
RECORD = ROOT / "sync" / "protection.yml"
REGIMES = ("protection", "ruleset")
DEPENDABOT_SETTINGS = ("security_updates", "vulnerability_alerts", "dependency_graph")


def gh_api(path: str) -> tuple[object | None, str]:
    """Return (payload, error). payload is None when the call fails."""
    result = subprocess.run(
        ["gh", "api", path],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        lines = (result.stderr or "").strip().splitlines()
        return None, lines[-1] if lines else f"gh exited {result.returncode}"
    try:
        return json.loads(result.stdout or "null"), ""
    except json.JSONDecodeError as e:
        return None, f"unreadable answer: {e}"


class Gate(NamedTuple):
    """What a branch makes a merge wait for."""

    contexts: list[str]
    reviews: int


def protection_gate(repo: str, branch: str) -> tuple[Gate | None, str]:
    """The gate classic protection holds, or (None, why not).

    One call for both halves. The full protection object carries the
    checks and the review rule together, and a branch with no review
    rule answers null rather than zero.
    """
    payload, error = gh_api(f"repos/{repo}/branches/{branch}/protection")
    if payload is None:
        return None, error
    if not isinstance(payload, dict):
        return None, "unexpected answer shape"
    checks = payload.get("required_status_checks") or {}
    names = list(checks.get("contexts") or [])
    names += [c.get("context", "") for c in checks.get("checks") or []]
    reviews = payload.get("required_pull_request_reviews") or {}
    count = reviews.get("required_approving_review_count") or 0
    return Gate(sorted({n for n in names if n}), int(count)), ""


def ruleset_gate(repo: str, branch: str) -> tuple[Gate | None, str]:
    """The gate the rulesets covering this branch hold.

    Rulesets stack, and a merge waits for all of them, so the strictest
    review count wins and every context counts.
    """
    payload, error = gh_api(f"repos/{repo}/rules/branches/{branch}")
    if payload is None:
        return None, error
    if not isinstance(payload, list):
        return None, "unexpected answer shape"
    names: set[str] = set()
    reviews = 0
    for rule in payload:
        parameters = rule.get("parameters") or {}
        if rule.get("type") == "required_status_checks":
            for check in parameters.get("required_status_checks") or []:
                context = check.get("context")
                if context:
                    names.add(context)
        elif rule.get("type") == "pull_request":
            count = parameters.get("required_approving_review_count") or 0
            reviews = max(reviews, int(count))
    return Gate(sorted(names), reviews), ""


def live_gate(repo: str, branch: str, regime: str) -> tuple[Gate | None, str]:
    """The gate the recorded regime reports for this branch."""
    if regime == "ruleset":
        return ruleset_gate(repo, branch)
    return protection_gate(repo, branch)


def is_not_found(error: str) -> bool:
    return "HTTP 404" in error


def security_updates(repo: str) -> tuple[bool | None, str]:
    """Whether Dependabot security updates are on, or (None, why not).

    The endpoint answers 200 with an `enabled` flag, or 404 when Dependabot
    is off for the repo, which leaves security updates off as well.
    """
    payload, error = gh_api(f"repos/{repo}/automated-security-fixes")
    if payload is None:
        if is_not_found(error):
            return False, ""
        return None, error or "empty answer"
    if not isinstance(payload, dict) or "enabled" not in payload:
        return None, "unexpected answer shape"
    return bool(payload["enabled"]), ""


def vulnerability_alerts(repo: str) -> tuple[bool | None, str]:
    """Whether Dependabot alerts are on, or (None, why not).

    The endpoint answers 204 with no body when alerts are on, and 404 when
    they are off.
    """
    payload, error = gh_api(f"repos/{repo}/vulnerability-alerts")
    if error:
        if is_not_found(error):
            return False, ""
        return None, error
    if payload is not None:
        return None, "unexpected answer shape"
    return True, ""


def dependency_graph(repo: str) -> tuple[bool | None, str]:
    """Whether the dependency graph is on, or (None, why not).

    No endpoint reports the graph for one repo, so this reads the code
    security configuration that GitHub applies to it. A repo with no
    configuration answers 204 and reads as unknown, because the record
    cannot be checked against it.
    """
    payload, error = gh_api(f"repos/{repo}/code-security-configuration")
    if payload is None:
        return None, error or "no code security configuration"
    if not isinstance(payload, dict):
        return None, "unexpected answer shape"
    if payload.get("status") not in ("attached", "enforced"):
        return None, f"configuration {payload.get('status')}"
    value = (payload.get("configuration") or {}).get("dependency_graph")
    if value == "enabled":
        return True, ""
    if value == "disabled":
        return False, ""
    return None, f"dependency_graph {value}"


DEPENDABOT_READERS = {
    "security_updates": security_updates,
    "vulnerability_alerts": vulnerability_alerts,
    "dependency_graph": dependency_graph,
}


def live_dependabot(repo: str) -> dict[str, tuple[bool | None, str]]:
    """Each Dependabot setting of one repo, as (value, error)."""
    return {name: DEPENDABOT_READERS[name](repo) for name in DEPENDABOT_SETTINGS}


def compare(wanted: list[str], live: list[str]) -> tuple[list[str], list[str]]:
    """(missing, extra) between the record and the live setting."""
    missing = sorted(set(wanted) - set(live))
    extra = sorted(set(live) - set(wanted))
    return missing, extra


def read_record() -> dict:
    return yaml.safe_load(RECORD.read_text(encoding="utf-8")) or {}


def load_dependabot() -> dict[str, bool]:
    """The Dependabot settings every repo in the record must hold."""
    wanted = read_record().get("dependabot")
    if not isinstance(wanted, dict):
        raise SystemExit(f"{RECORD} has no 'dependabot' map")
    if set(wanted) != set(DEPENDABOT_SETTINGS):
        raise SystemExit(
            f"{RECORD}: 'dependabot' must set exactly {', '.join(DEPENDABOT_SETTINGS)}"
        )
    for name, value in wanted.items():
        if not isinstance(value, bool):
            raise SystemExit(f"{RECORD}: dependabot.{name} must be true or false")
    return wanted


def load_record() -> list[dict]:
    entries = read_record().get("protected")
    if not isinstance(entries, list) or not entries:
        raise SystemExit(f"{RECORD} has no 'protected' entry list")
    for entry in entries:
        regime = entry.get("regime", "protection")
        if regime not in REGIMES:
            raise SystemExit(f"{entry.get('repo')}: unknown regime {regime!r}")
    return entries


def audit(entries: list[dict]) -> int:
    """Print the table; return 1 when any branch differs."""
    print("| Repo | Branch | Regime | Missing | Extra | Reviews |")
    print("|---|---|---|---|---|---|")
    problems = 0
    for entry in entries:
        repo = entry["repo"]
        branch = entry.get("branch", "main")
        regime = entry.get("regime", "protection")
        wanted = list(entry.get("contexts") or [])
        wanted_reviews = int(entry.get("reviews", 0))
        live, error = live_gate(repo, branch, regime)
        if live is None:
            problems += 1
            print(f"| {repo} | {branch} | {regime} | UNREADABLE | {error} | - |")
            continue
        missing, extra = compare(wanted, live.contexts)
        reviews = f"{wanted_reviews}/{live.reviews}"
        if missing or extra or wanted_reviews != live.reviews:
            problems += 1
        print(
            f"| {repo} | {branch} | {regime} | "
            f"{', '.join(missing) or '-'} | {', '.join(extra) or '-'} | "
            f"{reviews} |"
        )
    return 1 if problems else 0


def on_off(value: bool | None) -> str:
    return {True: "on", False: "off", None: "?"}[value]


def audit_dependabot(repos: list[str], wanted: dict[str, bool]) -> int:
    """Print the Dependabot table; return 1 when any repo differs.

    Each cell reads wanted/live, the way the Reviews column does.
    """
    print("| Repo | Security updates | Vulnerability alerts | Dependency graph |")
    print("|---|---|---|---|")
    problems = 0
    for repo in repos:
        live = live_dependabot(repo)
        cells = []
        differs = False
        for name in DEPENDABOT_SETTINGS:
            value, error = live[name]
            cell = f"{on_off(wanted[name])}/{on_off(value)}"
            if value is None:
                differs = True
                cell = f"UNREADABLE: {error}"
            elif value != wanted[name]:
                differs = True
                cell = f"**{cell}**"
            cells.append(cell)
        problems += differs
        print(f"| {repo} | {' | '.join(cells)} |")
    return 1 if problems else 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", help="audit one owner/name repo only")
    args = parser.parse_args()

    entries = load_record()
    wanted = load_dependabot()
    if args.repo:
        entries = [e for e in entries if e["repo"] == args.repo]
        if not entries:
            raise SystemExit(f"{args.repo} is not in sync/protection.yml")
    repos = list(dict.fromkeys(e["repo"] for e in entries))
    gates = audit(entries)
    print()
    print("Dependabot settings, wanted/live:")
    print()
    settings = audit_dependabot(repos, wanted)
    return 1 if gates or settings else 0


if __name__ == "__main__":
    sys.exit(main())
