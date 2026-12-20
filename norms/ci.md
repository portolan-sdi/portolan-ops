# CI norms

Reusable workflows in portolan-ops hold the shared CI logic. Sync copies each one into the repos that use it, at the same path, and repos call the local copy. These are the rules for any CI change in any repo. The workflows and scripts are the record of what CI does, so read them for the details.

Maintainers who ship CI changes, add repos, or change branch protection follow [maintaining-ci.md](../docs/maintaining-ci.md).

## Workflow families

| Repo type | Workflow | Examples |
|---|---|---|
| Python packages | `reusable-python-ci.yml` | rashid, portolan-cli |
| STAC extensions | `reusable-stac-ext.yml` | stac-partition-extension, stac-iceberg-extension |

Release, deployment, and end-to-end workflows stay in each repo beside the shared caller.

## Workflow rules

Pin actions to a full commit SHA with a version comment:

```yaml
uses: actions/checkout@9c091bb2... # v7.0.0
```

The portolan-ops reusable workflows are the one exception. Callers use the local copy, as in `uses: ./.github/workflows/reusable-python-ci.yml`. Never edit that copy in the repo. A change to it lands in portolan-ops and arrives as a sync pull request, and Renovate leaves it alone.

Pin other tools to exact versions. This covers hook `rev` values and tools installed through uvx or pip, such as `--with pyyaml==X.Y.Z`.

Renovate reads hook `rev` values and action pins on its own. A workflow `env` value or a `uvx tool@X.Y.Z` argument needs a comment on the line above it:

```yaml
# renovate: datasource=pypi depName=prek
PREK_VERSION: ${{ vars.PREK_VERSION || '0.5.6' }}
```

Set `permissions: contents: read` at workflow level. Grant extra permissions only to the job that needs them.

Set `persist-credentials: false` on checkout unless the job pushes.

Never filter `pull_request` events by branch. GitHub applies that filter to the target branch, so `branches: [main]` leaves pull requests into release branches unchecked. Branch filters on `push` are fine. `scripts/check_workflow_triggers.py` enforces this.

Use concurrency groups to cancel superseded runs on the same ref.

Use `uv` for Python tooling and `uv sync --locked` for installs. A stale lockfile must fail the build.

Set a timeout on every job. Lint and audit jobs get 15 minutes. Test matrices get 20 minutes unless measurements justify longer.

## Runners

Slow Linux and Windows jobs run on RunsOn, on EC2 in Radiant Earth's AWS account. Route a job with this expression:

```yaml
runs-on: >-
  ${{
    vars.RUNSON_ENABLED == 'true'
    && (!github.event.pull_request
        || github.event.pull_request.head.repo.full_name
           == github.repository)
    && format('runs-on={0}/runner=4cpu-linux-x64', github.run_id)
    || 'ubuntu-latest'
  }}
```

- Route a job when its median run takes about 2 minutes or more. RunsOn boots a VM for each job. That boot makes a shorter job slower.
- Use `runner=16cpu-linux-x64` for the pytest suites of portolan-cli, portolan-registry, and rashid, and `runner=4cpu-linux-x64` for every other Linux job. GitHub's runner for public repos has 4 CPUs, and a smaller size runs slower.
- On Windows, replace the runner with `image=windows25-full-x64/family=m8i/cpu=4` and the fallback with `windows-latest`. Use `cpu=16` for those three test suites. A Windows VM takes 1 to 3 minutes to boot. macOS stays on GitHub.
- In a matrix, route only the Linux and Windows cells and fall back to `matrix.os`.
- `reusable-python-ci.yml` takes the routed label through `runner-linux` and `runner-windows`.
- Set `enable-cache: true` on `astral-sh/setup-uv`. Its default turns the cache off on self-hosted runners.
- A fork pull request and a fork of the repo fall back to GitHub. Do not test `head.repo.fork`, because portolan-browser is itself a fork.
- The org variable `RUNSON_ENABLED` is the kill switch. Set it to anything but `true`, and every routed job falls back to GitHub.
- Keep these jobs on GitHub: a job that runs on `pull_request_target`, `workflow_run`, `issue_comment`, `issues`, or another event that outsiders can trigger; bot, board, and governance jobs; and release and publish jobs that hold OIDC or deploy credentials.

## Python repos

`templates/repo/.pre-commit-config.yaml` lists the lint and quality hooks. CI runs its commit and push stages, so local hooks are optional.

- `diff-cover` requires 90% coverage on the lines a pull request changes.
- Codecov statuses are informational. Never make `codecov/*` a required check.
- Each exception in `.pip-audit-ignores` needs a reason and an expiry date. An expired exception fails CI.
- Ruff's `C901` and `PLR09` rules are the complexity gate. Select them in `[tool.ruff.lint]`.
- Test invariants with Hypothesis property tests, not only fixed examples.
- Keep Ubuntu in the test matrix for pull requests. Codecov and diff-cover run only there.
- `reusable-python-ci.yml` sets `UV_PYTHON` in each test cell, so the cell runs its matrix Python even when `.python-version` pins another. A step fails the cell when the interpreter differs.
- A pull request runs Ubuntu at every version in `python-versions`, plus one Windows cell at 3.13. A push to `main` adds one macOS cell. A schedule or a manual dispatch runs every OS at every version. The `runner-linux` input names the runner for every Linux job, and `runner-windows` names it for every Windows cell.

## Dependency updates

Renovate updates dependencies. `renovate.yml` runs it every hour as the portolan-renovate app, and `renovate/default.json5` holds the policy for every repo.

- Every update merges when the required checks pass, majors included. The checks are the gate.
- Non-major updates usually open as one grouped pull request early on Monday (UTC). Major updates usually open on their own.
- A release must be 7 days old before Renovate proposes it.
- Security fixes skip the schedule and the 7-day delay.
- A weekly lock-file refresh, early on Monday (UTC), moves transitive dependencies. It clears a `pip-audit` failure that comes from a transitive pin. To clear one sooner, tick the refresh under "Awaiting Schedule" on the Dependency Dashboard.
- Each repo has a Dependency Dashboard issue that lists pending and held updates.

A repo that needs an exception adds a `renovate.json5` with only the exception, and a comment that gives the reason. To review one package by hand before it merges, set `automerge: false` in a `packageRules` entry for it.

## Prose and links

For prose, see [prose.md](prose.md).

The synced `links.yml` checks external URLs weekly and on a manual dispatch. It keeps one "Broken external links" issue current. portolan-ops also checks relative links and anchors on its own pull requests. To check a repo locally, run this from a repo with portolan-ops checked out beside it:

```bash
../portolan-ops/scripts/lychee.sh --offline .
```

Put repo exceptions in `lychee.toml` under `exclude_path` or in `.lycheeignore`, one pattern per line. Give a reason for each. A repo can add exclusions but cannot remove the ones in `lychee/org.toml`.

A site with a build step adds a `site-links` job that passes the built site to `reusable-links.yml`. That workflow's header explains the inputs.

## Workflow and script reference

| Topic | Read |
|---|---|
| Which files sync to which repos | `sync/manifest.yml`, `scripts/sync.py` |
| Sync auto-merge and retired files | `sync/manifest.yml`, `scripts/sync.py` |
| Workflow and setting repair, daily | `automation-reconcile.yml` |
| Dependency and tool version updates | `renovate.yml`, `renovate/default.json5`, `renovate/global.json5` |
| Synced `AGENTS.md` block | `scripts/build_agents_block.py` |
