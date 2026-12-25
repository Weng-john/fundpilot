#!/usr/bin/env bash
# Usage: yield-alert.sh <dir with alert.txt and alert.md>. Needs gh, GH_TOKEN, GH_REPO and OWNER.
# Keeps at most one open issue labelled "yield-alert".
set -euo pipefail
dir=$1
state=$(cat "$dir/alert.txt")
open=$(gh issue list --label yield-alert --state open --json number --jq '.[0].number // empty')

case "$state" in
  open)
    if [ -n "$open" ]; then
      echo "issue #$open is already open"
    else
      gh label create yield-alert --color 0e8a16 --description "Yield beats insured deposits" --force
      { echo "@$OWNER 有平台的利率明顯高於定存。"; echo; cat "$dir/alert.md"; } > "$dir/body.md"
      gh issue create --title "利率提醒：有平台高於定存" --label yield-alert \
        --assignee "$OWNER" --body-file "$dir/body.md"
    fi
    ;;
  close)
    if [ -n "$open" ]; then
      { echo "利率已回落到門檻以下，自動關閉。"; echo; cat "$dir/alert.md"; } > "$dir/body.md"
      gh issue comment "$open" --body-file "$dir/body.md"
      gh issue close "$open"
    else
      echo "no open alert"
    fi
    ;;
  keep) echo "no change" ;;
  *) echo "unexpected state: $state" >&2; exit 1 ;;
esac
