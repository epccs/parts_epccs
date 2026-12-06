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
- Scripts read `INVENTREE_URL` and `INVENTREE_TOKEN` from the environment. All scripts use `api/inv_common.py`
  and run from any cwd.
- Data in this public repo is from the dev instance's fictitious demo data.

## Layout

- `api/inv-parts_to_json.py` — pull parts/BOMs/suppliers/categories -> `data/parts/<level>/<category path>/`
- `api/json_to_inv-parts.py` — push the JSON back into an instance
- `api/inv-companies2json.py`, `api/json2inv-companies.py` — companies pull/push
- `api/rm-inv-*.py` — delete parts/categories/companies from an instance
- `api/migrate-format1.py` — one-off, offline: rewrite an old (pre format 2) `data/` tree into format 2 (tested 2026-12-06
  on the demo data of 3a2c8fd^/2e62b36^ and by a push + pull round trip of converted data; see its header)
- `data/parameters/` — parameter templates + selection lists (pulled by both pull scripts, pushed on demand)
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
  template, blocks BOM edits; whole-BOM validation runs in the background worker (wait before setting line
  flags); parts used in a BOM or locked/active cannot be deleted; category DELETE without flags moves parts and
  subcategories to the parent, with `delete_parts` it bulk-deletes parts skipping those checks (the rm script
  only deletes empty categories, flags false).
- Keep changes compatible with existing JSON files in `data/`, or provide a migration step.
- The owner's private sibling repo `../parts_epccs_priv` holds the real data and copies of `api/` and the docs;
  after a script change is committed here, remind the owner to copy it there (see its CLAUDE.md). Its instance is a
  third machine, `protactinium.local` (setup notes and its TODOs are in that repo's CLAUDE.md, not here).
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
Done 2026-12-02 (16): rm-inv-parts.py / rm-inv-categories.py rewritten for format 2 (dependency-ordered,
blocking report, `--dry-run`); tested on inventree.local by deleting Furniture + Category 0 and re-pushing
(round trip identical). Fixed the push race with background BOM validation found by that test.
Done 2026-12-02 (17): parameters (parts, manufacturer parts, companies), parameter templates + selection lists
(`data/parameters/`), part test templates, category default parameters; still format 2 (new keys). Pushed to
inventree.local; dev and prod pulls identical. Attachments: none on dev, not carried. Test results (on stock
items) are instance data, not carried. Company address order in JSON is now by content (was pk order).

11. Multi-instance convenience: per-instance env files (e.g. `.env.dev`, `.env.prod`, git-ignored) for URL/token.
18. Stock locations (added 2026-12-06): research them on dev (`dev-inventree.local`) so a pull/push script pair can
    carry them as JSON like categories: the API (`stock/location/`, location types, tree/`pathstring`, `structural`,
    `external`, parameters?), what is definition and what is instance data (stock items themselves are instance
    data and stay out), and a JSON layout (e.g. `data/locations/`) for `Parts_JSON.md`. The private repo dropped an
    old `stocklocation.json` (pre format 2 export) waiting for this.

## TODO — server (inventree.local)

Done 2026-12-02/03: (14) nightly backups, cron 03:00 runs `~/bin/inventree-backup.sh` (7 dailies + 26 Sundays,
log `~/inventree-backup.log`, mails `INVENTREE_ADMIN_EMAIL` on failure; `BACKEND_SETUP_1.x.md` j.). (13) email:
gmail SMTP via the Workspace account (the old `.env` used the wrong `..._USE_TLS/_USE_SSL` names, which InvenTree
ignores; `BACKEND_SETUP_1.x.md` 1b). Copying backups off the machine was dropped by the owner.

Done 2026-12-04: (15) https with Caddy's internal CA (`BACKEND_SETUP_1.x.md` 1k): `INVENTREE_SITE_URL` is
`https://inventree.local`, root imported on prod (Ubuntu store) and the owner's Windows PC; prod `~/.profile` uses https.
Step 8 (new admin password + API token, the old ones crossed the LAN in the clear) marked done by the owner 2026-12-04.
