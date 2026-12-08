# Repo norms

Every active portolan-sdi repo follows these conventions. The [setup-repo skill](../.claude/skills/setup-repo/SKILL.md) can create the required files.

## Required files and structure

Use the [repo templates](../templates/repo/) to set up these files:

| File | Requirement |
|---|---|
| `LICENSE` | Synced from ops; see [License](#license) |
| `README.md` | Repo-specific documentation following [prose.md](prose.md) |
| `AGENTS.md` | Synced ops norms block at the top, followed by all repo-specific agent instructions |
| `CLAUDE.md` | One synced import line pointing to `AGENTS.md` |
| `.github/workflows/ci.yml` | Thin caller for the repo's workflow family; see [ci.md](ci.md) |
| `zizmor.yml` | Copied from the repo templates |

Sync overwrites `CLAUDE.md`, so additional content there will be lost. [Issue forms](/templates/ISSUE_TEMPLATE/) must require enough information to reproduce a problem or confirm completion, with blank issues disabled. [Issue forms](#issue-forms) describes the checks that compare each issue body with its form.

Community health files live in [`policies/`](../policies/) and [`templates/`](../templates/) and sync to the organization's [`.github` repo](https://github.com/portolan-sdi/.github). GitHub applies the code of conduct, contributing guide, security policy, and issue and pull request templates automatically. Add repo-local copies only when a repo needs to override an organization default.

## License

Use Apache-2.0 except in portolan-browser. That repo inherited ISC-licensed code from the stac-browser fork and remains ISC while the license for new code is undecided.

## Naming and assets

Use lowercase, hyphenated repo names. Prefix organization tools with `portolan-`, as in `portolan-registry`, and STAC extensions with `stac-`, as in `stac-partition-extension`.

Keep versioned assets such as logos and fonts in portolan-ops' `brand/` directory. Other binaries belong in object storage or Drive. Archive retired repos and remove them from the organization profile.

## Releases and commits

Enforce [Conventional Commits](https://www.conventionalcommits.org) with the Commitizen hook in the synced `.pre-commit-config.yaml`. Include `--hook-type commit-msg` when installing hooks, and squash-merge pull requests so their titles become the commit messages.

Repos that publish packages should configure version bumps in `[tool.commitizen]` with `tag_format = "v$version"`. portolan-ops uses `.cz.toml` for commit-message checks because it releases CI by moving a tag.

Python packages should use bump-commit-triggered release workflows with PyPI trusted publishing, following portolan-cli's setup. STAC extensions should publish versioned JSON schemas to GitHub Pages on release.

## Issue labels and milestones

Use consistent labels and milestones so queries work across repos. Triage keeps each issue to the sets below. The reporter proposes a priority, and the person who triages the issue confirms or changes it.

### Labels

Each issue needs exactly one type label, applied automatically by its issue form:

| Label | Use it for |
|---|---|
| `bug` | Behavior that violates the documented contract |
| `enhancement` | A new capability or a change to existing behavior |
| `documentation` | Documentation, README, or spec prose |
| `task` | Chores, refactoring, CI, or maintenance |

These additional labels are optional and available in every repo:

| Label | Meaning |
|---|---|
| `blocked` | Waiting on another issue or an outside party |
| `needs-rewrite` | Body lacks evidence or required sections of its issue form |
| `automated` | Opened by a CI workflow |
| `good first issue`, `help wanted` | Invitations to contributors |
| `question`, `duplicate`, `invalid`, `wontfix` | Triage outcomes |
| `dependencies`, `github_actions` | Dependency updates. Renovate sets `dependencies`. Older Dependabot pull requests use `github_actions` |

Some repos also use these specialized labels:

| Repo | Labels |
|---|---|
| portolan-registry | `catalog-feedback`, `catalog-removal` |
| portolan-data | `dataset` |
| portolan-spec | `schemas`, `spec-sync`, `no-validator-change` |
| portolan-cli | `nightly-network-failure` |

To add a label to the org set, add it to the tables above in a pull request before you create it in GitHub.

### Priority

Each issue has one priority label from this set. The issue forms include a required Priority field. The person who triages the issue applies the matching label:

| Label | Meaning | Examples |
|---|---|---|
| `P0` | Fix now | Silent data loss or corruption, a secret leaked into published output, published data that is wrong with no warning, a broken release or install on a mainstream platform |
| `P1` | Fix next | A common workflow fails with no reasonable workaround, output that validators reject, a CI or quality gate that checks nothing |
| `P2` | Planned | A bug with a workaround or limited to an edge case, a usability problem, performance work, an enhancement with clear demand |
| `P3` | Backlog | A speculative feature, an exploration or spike, a long-horizon tracking issue, work that waits on another project |

Keep `P0` rare. To re-rank an issue, replace its priority label.

Public forms in portolan-registry, portolan-registry-qgis, and portolan-data leave priority out. So do alert issues that a workflow opens with the `automated` label. Triage picks the priority for these from the table alone.

### Issue forms

GitHub applies an issue form only in the web UI. `gh issue create --body` and the REST API skip it. Before filing, the synced writing hook compares the body with the form. It denies a `gh issue create` whose body lacks a required section of the form its labels select. It also denies a body it cannot read, and an issue filed through `gh api`. The hook lists the headings the body needs. The hook runs in Claude Code only, so a person or another agent runs the same check by hand (see [prose.md](prose.md#what-enforces-what)).

Write each section under the form field's label as a heading, such as `### Priority`. Pass the form's type label with `--label`.

### Milestones

An issue can have no milestone or one of these:

| Milestone | Due date | Meaning |
|---|---|---|
| `v1.0` | 2026-12-30 | Required for 1.0 |
| `Post-v1.0` | None | Wanted, but does not block 1.0 |

Use no other milestone on an open issue. Closed per-version milestones, such as portolan-cli's `v0.7.0`, remain as release history.

## Project board

Issues and human-authored pull requests go on the [Portolan Releases board](https://github.com/orgs/portolan-sdi/projects/1), initially as `Ready`. No ops workflow adds them, so add an item by hand.

| Status | Meaning |
|---|---|
| `Ready` | Work can start |
| `In progress` | Work has started |
| `Done` | Work is complete |

Bot pull requests stay off the board because Renovate, ops sync, and registry updates merge through their required checks.
