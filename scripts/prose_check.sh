#!/usr/bin/env bash
# Run the org prose check the way CI runs it.
#
# reusable-vale.yml calls this script, and so does a person at a terminal,
# so both use the same Vale version, the same rules, and the same baseline.
#
#   ops/scripts/prose_check.sh                 # this repo, CI's failure mode
#   ops/scripts/prose_check.sh --ops-ref v1    # the rules downstream CI uses
#   ops/scripts/prose_check.sh --base origin/main --fail-on new-errors
#
# Run it from the root of the repo to check, or pass --repo. The script:
#
#   - installs the pinned Vale release below into a cache, once per version.
#     VALE_BIN skips the download and uses the binary it names.
#   - takes the rules from the portolan-ops checkout it lives in. --ops-ref
#     exports another ops ref instead. Downstream CI uses the v1 tag.
#   - fetches the pinned style packages with scripts/vale_sync.sh.
#   - reports every alert, extracts website copy from messages/en.json, and
#     reports selected proselint findings. None of these fail.
#   - fails per --fail-on:
#       error       every error-level finding fails (portolan-ops itself)
#       new-errors  only errors the change adds fail (every other repo).
#                   The baseline is --base-dir, or the --base ref, or the
#                   merge base with origin/HEAD.
#       none        report only
#
# Options:
#   --repo DIR       repo to check (default: the current git root)
#   --ops-ref REF    take the rules from this ops ref (default: this checkout)
#   --fail-on MODE   error, new-errors, or none (default: error in ops,
#                    new-errors elsewhere)
#   --base REF       baseline commit for new-errors
#   --base-dir DIR   baseline tree for new-errors, already checked out
#   --head REF       compare renames up to this commit, not the working tree
#   --paths "A B"    paths to lint (default: .)
#   --glob GLOB      Vale file glob (default: *)
#   --messages FILE  website message catalogue (default: messages/en.json)
#   --test-rules     also run scripts/test_vale_styles.py from ops
#   --no-lint        skip linting. Use with --test-rules.
set -euo pipefail

# renovate: datasource=github-releases depName=vale-cli/vale
VALE_VERSION=3.28.1
# renovate: datasource=pypi depName=proselint
PROSELINT_VERSION=0.16.0

script_ops=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)

repo=""
ops_ref=""
fail_on=""
base=""
base_dir=""
head=""
paths="."
glob="*"
messages="messages/en.json"
test_rules=false
lint=true

while (($#)); do
  case "$1" in
    --repo) repo=$2; shift 2 ;;
    --ops-ref) ops_ref=$2; shift 2 ;;
    --fail-on) fail_on=$2; shift 2 ;;
    --base) base=$2; shift 2 ;;
    --base-dir) base_dir=$2; shift 2 ;;
    --head) head=$2; shift 2 ;;
    --paths) paths=$2; shift 2 ;;
    --glob) glob=$2; shift 2 ;;
    --messages) messages=$2; shift 2 ;;
    --test-rules) test_rules=true; shift ;;
    --no-lint) lint=false; shift ;;
    -h | --help) sed -n '2,38p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) echo "prose_check: unknown argument $1" >&2; exit 2 ;;
  esac
done

repo=$(cd "${repo:-$(git rev-parse --show-toplevel)}" && pwd)

work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT

# The rules. An exported ref matches what CI checks out at that ref.
ops=$script_ops
if [ -n "$ops_ref" ]; then
  ops=$work/ops
  mkdir -p "$ops"
  git -C "$script_ops" archive "$ops_ref" | tar -x -C "$ops"
fi
echo "rules: portolan-ops@$(git -C "$script_ops" rev-parse --short "${ops_ref:-HEAD}")"

if [ -z "$fail_on" ]; then
  if [ "$repo" = "$script_ops" ]; then fail_on=error; else fail_on=new-errors; fi
fi
case "$fail_on" in
  error | new-errors | none) ;;
  *) echo "prose_check: unknown --fail-on $fail_on" >&2; exit 2 ;;
esac

# The Vale binary.
vale_target() {
  case "$(uname -s)-$(uname -m)" in
    Linux-x86_64) echo Linux_64-bit ;;
    Linux-aarch64 | Linux-arm64) echo Linux_arm64 ;;
    Darwin-arm64) echo macOS_arm64 ;;
    Darwin-x86_64) echo macOS_64-bit ;;
    *) echo "prose_check: no Vale release for $(uname -s) $(uname -m)" >&2; return 1 ;;
  esac
}

if [ -z "${VALE_BIN:-}" ]; then
  cache=${XDG_CACHE_HOME:-$HOME/.cache}/portolan-ops/vale-$VALE_VERSION
  VALE_BIN=$cache/vale
  if [ ! -x "$VALE_BIN" ]; then
    mkdir -p "$cache"
    asset="vale_${VALE_VERSION}_$(vale_target).tar.gz"
    url="https://github.com/vale-cli/vale/releases/download/v$VALE_VERSION/$asset"
    curl -fsSL --retry 3 "$url" -o "$work/vale.tar.gz"
    tar -xzf "$work/vale.tar.gz" -C "$cache" vale
  fi
fi
"$VALE_BIN" --version
vale_dir=$(cd "$(dirname "$VALE_BIN")" && pwd)
export PATH="$vale_dir:$PATH"

# The style packages. vale_sync.sh calls `vale`, which PATH now resolves
# to the pinned binary.
(cd "$ops" && "$script_ops/scripts/vale_sync.sh")

if $test_rules; then
  (cd "$ops" && python3 scripts/test_vale_styles.py)
fi
$lint || exit 0

config=$ops/.vale.ini

extract_messages() {
  if [ -f "$1/$messages" ]; then
    (cd "$1" && python3 "$ops/scripts/vale_messages.py" extract "$messages")
  fi
}

# vale_run DIR LEVEL OUTPUT: lint DIR at LEVEL. The caller decides what a
# non-zero exit means.
vale_run() {
  local dir=$1 level=$2 output=$3
  # shellcheck disable=SC2086
  (cd "$dir" && vale --config "$config" --glob "$glob" \
    --minAlertLevel "$level" --output "$output" $paths)
}

extract_messages "$repo"

echo "== Every Vale alert"
vale_run "$repo" suggestion line || true

if [ -f "$repo/.vale-web/messages.map.json" ]; then
  echo "== Website copy alerts, by message key"
  (cd "$repo" && vale --config "$config" --glob "$glob" \
    --minAlertLevel suggestion --output JSON .vale-web/messages.md \
    | python3 "$ops/scripts/vale_messages.py" remap) || true
fi

echo "== Selected proselint findings"
mapfile -d '' files < <(
  git -C "$repo" ls-files -z -- '*.md' '*.mdx' \
    ':(exclude).claude/**' \
    ':(exclude)policies/AI_POLICY.md' \
    ':(exclude)policies/CODE_OF_CONDUCT.md' \
    ':(exclude)brand/slidev-addon-portolan/example/slides.md'
)
if [ -f "$repo/.vale-web/messages.md" ]; then
  files+=(.vale-web/messages.md)
fi
if ((${#files[@]})); then
  (cd "$repo" && uvx --from "proselint==$PROSELINT_VERSION" proselint check \
    --config "$ops/proselint.json" "${files[@]}") || true
fi

case "$fail_on" in
  none)
    exit 0
    ;;
  error)
    echo "== Gate: every error"
    vale_run "$repo" error line
    ;;
  new-errors)
    echo "== Gate: errors this change adds"
    if [ -z "$base_dir" ]; then
      if [ -z "$base" ]; then
        base=$(git -C "$repo" merge-base HEAD origin/HEAD 2>/dev/null ||
          git -C "$repo" merge-base HEAD origin/main)
      fi
      base_dir=$work/base
      mkdir -p "$base_dir"
      git -C "$repo" archive "$base" | tar -x -C "$base_dir"
    fi
    base_dir=$(cd "$base_dir" && pwd)
    if [ -z "$base" ]; then
      base=$(git -C "$base_dir" rev-parse HEAD)
    fi
    extract_messages "$base_dir"
    vale_run "$repo" error JSON > "$work/current-vale.json" || true
    vale_run "$base_dir" error JSON > "$work/base-vale.json" || true
    # shellcheck disable=SC2086
    git -C "$repo" diff --name-status -z --find-renames "$base" $head -- \
      > "$work/renames"
    python3 "$ops/scripts/compare_vale.py" \
      "$work/base-vale.json" "$work/current-vale.json" \
      --renames "$work/renames"
    ;;
esac
