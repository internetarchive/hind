#!/bin/bash
set -euo pipefail

# Runs all the tests.  Needs: python 3.11+, curl, jq
#
# Usage: test/run.sh  [path to project.nomad, from https://github.com/internetarchive/nomad]

cd "$(dirname "$0")/.."
PROJECT_NOMAD=${1:-"../nomad/project.nomad"}
export PYTHONDONTWRITEBYTECODE=1

echo "== shell scripts syntax"
sh   -n install.sh
bash -n bin/audit.sh

for TEST in test/*-test.py; do
  echo "== $TEST"
  python3 "$TEST"
done

if [ "${1:-}" != "" ] || [ -e "$PROJECT_NOMAD" ]; then
  echo "== test/kv-policy.py"
  python3 test/kv-policy.py "$PROJECT_NOMAD"
else
  echo "== SKIPPED test/kv-policy.py - no $PROJECT_NOMAD"
fi
