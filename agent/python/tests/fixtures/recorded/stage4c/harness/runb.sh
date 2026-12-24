#!/bin/sh
# usage: runb.sh KIND(exposed|fixtures) LIBKEY DOCS CASES OUT
S=$(cat ../results/scratch_path.txt)
export PYTHONPATH=$PWD:/home/pc/Desktop/Rajdeep_Dev/Docket/services/document-worker/src:/home/pc/Desktop/Rajdeep_Dev/Docket/tooling/alpha
export ALPHA_GEN_LOG=/home/pc/Desktop/Rajdeep_Dev/Docket/research/ledgers/docket-generations.jsonl
S4_LIB=$S/lib-$2 S4_DOCS=$3 S4_CASES=$4 WPX_PROFILE=kernel-alpha /home/pc/Desktop/Rajdeep_Dev/Docket/services/document-worker/.venv/bin/python run_real.py $1 ../results/$5.json > ../results/$5.log 2>&1
