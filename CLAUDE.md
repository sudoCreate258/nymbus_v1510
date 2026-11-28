# CLAUDE.md — rules for Claude Code in this repo

The project rules live in `.kiro/steering/` (nymbus.md, product.md, rules.md, tech.md) and
`CONTRIBUTING.md`. Read them first; they apply to Claude exactly as to Kiro. This file only adds what
is specific to Claude sessions.

## Git
- Work on `feature/*` or `chore/*` branched from `develop`. PRs into `develop`, merge commits, merge on green CI.
- Never push to `main`, never force-push, never rewrite pushed history, never create or push tags
  (releases go through the Release PR workflow; the owner merges and tags).
- Commit with `git commit -s` (DCO). Install the gate once: `bash scripts/install-hooks.sh` (the Linux helpers in `scripts/*.sh` need bash, not sh).
- Run `sh scripts/ci-local.sh` before pushing; the pre-push hook refuses a push otherwise.

## Data and secrets
- Never commit or print: `data/inbox/`, exports, `.env`, `certs/`, any `*.key`, the ingest token.
  Do not ask the owner to paste the token into chat; he puts it in `.env` himself.
- Test fixtures are synthetic only (`*.SYNTHETIC.*`). Never copy real readings into tests or docs.
- Records are immutable; deletion only through `manage.py erase_dtom`, and `--yes` is the owner's call
  (always show the dry run first).

## Host safety (owner's personal Ubuntu machine, `lazarus`, on Wi-Fi)
- Containers publish on 127.0.0.1 only; the dtom LAN port 8443 is the one exception.
- Do not change firewall (ufw), SSH, Docker daemon or system settings. Do not install system packages
  without asking.

## Planning files
- `.planner/` is gitignored on purpose (planner ↔ builder notes). Briefs go in `.planner/to-builder/`,
  reports in `.planner/to-planner/`. Drafts in `.planner/drafts/` are not approved work.
