# Controlled browser adapter (experimental, off by default)

The kernel starts `sandbox.sh`, which runs `worker.py` inside its own namespaces with no network except a private loopback.
The adapter, the installed Google Chrome and the synthetic portal (`portal.py`) all live in there and exit together.
It serves only that portal. It cannot reach the internet, this machine's other services, or your home directory.

## Install

Needs `bwrap` and an installed Google Chrome (tested with 158.0.8127.107).

    python3 -m venv services/browser-worker/.venv
    services/browser-worker/.venv/bin/pip install playwright==1.56.0

No Playwright browser is downloaded. The environment is about 153 MB.

| Package | Version | Licence |
| --- | --- | --- |
| playwright (includes a Node driver) | 1.56.0 | Apache-2.0 |
| greenlet | 3.5.6 | MIT AND PSF-2.0 |
| pyee | 13.0.1 | MIT |
| typing_extensions | 4.16.0 | PSF-2.0 |

## Run

    tooling/launch/kernel.sh up --data ~/docket-m5 --sample --mail --web --show-browser

`--site clinic` selects the second portal layout. Without `--web` the browser tools do not exist.
`--show-browser` requires an explicitly provisioned disposable X11 display in `DOCKET_BROWSER_DISPLAY` (`:N`, N >= 10, distinct from ambient `DISPLAY`). Only that socket is bound. If it needs authentication, supply its dedicated file in `DOCKET_BROWSER_XAUTHORITY`. An X11 client can see other windows on that disposable display. The sandbox starts with an empty root and binds only worker/runtime assets and the selected scratch session/state.

## Test

    cd services/browser-worker && python3 -m unittest -v test_adapter

A real browser, no model.
