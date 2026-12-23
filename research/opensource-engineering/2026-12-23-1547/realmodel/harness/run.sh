#!/bin/sh
# usage: run.sh LIB DOCS script args...  (frozen code)
SC=/tmp/claude-1000/s/245365216758/scratchpad
export SCR=$SC PYTHONPATH=$SC/work/h:$SC/frozen/services/document-worker/src:$SC/frozen/tooling/alpha WPX_SRC_PATH=$SC/frozen/services/document-worker/src
LIB=$1; DOCS=$2; shift 2
cd $SC/work/h
S4_LIB=$LIB S4_DOCS=$DOCS WPX_PROFILE=kernel-alpha exec /home/pc/Desktop/Rajdeep_Dev/Local_Agent/backend/.venv/bin/python "$@"
