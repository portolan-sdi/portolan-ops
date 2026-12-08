#!/usr/bin/env python3
"""Unit tests for check_protection.py.

Run directly (check.yml does):

    uv run --no-project --with pyyaml==6.0.3 python \
        scripts/test_check_protection.py

The API payloads are recorded, so no test reaches the network.
"""

import contextlib
import io
import sys
import unittest
from pathlib import Path
from typing import ClassVar

sys.path.insert(0, str(Path(__file__).resolve().parent))

import check_protection as audit

# GET repos/{repo}/branches/{branch}/protection
PROTECTION = {
    "required_status_checks": {
        "strict": False,
        "contexts": ["checks / layout", "check"],
        "checks": [
            {"context": "checks / layout", "app_id": None},
            {"context": "check", "app_id": None},
        ],
    },
    # The shape a branch with no review rule answers with.
    "required_pull_request_reviews": None,
    "allow_force_pushes": {"enabled": False},
}

PROTECTION_WITH_REVIEWS = {
    "required_status_checks": {"strict": False, "contexts": ["test"], "checks": []},
    "required_pull_request_reviews": {
        "required_approving_review_count": 2,
        "dismiss_stale_reviews": False,
    },
}

# GET repos/{repo}/rules/branches/{branch}
RULES = [
    {"type": "deletion"},
    {
        "type": "required_status_checks",
        "parameters": {
            "required_status_checks": [
                {"context": "CI Success"},
                {"context": "codecov/patch"},
            ]
        },
    },
    {"type": "pull_request", "parameters": {"required_approving_review_count": 0}},
]

# Two rulesets covering one branch. GitHub returns their rules in one
# list, and a merge waits for both.
STACKED_RULES = RULES + [
    {"type": "pull_request", "parameters": {"required_approving_review_count": 1}},
]


class ProtectionGateTest(unittest.TestCase):
    def call(self, payload, error=""):
        original = audit.gh_api
        audit.gh_api = lambda path: (payload, error)
        try:
            return audit.protection_gate("org/a", "main")
        finally:
            audit.gh_api = original

    def test_merges_contexts_and_checks_without_duplicates(self):
        gate, error = self.call(PROTECTION)
        self.assertEqual(gate.contexts, ["check", "checks / layout"])
        self.assertEqual(error, "")

    def test_null_review_rule_reads_as_no_reviews(self):
        gate, _ = self.call(PROTECTION)
        self.assertEqual(gate.reviews, 0)

    def test_review_count_is_read(self):
        gate, _ = self.call(PROTECTION_WITH_REVIEWS)
        self.assertEqual(gate.reviews, 2)
        self.assertEqual(gate.contexts, ["test"])

    def test_unprotected_branch_reports_the_error(self):
        gate, error = self.call(None, "gh: Branch not protected (HTTP 404)")
        self.assertIsNone(gate)
        self.assertIn("404", error)


class RulesetGateTest(unittest.TestCase):
    def call(self, payload, error=""):
        original = audit.gh_api
        audit.gh_api = lambda path: (payload, error)
        try:
            return audit.ruleset_gate("org/a", "main")
        finally:
            audit.gh_api = original

    def test_reads_the_status_check_rule(self):
        gate, _ = self.call(RULES)
        self.assertEqual(gate.contexts, ["CI Success", "codecov/patch"])

    def test_a_pull_request_rule_asking_no_review_reads_as_zero(self):
        gate, _ = self.call(RULES)
        self.assertEqual(gate.reviews, 0)

    def test_stacked_rulesets_take_the_strictest_count(self):
        # Two rulesets cover the branch. A merge waits for both, so the
        # branch demands the larger of the two.
        gate, _ = self.call(STACKED_RULES)
        self.assertEqual(gate.reviews, 1)

    def test_branch_with_no_rules_has_no_gate(self):
        gate, error = self.call([])
        self.assertEqual(gate.contexts, [])
        self.assertEqual(gate.reviews, 0)
        self.assertEqual(error, "")


class LiveGateTest(unittest.TestCase):
    def test_regime_picks_the_endpoint(self):
        seen = []
        original = audit.gh_api

        def record(path):
            seen.append(path)
            return [], ""

        audit.gh_api = record
        try:
            audit.live_gate("org/a", "main", "ruleset")
            audit.live_gate("org/a", "main", "protection")
        finally:
            audit.gh_api = original
        self.assertIn("rules/branches/main", seen[0])
        self.assertTrue(seen[1].endswith("branches/main/protection"))


class CompareTest(unittest.TestCase):
    def test_match_reports_nothing(self):
        self.assertEqual(audit.compare(["a", "b"], ["b", "a"]), ([], []))

    def test_missing_context_is_reported(self):
        self.assertEqual(audit.compare(["a", "b"], ["a"]), (["b"], []))

    def test_extra_context_is_reported(self):
        # An extra gate is not a failure of the fleet, but the record
        # must name every check a merge waits on.
        self.assertEqual(audit.compare(["a"], ["a", "z"]), ([], ["z"]))


class AuditTest(unittest.TestCase):
    def run_audit(self, entries, answers):
        original = audit.live_gate
        audit.live_gate = lambda repo, branch, regime: answers[(repo, branch)]
        try:
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                code = audit.audit(entries)
        finally:
            audit.live_gate = original
        return code, out.getvalue()

    def entry(self, **kw):
        base = {"repo": "org/a", "branch": "main", "contexts": ["test"], "reviews": 0}
        base.update(kw)
        return [base]

    def gate(self, contexts=("test",), reviews=0):
        return {("org/a", "main"): (audit.Gate(list(contexts), reviews), "")}

    def test_matching_fleet_exits_zero(self):
        code, _ = self.run_audit(self.entry(), self.gate())
        self.assertEqual(code, 0)

    def test_difference_exits_nonzero(self):
        code, out = self.run_audit(self.entry(), self.gate(contexts=()))
        self.assertEqual(code, 1)
        self.assertIn("test", out)

    def test_an_unrecorded_review_requirement_exits_nonzero(self):
        # The rule that blocked portolan-cli#777. The checks matched, and
        # a review requirement nobody recorded held the merge.
        code, out = self.run_audit(self.entry(), self.gate(reviews=1))
        self.assertEqual(code, 1)
        self.assertIn("0/1", out)

    def test_a_recorded_review_requirement_is_no_difference(self):
        code, out = self.run_audit(self.entry(reviews=1), self.gate(reviews=1))
        self.assertEqual(code, 0)
        self.assertIn("1/1", out)

    def test_unreadable_branch_exits_nonzero(self):
        # A token without administration:read reads nothing and must not
        # report a clean fleet.
        answers = {("org/a", "main"): (None, "HTTP 403")}
        code, out = self.run_audit(self.entry(), answers)
        self.assertEqual(code, 1)
        self.assertIn("UNREADABLE", out)


def with_answer(payload, error=""):
    """Patch gh_api to answer one recorded payload."""

    @contextlib.contextmanager
    def patched():
        original = audit.gh_api
        audit.gh_api = lambda path: (payload, error)
        try:
            yield
        finally:
            audit.gh_api = original

    return patched()


# GET repos/{repo}/code-security-configuration, trimmed.
CONFIGURATION = {
    "status": "enforced",
    "configuration": {
        "id": 286490,
        "dependency_graph": "enabled",
        "dependabot_alerts": "enabled",
        "dependabot_security_updates": "enabled",
    },
}


class SecurityUpdatesTest(unittest.TestCase):
    def test_enabled_reads_as_on(self):
        with with_answer({"enabled": True, "paused": False}):
            self.assertEqual(audit.security_updates("org/a"), (True, ""))

    def test_disabled_reads_as_off(self):
        with with_answer({"enabled": False, "paused": False}):
            self.assertEqual(audit.security_updates("org/a"), (False, ""))

    def test_not_found_reads_as_off(self):
        # GitHub answers 404 when Dependabot is off for the repo.
        with with_answer(None, "gh: Not Found (HTTP 404)"):
            self.assertEqual(audit.security_updates("org/a"), (False, ""))

    def test_forbidden_is_unreadable(self):
        with with_answer(None, "gh: Resource not accessible (HTTP 403)"):
            value, error = audit.security_updates("org/a")
        self.assertIsNone(value)
        self.assertIn("403", error)


class VulnerabilityAlertsTest(unittest.TestCase):
    def test_no_content_reads_as_on(self):
        # 204 with no body: gh prints nothing, which decodes to None.
        with with_answer(None, ""):
            self.assertEqual(audit.vulnerability_alerts("org/a"), (True, ""))

    def test_not_found_reads_as_off(self):
        with with_answer(None, "gh: Vulnerability alerts are disabled. (HTTP 404)"):
            self.assertEqual(audit.vulnerability_alerts("org/a"), (False, ""))

    def test_forbidden_is_unreadable(self):
        with with_answer(None, "gh: Resource not accessible (HTTP 403)"):
            value, _ = audit.vulnerability_alerts("org/a")
        self.assertIsNone(value)


class DependencyGraphTest(unittest.TestCase):
    def test_enabled_in_the_configuration_reads_as_on(self):
        with with_answer(CONFIGURATION):
            self.assertEqual(audit.dependency_graph("org/a"), (True, ""))

    def test_disabled_in_the_configuration_reads_as_off(self):
        payload = {
            "status": "attached",
            "configuration": {"dependency_graph": "disabled"},
        }
        with with_answer(payload):
            self.assertEqual(audit.dependency_graph("org/a"), (False, ""))

    def test_no_configuration_is_unreadable(self):
        with with_answer(None, ""):
            value, error = audit.dependency_graph("org/a")
        self.assertIsNone(value)
        self.assertIn("no code security configuration", error)

    def test_a_detached_configuration_is_unreadable(self):
        payload = dict(CONFIGURATION, status="detached")
        with with_answer(payload):
            value, error = audit.dependency_graph("org/a")
        self.assertIsNone(value)
        self.assertIn("detached", error)


class AuditDependabotTest(unittest.TestCase):
    WANTED: ClassVar[dict[str, bool]] = {
        "security_updates": False,
        "vulnerability_alerts": True,
        "dependency_graph": True,
    }

    def run_audit(self, live):
        original = audit.live_dependabot
        audit.live_dependabot = lambda repo: live
        try:
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                code = audit.audit_dependabot(["org/a"], self.WANTED)
        finally:
            audit.live_dependabot = original
        return code, out.getvalue()

    def live(self, **kw):
        values = {name: (value, "") for name, value in self.WANTED.items()}
        values.update(kw)
        return values

    def test_matching_repo_exits_zero(self):
        code, out = self.run_audit(self.live())
        self.assertEqual(code, 0)
        self.assertIn("| org/a | off/off | on/on | on/on |", out)

    def test_security_updates_left_on_exits_nonzero(self):
        # The case after Dependabot retired: dependabot.yml was gone, but the
        # repo setting still opened security pull requests.
        code, out = self.run_audit(self.live(security_updates=(True, "")))
        self.assertEqual(code, 1)
        self.assertIn("**off/on**", out)

    def test_alerts_turned_off_exits_nonzero(self):
        # Renovate reads the alerts. With them off it opens no security fix.
        code, out = self.run_audit(self.live(vulnerability_alerts=(False, "")))
        self.assertEqual(code, 1)
        self.assertIn("**on/off**", out)

    def test_unreadable_setting_exits_nonzero(self):
        code, out = self.run_audit(self.live(dependency_graph=(None, "HTTP 403")))
        self.assertEqual(code, 1)
        self.assertIn("UNREADABLE: HTTP 403", out)


class MainTest(unittest.TestCase):
    def run_main(self, gates, settings):
        saved = (audit.audit, audit.audit_dependabot, sys.argv)
        audit.audit = lambda entries: gates
        audit.audit_dependabot = lambda repos, wanted: settings
        sys.argv = ["check_protection.py"]
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                return audit.main()
        finally:
            audit.audit, audit.audit_dependabot, sys.argv = saved

    def test_either_table_differing_exits_nonzero(self):
        self.assertEqual(self.run_main(0, 0), 0)
        self.assertEqual(self.run_main(1, 0), 1)
        self.assertEqual(self.run_main(0, 1), 1)

    def test_each_repo_is_read_once(self):
        # portolan-cli has two branches in the record, and one row of settings.
        seen = []
        saved = (audit.audit, audit.audit_dependabot, sys.argv)
        audit.audit = lambda entries: 0
        audit.audit_dependabot = lambda repos, wanted: seen.extend(repos) or 0
        sys.argv = ["check_protection.py"]
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                audit.main()
        finally:
            audit.audit, audit.audit_dependabot, sys.argv = saved
        self.assertEqual(len(seen), len(set(seen)))
        self.assertIn("portolan-sdi/portolan-cli", seen)


class LoadDependabotTest(unittest.TestCase):
    def load(self, data):
        original = audit.read_record
        audit.read_record = lambda: data
        try:
            return audit.load_dependabot()
        finally:
            audit.read_record = original

    def test_a_missing_map_is_refused(self):
        with self.assertRaises(SystemExit):
            self.load({"protected": []})

    def test_a_missing_setting_is_refused(self):
        with self.assertRaises(SystemExit):
            self.load({"dependabot": {"security_updates": False}})

    def test_a_non_boolean_value_is_refused(self):
        # YAML reads "off" as a string when it is quoted. The audit must not
        # compare a string with a live boolean.
        data = {
            "dependabot": {
                "security_updates": "off",
                "vulnerability_alerts": True,
                "dependency_graph": True,
            }
        }
        with self.assertRaises(SystemExit):
            self.load(data)


class RecordTest(unittest.TestCase):
    def test_dependabot_security_updates_stay_off(self):
        # Renovate owns security pull requests. Dependabot alerts and the
        # dependency graph stay on, because Renovate reads the alerts.
        self.assertEqual(
            audit.load_dependabot(),
            {
                "security_updates": False,
                "vulnerability_alerts": True,
                "dependency_graph": True,
            },
        )

    def test_every_entry_is_well_formed(self):
        entries = audit.load_record()
        for entry in entries:
            self.assertIn("/", entry["repo"])
            self.assertTrue(entry["branch"])
            self.assertIn(entry["regime"], audit.REGIMES)
            self.assertIsInstance(entry["contexts"], list)
            self.assertIsInstance(entry["reviews"], int)

    def test_no_branch_waits_for_a_review(self):
        # The checks are the gate. A branch that waits for a review
        # stalls its own sync pull request, because auto-merge cannot use
        # the admin bypass. Raise this here first if that ever changes.
        for entry in audit.load_record():
            self.assertEqual(entry["reviews"], 0, entry["repo"])

    def test_a_branch_with_no_check_says_why(self):
        # A branch that requires no check merges on an admin's word alone,
        # so it has to carry a note that says why.
        for entry in audit.load_record():
            if entry["contexts"]:
                continue
            note = entry.get("note", "")
            self.assertTrue(note, f"{entry['repo']} {entry['branch']}: no note")
            self.assertGreater(len(note.split()), 5)

    def test_no_branch_requires_a_retired_org_check(self):
        # repo-checks.yml is retired. A branch that still requires one of
        # its checks waits forever, because nothing posts it.
        retired = {"checks / layout", "checks / pull-request"}
        for entry in audit.load_record():
            self.assertFalse(retired & set(entry["contexts"]), entry["repo"])

    def test_no_branch_requires_a_python_3_12_cell(self):
        # reusable-python-ci.yml dropped 3.12 from its default matrix.
        for entry in audit.load_record():
            for context in entry["contexts"]:
                self.assertNotIn(", 3.12)", context, entry["repo"])

    def test_no_repo_and_branch_pair_repeats(self):
        pairs = [(e["repo"], e["branch"]) for e in audit.load_record()]
        self.assertEqual(len(pairs), len(set(pairs)))

    def test_no_branch_requires_an_external_coverage_status(self):
        # diff-cover is the merge gate. A missing Codecov callback cannot
        # leave a pull request in a pending state.
        for entry in audit.load_record():
            contexts = entry["contexts"]
            self.assertFalse(
                any(context.startswith("codecov/") for context in contexts),
                entry["repo"],
            )


if __name__ == "__main__":
    unittest.main(verbosity=2)
