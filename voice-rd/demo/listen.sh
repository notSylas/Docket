#!/usr/bin/env bash
# Blind voice rating; keys and resume are described in demo/listen.py. Do not open KEY.json until you have finished.
exec python3 -I "$(dirname "$0")/listen.py"
