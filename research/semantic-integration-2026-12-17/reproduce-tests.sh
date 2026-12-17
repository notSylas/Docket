#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/../../backend"
export PYTHONPATH="$PWD/src"
export DOCKET_DATA_DIR=/tmp/dk-semantic-tests
export DOCKET_EMBED_TOKENIZER=heuristic HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1
PYTHON="../research/external-tech-eval/.venv/bin/python"
timeout 180 "$PYTHON" -m pytest tests/unit/test_semantic_integration_properties.py tests/unit/test_period_binding.py tests/unit/test_plan_schema.py tests/unit/test_unified_engine.py tests/unit/test_table_integrity.py tests/unit/test_query_trust.py tests/unit/test_inference_gateway.py tests/unit/test_doc_identity_routing.py tests/unit/test_source_completeness.py tests/unit/test_multi_source_resolution.py tests/unit/test_query_signals.py -k 'not recorded_model_output' -q
timeout 180 "$PYTHON" -m pytest tests/unit/ingestion/test_semantic_integration.py tests/unit/ingestion/test_table_engine.py tests/unit/ingestion/test_table_query.py tests/unit/ingestion/test_text_support_and_units.py tests/unit/ingestion/test_table_sections.py -q
timeout 180 .venv/bin/python -m pytest tests/e2e/test_evidence_privacy_resilience.py -q
timeout 180 .venv/bin/python -m unittest discover -s ../voice-rd/tests -p test_kivon.py
