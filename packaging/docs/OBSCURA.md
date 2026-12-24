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
- Reproducible build: `packaging/obscura/OBSCURA.lock` pins the upstream commit, features and toolchain;
  `packaging/obscura/build-obscura.sh` rebuilds it from a checkout (`OBSCURA_SRC`) or a repository URL you supply (`OBSCURA_REPO`),
  and `package-obscura.sh` produces the archive. Verification record: research/intelligence-engineering/2026-12-24-0030/Q7_OBSCURA_REPORT.md.
