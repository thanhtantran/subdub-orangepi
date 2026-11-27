#!/usr/bin/env bash
set -euo pipefail
MSG="${1:-Sync from internal repo}"
TREE=$(git rev-parse 'main^{tree}')
PARENT=$(git rev-parse public)
NEW=$(git commit-tree "$TREE" -p "$PARENT" -m "$MSG")
git update-ref refs/heads/public "$NEW" "$PARENT"
git push github
echo "Published $NEW"
