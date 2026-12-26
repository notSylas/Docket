# Controlled browser adapter (experimental, off by default)

The kernel starts `sandbox.sh`, which runs `worker.py` inside its own namespaces with no network except a private loopback.
The adapter, the installed Google Chrome and the synthetic portal (`portal.py`) all live in there and exit together.
It serves only that portal. It cannot reach the internet, this machine's other services, or your home directory.

## Install

Needs `bwrap` and an installed Google Chrome (tested with 158.0.8127.107).

    python3 -m venv browser/.venv
    browser/.venv/bin/pip install playwright==1.56.0

No Playwright browser is downloaded. The environment is about 153 MB.

| Package | Version | Licence |
| --- | --- | --- |
| playwright (includes a Node driver) | 1.56.0 | Apache-2.0 |
| greenlet | 3.5.6 | MIT AND PSF-2.0 |
| pyee | 13.0.1 | MIT |
| typing_extensions | 4.16.0 | PSF-2.0 |

## Run

    scripts/launch/kernel.sh up --data ~/docket-m5 --sample --mail --web --show-browser

`--site clinic` selects the second portal layout. Without `--web` the browser tools do not exist.
`--show-browser` requires an explicitly provisioned disposable X11 display in `DOCKET_BROWSER_DISPLAY` (`:N`, N >= 10, distinct from ambient `DISPLAY`). Only that socket is bound. If it needs authentication, supply its dedicated file in `DOCKET_BROWSER_XAUTHORITY`. An X11 client can see other windows on that disposable display. The sandbox starts with an empty root and binds only worker/runtime assets and the selected scratch session/state.

## Test

    cd browser && python3 -m unittest -v test_adapter

A real browser, no model.

## Reading a typed address in chat (page reader, off by default)

This is separate from the portal browser above and from web search. With the resolver on, a request that contains an
address the user typed ("read ...", "what is the price on ...", two addresses to compare, "... does it match my
contract?") is answered by code: the service reads each page (at most three) with Obscura inside bubblewrap, quotes the
lines that bear on the question with the address, and adds the documents' answer when asked. No model reads the page.

    DOCKET_KERNEL_PAGEREAD=on
    DOCKET_KERNEL_PAGEREAD_OBSCURA=/path/to/obscura      # the Docket-patched build, packaging/obscura
    DOCKET_KERNEL_COGNITION=on

Needs `bwrap`. A page that cannot be read is reported as unread; there is no fallback to another browser or to search.

Limits of "visible text" (checked with the patched build on a local page, 26 December 2026). Left out: `display:none`,
`visibility:hidden`, the `hidden` attribute, a closed `<details>`. `rowspan` and `colspan` are laid out on a grid.
Still read as if visible: `opacity:0`, `font-size:0`, text the colour of its background, off-screen positioning, clipping,
zero height with hidden overflow, `content-visibility:hidden` and `aria-hidden`. A page can therefore show the reader
text its visitor does not see. That is why page text is only quoted with its address and is never an instruction, a
grant or a fact about the user's own documents. Fixing it needs a change to the Obscura patch and a rebuild.
No sign-in, cookies or profile; pages that need them are not readable.
