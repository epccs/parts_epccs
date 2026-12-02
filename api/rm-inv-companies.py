#!/usr/bin/env python3
# file name: rm-inv-companies.py
# version: 2026-12-02-v1
# --------------------------------------------------------------
# Delete InvenTree companies named by JSON files in data/companies/
# * Glob patterns are required (file names or company names), e.g. 'Customer_?.json', '*'
# * Company name comes from the JSON "name"; matched by exact name, falling back to the
#   sanitized form used by older JSON files
# * Before deleting, every company is checked. Deleting a company in InvenTree 1.x:
#     - CASCADE deletes its addresses, contacts, supplier parts (+ their price breaks)
#       and manufacturer parts
#     - leaves purchase/sales/return orders in place but unlinks them (company -> empty)
#   Companies with supplier/manufacturer parts or orders are NOT deleted unless
#   --clean-dependencies is given. Orders are never deleted by this script.
# * --dry-run shows what would be deleted; nothing is changed
# * One confirmation for the whole run (type YES), or --yes to skip it
# * --remove-json deletes the JSON file of each company that was deleted
# --------------------------------------------------------------
# Example usage:
# python3 ./api/rm-inv-companies.py "Customer_?.json" --dry-run
# python3 ./api/rm-inv-companies.py "Customer_?.json"
# python3 ./api/rm-inv-companies.py "Bourns_Inc.json" --clean-dependencies
# python3 ./api/rm-inv-companies.py "*" --remove-json --clean-dependencies --yes
# --------------------------------------------------------------
import argparse

from inv_common import (
    COMPANY_API, ApiError, CompanyIndex, InvenTreeAPI, load_company_files, set_verbose,
)

# (label, endpoint or company field, filter, blocks deletion without --clean-dependencies, what happens)
DEPENDENCIES = [
    ("addresses", "company/address/", "company", False, "deleted"),
    ("contacts", "company/contact/", "company", False, "deleted"),
    ("parameters", "parameter/", {"model_type": "company.company"}, False, "deleted"),
    ("supplier parts", "parts_supplied", None, True, "deleted"),
    ("supplier price breaks", "company/price-break/", "supplier", True, "deleted"),
    ("manufacturer parts", "parts_manufactured", None, True, "deleted"),
    ("purchase orders", "order/po/", "supplier", True, "kept, unlinked"),
    ("sales orders", "order/so/", "customer", True, "kept, unlinked"),
    ("return orders", "order/ro/", "customer", True, "kept, unlinked"),
]


def count_or_zero(api, endpoint, params) -> int:
    """The supplier/customer filters only accept companies with that role (is_supplier, ...);
    the API answers 400 'not one of the available choices' for others, which means none."""
    try:
        return api.count(endpoint, params)
    except ApiError as e:
        if e.status == 400 and "valid choice" in e.body:
            return 0
        raise


def check_dependencies(api, company) -> dict:
    deps = {}
    for label, source, flt, _, _ in DEPENDENCIES:
        if flt is None:
            deps[label] = company.get(source) or 0  # count included in the company record
        elif isinstance(flt, dict):  # generic parameters: filter by model type + id
            deps[label] = api.count(source, {**flt, "model_id": company["pk"]})
        else:
            deps[label] = count_or_zero(api, source, {flt: company["pk"]})
    return deps


def main():
    parser = argparse.ArgumentParser(description="Delete InvenTree companies named by data/companies JSON files.")
    parser.add_argument("patterns", nargs="+",
                        help="Glob patterns for file names or company names (e.g. 'Customer_?.json', '*')")
    parser.add_argument("--dry-run", action="store_true", help="Show what would be deleted; change nothing")
    parser.add_argument("--clean-dependencies", action="store_true",
                        help="Also delete companies that have supplier/manufacturer parts or orders "
                             "(their parts are deleted with them; orders are kept but unlinked)")
    parser.add_argument("--remove-json", action="store_true", help="Delete the JSON file of each deleted company")
    parser.add_argument("--yes", action="store_true", help="Do not ask for confirmation")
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

    # 1. Plan
    plan, blocked, missing = [], [], []
    for path, data in files:
        company = index.find(data["name"])
        if company is None:
            missing.append(path.name)
            continue
        deps = check_dependencies(api, company)
        blocking = {k: n for (k, _, _, blocks, _), n in zip(DEPENDENCIES, deps.values()) if blocks and n}
        effects = [f"{n} {label} {what}" for (label, _, _, _, what), n in zip(DEPENDENCIES, deps.values()) if n]
        line = f"'{company['name']}' (pk {company['pk']})" + (f": {', '.join(effects)}" if effects else "")
        if blocking and not args.clean_dependencies:
            blocked.append(line)
        else:
            plan.append((path, company, line))

    for name in missing:
        print(f"not on server: {name}")
    for line in blocked:
        print(f"BLOCKED (use --clean-dependencies): {line}")
    for _, _, line in plan:
        print(f"{'would delete' if args.dry_run else 'delete'}: {line}")
    if not plan:
        print("SUMMARY: nothing to delete")
        return
    if args.dry_run:
        print(f"SUMMARY: would delete {len(plan)} companies, {len(blocked)} blocked, "
              f"{len(missing)} not on server   (dry run, nothing changed)")
        return

    # 2. Confirm once
    if not args.yes:
        answer = input(f"Type YES to permanently delete {len(plan)} companies from {api.base}: ")
        if answer != "YES":
            print("Cancelled")
            return

    # 3. Delete
    deleted = failed = 0
    for path, company, _ in plan:
        try:
            api.delete(f"{COMPANY_API}{company['pk']}/")
            deleted += 1
            print(f"deleted '{company['name']}'")
            if args.remove_json:
                path.unlink()
                print(f"  removed {path.name}")
        except ApiError as e:
            failed += 1
            print(f"ERROR: '{company['name']}': {e}")
    print(f"SUMMARY: {deleted} deleted, {failed} failed, {len(blocked)} blocked, {len(missing)} not on server")


if __name__ == "__main__":
    try:
        main()
    except ApiError as e:
        raise SystemExit(f"ERROR: {e}")
