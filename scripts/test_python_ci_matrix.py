#!/usr/bin/env python3
"""Tests for the test matrix that reusable-python-ci.yml plans.

The plan job's step is read from the workflow file and run in bash, so
these tests check the shipped script and not a copy of it.

    uv run --no-project --with pyyaml python scripts/test_python_ci_matrix.py
"""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
WORKFLOW = ROOT / ".github" / "workflows" / "reusable-python-ci.yml"


def load() -> dict:
    return yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))


def inputs() -> dict:
    data = load()
    triggers = data.get("on", data.get(True))
    return triggers["workflow_call"]["inputs"]


def plan_step() -> str:
    for step in load()["jobs"]["plan"]["steps"]:
        if step.get("id") == "plan":
            return str(step["run"])
    raise KeyError("no step with id plan")


def plan(event: str, **overrides: str) -> list[tuple[str, str, str]]:
    """Run the plan step for one event. Return (os, python, runner) cells."""
    defaults = {k: str(v.get("default", "")) for k, v in inputs().items()}
    defaults.update(overrides)
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "output"
        out.write_text("")
        env = {
            **os.environ,
            "GITHUB_OUTPUT": str(out),
            "EVENT": event,
            "PYTHON_VERSIONS": defaults["python-versions"],
            "OS_ALL": defaults["os"],
            "OS_PULL_REQUEST": defaults["os-pull-request"],
            "NON_LINUX_PYTHON": defaults["non-linux-python"]
            or defaults["coverage-python"],
            "RUNNER_LINUX": defaults["runner-linux"],
            "RUNNER_WINDOWS": defaults["runner-windows"],
        }
        subprocess.run(
            ["bash", "-eo", "pipefail", "-c", plan_step()],
            env=env,
            check=True,
            capture_output=True,
            text=True,
        )
        line = out.read_text().strip()
    key, _, value = line.partition("=")
    assert key == "matrix", line
    return [
        (c["os"], c["python-version"], c["runner"])
        for c in json.loads(value)["include"]
    ]


class DefaultShapeTest(unittest.TestCase):
    def test_pull_request(self) -> None:
        self.assertEqual(
            plan("pull_request"),
            [
                ("ubuntu", "3.11", "ubuntu-latest"),
                ("ubuntu", "3.13", "ubuntu-latest"),
                ("windows", "3.13", "windows-latest"),
            ],
        )

    def test_push_adds_macos(self) -> None:
        self.assertEqual(
            plan("push"),
            [
                ("ubuntu", "3.11", "ubuntu-latest"),
                ("ubuntu", "3.13", "ubuntu-latest"),
                ("macos", "3.13", "macos-latest"),
                ("windows", "3.13", "windows-latest"),
            ],
        )

    def test_schedule_and_dispatch_run_everything(self) -> None:
        for event in ("schedule", "workflow_dispatch"):
            with self.subTest(event=event):
                cells = plan(event)
                self.assertEqual(len(cells), 6)
                self.assertIn(("macos", "3.11", "macos-latest"), cells)
                self.assertIn(("windows", "3.11", "windows-latest"), cells)

    def test_no_default_runs_3_12(self) -> None:
        for event in ("pull_request", "push", "schedule"):
            with self.subTest(event=event):
                self.assertNotIn("3.12", [c[1] for c in plan(event)])


class CallerTest(unittest.TestCase):
    def test_linux_runner_label(self) -> None:
        cells = plan("pull_request", **{"runner-linux": "runs-on=1/family=m7"})
        linux = [c[2] for c in cells if c[0] == "ubuntu"]
        self.assertEqual(set(linux), {"runs-on=1/family=m7"})
        self.assertIn(("windows", "3.13", "windows-latest"), cells)

    def test_windows_runner_label(self) -> None:
        label = "runs-on=1/image=windows25-full-x64/family=m8i/cpu=4"
        cells = plan("push", **{"runner-windows": label})
        self.assertIn(("windows", "3.13", label), cells)
        self.assertIn(("macos", "3.13", "macos-latest"), cells)
        self.assertIn(("ubuntu", "3.13", "ubuntu-latest"), cells)

    def test_runs_on_labels_for_every_cell(self) -> None:
        # The labels a caller passes to route its jobs to RunsOn
        # (norms/ci.md, "Runners").
        linux = "runs-on=123/runner=16cpu-linux-x64"
        windows = "runs-on=123/image=windows25-full-x64/family=m8i/cpu=16"
        cells = plan("schedule", **{"runner-linux": linux, "runner-windows": windows})
        runners: dict[str, set[str]] = {}
        for os_name, _, runner in cells:
            runners.setdefault(os_name, set()).add(runner)
        self.assertEqual(runners["ubuntu"], {linux})
        self.assertEqual(runners["windows"], {windows})
        self.assertEqual(runners["macos"], {"macos-latest"})

    def test_os_limits_pull_requests(self) -> None:
        # portolan-registry runs ubuntu alone and keeps the default
        # os-pull-request, so its pull requests must stay on ubuntu.
        cells = plan("pull_request", os='["ubuntu"]')
        self.assertEqual({c[0] for c in cells}, {"ubuntu"})

    def test_old_explicit_version_list_still_works(self) -> None:
        cells = plan("pull_request", **{"python-versions": '["3.11", "3.12", "3.13"]'})
        self.assertEqual(
            [c[:2] for c in cells],
            [
                ("ubuntu", "3.11"),
                ("ubuntu", "3.12"),
                ("ubuntu", "3.13"),
                ("windows", "3.13"),
            ],
        )

    def test_ubuntu_only_pull_request_list(self) -> None:
        cells = plan("pull_request", **{"os-pull-request": '["ubuntu"]'})
        self.assertEqual({c[0] for c in cells}, {"ubuntu"})

    def test_non_linux_python(self) -> None:
        cells = plan("push", **{"non-linux-python": "3.11"})
        self.assertIn(("macos", "3.11", "macos-latest"), cells)
        self.assertNotIn(("macos", "3.13", "macos-latest"), cells)

    def test_selftest_inputs(self) -> None:
        # ci-selftest.yml keeps a Windows cell on pull requests. It guards
        # the shell regression (portolan-ops#132).
        cells = plan(
            "pull_request",
            **{
                "python-versions": '["3.13"]',
                "os": '["ubuntu", "windows"]',
                "os-pull-request": '["ubuntu", "windows"]',
            },
        )
        self.assertEqual(
            [c[:2] for c in cells], [("ubuntu", "3.13"), ("windows", "3.13")]
        )

    def test_empty_matrix_fails(self) -> None:
        with self.assertRaises(subprocess.CalledProcessError):
            plan("pull_request", os='["macos"]', **{"os-pull-request": '["ubuntu"]'})


class WorkflowTest(unittest.TestCase):
    def test_test_job_uses_the_plan(self) -> None:
        job = load()["jobs"]["test"]
        self.assertEqual(job["needs"], "plan")
        self.assertIn("needs.plan.outputs.matrix", job["strategy"]["matrix"])

    def test_check_names_keep_their_format(self) -> None:
        name = load()["jobs"]["test"]["name"]
        self.assertEqual(name, "test (${{ matrix.os }}, ${{ matrix.python-version }})")

    def test_cells_use_their_interpreter(self) -> None:
        job = load()["jobs"]["test"]
        self.assertEqual(job["env"]["UV_PYTHON"], "${{ matrix.python-version }}")
        names = [s.get("name") for s in job["steps"]]
        self.assertIn("The environment runs the matrix Python", names)

    def test_linux_jobs_use_the_runner_input(self) -> None:
        jobs = load()["jobs"]
        for name in ("lint", "security", "plan"):
            with self.subTest(job=name):
                self.assertEqual(jobs[name]["runs-on"], "${{ inputs.runner-linux }}")

    def test_every_new_input_is_optional(self) -> None:
        for name, spec in inputs().items():
            with self.subTest(input=name):
                self.assertFalse(spec.get("required", False))
                self.assertIn("default", spec)


if __name__ == "__main__":
    unittest.main(verbosity=2)
