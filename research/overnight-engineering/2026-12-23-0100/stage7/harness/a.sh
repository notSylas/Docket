#!/usr/bin/env bash
cd /home/pc/Desktop/Rajdeep_Dev/Docket
exec services/document-worker/.venv-worker/bin/python research/overnight-engineering/2026-12-23-0100/stage7/harness/ask.py /tmp/claude-1000/s/260048111998/scratchpad/stage7/data/.kernel/d.sock /home/pc/Desktop/Rajdeep_Dev/Docket/research/ledgers/docket-generations.jsonl "$@"
