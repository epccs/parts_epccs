#!/usr/bin/env python3
# file name: inv-companies2json.py
# version: 2026-12-02-v1
# --------------------------------------------------------------
# Export InvenTree companies + their addresses, contacts and parameters to data/companies/*.json
# (and the parameter templates to data/parameters/, as inv-parts_to_json.py does)
# * The JSON keeps the real company name ("Bourns Inc."); only the file name is
#   sanitized (Bourns_Inc.json: spaces -> _, dots removed, invalid chars -> _)
# * Optional glob patterns, matched (case-insensitive) against the real name or the file name
# * --dry-run shows what would be written/changed without touching any file
# * A full export (no patterns) also reports JSON files with no matching company;
#   --prune deletes them
# * Compatible with json2inv-companies.py and rm-inv-companies.py
# --------------------------------------------------------------
# example usage:
# python3 ./api/inv-companies2json.py                  # export all
# python3 ./api/inv-companies2json.py --dry-run        # show what would change
# python3 ./api/inv-companies2json.py "Customer_?"     # Customer_A .. Customer_E
# python3 ./api/inv-companies2json.py "Bourns*"
# python3 ./api/inv-companies2json.py --prune          # export all, delete stale files
# --------------------------------------------------------------
import argparse
import json

from inv_common import (
    ADDRESS_API, ADDRESS_FIELDS, COMPANY_API, COMPANY_DIR, COMPANY_FIELDS, CONTACT_API, CONTACT_FIELDS,
    MODEL_COMPANY,
    ApiError, address_key, InvenTreeAPI, debug, glob_match, parameters_by_model, parameters_to_json, pull_parameter_files,
    sanitize_filename, set_verbose,
)


def company_to_json(company: dict, addresses: list[dict], contacts: list[dict], parameters: list[dict]) -> dict:
    data = {k: company.get(k) for k in COMPANY_FIELDS}
    data["addresses"] = [
        {k: a.get(k) for k in ADDRESS_FIELDS}
        # by content, not pk: the push creates the primary address last, so pk order differs between instances
        for a in sorted(addresses, key=lambda a: (not a.get("primary"), address_key(a)))
    ]
    data["contacts"] = [
        {k: c.get(k) for k in CONTACT_FIELDS}
        for c in sorted(contacts, key=lambda c: c["pk"])
    ]
    data["parameters"] = parameters
    return data


def group_by_company(items: list[dict]) -> dict[int, list]:
    out: dict[int, list] = {}
    for it in items:
        out.setdefault(it["company"], []).append(it)
    return out


def main():
    parser = argparse.ArgumentParser(description="Export InvenTree companies to data/companies/*.json")
    parser.add_argument("patterns", nargs="*",
                        help="Glob patterns for company names or file names (e.g. 'Customer_?', 'Bourns*'). "
                             "Default: all companies. A .json suffix is ignored.")
    parser.add_argument("--dry-run", action="store_true", help="Show what would be written; change nothing")
    parser.add_argument("--prune", action="store_true",
                        help="With a full export, delete JSON files that have no matching company")
    parser.add_argument("-v", "--verbose", action="store_true", help="Print every API request")
    args = parser.parse_args()
    set_verbose(args.verbose)
    if args.prune and args.patterns:
        parser.error("--prune only works with a full export (no patterns)")

    api = InvenTreeAPI()
    print(f"Server: {api.base}" + ("   (dry run)" if args.dry_run else ""))
    companies = api.get_all(COMPANY_API)
    addresses = api.get_all(ADDRESS_API)
    contacts = api.get_all(CONTACT_API)
    addr_by_company = group_by_company(addresses)
    cont_by_company = group_by_company(contacts)
    params = parameters_by_model(api)
    print(f"Fetched {len(companies)} companies, {len(addresses)} addresses, {len(contacts)} contacts")
    templates = pull_parameter_files(api, args.dry_run)

    selected = [c for c in companies
                if not args.patterns
                or glob_match(c["name"], args.patterns)
                or glob_match(sanitize_filename(c["name"]), args.patterns)]

    # Two names that sanitize to the same file name would overwrite each other
    used: dict[str, str] = {}
    counts = {"new": 0, "changed": 0, "unchanged": 0}
    written_files = set()
    for c in sorted(selected, key=lambda c: c["name"].lower()):
        stem = sanitize_filename(c["name"])
        if stem.lower() in used:
            stem = f"{stem}-{c['pk']}"
            print(f"WARNING: '{c['name']}' and '{used[sanitize_filename(c['name']).lower()]}' "
                  f"share a file name; writing {stem}.json")
        used[stem.lower()] = c["name"]
        path = COMPANY_DIR / f"{stem}.json"
        written_files.add(path.name.lower())
        c_addr = addr_by_company.get(c["pk"], [])
        c_cont = cont_by_company.get(c["pk"], [])
        c_par = parameters_to_json(params.get((MODEL_COMPANY, c["pk"]), []), templates)
        text = json.dumps(company_to_json(c, c_addr, c_cont, c_par), indent=4, ensure_ascii=False) + "\n"
        old = path.read_text(encoding="utf-8") if path.exists() else None
        if old == text:
            counts["unchanged"] += 1
            debug(f"unchanged {path.name}")
            continue
        state = "new" if old is None else "changed"
        counts[state] += 1
        print(f"{'would write' if args.dry_run else 'wrote'} {state:7} {path.name}  "
              f"('{c['name']}', {len(c_addr)} addresses, {len(c_cont)} contacts, {len(c_par)} parameters)")
        if not args.dry_run:
            COMPANY_DIR.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")

    stale = []
    if not args.patterns and COMPANY_DIR.is_dir():
        stale = [p for p in sorted(COMPANY_DIR.glob("*.json")) if p.name.lower() not in written_files]
        for p in stale:
            if args.prune and not args.dry_run:
                p.unlink()
                print(f"deleted stale {p.name}")
            else:
                print(f"{'would delete' if args.prune else 'stale (no such company on server)'}: {p.name}")

    print(f"SUMMARY: {len(selected)} selected: {counts['new']} new, {counts['changed']} changed, "
          f"{counts['unchanged']} unchanged" + (f"; {len(stale)} stale files" if stale else "")
          + ("   (dry run, nothing written)" if args.dry_run else ""))


if __name__ == "__main__":
    try:
        main()
    except ApiError as e:
        raise SystemExit(f"ERROR: {e}")
