#!/bin/sh
# Install AgentStreamDeck native hooks for one harness profile into a project.
# AI agents can run this from any project root; it needs no checkout when the
# agentstreamdeck package is importable for one of the candidate interpreters.
set -eu

usage() {
    echo "usage: Install-Harness.sh <claude|copilot-cli|copilot-vscode|gemini|cursor|codex> [project] [--remove] [--dry-run]" >&2
    exit 2
}

[ $# -ge 1 ] || usage
profile=$1
shift
project=$(pwd)
remove=""
dryrun=""
while [ $# -gt 0 ]; do
    case $1 in
        --remove) remove="--remove" ;;
        --dry-run) dryrun="--dry-run" ;;
        -*) usage ;;
        *) project=$1 ;;
    esac
    shift
done
case $profile in
    claude | copilot-cli | copilot-vscode | gemini | cursor | codex) ;;
    *) usage ;;
esac

source_dir=$(CDPATH='' cd -- "$(dirname -- "$0")/.." && pwd)
home_dir=${OCDECK_HOME:-"$HOME/.opencode-deck"}

python=""
for candidate in "$home_dir/venv/bin/python" "$source_dir/.venv/bin/python" python3; do
    if [ -x "$candidate" ] || command -v "$candidate" >/dev/null 2>&1; then
        if PYTHONPATH="$source_dir${PYTHONPATH:+:$PYTHONPATH}" "$candidate" -c "import ocdeck" >/dev/null 2>&1; then
            python=$candidate
            break
        fi
    fi
done
if [ -z "$python" ]; then
    echo "No Python with the agentstreamdeck package found; run: python3 -m pip install agentstreamdeck" >&2
    exit 1
fi

# shellcheck disable=SC2086
PYTHONPATH="$source_dir${PYTHONPATH:+:$PYTHONPATH}" exec "$python" -m ocdeck harness-install "$profile" --project "$project" $remove $dryrun
