# InvenTree API Scripts Documentation

This file documents the CLI usage of scripts in the `api` folder for managing companies, parts,
and categories in an InvenTree instance via its API. The scripts support exporting, importing,
and deleting data using JSON files in `data/companies`, `data/parts` and `data/parameters`.

## Prerequisites

- Python 3: Ensure Python 3 is installed.
- Dependencies: Install required packages:

  ```bash
  pip install requests
  ```

- Environment Variables:

  ```bash
  export INVENTREE_URL='https://inventree.local/'  # Your InvenTree instance URL
  export INVENTREE_TOKEN='your-token'             # Your API token
  ```

- InvenTree API

  <https://docs.inventree.org/en/latest/api/schema/#api-schema-documentation>

## Scripts Overview

### Company scripts (common to all three)

- Shared code is in `api/inv_common.py` (URL/token, requests with timeouts, pagination, file names).
- Can be run from any directory; `data/` is found relative to the script (`<repo>/data/companies`).
- `INVENTREE_URL` works with or without a trailing `/`.
- The JSON stores the real company `name` (e.g. `"Bourns Inc."`); only the file name is sanitized
  (`Bourns_Inc.json`: spaces -> `_`, dots removed, `<>:"/\|?*` -> `_`).
- Glob patterns match (case-insensitive) the file name or the real name; a `.json` suffix is optional.
- Companies on the server are matched by exact name, falling back to the sanitized form, so JSON files
  from older versions (which stored `"Bourns_Inc"`) still match `Bourns Inc.` instead of creating a duplicate.
- `--dry-run` on every script shows what would happen without changing the server or files.
- `-v` / `--verbose` prints every API request.

### 1. inv-companies2json.py

Exports companies + addresses + contacts + parameters from InvenTree to `data/companies/*.json`.
Also writes the parameter templates to `data/parameters/` (see "Parameters" below).

```bash
python3 ./api/inv-companies2json.py [glob_pattern...] [--dry-run] [--prune] [-v]
```

- Writes only files whose content changed and reports each as `new` / `changed`; the summary counts unchanged ones.
- A full export (no patterns) lists JSON files with no matching company on the server as `stale`;
  `--prune` deletes them.
- Two companies whose names sanitize to the same file name get `-<pk>` appended to the second file name.
- Examples:

  ```bash
  python3 ./api/inv-companies2json.py --dry-run     # what would change
  python3 ./api/inv-companies2json.py               # export all
  python3 ./api/inv-companies2json.py "Customer_?"  # Customer A .. Customer E
  python3 ./api/inv-companies2json.py "Bourns*"     # Bourns Inc. -> Bourns_Inc.json
  ```

### 2. json2inv-companies.py

Imports companies + addresses + contacts + parameters from `data/companies/*.json` into InvenTree.

```bash
python3 ./api/json2inv-companies.py [glob_pattern...] [--update] [--dry-run] [-v]
```

- Default: creates companies that do not exist (with their addresses and contacts); existing companies are skipped.
- `--update`: also makes existing companies match the JSON: changed fields are PATCHed, missing addresses
  and contacts are added, changed ones are PATCHed. Addresses/contacts on the server that are not in the JSON
  are reported, not deleted. Addresses are matched on title + street/city/province/country (titles alone
  repeat), contacts on name (case-insensitive). A JSON file without a `contacts` key (older export) leaves
  the server's contacts alone.
- Examples:

  ```bash
  python3 ./api/json2inv-companies.py --dry-run          # what would be created
  python3 ./api/json2inv-companies.py                    # create all missing companies
  python3 ./api/json2inv-companies.py --update --dry-run # what would change on existing ones
  python3 ./api/json2inv-companies.py "Customer_?.json"  # Customer A .. Customer E
  ```

### 3. rm-inv-companies.py

Deletes the InvenTree companies named by JSON files in `data/companies`.

```bash
python3 ./api/rm-inv-companies.py glob_pattern... [--dry-run] [--clean-dependencies] [--remove-json] [--yes] [-v]
```

- Patterns are required (use `"*"` for all).
- Deleting a company in InvenTree 1.x also deletes (cascade) its addresses, contacts, supplier parts
  (+ price breaks) and manufacturer parts. Purchase/sales/return orders are kept but lose their company link.
  The script counts these for each company and shows them.
- Companies with supplier parts, manufacturer parts or orders are BLOCKED unless `--clean-dependencies`
  is given. The script never deletes orders itself.
- Asks once (type `YES`) before deleting; `--yes` skips the question.
- `--remove-json` deletes the JSON file of each company that was deleted.
- Examples:

  ```bash
  python3 ./api/rm-inv-companies.py "*" --dry-run                       # what would be deleted / blocked
  python3 ./api/rm-inv-companies.py "Customer_?.json"                   # deletes them if nothing blocks
  python3 ./api/rm-inv-companies.py "Bourns_Inc.json" --clean-dependencies
  ```

### Parts scripts (common)

- Use `api/inv_common.py` like the company scripts: any working directory, `INVENTREE_URL` with or
  without trailing `/`, `--dry-run`, `-v` / `--verbose`.
- JSON format 2 (see `Parts_JSON.md`): real names in the JSON, sanitized names only in file/dir names.
- Push companies first (`json2inv-companies.py`); the parts push does not create companies.

### Parameters and test templates (companies and parts scripts)

- `data/parameters/templates.json` holds every parameter template; `selection_lists.json` the selection
  lists (with entries) that templates use. Both pull scripts write them (always all templates).
- Parameters are stored with their object (part, manufacturer part, company) as
  `{"template": <name>, "data": ..., "note": ...}` and matched on the server by template.
- Category default parameters are in the `category.json` entries (`parameter_templates`).
- Part test templates (the part's own; variants inherit their template's) are in the part JSON
  (`test_templates`), matched by test name. Test *results* belong to stock items and are not carried.
- The pushes create a missing template (and its selection list) from `data/parameters/` the first time it is
  needed; a full push (no patterns) creates every template. With `--update` existing templates, selection lists,
  parameters and test templates are brought in line; server ones not in the JSON are reported, never deleted.
- A selection list is created unlocked, filled, then locked if the JSON says so: InvenTree 1.7 refuses any
  API change to a locked list (even unlocking it), so a locked list that differs is only reported.
- A JSON file without these keys (older pull) leaves parameters / test templates alone.

### 4. inv-parts_to_json.py

Pulls categories, parts, BOMs, manufacturer/supplier parts and price breaks into `data/parts`.

```bash
python3 ./api/inv-parts_to_json.py [glob_pattern...] [--dry-run] [--prune] [-v]
```

- Uses a handful of list calls (all parts, BOM lines, supplier parts ... at once), ~10 s for the dev data.
- `data/parts/<level>/<category path>/<Name[.REV]>.json` (+ `.bom.json`); categories in `data/parts/0/`.
- Level = 1 + highest level of the part's dependencies (`variant_of`, `revision_of`, BOM sub-parts);
  dependency cycles are reported and broken.
- BOM files hold only the part's own lines (inherited template lines stay with the template).
- Also pulls parameters, test templates, category default parameters and `data/parameters/` (see above).
- Only changed files are written. A full pull (no patterns) lists files that no longer belong to any
  part/category as `stale`; `--prune` deletes them (parts can move level, e.g. when a revision is added).
- Patterns match the real part name or the file name, e.g. `"*Table"`, `"C_*_0402"`.
- Examples:

  ```bash
  python3 ./api/inv-parts_to_json.py --dry-run   # what would change
  python3 ./api/inv-parts_to_json.py --prune     # full pull, remove stale files
  python3 ./api/inv-parts_to_json.py "*Table"    # only matching parts
  ```

### 5. json_to_inv-parts.py

Pushes `data/parts` (format 2) to InvenTree.

```bash
python3 ./api/json_to_inv-parts.py [glob_pattern...] [--update] [--dry-run] [-v]
```

- Order: categories top-down (from `category.json`; on a full push also empty ones), then parts level by
  level, then BOMs level by level (with BOM validation), then locking.
- Parts are matched on name + revision. Default: create missing parts (with manufacturer parts, supplier
  parts, price breaks and BOM); existing parts are skipped.
- `--update`: also make existing categories, parts, manufacturer/supplier parts, price breaks and BOM lines
  match the JSON (locked parts are unlocked for the change and locked again). Server items that are not in
  the JSON are reported, never deleted.
- Missing companies or dependencies are reported as errors (that part/supplier is skipped); the run goes on.
- Also pushes parameters, test templates and category default parameters (see above); a locked part is
  unlocked around those changes.
- After creating a category it waits until the server reports the right path (InvenTree 1.7 rebuilds
  category trees in its background worker; creating children too early gives them a wrong path).
- Likewise it waits for a whole-BOM validation (also run by the background worker, which marks every line
  validated) before setting the `validated` flag of single BOM lines.
- Patterns are paths under `data/parts` (`.json` optional).
- Examples:

  ```bash
  python3 ./api/json_to_inv-parts.py --dry-run                 # everything, show only
  python3 ./api/json_to_inv-parts.py                           # create all missing (~5 min for 438 parts)
  python3 ./api/json_to_inv-parts.py --update --dry-run        # what differs on existing parts
  python3 ./api/json_to_inv-parts.py "*/Furniture/**/*"        # one category tree, all levels
  python3 ./api/json_to_inv-parts.py "1/Furniture/*_Top"
  ```

### 6. rm-inv-parts.py

Deletes the InvenTree parts named by part JSON files in `data/parts` (format 2).

```bash
python3 ./api/rm-inv-parts.py glob_pattern... [--dry-run] [--clean-dependencies] [--remove-json] [--yes] [-v]
```

- Patterns are required and are paths under `data/parts`, as for `json_to_inv-parts.py` (`"**/*"` for all).
  Parts are matched on name + revision from the JSON.
- Deleting a part in InvenTree 1.7 also deletes (cascade) its BOM lines, manufacturer/supplier parts (+ price
  breaks), stock items (+ their return order lines) and build orders. Sales/purchase order lines are kept but
  lose their part. Its variants and revisions lose their `variant_of` / `revision_of` link.
  The script counts these for each part and shows them.
- Always BLOCKED: a part used in the BOM of a part that is not selected, or with variants/revisions that are
  not selected (select those too). Parts with stock items, build orders or order lines are BLOCKED unless
  `--clean-dependencies` is given. A blocked assembly also blocks the selected parts in its BOM.
- Parts are deleted assemblies first, then their sub-parts (variants/revisions before their template/original).
  Locked or active parts are unlocked and made inactive just before deleting (InvenTree refuses otherwise);
  if the delete fails, that state is put back.
- Asks once (type `YES`) before deleting; `--yes` skips the question.
- `--remove-json` deletes the JSON and `.bom.json` of each deleted part (and directories left empty).
- Categories are left alone; delete empty ones afterwards with `rm-inv-categories.py`.
- Examples:

  ```bash
  python3 ./api/rm-inv-parts.py "*/Furniture/**/*" --dry-run          # what would be deleted / blocked
  python3 ./api/rm-inv-parts.py "4/Mechanical/Widgets/Encabulator.C"
  python3 ./api/rm-inv-parts.py "**/*" --clean-dependencies --remove-json --yes
  ```

### 7. rm-inv-categories.py

Deletes EMPTY InvenTree part categories named by `data/parts/0/**/category.json`.

```bash
python3 ./api/rm-inv-categories.py glob_pattern... [--dry-run] [--remove-json] [--yes] [-v]
```

- Patterns are required and match the real category path (`"Electronics/Passives/Capacitors"`) or its
  directory form (`"Category_0/Category_1"`), case ignored. `*` also matches `/`: `"Furniture*"` is
  Furniture and everything below it; `"*"` is all.
- A category that still holds parts, or has a subcategory that is not selected (or is blocked), is BLOCKED.
  Delete the parts first with `rm-inv-parts.py`. Deepest categories are deleted first.
- The DELETE request always sends `delete_parts` and `delete_child_categories` as false. (InvenTree itself
  would move parts/subcategories to the parent, or with `delete_parts` bulk-delete the parts, skipping the
  checks for locked, active and BOM use.)
- Asks once (type `YES`) before deleting; `--yes` skips the question.
- `--remove-json` removes each deleted category from its `category.json` (emptied files and directories are
  deleted) and warns if part files still use the category (a push would create it again).
- Examples:

  ```bash
  python3 ./api/rm-inv-categories.py "Category_0*" --dry-run
  python3 ./api/rm-inv-parts.py "*/Furniture/**/*" &&   python3 ./api/rm-inv-categories.py "Furniture*" --remove-json      # parts, then their categories
  ```

## Notes

- Sanitization: only file and directory names are sanitized (spaces -> `_`; dots removed for companies and
  categories, `.` -> `,` in part names). The JSON always holds the real names.
- Safety: Test on a non-production instance, as deletions are irreversible. Use `--remove-json` cautiously.
- Verification: After running scripts, verify results in the InvenTree web interface or via API:

  ```bash
  curl -H "Authorization: Token $INVENTREE_TOKEN" "http://inventree.local/api/company/"
  curl -H "Authorization: Token $INVENTREE_TOKEN" "http://inventree.local/api/part/?category=3"
  ```

- Troubleshooting: Check debug output for errors. Ensure `INVENTREE_URL` and `INVENTREE_TOKEN` are set correctly.
- Folder Naming: The `api` folder name is appropriate, as these scripts interact with the InvenTree API.
