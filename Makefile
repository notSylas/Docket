# Docket: root developer interface. `make -j4 test` runs the independent suites side by side.
# Nothing here downloads a model or calls one.
SHELL := /bin/bash
ROOT  := $(CURDIR)
WORKER  := services/document-worker
# The project's own environment (tooling/launch/make-venv.sh) when it exists, else the linked one.
PYTHON  ?= $(if $(wildcard $(ROOT)/.venv-docket/bin/python),$(ROOT)/.venv-docket/bin/python,$(ROOT)/$(WORKER)/.venv/bin/python)
# Pinned to this checkout: an installed environment may point at another one.
export PYTHONPATH := $(ROOT)/$(WORKER)/src:$(ROOT)/tooling/alpha
ARGS ?= --demo

.PHONY: help doctor origin build build-rust build-web build-voice test test-rust test-python test-web test-voice test-workers lint dev stop

help:
	@echo "make doctor | build | build-voice | test (use -j4) | lint | dev [ARGS=...] | stop [ARGS=...]"

doctor: origin
	@./docket diagnose

# The engine and the model-call counter must load from this checkout, not from the one an environment was installed from.
origin:
	@"$(PYTHON)" -c 'import sys,docket,ledger; bad=[m.__file__ for m in (docket,ledger) if not m.__file__.startswith("$(ROOT)/")]; sys.exit("loads from another checkout: %s" % bad if bad else 0)' \
	  && echo "  ok       Python code loads from this checkout"

build: build-rust build-web

build-rust:
	cargo build --release --offline --locked --workspace

build-web:
	cd apps/desktop && npm run -s build
	cd apps/desktop/src-tauri && cargo build --release --offline --locked

# Needs the development files under services/voice/build (see services/voice/README.md).
build-voice:
	cd services/voice/runtime && . ./env.sh && cargo build --release --offline --locked

test: test-rust test-python test-web test-voice test-workers

test-rust:
	cargo test --offline --locked --workspace

test-python: origin
	cd $(WORKER) && "$(PYTHON)" -m pytest tests -q

test-web:
	cd apps/desktop && npm test && npx --no-install tsc --noEmit && npm run -s build
	cd apps/desktop/src-tauri && cargo test --offline --locked

test-voice:
	cd services/voice && .venv-kivon/bin/python tools/run_tests.py
	cd services/voice/runtime && . ./env.sh && cargo test --release --offline --locked

test-workers:
	services/browser-worker/.venv/bin/python services/browser-worker/test_adapter.py
	python3 services/visual-worker/test_desk.py
	python3 services/inference/test_gate.py
	"$(PYTHON)" -m pytest -q tooling/alpha/test_ledger.py

lint:
	cargo fmt --all --check
	cargo clippy --offline --locked --workspace --all-targets -- -D warnings

dev:
	./docket start $(ARGS)

stop:
	./docket stop $(ARGS)

QA_PYTHON ?= python3

.PHONY: qa-doctor qa-engineering qa-desktop qa-voice qa-intelligence qa-computer qa-browser qa-security qa-performance qa-package qa-all qa-core qa-release qa-release-core qa-report

qa-doctor qa-engineering qa-desktop qa-voice qa-intelligence qa-computer qa-browser qa-security qa-performance qa-package:
	$(QA_PYTHON) tooling/qa/run.py $(patsubst qa-%,%,$@)

qa-all:
	$(QA_PYTHON) tooling/qa/run.py all

# Core intelligence qualification only; voice, browser, computer control, desktop and package are excluded, not passed.
qa-core:
	$(QA_PYTHON) tooling/qa/run.py --profile core all

# Release gates: non-zero unless every verdict of the profile is PASS.
qa-release-core:
	$(QA_PYTHON) tooling/qa/run.py --profile core --strict all

qa-release:
	$(QA_PYTHON) tooling/qa/run.py --strict all

qa-report:
	$(QA_PYTHON) tooling/qa/report.py --out $(or $(QA_RUN),$(lastword $(sort $(wildcard research/automated-qualification/*))))
