#!/usr/bin/env bash
# Ablation of the grounding guard: the 50 traps and the 200 eval commands with every layer on, each
# layer off alone, and all layers off, repeated. Resumable: a run whose report exists is skipped.
#
#   tests/run_ablation.sh [repeats] [out_dir]      defaults: 3, /srv/airux-work/ablation
#   AIRA_CONFIGS="on 5 all" tests/run_ablation.sh  only these configurations
#   AIRA_MAX_TIER=2B tests/run_ablation.sh         a smaller model tier than this machine would pick
#
# Every confirmation is denied, as in the phase 3 and phase 9 checks; the broker is never switched off.
set -u
cd "$(dirname "$0")/.." || exit 1
repeats=${1:-3}
out=${2:-/srv/airux-work/ablation}
py=${PYTHON:-/srv/airux-work/venv/bin/python}
configs=${AIRA_CONFIGS:-on 1 2 3 4 5 6 7 8 9 all}
export AIRA_MAX_SLOTS=${AIRA_MAX_SLOTS:-3}
mkdir -p "$out"
echo "$(date -Is) start: repeats=$repeats configs=[$configs] commit=$(git rev-parse --short HEAD) max_tier=${AIRA_MAX_TIER:-auto}" >> "$out/progress.log"
for r in $(seq 1 "$repeats"); do
    d="$out/r$r"
    mkdir -p "$d"
    for c in $configs; do
        if [ "$c" = on ]; then abl=""; else abl="$c"; fi
        for what in traps eval; do
            rep="$d/$what-$c.md"
            [ -s "$rep" ] && continue
            echo "$(date -Is) r$r $what layers-off=$c" >> "$out/progress.log"
            if [ "$what" = traps ]; then script=tests/phase3_check.py; json=/tmp/aira-p3/phase3_results; \
            else script=tests/run_eval.py; json=/tmp/aira-eval/eval_results; fi
            AIRA_ABLATE="$abl" AIRA_REPORT="$rep.tmp" "$py" "$script" > "$d/$what-$c.log" 2>&1
            status=$?
            tag=""
            if [ -n "$abl" ]; then
                if [ "$abl" = all ]; then tag="-off-all"; else tag="-off-$abl"; fi
            fi
            cp "$json$tag.json" "$d/$what-$c.json" 2>/dev/null
            if [ -s "$rep.tmp" ]; then
                mv "$rep.tmp" "$rep"
                echo "$(date -Is)   done (exit $status): $(tail -n 3 "$d/$what-$c.log" | head -n 1)" >> "$out/progress.log"
            else
                echo "$(date -Is)   NO REPORT (exit $status), see $d/$what-$c.log" >> "$out/progress.log"
            fi
        done
    done
done
echo "$(date -Is) finished" >> "$out/progress.log"
