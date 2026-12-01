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
  - `inventree.local` — "production" install (setup: `BACKEND_SETUP_1.x.md`), fresh 1.7.5 install 2026-12-01
    (empty; to be filled from dev with the scripts). Compose dir `~/git/InvenTree/contrib/container`;
    untracked `docker-compose.override.yml` there sends backups to the Samba-shared HDD.
- SSH: `ssh rsutherland@dev-inventree.local` and `ssh rsutherland@inventree.local` work with key auth
  (non-interactive commands only; no interactive `sudo` password prompts or editors from Claude's shell).
  On both machines rsutherland is in the `docker` group, so `docker compose` works without sudo.
- Scripts read `INVENTREE_URL` and `INVENTREE_TOKEN` from the environment and must be run from the repo root
  (they use the relative path `data/parts`).
- Data in this public repo is from the dev instance's fictitious demo data.

## Layout

- `api/inv-parts_to_json.py` — pull parts/BOMs/suppliers/categories -> `data/parts/<level>/<category path>/`
- `api/json_to_inv-parts.py` — push the JSON back into an instance
- `api/inv-companies2json.py`, `api/json2inv-companies.py` — companies pull/push
- `api/rm-inv-*.py` — delete parts/categories/companies from an instance
- `Parts_JSON.md` — JSON formats; `api_documentation.md` — script CLI usage
- Level dirs: `0/` holds `category.json` files; level N parts depend only on parts at levels < N
  (dependencies = `variant_of` + BOM sub-parts).

## Conventions

- Prefer the live API schema (`<instance>/api/schema/`, browsable API) over memory for field names,
  filters and read-only fields — InvenTree 1.x changed things.
- Keep changes compatible with existing JSON files in `data/`, or provide a migration step.
- Keep `BACKEND_SETUP_1.x.md` / `BACKEND_DEVSETUP_1.x.md` in step with what is done on the servers.
- Scripts run on the servers (Windows Python has no `requests`); each server has its own, often stale,
  `~/git/parts_epccs` checkout. To run uncommitted scripts/data, scp `api/` + the needed `data/` subdir to a
  scratch dir (e.g. `~/claude-test/`), run from there with `. ~/.profile` for URL/token, then delete it.
  Always `--dry-run` first; never run deletes against dev (it is the source of the data).

## TODO — script fixes (from review 2026-11-30)

Priority 1 (needed before syncing dev -> prod):

1. **Names altered on round-trip.** Pull writes the sanitized filename form into JSON (`' '`->`_`, `.`->`,`;
   categories drop `.`), and push uses it as the real name. Store the real `name` / category `pathstring`
   in JSON; sanitize only for file/dir paths. Push should take names from JSON, not from filenames/dirs.
   - Companies: DONE 2026-12-01 (`data/companies` re-exported from dev with real names).
   - Parts: still sanitized, incl. `supplier_name` / `manufacturer_name` in part JSON. Until fixed, do NOT push
     parts to an instance with real-named companies: `json_to_inv-parts.py` get-or-creates companies by name and
     would create duplicates like `Panasonic_Electronic_Components`. Fix pull+push together and re-pull from dev;
     reuse `CompanyIndex` (exact name, sanitized fallback) from `api/inv_common.py` for the company lookup.
2. **Revisions with `.` break filename parsing.** `parse_filename` uses `rsplit(".", 1)` but
   `sanitize_revision` doesn't replace `.`. Fix (e.g. read name/revision from JSON content, or escape `.` in revision).
3. **Possible duplicate parts on re-push.** Existing-part match compares `p.get("IPN", "")` to `""`;
   if the server returns `IPN: null` they never match. Use `(p.get("IPN") or "")` (also `revision`), here and in `push_bom`.

Priority 2:

4. **Push order.** Glob is sorted lexically (`10/` before `2/`) — sort by numeric level. Grouping revisions by
   name can push a high-level revision before its BOM dependencies exist — process per level instead.
5. **Lost fields.** BOM: add `reference`, `optional`, `consumable`, `allow_variants`, `inherited`, `overage`.
   Part: save/restore `active` (push currently forces `active: True`).
6. **Validation fields.** Check whether `BomItem.validated` and `Part.validated_bom` are read-only in 1.x
   (validation may need the dedicated validate endpoints). If so, the current PATCHes are silent no-ops.
7. **Price-break filter.** Pull filters with `supplier_part=`, push with `part=` — confirm against schema which
   one the API honours; an ignored filter returns all price breaks.

Priority 3 (cleanup):

8. Pull: reuse `all_parts` for BOM sub-parts instead of one GET per BOM line.
9. Push: create categories from `category.json` (description, icon, default keywords), not just dir names.
10. Allow running from any cwd (resolve `data/` relative to the script / repo root).
    Done for the company scripts via `api/inv_common.py` (also URL normalising, timeouts, pagination,
    `--dry-run`, `-v`); move the parts/category scripts onto it.
11. Multi-instance convenience: per-instance env files (e.g. `.env.dev`, `.env.prod`, git-ignored) for URL/token.
12. Optional: consider the official `inventree` Python package instead of raw `requests`.
15. ~~Company contacts~~ DONE 2026-12-01: exported/imported with the companies (70 on dev, pushed to inventree.local).

## TODO — server (inventree.local)

13. **Email.** Never got SMTP working (gmail app password in `.env`). Work out a setup that works
    (test with InvenTree's test-email action / `invoke` shell) and document it in `BACKEND_SETUP_1.x.md`.
14. **Automatic backups.** Backups now go to the HDD (`/srv/samba-share/inventree-backup`, via
    `docker-compose.override.yml`), but only when `invoke backup`/`invoke update` is run. Enable/schedule
    InvenTree's automatic backup and decide on retention.
