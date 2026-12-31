# Maintaining CI

Procedures for portolan-ops maintainers. The rules for every CI change live in [norms/ci.md](../norms/ci.md).

## Shipping a CI change

Each repo calls a local copy of the shared workflow, at the same path as in this repo. A merge to `main` runs sync, and sync opens a pull request in each repo whose copy changed. That pull request runs the new workflow in the repo's own CI. It merges itself when the repo's required checks pass. A sync pull request that fails stays open, and the repo keeps its old copy until someone fixes it.

To roll back, revert the change in this repo and merge. Sync opens a new pull request with the old copy.

## Adding a repo to a family

1. Copy the family caller from `ci/` to `.github/workflows/ci.yml`.
2. Confirm that the portolan-renovate app can reach the repo, and delete any `.github/dependabot.yml`. Renovate needs no file in the repo.
3. Add the repo to `sync/manifest.yml` so it receives the shared workflow the caller uses, the agent files, the contributing guide, and the AI policy.
4. Fix what the new checks find.
5. Delete the old workflows after the new caller passes.

Each repo maintains its own copy of the family caller, because repos set different inputs. Sync would overwrite them.

## Sync

Sync writes default branches only. To report drift on a long-lived release branch, list it under `extra_branches` in `sync/manifest.yml`. The repo cherry-picks the fixes itself. Remove the entry once the branch merges. Otherwise the weekly report fails on a branch nobody uses.

Sync refuses to push when the `ops-sync` branch holds a commit it did not make. Merge or drop that commit, then rerun sync.

Sync turns on auto-merge for every sync pull request. The pull request waits for the repo's required checks, or merges at once when the branch requires none. The repo needs `allow_auto_merge` on.

## Branch protection

`sync/protection.yml` records the required checks and review count for each protected branch. Each branch requires the jobs that build and test its repo. Renovate merges every update on the required checks alone. When a branch has no required check, its `note` says why.

All branches set `reviews: 0`. A maintainer cannot approve their own work, and auto-merge ignores admin bypass. In portolan-cli#777, a review requirement blocked a sync pull request whose checks passed.

`protection-audit.yml` runs `scripts/check_protection.py` every Monday and keeps one issue open until GitHub matches the record. Update the record before you change GitHub.

Classic protection and rulesets are stored apart. Moving a branch between them drops its required checks without warning.

Update required checks with the endpoint that changes only checks:

```bash
gh api -X PATCH \
  repos/OWNER/REPO/branches/main/protection/required_status_checks \
  -f 'contexts[]=check' \
  -f 'contexts[]=test'
```

The call sets the whole list, so name every check the record names. To require no check at all, delete the rule:

```bash
gh api -X DELETE \
  repos/OWNER/REPO/branches/main/protection/required_status_checks
```

`PUT .../protection` replaces the whole object and deletes the review rules.

Require a check only after it has passed several times, and only if it runs on every pull request. A push-only check, a workflow with a `paths:` filter, or a job with an `if:` that skips some pull requests leaves those pull requests waiting forever.

## Dependabot settings

Renovate opens every dependency pull request, security fixes included. Dependabot security updates stay off in every repo. Dependabot alerts and the dependency graph stay on, because Renovate reads the alerts. The `dependabot` map in `sync/protection.yml` records this, and `protection-audit.yml` reports each repo that differs.

Security updates are a repo setting apart from `dependabot.yml`. A repo without that file can still have the setting on.

A code security configuration for the whole org sets all three. GitHub enforces it on every repo and on new repos. Change the configuration, not one repo. Find its ID, then change the one field:

```bash
gh api orgs/portolan-sdi/code-security/configurations \
  --jq '.[] | "\(.id) \(.name) \(.dependabot_security_updates)"'
gh api -X PATCH \
  orgs/portolan-sdi/code-security/configurations/CONFIG_ID \
  -f dependabot_security_updates=disabled
```

## Tool versions

Workflows read prek and pyyaml versions from the org variables `PREK_VERSION` and `PYYAML_VERSION`, with an inline fallback. GitHub applies a change to an org variable in every repo at once, with no review. Treat it as a deployment.

Renovate updates each literal that has a `# renovate:` comment on the line above it. When an org variable overrides the literal, also update the variable. The pull request body says so.

Renovate updates `LYCHEE_VERSION` in `scripts/lychee.sh` and then runs `scripts/lychee_sums.sh`, which rewrites every platform checksum. To update lychee by hand, change the version and run that script.
