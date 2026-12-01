# InvenTree API Scripts Documentation

This file documents the CLI usage of scripts in the `api` folder for managing companies, parts,
and categories in an InvenTree instance via its API. The scripts support exporting, importing,
and deleting data using JSON files in `data/companies` and `data/parts`.

## Prerequisites

- Python 3: Ensure Python 3 is installed.
- Dependencies: Install required packages:

  ```bash
  pip install requests
  ```

- Environment Variables:

  ```bash
  export INVENTREE_URL='http://inventree.local/'  # Your InvenTree instance URL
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

Exports companies + addresses + contacts from InvenTree to `data/companies/*.json`.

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

Imports companies + addresses + contacts from `data/companies/*.json` into InvenTree.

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

### 4. inv-parts2json.py

Exports parts and categories from InvenTree to a hierarchical structure in `data/parts`.

Usage:

```bash
python3 ./api/inv-parts2json.py
```

- Output: Creates `data/parts` with category folders (e.g., `Electronics/Passives/Capacitors`),
  `category.json` files, and part JSON files (e.g., `C_100nF_0402.json`). Sanitizes names
  (spaces to `_`, dots to `,`, `image` and `thumbnail` set to `""`).
- Example:

  ```bash
  python3 ./api/inv-parts2json.py
  # Creates data/parts/Electronics/Passives/Capacitors/C_100nF_0402.json
  ```

### 5. json2inv-parts.py

Imports parts from JSON files in `data/parts` to InvenTree, creating categories as needed.

Usage:

```bash
python3 ./api/json2inv-parts.py [glob_pattern...] [--force-ipn]
```

- Arguments:
  - `glob_pattern`: Optional glob patterns (e.g., `Electronics/Passives/Capacitors/C_*.json`).
    Defaults to `**/*.json` (recursive).
  - `--force-ipn`: Generates default IPN from part name if null or missing.
- Examples:

  ```bash
  python3 ./api/json2inv-parts.py "Electronics/Passives/Capacitors/C_*.json" --force-ipn  # Imports capacitors
  python3 ./api/json2inv-parts.py "Paint/Yellow_Paint.json" --force-ipn                   # Imports single part
  python3 ./api/json2inv-parts.py                                                         # Imports all parts
  ```

### 6. rm-inv-parts.py

Deletes parts from InvenTree based on JSON files in `data/parts`.

Usage:

```bash
python3 ./api/rm-inv-parts.py [glob_pattern...] [--remove-json]
```

- Arguments:
  - `glob_pattern`: Glob patterns (e.g., `Paint/Yellow_Paint.json`, `Electronics/Passives/Capacitors/C_*.json`).
  - `--remove-json`: Deletes JSON files after successful deletion from InvenTree.
- Examples:

  ```bash
  python3 ./api/rm-inv-parts.py "Paint/Yellow_Paint.json" --remove-json                   # Deletes single part and JSON
  python3 ./api/rm-inv-parts.py "Electronics/Passives/Capacitors/C_*.json"               # Deletes capacitors
  ```

### 7. rm-inv-categories.py

Deletes empty categories from InvenTree based on folders in `data/parts`.

Usage:

```bash
python3 ./api/rm-inv-categories.py [glob_pattern...] [--remove-json]
```

- Arguments:
  - `glob_pattern`: Glob patterns for category folders (e.g., `Electronics/Passives/Capacitors`, `*`).
  - `--remove-json`: Deletes `category.json` files after successful deletion.
- Examples:

  ```bash
  python3 ./api/rm-inv-categories.py "Category_0/Category_1/Category_2/Category_3/Category_4" --remove-json  # Deletes Category_4 if empty
  python3 ./api/rm-inv-parts.py "Electronics/Passives/Capacitors/C_*.json" && \
  python3 ./api/rm-inv-categories.py "Electronics/Passives/Capacitors" --remove-json  # Deletes parts then category
  ```

## Notes

- Sanitization: Company and part names have spaces replaced with `_`, dots removed (companies) or replaced with `,` (parts). Categories use `_` for spaces.
  Company JSON now keeps the real name (sanitized only in the file name); parts/categories still store the
  sanitized form (TODO #1), including the `supplier_name` / `manufacturer_name` references to companies.
- Safety: Test on a non-production instance, as deletions are irreversible. Use `--remove-json` cautiously.
- Verification: After running scripts, verify results in the InvenTree web interface or via API:

  ```bash
  curl -H "Authorization: Token $INVENTREE_TOKEN" "http://inventree.local/api/company/"
  curl -H "Authorization: Token $INVENTREE_TOKEN" "http://inventree.local/api/part/?category=3"
  ```

- Troubleshooting: Check debug output for errors. Ensure `INVENTREE_URL` and `INVENTREE_TOKEN` are set correctly.
- Folder Naming: The `api` folder name is appropriate, as these scripts interact with the InvenTree API.
