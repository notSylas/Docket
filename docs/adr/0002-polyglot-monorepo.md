# ADR 0002: Polyglot monorepo layout

Status: proposed, awaiting founder review.

## Context

ADR 0001 kept `app/` and `backend/` where they were to avoid churn. Since then the repository has gained a second desktop window, a voice component, several workers and launchers spread over `app/`, `voice-rd/` and `research/`. The founder asked for one clear layout before further features.

## Decision

- Group by role: `apps/`, `crates/`, `services/`, `tooling/`, `config/`, `tests/fixtures/`.
- Move with `git mv`; keep crate and package names, versions and lockfiles.
- Keep three Cargo workspaces and one npm package (see the development guide).
- Keep `voice-rd`'s contents together as `services/voice`: its runtime, gateway, models and build files find each other by relative path.
- Keep the names `evals/`, `research/`, `archive/` and `packaging/`: recorded evidence refers to them.
- Create no `packages/`, no root `package.json`, no central test tree beyond shared fixtures: nothing has a second consumer yet.
- Keep `app/*.sh` as forwarding scripts.

## Consequences

- Python test files and the engine's eval command count one more parent folder.
- Launchers no longer read settings or the model-server script from `research/`; `config/kernel-settings.json` and `services/inference/llama.sh` are the active copies and the originals stay as records.
- Frozen scripts that name old paths run only from a checkout of the earlier commit.
- Branches made before this change need their edits moved to the new paths when merged.
