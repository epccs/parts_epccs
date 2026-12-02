#!/usr/bin/env python3
# file name: rm-inv-categories.py
# version: 2026-12-02-v1 (JSON format 2)
# --------------------------------------------------------------
# Delete EMPTY InvenTree part categories named by data/parts/0/**/category.json
# * Glob patterns are required and match the category path as stored in the JSON ("pathstring",
#   real names, e.g. 'Electronics/Passives/Capacitors') or its directory form under data/parts/0
#   ('Category_0/Category_1'). Case is ignored; '*' also matches '/', so 'Electronics*' selects
#   Electronics and every category below it. '*' selects everything.
# * Categories are matched on the server by the path built from name + parent chain
# * Only empty categories are deleted: a category that still holds parts, or has a subcategory
#   that is not selected (or is blocked), is BLOCKED. Delete the parts first with rm-inv-parts.py.
#   (InvenTree's own category delete would move parts and subcategories to the parent, or with
#   delete_parts bulk-delete the parts skipping all of the part checks; this script never does either.)
# * Deepest categories are deleted first
# * --dry-run shows what would be deleted; nothing is changed
# * One confirmation for the whole run (type YES), or --yes to skip it
# * --remove-json removes each deleted category from its category.json (files and directories
#   left empty are deleted)
# --------------------------------------------------------------
# Example usage:
# python3 ./api/rm-inv-categories.py "Category_0*" --dry-run
# python3 ./api/rm-inv-categories.py "Category_0/Category_1/Category_2/Category_3/Category_4" --remove-json
# python3 ./api/rm-inv-parts.py "*/Electronics/Passives/Capacitors/*" && \
#   python3 ./api/rm-inv-categories.py "Electronics/Passives/Capacitors" --remove-json
# --------------------------------------------------------------
import argparse
import json
from collections import defaultdict

from inv_common import (
    CATEGORY_API, PART_API, PARTS_DIR,
    ApiError, InvenTreeAPI, category_dir, category_files, category_paths, glob_match, load_part_files,
    set_verbose,
)


def plan_deletion(selected: dict, parts_in: dict, children: dict):
    """selected: path -> server category. Returns (deletable paths, {path: reason})."""
    blocked = {}
    for path, cat in selected.items():
        if parts_in[cat["pk"]]:
            blocked[path] = f"holds {parts_in[cat['pk']]} parts (delete them first with rm-inv-parts.py)"
    changed = True
    while changed:  # a category whose subcategory stays must stay too
        changed = False
        for path in sorted(selected):
            if path in blocked:
                continue
            staying = [c for c in children[path] if c not in selected or c in blocked]
            if staying:
                blocked[path] = "has subcategories that stay: " + ", ".join(
                    f"'{c}'" + (" (blocked)" if c in blocked else " (not selected)") for c in staying)
                changed = True
    deletable = sorted((p for p in selected if p not in blocked), key=lambda p: (-p.count("/"), p.lower()))
    return deletable, blocked


def remove_from_json(deleted: set, where: dict):
    """Drop deleted categories from their category.json files; remove emptied files and directories."""
    by_file = defaultdict(list)
    for path in deleted:
        if path in where:
            by_file[where[path]].append(path)
    for f, paths in sorted(by_file.items()):
        entries = [c for c in json.loads(f.read_text(encoding="utf-8")) if c["pathstring"] not in paths]
        rel = f.relative_to(PARTS_DIR).as_posix()
        if entries:
            f.write_text(json.dumps(entries, indent=4, ensure_ascii=False) + "\n", encoding="utf-8")
            print(f"  {rel}: removed {', '.join(sorted(paths))}")
        else:
            f.unlink()
            print(f"  removed {rel}")
    root = PARTS_DIR / "0"
    for d in sorted((p for p in root.rglob("*") if p.is_dir()), key=lambda p: -len(p.parts)):
        if not any(d.iterdir()):
            d.rmdir()


def main():
    parser = argparse.ArgumentParser(description="Delete empty InvenTree part categories named by data/parts/0 category.json files.")
    parser.add_argument("patterns", nargs="+",
                        help="Glob patterns for category paths (e.g. 'Paint', 'Electronics/Passives/*', 'Category_0*', '*')")
    parser.add_argument("--dry-run", action="store_true", help="Show what would be deleted; change nothing")
    parser.add_argument("--remove-json", action="store_true",
                        help="Remove each deleted category from its category.json")
    parser.add_argument("--yes", action="store_true", help="Do not ask for confirmation")
    parser.add_argument("-v", "--verbose", action="store_true", help="Print every API request")
    args = parser.parse_args()
    set_verbose(args.verbose)

    where = {}  # pathstring -> category.json that lists it
    for f, entries in category_files():
        for c in entries:
            where[c["pathstring"]] = f
    wanted = sorted(p for p in where
                    if glob_match(p, args.patterns) or glob_match(category_dir(p).as_posix(), args.patterns))
    if not wanted:
        print("No matching categories in data/parts/0")
        return
    api = InvenTreeAPI()
    print(f"Server: {api.base}   {len(wanted)} categories" + ("   (dry run)" if args.dry_run else ""))
    server = category_paths(api.get_all(CATEGORY_API))
    children = defaultdict(list)
    for path in server:
        if "/" in path:
            children[path.rsplit("/", 1)[0]].append(path)
    parts_in = defaultdict(int)
    for p in api.get_all(PART_API):
        if p.get("category") is not None:
            parts_in[p["category"]] += 1

    # 1. Plan
    selected = {p: server[p] for p in wanted if p in server}
    missing = [p for p in wanted if p not in server]
    deletable, blocked = plan_deletion(selected, parts_in, children)
    for path in missing:
        print(f"not on server: '{path}'")
    for path, reason in sorted(blocked.items()):
        print(f"BLOCKED: '{path}': {reason}")
    for path in deletable:
        print(f"{'would delete' if args.dry_run else 'delete'}: '{path}' (pk {selected[path]['pk']})")
    if args.remove_json:
        used = sorted({d["category"] for _, _, d, _ in load_part_files(None) if d["category"] in deletable})
        for path in used:
            print(f"note: part files in data/parts still use '{path}'; a push would create it again")
    if not deletable:
        print(f"SUMMARY: nothing to delete, {len(blocked)} blocked, {len(missing)} not on server")
        return
    if args.dry_run:
        print(f"SUMMARY: would delete {len(deletable)} categories, {len(blocked)} blocked, "
              f"{len(missing)} not on server   (dry run, nothing changed)")
        return

    # 2. Confirm once
    if not args.yes:
        answer = input(f"Type YES to permanently delete {len(deletable)} categories from {api.base}: ")
        if answer != "YES":
            print("Cancelled")
            return

    # 3. Delete, deepest first. The flags are sent explicitly: nothing is moved or bulk-deleted.
    deleted, failed = set(), set()
    for path in deletable:
        if any(c in failed for c in children[path]):
            failed.add(path)
            print(f"skipped '{path}': a subcategory was not deleted")
            continue
        try:
            api.delete(f"{CATEGORY_API}{selected[path]['pk']}/",
                       {"delete_parts": False, "delete_child_categories": False})
            deleted.add(path)
            print(f"deleted '{path}'")
        except ApiError as e:
            failed.add(path)
            print(f"ERROR: '{path}': {e}")
    if args.remove_json:
        remove_from_json(deleted, where)
    print(f"SUMMARY: {len(deleted)} deleted, {len(failed)} failed or skipped, "
          f"{len(blocked)} blocked, {len(missing)} not on server")


if __name__ == "__main__":
    try:
        main()
    except ApiError as e:
        raise SystemExit(f"ERROR: {e}")
