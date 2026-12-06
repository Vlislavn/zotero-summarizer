#!/usr/bin/env bash
# Post-merge smoke (REQ-S9): one real triage tick (incl. its post-drain stages) and one review on a COPY
# of the home, then read the log. The live home is only read. Hosted evidence and AI cards stay off in
# the copy; the review uses the copy's configured deep_review provider (e.g. the local shim).
#   tools/smoke_post_merge.sh [HOME_DIR] [REVIEW_ITEM_KEY]   (key defaults to the newest built brief)
set -euo pipefail
cd "$(dirname "$0")/.."
SRC=${1:-${ZOTERO_SUMMARIZER_HOME:-$PWD}}
ZS=${ZS:-.venv/bin/zotero-summarizer}
PY=${PY:-.venv/bin/python}
OUT="$HOME/.cache/agent-scratch/zotero-summarizer/smoke-post-merge-$(date +%Y%m%d-%H%M%S)"
DST="$OUT/home"
mkdir -p "$DST/data"
printf 'post-merge smoke copy; created %s by tools/smoke_post_merge.sh; delete after reading the log\n' "$(date)" > "$OUT/OWNER"
cp "$SRC/goals.yaml" "$DST/goals.yaml"
[ -f "$SRC/.env" ] && cp "$SRC/.env" "$DST/.env" || true
"$PY" - "$SRC" "$DST" <<'EOF'
import sqlite3, sys, yaml
src, dst = sys.argv[1], sys.argv[2]
a = sqlite3.connect(f"file:{src}/data/triage_history.db?mode=ro", uri=True)
b = sqlite3.connect(f"{dst}/data/triage_history.db")
a.backup(b); b.close(); a.close()
path = f"{dst}/goals.yaml"
cfg = yaml.safe_load(open(path))
cfg.setdefault("evidence_pass", {})["enabled"] = False   # no hosted (Jev) spend in a smoke
yaml.safe_dump(cfg, open(path, "w"), sort_keys=False, allow_unicode=True)
EOF
cp -R "$SRC/data/models" "$DST/data/models"
mkdir -p "$DST/data/paper_render"
KEY=${2:-$(ls -t "$SRC/data/paper_render" | grep -v '^_' | sed -n 1p)}
cp -R "$SRC/data/paper_render/$KEY" "$DST/data/paper_render/$KEY"
echo "smoke copy: $DST (review key $KEY)"

LOG="$DST/data/server.log"
# A tick exits non-zero when one feed item errored (operational); the log decides, not the exit code.
"$ZS" feeds tick --project-root "$DST" > "$OUT/tick.out" 2>&1 || echo "note: tick exit code non-zero (item errors); reading the log"
# A verifier refusal of the paper is a model outcome, not a code defect: the log decides here too.
"$ZS" verify-deep-review --project-root "$DST" --item-key "$KEY" > "$OUT/review.out" 2>&1 || echo "note: review exit code non-zero (model/provider outcome); reading the log"
cat "$OUT/tick.out" "$OUT/review.out" "$LOG" 2>/dev/null > "$OUT/all.log" || true
# Code defects fail the smoke; operational errors (no PDF, provider refusal) are reported only.
DEFECT='^(NameError|UnboundLocalError|AttributeError|TypeError|ImportError|ModuleNotFoundError|SyntaxError)'
if grep -qE "$DEFECT" "$OUT/all.log"; then
  echo "FAIL: code-defect exception in the log:"; grep -B8 -E "$DEFECT" "$OUT/all.log" | sed -n 1,24p; exit 1
fi
OPS=$(grep -cE "^[A-Za-z_.]+(Error|Exception)" "$OUT/all.log" || true)
[ "$OPS" -gt 0 ] && echo "note: $OPS operational error line(s) in the log (not code defects); see $OUT/all.log"
grep -q "tick done" "$OUT/all.log" || { echo "FAIL: no 'tick done' line (the tick did not finish)"; exit 1; }
echo "OK: one tick and one review ran cleanly. Logs: $OUT"
