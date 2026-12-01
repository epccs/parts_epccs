#!/usr/bin/env python3
# file name: json2inv-companies.py
# version: 2026-12-01-v4
# --------------------------------------------------------------
# Import companies + addresses + contacts from data/companies/*.json -> InvenTree
# * Company name comes from the JSON "name" (not the file name)
# * Existing companies are matched by exact name, falling back to the sanitized form
#   (older JSON files stored 'Bourns_Inc' for 'Bourns Inc.'), so re-runs do not duplicate
# * Default: create missing companies (with addresses and contacts); existing ones are left alone
# * --update: also bring existing companies in line with the JSON (changed fields,
#   missing/changed addresses and contacts). Ones on the server but not in the JSON are reported, not deleted.
#   Addresses match on title + street/city/country, contacts on name (case-insensitive).
# * --dry-run shows what would be created/changed without writing to the server
# --------------------------------------------------------------
# example usage:
# python3 ./api/json2inv-companies.py --dry-run          # show what would happen (all files)
# python3 ./api/json2inv-companies.py                    # create missing companies
# python3 ./api/json2inv-companies.py --update           # create missing + update existing
# python3 ./api/json2inv-companies.py "Customer_?"       # Customer_A .. Customer_E
# python3 ./api/json2inv-companies.py "Bourns_Inc.json"
# --------------------------------------------------------------
import argparse

from inv_common import (
    ADDRESS_API, ADDRESS_FIELDS, COMPANY_API, COMPANY_FIELDS, CONTACT_API, CONTACT_FIELDS,
    ApiError, CompanyIndex, InvenTreeAPI, address_key, contact_key, load_company_files, norm,
    sanitize_filename, set_verbose,
)

# Child records synced per company: (JSON key, endpoint, fields, match key, description, create order)
CHILDREN = [
    ("addresses", ADDRESS_API, ADDRESS_FIELDS, address_key,
     lambda a: f"address '{a.get('title')}' ({a.get('line1')})",
     lambda a: bool(a.get("primary"))),  # create primary last, so it ends up primary
    ("contacts", CONTACT_API, CONTACT_FIELDS, contact_key,
     lambda c: f"contact '{c.get('name')}'",
     lambda c: 0),
]


def company_payload(data: dict) -> dict:
    payload = {k: data[k] for k in COMPANY_FIELDS if k in data}
    if not payload.get("currency"):
        payload.pop("currency", None)  # let the server use its default currency
    return payload


def sync_children(api, company_pk, data, server_children, dry_run, label) -> int:
    """Create/patch addresses and contacts so the server has every one in the JSON.
    A JSON file without a 'contacts' (or 'addresses') key is from an older export: that kind is skipped.
    Returns the number of changes."""
    changes = 0
    for key, endpoint, fields, keyfn, describe, order in CHILDREN:
        if key not in data:
            continue
        remaining = list(server_children.get(key, {}).get(company_pk, []))
        for item in sorted(data[key] or [], key=order):
            payload = {k: item[k] for k in fields if k in item}
            match = next((s for s in remaining if keyfn(s) == keyfn(item)), None)
            if match is None:
                changes += 1
                print(f"  {'would add' if dry_run else 'add'} {describe(item)} to {label}")
                if not dry_run:
                    api.post(endpoint, {**payload, "company": company_pk})
                continue
            remaining.remove(match)
            diff = {k: v for k, v in payload.items() if norm(v) != norm(match.get(k))}
            if diff:
                changes += 1
                print(f"  {'would update' if dry_run else 'update'} {describe(item)} of {label}: {sorted(diff)}")
                if not dry_run:
                    api.patch(f"{endpoint}{match['pk']}/", diff)
        for extra in remaining:
            print(f"  note: server {describe(extra)} of {label} is not in the JSON (left as is)")
    return changes


def summary_counts(data: dict) -> str:
    return ", ".join(f"{len(data[k] or [])} {k}" for k, *_ in CHILDREN if k in data)


def main():
    parser = argparse.ArgumentParser(description="Import InvenTree companies from data/companies/*.json")
    parser.add_argument("patterns", nargs="*",
                        help="Glob patterns for file names or company names (e.g. 'Customer_?.json'). Default: all")
    parser.add_argument("--update", action="store_true",
                        help="Also update existing companies (fields, addresses, contacts) to match the JSON")
    parser.add_argument("--dry-run", action="store_true", help="Show what would be done; change nothing")
    parser.add_argument("-v", "--verbose", action="store_true", help="Print every API request")
    args = parser.parse_args()
    set_verbose(args.verbose)

    files = load_company_files(args.patterns)
    if not files:
        print("No matching JSON files in data/companies")
        return
    api = InvenTreeAPI()
    print(f"Server: {api.base}   {len(files)} files" + ("   (dry run)" if args.dry_run else ""))
    index = CompanyIndex(api.get_all(COMPANY_API))
    server_children: dict[str, dict[int, list]] = {}
    for key, endpoint, *_ in CHILDREN:
        grouped = server_children.setdefault(key, {})
        for item in api.get_all(endpoint):
            grouped.setdefault(item["company"], []).append(item)

    counts = {"created": 0, "updated": 0, "unchanged": 0, "skipped": 0, "failed": 0}
    for path, data in files:
        name = data["name"]
        try:
            existing = index.find(name)
            if existing is None:
                print(f"{'would create' if args.dry_run else 'create'} '{name}' ({path.name}, {summary_counts(data)})")
                if args.dry_run:
                    new_pk = None
                else:
                    new = api.post(COMPANY_API, company_payload(data))
                    index.add(new)
                    new_pk = new["pk"]
                sync_children(api, new_pk, data, {}, args.dry_run, name)
                counts["created"] += 1
                continue

            label = f"'{existing['name']}' (pk {existing['pk']})"
            if existing["name"] != name:
                print(f"note: {path.name} name '{name}' matched server company {label}")
            if not args.update:
                counts["skipped"] += 1
                continue
            payload = company_payload(data)
            diff = {k: v for k, v in payload.items() if norm(v) != norm(existing.get(k))}
            if "name" in diff and sanitize_filename(existing["name"]) == name:
                # an old sanitized name must not overwrite the real name on the server
                diff.pop("name")
            changed = bool(diff)
            if diff:
                print(f"{'would update' if args.dry_run else 'update'} {label}: {sorted(diff)}")
                if not args.dry_run:
                    api.patch(f"{COMPANY_API}{existing['pk']}/", diff)
            n = sync_children(api, existing["pk"], data, server_children, args.dry_run, label)
            changed = changed or bool(n)
            counts["updated" if changed else "unchanged"] += 1
        except ApiError as e:
            counts["failed"] += 1
            print(f"ERROR: {path.name}: {e}")

    print("SUMMARY: " + ", ".join(f"{v} {k}" for k, v in counts.items() if v or k in ("created", "failed"))
          + ("   (existing companies not checked; use --update)" if counts["skipped"] else "")
          + ("   (dry run, nothing changed)" if args.dry_run else ""))


if __name__ == "__main__":
    try:
        main()
    except ApiError as e:
        raise SystemExit(f"ERROR: {e}")
