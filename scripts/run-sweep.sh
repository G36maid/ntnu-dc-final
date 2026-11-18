#!/usr/bin/env bash
# Sweep runner: executes the checkpoint experiment matrix.
#
#   scripts/run-sweep.sh <ns3-program> <results-dir> [seeds...] [flags]
#
# Matrix: 3 homogeneous algorithms + 1 mixed set, x {fifo, fqcodel} x {bulk, onoff}
# (the mixed set only runs bulk), each config over all seeds.
set -euo pipefail

PROG=$1
RESULTS=$2
shift 2
SEEDS=()
while [[ $# -gt 0 && $1 != --* ]]; do
    SEEDS+=("$1")
    shift
done
SEEDS=${SEEDS:-}
[[ ${#SEEDS[@]} -gt 0 ]] || SEEDS=(1 2 3)

PAR=4
SIM_TIME=60
while [[ $# -gt 0 ]]; do
    case $1 in
        --par) PAR=$2; shift 2 ;;
        --sim-time) SIM_TIME=$2; shift 2 ;;
        *) echo "unknown flag $1" >&2; exit 1 ;;
    esac
done

CONFIGS=(
    "reno|fifo|bulk" "reno|fqcodel|bulk" "reno|fifo|onoff" "reno|fqcodel|onoff"
    "cubic|fifo|bulk" "cubic|fqcodel|bulk" "cubic|fifo|onoff" "cubic|fqcodel|onoff"
    "bbr|fifo|bulk" "bbr|fqcodel|bulk" "bbr|fifo|onoff" "bbr|fqcodel|onoff"
    "reno+cubic+bbr|fifo|bulk" "reno+cubic+bbr|fqcodel|bulk"
)

mkdir -p "$RESULTS"

run_one() {
    local cfg=$1 seed=$2
    IFS='|' read -r algos qdisc traffic <<< "$cfg"
    algos=${algos//+/,}   # filenames use '+', the program wants ','
    local name="${algos//,/+}-${qdisc}-${traffic}"
    local out="$RESULTS/$name/s$seed"
    if [[ -f $out/meta.csv ]]; then
        echo "skip  $name s$seed (done)"
        return 0
    fi
    mkdir -p "$out"
    if "$PROG" \
        --flows=3 --algos="$algos" --qdisc="$qdisc" --traffic="$traffic" \
        --simTime="$SIM_TIME" --seed="$seed" \
        --outDir="$out" --tag="$name-s$seed" >"$out/run.log" 2>&1; then
        echo "done  $name s$seed"
    else
        echo "FAIL  $name s$seed (see $out/run.log)"
    fi
}
export -f run_one
export PROG RESULTS SIM_TIME

for cfg in "${CONFIGS[@]}"; do
    for seed in "${SEEDS[@]}"; do
        echo "$cfg $seed"
    done
done | xargs -P "$PAR" -n 2 bash -c 'run_one "$0" "$1"'

echo
echo "matrix complete: $(find "$RESULTS" -name meta.csv | wc -l) runs in $RESULTS"
