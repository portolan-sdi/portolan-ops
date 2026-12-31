---
name: setup-repo
description: >
  Scaffold a new portolan-sdi repo, or bring an existing one up to org
  norms. Use when asked to "set up a repo", "stand up a new repo", "add
  org boilerplate", or "bring this repo up to ops standards". Reads the
  canonical files from portolan-ops and applies the norms in norms/.
---

# Setup a portolan-sdi repo

Scaffold a repo to org standards. Ground truth is [portolan-ops](https://github.com/portolan-sdi/portolan-ops). Never invent values this repo already defines.

## Step 1: Assess

Inventory what exists before writing anything: `LICENSE`, `README.md`, `AGENTS.md`, `.github/workflows/`, `.pre-commit-config.yaml`, and (Python) `pyproject.toml`. Read before write. Merge, never blindly overwrite.

Determine the repo's CI family from `norms/ci.md`: python-package or stac-extension. A repo in neither family keeps its own CI.

## Step 2: Confirm the checklist

Present what will be added or changed and get confirmation. Everything below is on by default except PyPI publishing, which is opt-in.

## Step 3: Apply

1. **LICENSE** — copy `LICENSE` from portolan-ops (Apache-2.0). Never another license without a human decision recorded in `norms/repos.md`.
2. **README.md** — from `templates/repo/README.md` if missing. Otherwise leave it alone.
3. **AGENTS.md** — from `templates/repo/AGENTS.md`. If the file exists, splice only the `ops-sync:begin`/`ops-sync:end` block at the top.
4. **CI** — copy the family's caller from `ci/<family>/ci.yml` to `.github/workflows/ci.yml`. Also copy the shared workflow it calls, such as `.github/workflows/reusable-python-ci.yml`, to the same path. Sync keeps that copy current after step 10. Delete superseded inline workflows only after the caller runs green.
5. **CLAUDE.md** — copy `templates/repo/CLAUDE.md` to `CLAUDE.md`. `CLAUDE.md` is the only way Claude Code sees `AGENTS.md`. Repo-specific instructions go in `AGENTS.md`, never in `CLAUDE.md`, which sync overwrites.
6. **links.yml** — copy `ci/links.yml` to `.github/workflows/links.yml`, and `.github/workflows/reusable-links.yml` to the same path. Run `../portolan-ops/scripts/lychee.sh --offline .` from the repo root and fix what it reports. Put a justified exception in `lychee.toml` (paths) or `.lycheeignore` (URLs), never in the org rules in `lychee/org.toml`. See the "Links" section of `norms/ci.md`.
7. **Dependency updates** — confirm that the portolan-renovate app can reach the repo. Delete any `.github/dependabot.yml`, because Renovate replaces it and needs no file in the repo.
8. **pre-commit** (Python) — from `templates/repo/.pre-commit-config.yaml`, merged with any existing hooks. Install all three stages: `uvx prek install --hook-type pre-commit --hook-type commit-msg --hook-type pre-push`.
9. **pyproject.toml** (Python) — dependency groups `dev` (pytest, pre-commit, ruff, deptry) and `docs` (mkdocs-material, mkdocstrings), with ruff config per the family reference (rashid). Add `[tool.commitizen]`, and `[tool.deptry]` where the package name differs from an import name.
10. **Register the repo** — add it to `sync/manifest.yml` in portolan-ops (LICENSE, CONTRIBUTING.md, AI_POLICY.md, AGENTS.md, CLAUDE.md, and links.yml entries at minimum, plus an entry for each reusable workflow the repo calls) and to the org-profile repo table in `sync/files/org-profile/README.md`.

## Hard rules

- Pin every GitHub Action to a full commit SHA with a version comment. Verify the SHA against the action's repo. Never write one from memory.
- `permissions: contents: read` at workflow top level. Broaden per job only as needed.
- Python tooling is `uv`. Test matrix default is 3.11–3.13.
- Conventional commits and squash-merge.
- Copy `CONTRIBUTING.md` and `AI_POLICY.md` from `policies/` into the repo root. If a separate contribution guide already exists there, put both shared files in `.github/`. For the code of conduct, security policy, and templates, use the org `.github` defaults unless the repo needs an override.

## Step 4: Validate

Run the repo's linters and tests (`uv run pre-commit run --all-files`, `uv run pytest`, or the family equivalent). In portolan-ops, run `python3 scripts/check_manifest.py`. Nothing is done until everything is green.
