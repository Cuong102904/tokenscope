#!/usr/bin/env bash
set -euo pipefail

ROOT=$(git rev-parse --show-toplevel)
PARENT=$(dirname "$ROOT")
WT_ROOT="${TOKENSCOPE_WT_ROOT:-$PARENT}"

usage() {
  cat <<'EOF'
Usage:
  scripts/harness/worktree.sh create <branch> [base]
  scripts/harness/worktree.sh list
  scripts/harness/worktree.sh clean <path_or_branch> [--force]
EOF
}

slugify() {
  printf '%s' "$1" | tr '/ ' '--' | tr -cd 'A-Za-z0-9._-'
}

find_branch_worktree() {
  local target_ref="refs/heads/$1"
  git -C "$ROOT" worktree list --porcelain | awk -v ref="$target_ref" '
    /^worktree / { path = substr($0, 10) }
    /^branch / { if (substr($0, 8) == ref) { print path; exit } }
  '
}

cmd="${1:-}"
case "$cmd" in
  create)
    [ "$#" -ge 2 ] || { usage >&2; exit 2; }
    branch="$2"
    base="${3:-customer/main}"
    if [ "$branch" = "main" ] || [ "$branch" = "master" ]; then
      echo "Refusing to create worktree for protected branch '$branch'" >&2
      exit 2
    fi
    existing=$(find_branch_worktree "$branch" || true)
    if [ -n "$existing" ]; then
      printf '%s\n' "$existing"
      exit 0
    fi
    slug=$(slugify "$branch")
    [ -n "$slug" ] || { echo "Invalid branch name '$branch'" >&2; exit 2; }
    wt_dir="$WT_ROOT/tokenscope-wt-$slug"
    if [ -e "$wt_dir" ]; then
      echo "Target worktree path already exists for another branch: $wt_dir" >&2
      exit 1
    fi
    mkdir -p "$WT_ROOT"
    if git -C "$ROOT" show-ref --verify --quiet "refs/heads/$branch"; then
      git -C "$ROOT" worktree add "$wt_dir" "$branch" >&2
    else
      if ! git -C "$ROOT" rev-parse --verify --quiet "$base" >/dev/null; then
        base="main"
      fi
      git -C "$ROOT" worktree add -b "$branch" "$wt_dir" "$base" >&2
    fi
    cd "$wt_dir" && pwd -P
    ;;
  list)
    git -C "$ROOT" worktree list
    ;;
  clean)
    [ "$#" -ge 2 ] || { usage >&2; exit 2; }
    target="$2"
    force_flag=""
    if [ "${3:-}" = "--force" ]; then
      force_flag="--force"
    fi
    if [ -d "$target" ]; then
      wt_path="$target"
    else
      wt_path=$(find_branch_worktree "$target" || true)
    fi
    [ -n "$wt_path" ] || { echo "No worktree found for '$target'" >&2; exit 1; }
    if [ -n "$force_flag" ]; then
      git -C "$ROOT" worktree remove --force "$wt_path"
    else
      git -C "$ROOT" worktree remove "$wt_path"
    fi
    ;;
  -h|--help|"")
    usage
    [ -n "$cmd" ] || exit 2
    ;;
  *)
    echo "Unknown subcommand: $cmd" >&2
    usage >&2
    exit 2
    ;;
esac
