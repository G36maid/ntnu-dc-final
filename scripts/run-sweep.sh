#!/usr/bin/env bash
# Usage: bash scripts/run-sweep.sh PROGRAM RESULTS [SEED...] [--matrix checkpoint|final|demo]
#        [--par N] [--sim-time SECONDS]
set -euo pipefail
export LC_ALL=C

die() { echo "run-sweep: $*" >&2; exit 2; }
(( $# >= 2 )) || die "expected PROGRAM RESULTS [SEED...] [--matrix NAME] [--par N] [--sim-time SECONDS]"
PROG=$1
RESULTS=$2
shift 2
[[ -f $PROG && -x $PROG ]] || die "not an executable: $PROG"
[[ -n $RESULTS ]] || die "empty results path"

seeds=()
while (( $# )) && [[ $1 != --* ]]; do
    seeds+=("$1")
    shift
done
PAR=4
SIM_TIME=60
MATRIX=checkpoint
while (( $# )); do
    (( $# >= 2 )) || die "missing value for $1"
    case $1 in
        --matrix) MATRIX=$2 ;;
        --par) PAR=$2 ;;
        --sim-time) SIM_TIME=$2 ;;
        *) die "unknown flag $1" ;;
    esac
    shift 2
done

algorithms=(reno cubic bbr reno+cubic+bbr)
traffic_models=(bulk onoff)
buffers=(1)
JITTER=100
case $MATRIX in
    checkpoint)
        (( ${#seeds[@]} )) || seeds=(1 2 3)
        rtts=('checkpoint:5,10,20')
        JITTER=0
        ;;
    final)
        (( ${#seeds[@]} )) || seeds=(1 2 3 4 5)
        algorithms+=(reno+bbr+cubic cubic+reno+bbr cubic+bbr+reno bbr+reno+cubic bbr+cubic+reno)
        # ratio:access delays (ms). RTT = 4 * access + 2 ms.
        rtts=('1:5,5,5' '2:5,7.25,10.5' '4:5,10.5,21.5' '8:5,15,43.5')
        buffers=(0.25 0.5 1 2 4)
        ;;
    demo)
        (( ${#seeds[@]} )) || seeds=(1)
        algorithms=(reno+cubic+bbr)
        traffic_models=(bulk)
        rtts=('4:5,10.5,21.5')
        ;;
    *) die "unknown matrix: $MATRIX" ;;
esac

positive_int() { [[ $1 =~ ^[1-9][0-9]{0,9}$ && $1 -le 2147483647 ]]; }
positive_int "$PAR" || die "invalid parallelism: $PAR"
[[ $SIM_TIME =~ ^([0-9]+([.][0-9]*)?|[.][0-9]+)$ ]] &&
    awk -v t="$SIM_TIME" -v j="$JITTER" -v m="$MATRIX" \
        'BEGIN { exit !(t > 2 + j/1000 + (m == "demo" ? 0 : 8/3 + 2)) }' ||
    die "invalid or too short simulation duration for $MATRIX: $SIM_TIME"
declare -A seen=()
for seed in "${seeds[@]}"; do
    positive_int "$seed" || die "invalid seed: $seed"
    [[ ! -v seen[$seed] ]] || die "duplicate seed: $seed"
    seen[$seed]=1
done

configs=()
for algos in "${algorithms[@]}"; do
    for qdisc in fifo fqcodel; do
        for traffic in "${traffic_models[@]}"; do
            # The original checkpoint omitted mixed on/off.
            [[ $MATRIX == checkpoint && $algos == *+* && $traffic == onoff ]] && continue
            for rtt in "${rtts[@]}"; do
                for buffer in "${buffers[@]}"; do
                    configs+=("$algos:$qdisc:$traffic:$rtt:$buffer")
                done
            done
        done
    done
done

# A run is reusable only for the same executable, parameters and intact data.
# Check the required files before publishing the completion record last.
signature() {
    printf '%s\n' "$1"
    sha256sum -- "${@:2}"
}

run_one() {
    local algos qdisc traffic ratio delays buffer seed=$2
    IFS=: read -r algos qdisc traffic ratio delays buffer <<< "$1"
    local name="$algos-$qdisc-$traffic"
    if [[ $ratio != checkpoint ]]; then name+="-r$ratio-b$buffer"; fi
    local out="$RESULTS/$name/s$seed" stage actual
    local args=(--flows=3 --algos="${algos//+/,}" --qdisc="$qdisc" --traffic="$traffic"
                --delaysMs="$delays" --bufferBdp="$buffer" --startJitterMs="$JITTER"
                --simTime="$SIM_TIME" --seed="$seed" --tag="$name-s$seed")
    local files=(flows.csv queue.csv {cwnd,rtt,inflight}-f{0,1,2}.csv meta.csv)
    local key="$PROG_HASH ${args[*]}"
    if [[ -s $out/.complete ]] &&
        actual=$(cd "$out" && signature "$key" "${files[@]}" 2>/dev/null) &&
        [[ $actual == "$(<"$out/.complete")" ]]; then
        echo "skip  $name s$seed (verified)"
        return 0
    fi

    # Execute in a fresh directory so an interrupted rerun cannot mix old and new CSVs.
    mkdir -p -- "$out"
    stage=$(mktemp -d -- "$out/.run.XXXXXXXX")
    if ! "$PROG" "${args[@]}" --outDir="$stage" >"$stage/run.log" 2>&1; then
        echo "FAIL  $name s$seed (see $stage/run.log)" >&2
        return 1
    fi
    (
        cd "$stage"
        if ! awk -F, -v tag="$name-s$seed" '
            FILENAME == "meta.csv" { meta++; if (FNR == 2 && $1 == tag && $2 == 3) matched = 1; next }
            FILENAME == "flows.csv" { flows++; next }
            FNR == 2 && NF >= 2 { traces++; nextfile }
            END { exit !(matched && meta == 2 && flows == 4 && traces == 10) }
        ' "${files[@]}"; then
            echo "FAIL  $name s$seed (incomplete CSV output in $stage)" >&2
            exit 1
        fi
        signature "$key" "${files[@]}" >.complete
        mv -- "${files[@]}" run.log ..
        mv -- .complete ..
    )
    rmdir -- "$stage"
    echo "done  $name s$seed"
}

PROG_HASH=$(sha256sum < "$PROG")
PROG_HASH=${PROG_HASH%% *}
export -f run_one signature
export PROG RESULTS SIM_TIME JITTER PROG_HASH
mkdir -p -- "$RESULTS"

# xargs returns a failure if any worker fails. Each worker needs its own shell
# options, since bash does not inherit errexit or nounset by default.
for cfg in "${configs[@]}"; do
    for seed in "${seeds[@]}"; do
        printf '%s\0%s\0' "$cfg" "$seed"
    done
done | xargs -0 -P "$PAR" -n 2 bash -euo pipefail -c 'run_one "$@"' _

echo "$MATRIX matrix complete: $((${#configs[@]} * ${#seeds[@]})) runs in $RESULTS"
