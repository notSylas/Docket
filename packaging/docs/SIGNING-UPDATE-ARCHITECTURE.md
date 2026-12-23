# Signing and update architecture (design only)

Status: **nothing here is implemented.** This package is not signed and has no update mechanism. No certificate or key exists, and
no claim of authenticity is made beyond the SHA-256 checksums it carries (which detect corruption, not tampering).

## Goals
Authentic releases, no silent updates, local-first (no mandatory phone-home), the existing install layout unchanged.

## Release artifacts
Per release: `docket-<version>-linux-x86_64.tar` (today's package), `SHA256SUMS`, and detached signatures (`.sig`) over the tarball and
`SHA256SUMS`. `MANIFEST.json` (commit, lock hash, bundled/not bundled) is inside the signed tarball.

## Signing
- Signing key held offline (hardware token); a release is signed on a separate machine from the build machine.
- Prefer **minisign/signify-style** Ed25519 signatures or `cosign`-style keyless signing with a transparency log; decide when the
  distribution channel exists. The public key ships in the installer and is also published out of band (website, repository).
- A package-format step (deb/AppImage) adds the format's own signing (apt repository key; AppImage embedded signature) on top.
- Reproducibility: build from `git archive` of a tagged commit with `--remap-path-prefix`; record toolchain versions in `MANIFEST.json`.

## Update check (opt-in)
- Off by default. When enabled, the app fetches one small signed `releases.json` (version, URL, SHA-256, minimum supported) over
  HTTPS, verifies its signature with the pinned public key, and only **tells** the user a newer version exists. It sends no
  identifier, no document or usage data.
- Applying an update is a user action: download the tarball, verify checksum and signature, run `install.sh` into a **new** prefix
  (versioned folders side by side), switch the launcher symlink, keep the old prefix until the new one starts. The library is shared and
  migrated by the existing migration step (back it up first; `doctor` blocks on an incompatible revision).
- Rollback = point the symlink back at the old prefix (downgrade across a library migration is not supported; the migration step
  must take a backup).

## Open decisions
Distribution channel (own repository, apt, Flatpak, AppImage); whether to bundle `uv`+standalone Python to drop the host
`python3.12-venv` requirement; key custody and rotation policy; Windows/macOS signing (Authenticode, notarization) which this project
has not started.
