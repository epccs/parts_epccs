# CLAUDE.md

Guidance for Claude Code when working in this repository.

## Project

Learning/exploring InvenTree (open-source inventory management). Goal: keep Parts, BOMs,
categories and companies as JSON in git (`data/`), with Python scripts (`api/`) that pull from
and push to an InvenTree instance, so parts/BOMs can be moved between instances.

- Owner works from a Windows machine (PowerShell / Git Bash); servers are Ubuntu running InvenTree 1.x in Docker.
- Instances:
  - `dev-inventree.local` — dev install, updated in place to 1.7.5 on 2026-12-01 (setup: `BACKEND_DEVSETUP_1.x.md`).
    Its database is in `~/git/InvenTree/data/` (inside the repo folder, so a nuke deletes it).
  - `inventree.local` — "production" install (setup: `BACKEND_SETUP_1.x.md`), fresh 1.7.5 install 2026-12-01,
    filled from dev with the scripts on 2026-12-01 (43 companies, 438 parts; round trip identical).
    Compose dir `~/git/InvenTree/contrib/container`;
    untracked `docker-compose.override.yml` there sends backups to the Samba-shared HDD.
- SSH: `ssh rsutherland@dev-inventree.local` and `ssh rsutherland@inventree.local` work with key auth
  (non-interactive commands only; no interactive `sudo` password prompts or editors from Claude's shell).
  On both machines rsutherland is in the `docker` group, so `docker compose` works without sudo.
- Scripts read `INVENTREE_URL` and `INVENTREE_TOKEN` from the environment. The company and parts pull/push
  scripts use `api/inv_common.py` and run from any cwd; the `rm-inv-parts.py` / `rm-inv-categories.py`
  scripts still need the repo root as cwd.
- Data in this public repo is from the dev instance's fictitious demo data.

## Layout

- `api/inv-parts_to_json.py` — pull parts/BOMs/suppliers/categories -> `data/parts/<level>/<category path>/`
- `api/json_to_inv-parts.py` — push the JSON back into an instance
- `api/inv-companies2json.py`, `api/json2inv-companies.py` — companies pull/push
- `api/rm-inv-*.py` — delete parts/categories/companies from an instance
- `Parts_JSON.md` — JSON formats; `api_documentation.md` — script CLI usage
- Level dirs: `0/` holds `category.json` files; level N parts depend only on parts at levels < N
  (dependencies = `variant_of` + `revision_of` + BOM sub-parts). Part JSON is format 2 (`"format": 2`).

## Conventions

- Prefer the live API schema (`<instance>/api/schema/`, browsable API) over memory for field names,
  filters and read-only fields — InvenTree 1.x changed things. An unknown filter is silently ignored
  (returns everything), so check filter names in the schema.
- InvenTree 1.7 behaviour the scripts work around: category trees are rebuilt by the background worker
  (a category created right after its parent can get a wrong `pathstring`); BOM line / whole-BOM validation
  only via `bom/{id}/validate/` and `part/{id}/bom-validate/`; a locked part, or a locked variant of a
  template, blocks BOM edits; parts used in a BOM or locked/active cannot be deleted; category DELETE needs
  `delete_parts` + `delete_child_categories`.
- Keep changes compatible with existing JSON files in `data/`, or provide a migration step.
- Keep `BACKEND_SETUP_1.x.md` / `BACKEND_DEVSETUP_1.x.md` in step with what is done on the servers.
- Scripts run on the servers (Windows Python has no `requests`); each server has its own, often stale,
  `~/git/parts_epccs` checkout. To run uncommitted scripts/data, scp `api/` + the needed `data/` subdir to a
  scratch dir (e.g. `~/claude-test/`), run from there with `. ~/.profile` for URL/token, then delete it.
  Always `--dry-run` first; never run deletes against dev (it is the source of the data).

## TODO — scripts

Done 2026-12-01 (review items 1-10, 15): real names in JSON (companies + parts), parts JSON format 2,
revision/variant links, all BOM/part/supplier fields, BOM validation, per-supplier price breaks (the old
pull had stored the same price breaks for every supplier part), level-ordered push, shared `api/inv_common.py`,
company contacts. Pull -> push -> pull between dev and inventree.local gives identical files.

16. **rm-inv-parts.py / rm-inv-categories.py.** Rewrite on `inv_common.py` for JSON format 2 (match parts by
    JSON name + revision, categories by `pathstring`), with `--dry-run`, one confirmation, dependency report
    like `rm-inv-companies.py`. Deleting parts needs: not used in a BOM (delete highest level first), inactive,
    unlocked; categories need the `delete_*` flags. Until then they do not find real-named parts.
11. Multi-instance convenience: per-instance env files (e.g. `.env.dev`, `.env.prod`, git-ignored) for URL/token.
12. Optional: consider the official `inventree` Python package instead of raw `requests`.
17. Optional: part parameters, test templates, attachments are not pulled/pushed (check whether dev uses them).

## TODO — server (inventree.local)

13. **Email.** Never got SMTP working (gmail app password in `.env`). Work out a setup that works
    (test with InvenTree's test-email action / `invoke` shell) and document it in `BACKEND_SETUP_1.x.md`.
14. **Automatic backups.** Backups now go to the HDD (`/srv/samba-share/inventree-backup`, via
    `docker-compose.override.yml`), but only when `invoke backup`/`invoke update` is run. Enable/schedule
    InvenTree's automatic backup and decide on retention.
