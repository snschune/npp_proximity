#!/usr/bin/env bash
set -u

PY="/home/sebastian/mambaforge3/envs/harvard-npp-bs/bin/python"
SCRIPT="build_us_hazard_dataset.py"
RUNS=25
SUCCESS=0
FAIL=0

for i in $(seq 1 "$RUNS"); do
  rm -rf downloads/*
  OUT="/tmp/eia_retry_test_${i}.csv"
  LOG="/tmp/eia_retry_test_${i}.log"

  if "$PY" "$SCRIPT" "$OUT" --only eia >"$LOG" 2>&1; then
    echo "run $i: SUCCESS"
    SUCCESS=$((SUCCESS+1))
  else
    echo "run $i: FAIL"
    FAIL=$((FAIL+1))
  fi
done

echo
echo "Total runs: $RUNS"
echo "Succeeded : $SUCCESS"
echo "Failed    : $FAIL"
