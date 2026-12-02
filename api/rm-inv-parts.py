#!/usr/bin/env python3
# file name: rm-inv-parts.py
# version: 2026-12-02-v2 (JSON format 2)
# --------------------------------------------------------------
# Delete InvenTree parts named by JSON files in data/parts/<level>/... (format 2)
# * Glob patterns are required, relative to data/parts like json_to_inv-parts.py
#   (e.g. '1/Furniture/*_Top', '*/Furniture/**/*', '**/*' for everything); '.json' is optional
# * Parts are matched on (name, revision) from the JSON, never on file names
# * Every selected part is checked first. Deleting a part in InvenTree 1.7:
#     - needs the part unlocked and inactive (this script does that just before deleting)
#     - is refused while the part is a sub-part in a BOM
#     - CASCADE deletes its BOM lines, parameters, test templates, supplier/manufacturer parts
#       (+ price breaks), stock items (+ their test results and return order lines) and build orders
#     - leaves sales order and purchase order lines in place but unlinked
#     - unlinks its variants (variant_of) and revisions (revision_of)
# * Always BLOCKED: a part used in the BOM of a part that is not selected, or with variants or
#   revisions that are not selected (select them too). Parts whose stock items, build orders or
#   order lines would be deleted/unlinked are BLOCKED unless --clean-dependencies is given.
#   A blocked assembly also blocks the selected parts in its BOM.
# * Parts are deleted in dependency order: assemblies before their sub-parts, variants and
#   revisions before their template / original part.
# * --dry-run shows what would be deleted; nothing is changed
# * One confirmation for the whole run (type YES), or --yes to skip it
# * --remove-json deletes the JSON + .bom.json of each deleted part (and directories left empty)
# * Categories are not deleted here: use rm-inv-categories.py afterwards
# --------------------------------------------------------------
# Example usage:
# python3 ./api/rm-inv-parts.py "1/Furniture/*_Top" --dry-run
# python3 ./api/rm-inv-parts.py "*/Furniture/**/*" --dry-run          # one category tree, all levels
# python3 ./api/rm-inv-parts.py "4/Mechanical/Widgets/Encabulator.C"
# python3 ./api/rm-inv-parts.py "**/*" --clean-dependencies --remove-json --yes
# --------------------------------------------------------------
import argparse
from collections import defaultdict

from inv_common import (
    BOM_API, MANUFACTURER_PART_API, MODEL_PART, PARAMETER_API, PART_API, PARTS_DIR, SUPPLIER_PART_API,
    TEST_TEMPLATE_API,
    ApiError, InvenTreeAPI, load_part_files, part_key, part_label, set_verbose,
)

STOCK_API = "stock/"
BUILD_API = "build/"
SO_LINE_API = "order/so-line/"
PO_LINE_API = "order/po-line/"
RO_LINE_API = "order/ro-line/"

# (label, blocks deletion without --clean-dependencies, what happens)
DEPENDENCIES = [
    ("BOM lines", False, "deleted"),
    ("parameters", False, "deleted"),
    ("test templates", False, "deleted"),
    ("supplier parts", False, "deleted"),
    ("manufacturer parts", False, "deleted"),
    ("stock items", True, "deleted"),
    ("return order lines", True, "deleted"),
    ("build orders", True, "deleted"),
    ("sales order lines", True, "kept, unlinked"),
    ("purchase order lines", True, "kept, unlinked"),
]


def count_by(items, key) -> dict:
    out = defaultdict(int)
    for it in items:
        if it.get(key) is not None:
            out[it[key]] += 1
    return out


class Server:
    """Everything on the server that refers to parts, loaded once."""

    def __init__(self, api):
        parts = api.get_all(PART_API)
        self.by_pk = {p["pk"]: p for p in parts}
        self.by_key = {}
        for p in parts:
            k = part_key(p["name"], p.get("revision"))
            if k in self.by_key:
                print(f"WARNING: server has two parts {part_label(*k)} (pk {self.by_key[k]['pk']}, {p['pk']}); using the first")
                continue
            self.by_key[k] = p
        bom = api.get_all(BOM_API)
        self.used_in = defaultdict(set)  # sub-part pk -> assembly pks
        for b in bom:
            self.used_in[b["sub_part"]].add(b["part"])
        self.variants = defaultdict(set)  # template pk -> variant pks
        self.revisions = defaultdict(set)  # original pk -> revision pks
        for p in parts:
            if p.get("variant_of"):
                self.variants[p["variant_of"]].add(p["pk"])
            if p.get("revision_of"):
                self.revisions[p["revision_of"]].add(p["pk"])
        stock = api.get_all(STOCK_API)
        stock_part = {s["pk"]: s["part"] for s in stock}
        ro_lines = [{"part": stock_part.get(r["item"])} for r in api.get_all(RO_LINE_API)]
        self.counts = {
            "BOM lines": count_by(bom, "part"),
            "parameters": count_by([p for p in api.get_all(PARAMETER_API) if p.get("model_type") == MODEL_PART],
                                   "model_id"),
            "test templates": count_by(api.get_all(TEST_TEMPLATE_API), "part"),
            "supplier parts": count_by(api.get_all(SUPPLIER_PART_API), "part"),
            "manufacturer parts": count_by(api.get_all(MANUFACTURER_PART_API), "part"),
            "stock items": count_by(stock, "part"),
            "return order lines": count_by(ro_lines, "part"),
            "build orders": count_by(api.get_all(BUILD_API), "part"),
            "sales order lines": count_by(api.get_all(SO_LINE_API), "part"),
            "purchase order lines": count_by(api.get_all(PO_LINE_API), "internal_part"),
        }

    def label(self, pk) -> str:
        p = self.by_pk[pk]
        return part_label(p["name"], p.get("revision"))

    def must_go_first(self, pk) -> set:
        """Parts that must be gone before this one can be deleted (or would be unlinked by it)."""
        return (self.used_in[pk] | self.variants[pk] | self.revisions[pk]) - {pk}


def plan_deletion(server, selected: dict, clean: bool):
    """Split the selected parts (pk -> rel path) into deletable and blocked (pk -> reason)."""
    blocked = {}
    for pk in selected:
        if not clean:
            heavy = [f"{server.counts[label][pk]} {label} {what}" for label, blocks, what in DEPENDENCIES
                     if blocks and server.counts[label][pk]]
            if heavy:
                blocked[pk] = ", ".join(heavy) + " (use --clean-dependencies)"
    # parts that stay on the server keep their sub-parts, templates and originals in use: repeat until stable
    changed = True
    while changed:
        changed = False
        ok = set(selected) - set(blocked)
        for pk in sorted(ok):
            reasons = []
            for what, others in (("used in BOM of", server.used_in[pk]),
                                 ("has variant", server.variants[pk]),
                                 ("has revision", server.revisions[pk])):
                staying = sorted(others - ok - {pk})
                if staying:
                    names = ", ".join(server.label(o) + (" (blocked)" if o in blocked else "") for o in staying)
                    reasons.append(f"{what} {names}")
            if reasons:
                blocked[pk] = "; ".join(reasons) + " - not selected"
                changed = True
    return [pk for pk in selected if pk not in blocked], blocked


def deletion_order(server, pks: list, level: dict) -> list:
    """Assemblies before sub-parts, variants/revisions before template/original; ties: highest level first."""
    todo = set(pks)
    order = []
    while todo:
        ready = [pk for pk in todo if not (server.must_go_first(pk) & todo)]
        if not ready:  # cannot happen with a consistent server; fall back to level order
            ready = list(todo)
        ready.sort(key=lambda pk: (-level[pk], server.label(pk).lower()))
        order.extend(ready)
        todo -= set(ready)
    return order


def delete_part(api, part):
    """Unlock, deactivate and delete; on failure put the old state back."""
    pk = part["pk"]
    restore = {}
    try:
        if part.get("locked"):
            api.patch(f"{PART_API}{pk}/", {"locked": False})
            restore["locked"] = True
        if part.get("active"):
            api.patch(f"{PART_API}{pk}/", {"active": False})
            restore["active"] = True
        api.delete(f"{PART_API}{pk}/")
    except ApiError:
        if restore:
            try:
                if "active" in restore:
                    api.patch(f"{PART_API}{pk}/", {"active": True})
                if "locked" in restore:
                    api.patch(f"{PART_API}{pk}/", {"locked": True})
            except ApiError as e:
                print(f"  WARNING: could not restore {sorted(restore)} of pk {pk}: {e}")
        raise


def remove_json(rel: str):
    path = PARTS_DIR / rel
    for f in (path, path.with_name(path.name[:-5] + ".bom.json")):
        if f.exists():
            f.unlink()
            print(f"  removed {f.relative_to(PARTS_DIR).as_posix()}")
    d = path.parent
    level_dir = PARTS_DIR / rel.split("/")[0]
    while d != level_dir and d.is_dir() and not any(d.iterdir()):
        d.rmdir()
        d = d.parent
    if level_dir.is_dir() and not any(level_dir.iterdir()):
        level_dir.rmdir()


def main():
    parser = argparse.ArgumentParser(description="Delete InvenTree parts named by data/parts JSON files (format 2).")
    parser.add_argument("patterns", nargs="+",
                        help="Glob patterns relative to data/parts (e.g. '1/Furniture/*_Top', '*/Furniture/**/*', '**/*')")
    parser.add_argument("--dry-run", action="store_true", help="Show what would be deleted; change nothing")
    parser.add_argument("--clean-dependencies", action="store_true",
                        help="Also delete parts that have stock items, build orders or order lines "
                             "(stock, its return order lines and build orders are deleted; sales/purchase order "
                             "lines are kept but unlinked)")
    parser.add_argument("--remove-json", action="store_true", help="Delete the JSON files of each deleted part")
    parser.add_argument("--yes", action="store_true", help="Do not ask for confirmation")
    parser.add_argument("-v", "--verbose", action="store_true", help="Print every API request")
    args = parser.parse_args()
    set_verbose(args.verbose)

    files = load_part_files(args.patterns)
    if not files:
        print("No matching part files under data/parts")
        return
    api = InvenTreeAPI()
    print(f"Server: {api.base}   {len(files)} part files" + ("   (dry run)" if args.dry_run else ""))
    server = Server(api)

    # 1. Plan
    selected, level, missing = {}, {}, []
    for lvl, rel, data, _ in files:
        part = server.by_key.get(part_key(data["name"], data.get("revision")))
        if part is None:
            missing.append(rel)
        elif part["pk"] in selected:
            print(f"WARNING: {rel} and {selected[part['pk']]} are the same part; using the first")
        else:
            selected[part["pk"]] = rel
            level[part["pk"]] = lvl
    deletable, blocked = plan_deletion(server, selected, args.clean_dependencies)
    order = deletion_order(server, deletable, level)

    def line(pk):
        p = server.by_pk[pk]
        effects = [f"{server.counts[label][pk]} {label} {what}" for label, _, what in DEPENDENCIES
                   if server.counts[label][pk]]
        state = [s for s in ("locked", "active") if p.get(s)]
        return (f"{server.label(pk)} (pk {pk}, {selected[pk]})"
                + (f" [{'+'.join(state)}]" if state else "")
                + (f": {', '.join(effects)}" if effects else ""))

    for rel in missing:
        print(f"not on server: {rel}")
    for pk, reason in sorted(blocked.items(), key=lambda t: selected[t[0]]):
        print(f"BLOCKED: {server.label(pk)} ({selected[pk]}): {reason}")
    for pk in order:
        print(f"{'would delete' if args.dry_run else 'delete'}: {line(pk)}")
    if not order:
        print(f"SUMMARY: nothing to delete, {len(blocked)} blocked, {len(missing)} not on server")
        return
    if args.dry_run:
        print(f"SUMMARY: would delete {len(order)} parts (locked/active ones are unlocked and deactivated first), "
              f"{len(blocked)} blocked, {len(missing)} not on server   (dry run, nothing changed)")
        return

    # 2. Confirm once
    if not args.yes:
        answer = input(f"Type YES to permanently delete {len(order)} parts from {api.base}: ")
        if answer != "YES":
            print("Cancelled")
            return

    # 3. Delete, in dependency order
    deleted, failed, skipped = set(), set(), set()
    for pk in order:
        waiting = server.must_go_first(pk) & (failed | skipped)
        if waiting:
            skipped.add(pk)
            print(f"skipped {server.label(pk)}: {', '.join(server.label(w) for w in sorted(waiting))} was not deleted")
            continue
        try:
            delete_part(api, server.by_pk[pk])
            deleted.add(pk)
            print(f"deleted {server.label(pk)}")
            if args.remove_json:
                remove_json(selected[pk])
        except ApiError as e:
            failed.add(pk)
            print(f"ERROR: {server.label(pk)}: {e}")
    print(f"SUMMARY: {len(deleted)} deleted, {len(failed)} failed, {len(skipped)} skipped, "
          f"{len(blocked)} blocked, {len(missing)} not on server")


if __name__ == "__main__":
    try:
        main()
    except ApiError as e:
        raise SystemExit(f"ERROR: {e}")
