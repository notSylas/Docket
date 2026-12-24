# Obscura page reader (optional)

Docket can read ONE web page per request with Obscura, a small headless page reader, to answer a question about a page the user
named. It is not unrestricted browser automation: one short-lived `obscura fetch --dump markdown` process per request, inside a
bubblewrap sandbox, off by default.

- Not in the base package (128 MB unstripped, 45 MB as a gzip archive). Install it separately:
  `docket-obscura install docket-obscura-0.1.0-dev-0f93485-linux-x86_64.tar.gz` (or `install.sh --with-obscura FILE`).
- Turn it on: `docket-obscura enable` (restart Docket). Turn it off: `docket-obscura disable`. Status: `docket-obscura status`.
- Needs `bubblewrap` (`sudo apt install bubblewrap`); without it the service refuses to read pages.
- The service validates the URL (http/https only; no credentials; no private, loopback, link-local or metadata addresses), owns
  the timeout, the byte cap (256 KB default, `DOCKET_KERNEL_PAGEREAD_MAX_BYTES`, at most 4 MB) and cancellation. Pages above the cap
  are refused whole, not truncated.
- Verification record: research/intelligence-engineering/2026-12-24-0030/Q7_OBSCURA_REPORT.md (unpatched build).

## Source, licence and Docket's patch
- Upstream: https://github.com/h4ckf0r0day/obscura, commit `0f9348591242e319a7c08f20ac55f96d58a403dc`, Apache-2.0
  (licence text: `LICENSE` in the archive).
- Docket ships a **modified** build. `patches/0001-visible-text-and-table-grid.patch` changes only the Markdown dump
  (`crates/obscura-js/src/markdown.rs`): text hidden by computed style (`display:none`, `visibility:hidden`), the `hidden`
  attribute or a closed `<details>` is left out, and tables with `rowspan`/`colspan` are laid out on a grid so each body cell
  keeps its column. The output is still untrusted page text. The archive carries the patch as `docket.patch`.

## Rebuilding
The recipe is `packaging/obscura/` in the source tree and `share/obscura/` in an installation. `OBSCURA.lock` pins the
repository, commit, patch checksum, features and toolchain. `build-obscura.sh` fetches the pinned commit (or uses a checkout
given as `OBSCURA_SRC`), applies the patch, builds, and calls `package-obscura.sh`, which refuses a binary that lacks the patch.
It needs network once for the Rust crates and the prebuilt V8 archive. Builds are not bit-reproducible.
