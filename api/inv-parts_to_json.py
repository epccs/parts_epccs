#!/usr/bin/env python3
# file name: inv-parts_to_json.py
# version: 2026-12-02-v1 (JSON format 2)
# --------------------------------------------------------------
# Pull parts, BOMs, suppliers/manufacturers/price breaks and categories from InvenTree
# -> data/parts/<level>/<category path>/<Name[.REV]>.json (+ .bom.json)
#    data/parts/0/[<category path>/]category.json  (the categories below that path)
#
# * Real names are stored in the JSON (part name, revision, category path, company names);
#   file and directory names are only sanitized copies and are never parsed back.
# * Levels: a part's level is 1 + the highest level of what it depends on
#   (variant_of, revision_of, BOM sub-parts), so pushing level 1, 2, 3 ... in order works.
#   Dependency cycles are reported and broken.
# * BOM files hold only the part's own BOM lines (lines inherited from a template stay with
#   the template), with all BOM fields; "bom_validated" records the part's BOM validation.
# * Price breaks are per supplier part.
# * Parameters (by template name) of parts and manufacturer parts, the part's own test templates
#   (variants inherit their template's) and category default parameter templates are stored too;
#   data/parameters/templates.json + selection_lists.json hold the parameter templates (always all).
# * Only files whose content changed are written; --dry-run writes nothing.
# * A full pull (no patterns) reports files that no longer match a part/category as stale;
#   --prune deletes them (needed after moving to format 2, or when parts change level).
#
# example usage:
# python3 ./api/inv-parts_to_json.py --dry-run
# python3 ./api/inv-parts_to_json.py                 # pull everything
# python3 ./api/inv-parts_to_json.py --prune         # pull everything, delete stale files
# python3 ./api/inv-parts_to_json.py "*Table"        # parts whose name or file name matches
# --------------------------------------------------------------
import argparse
import json
from collections import defaultdict

from inv_common import (
    BOM_API, BOM_FIELDS, CATEGORY_API, CATEGORY_FIELDS, CATEGORY_PARAMETER_API, COMPANY_API,
    MANUFACTURER_PART_API, MANUFACTURER_PART_FIELDS, MODEL_MANUFACTURER_PART, MODEL_PART, PART_API,
    PART_FIELDS, PART_FORMAT, PARTS_DIR, PRICE_BREAK_API, PRICE_BREAK_FIELDS, SUPPLIER_PART_API,
    SUPPLIER_PART_FIELDS, TEST_TEMPLATE_API, TEST_TEMPLATE_FIELDS,
    ApiError, InvenTreeAPI, category_dir, debug, glob_match, norm, parameters_by_model, parameters_to_json,
    part_label, part_ref, pull_parameter_files, sanitize_part_stem, set_verbose,
)


def group(items, key):
    out = defaultdict(list)
    for it in items:
        out[it[key]].append(it)
    return out


def compute_levels(parts: dict, deps: dict) -> dict:
    """Level 1 = no dependencies; otherwise 1 + max(level of dependencies). Cycle-safe."""
    level, state = {}, {}  # state: 1 = visiting, 2 = done

    def visit(pk, chain):
        if state.get(pk) == 2:
            return level[pk]
        if state.get(pk) == 1:
            cyc = chain[chain.index(pk):] + [pk]
            print("WARNING: dependency cycle: " + " -> ".join(parts[p]["name"] for p in cyc))
            return 0
        state[pk] = 1
        lv = 1
        for d in deps.get(pk, ()):
            if d in parts and d != pk:
                lv = max(lv, 1 + visit(d, chain + [pk]))
        state[pk] = 2
        level[pk] = lv
        return lv

    for pk in parts:
        visit(pk, [])
    return level


class Writer:
    """Writes JSON files only when changed; tracks every file that belongs to the pull."""

    def __init__(self, dry_run: bool):
        self.dry_run = dry_run
        self.kept = set()
        self.counts = {"new": 0, "changed": 0, "unchanged": 0}

    def write(self, path, data, label):
        self.kept.add(path.resolve())
        text = json.dumps(data, indent=4, ensure_ascii=False) + "\n"
        old = path.read_text(encoding="utf-8") if path.exists() else None
        if old == text:
            self.counts["unchanged"] += 1
            return
        state = "new" if old is None else "changed"
        self.counts[state] += 1
        print(f"{'would write' if self.dry_run else 'wrote'} {state:7} {path.relative_to(PARTS_DIR).as_posix()}  {label}")
        if not self.dry_run:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description="Pull InvenTree parts/BOMs/categories to data/parts/ (format 2)")
    parser.add_argument("patterns", nargs="*",
                        help="Glob patterns for part names or file names (e.g. '*Table', 'C_*_0402'). Default: all")
    parser.add_argument("--dry-run", action="store_true", help="Show what would be written; change nothing")
    parser.add_argument("--prune", action="store_true",
                        help="With a full pull, delete files under data/parts that no longer match anything")
    parser.add_argument("-v", "--verbose", action="store_true", help="Print every API request")
    args = parser.parse_args()
    set_verbose(args.verbose)
    patterns = [p for p in args.patterns if p not in ("*", "**/*")]
    if args.prune and patterns:
        parser.error("--prune only works with a full pull (no patterns)")

    api = InvenTreeAPI()
    print(f"Server: {api.base}" + ("   (dry run)" if args.dry_run else ""))

    # ------------------------------------------------------------------
    # 1. Fetch everything in a few list calls
    # ------------------------------------------------------------------
    categories = {c["pk"]: c for c in api.get_all(CATEGORY_API)}
    parts = {p["pk"]: p for p in api.get_all(PART_API)}
    bom_by_part = group(api.get_all(BOM_API), "part")  # own lines only (keyed by owning part)
    companies = {c["pk"]: c["name"] for c in api.get_all(COMPANY_API)}
    sp_by_part = group(api.get_all(SUPPLIER_PART_API), "part")
    mps = {m["pk"]: m for m in api.get_all(MANUFACTURER_PART_API)}
    mp_by_part = group(mps.values(), "part")
    pb_by_sp = group(api.get_all(PRICE_BREAK_API), "part")
    params = parameters_by_model(api)
    tests_by_part = group(api.get_all(TEST_TEMPLATE_API), "part")
    cat_params = group(api.get_all(CATEGORY_PARAMETER_API), "category")
    print(f"Fetched {len(parts)} parts, {len(categories)} categories, "
          f"{sum(map(len, bom_by_part.values()))} BOM lines, {sum(map(len, sp_by_part.values()))} supplier parts, "
          f"{len(mps)} manufacturer parts, {sum(map(len, pb_by_sp.values()))} price breaks, "
          f"{sum(map(len, params.values()))} parameters, {sum(map(len, tests_by_part.values()))} test templates")

    # parameter templates + their selection lists (always all of them)
    templates = pull_parameter_files(api, args.dry_run)
    writer = Writer(args.dry_run)

    # ------------------------------------------------------------------
    # 2. Categories: data/parts/0/category.json = top level,
    #    data/parts/0/<path>/category.json = children of <path>
    # ------------------------------------------------------------------
    children = defaultdict(list)
    for c in sorted(categories.values(), key=lambda c: c["pathstring"].lower()):
        entry = {k: c.get(k) for k in CATEGORY_FIELDS}
        entry["pathstring"] = c["pathstring"]
        entry["parameter_templates"] = sorted(
            ({"template": templates[cp["template"]]["name"] if cp["template"] in templates else f"#{cp['template']}",
              "default_value": cp.get("default_value")} for cp in cat_params.get(c["pk"], [])),
            key=lambda t: t["template"].lower())
        children[c.get("parent")].append(entry)
    for parent_pk, subs in children.items():
        rel = category_dir(categories[parent_pk]["pathstring"]) if parent_pk else None
        path = PARTS_DIR / "0" / rel / "category.json" if rel else PARTS_DIR / "0" / "category.json"
        writer.write(path, subs, f"({len(subs)} categories)")

    # ------------------------------------------------------------------
    # 3. Dependencies and levels
    # ------------------------------------------------------------------
    deps = defaultdict(set)
    for pk, p in parts.items():
        for field in ("variant_of", "revision_of"):
            if p.get(field):
                deps[pk].add(p[field])
        for line in bom_by_part.get(pk, []):
            deps[pk].add(line["sub_part"])
    levels = compute_levels(parts, deps)

    # ------------------------------------------------------------------
    # 4. Parts
    # ------------------------------------------------------------------
    used_stems = {}
    selected = 0
    for pk, p in sorted(parts.items(), key=lambda kv: (kv[1]["name"].lower(), norm(kv[1].get("revision")))):
        stem = sanitize_part_stem(p["name"], p.get("revision"))
        if patterns and not (glob_match(p["name"], patterns) or glob_match(stem, patterns)):
            continue
        if not p.get("category"):
            print(f"WARNING: {part_label(p['name'], p.get('revision'))} has no category, skipped")
            continue
        selected += 1
        cat = categories[p["category"]]
        folder = PARTS_DIR / str(levels[pk]) / category_dir(cat["pathstring"])
        key = (folder / stem).as_posix().lower()
        if key in used_stems:
            print(f"WARNING: {part_label(p['name'], p.get('revision'))} and {used_stems[key]} share a file name; "
                  f"adding -{pk}")
            stem = f"{stem}-{pk}"
        used_stems[key] = part_label(p["name"], p.get("revision"))

        data = {"format": PART_FORMAT}
        data.update({k: p.get(k) for k in PART_FIELDS})
        data["IPN"] = p.get("IPN") or ""
        data["revision"] = p.get("revision") or ""
        data["category"] = cat["pathstring"]
        data["variant_of"] = part_ref(parts.get(p.get("variant_of")))
        data["revision_of"] = part_ref(parts.get(p.get("revision_of")))

        bom_lines = sorted(bom_by_part.get(pk, []), key=lambda b: b["pk"])
        data["bom_validated"] = False
        if bom_lines:
            data["bom_validated"] = bool(api.get(f"{PART_API}{pk}/bom-validate/").get("bom_validated"))

        data["manufacturer_parts"] = [
            {"manufacturer_name": companies.get(m["manufacturer"], ""), **{k: m.get(k) for k in MANUFACTURER_PART_FIELDS},
             "parameters": parameters_to_json(params.get((MODEL_MANUFACTURER_PART, m["pk"]), []), templates)}
            for m in sorted(mp_by_part.get(pk, []), key=lambda m: m["pk"])
        ]
        suppliers = []
        for sp in sorted(sp_by_part.get(pk, []), key=lambda s: s["pk"]):
            entry = {"supplier_name": companies.get(sp["supplier"], "")}
            entry.update({k: sp.get(k) for k in SUPPLIER_PART_FIELDS})
            entry["pack_quantity"] = sp.get("pack_quantity") or "1"  # blank means single items; servers store "1"
            mp = mps.get(sp.get("manufacturer_part"))
            entry["manufacturer_name"] = companies.get(mp["manufacturer"], "") if mp else ""
            entry["MPN"] = mp["MPN"] if mp else ""
            entry["price_breaks"] = [
                {k: pb.get(k) for k in PRICE_BREAK_FIELDS}
                for pb in sorted(pb_by_sp.get(sp["pk"], []), key=lambda b: float(b["quantity"]))
            ]
            suppliers.append(entry)
        data["suppliers"] = suppliers
        data["parameters"] = parameters_to_json(params.get((MODEL_PART, pk), []), templates)
        data["test_templates"] = [{k: t.get(k) for k in TEST_TEMPLATE_FIELDS}
                                  for t in sorted(tests_by_part.get(pk, []), key=lambda t: t["test_name"].lower())]
        writer.write(folder / f"{stem}.json", data,
                     f"({part_label(p['name'], p.get('revision'))}, level {levels[pk]})")

        if bom_lines:
            bom = []
            for line in bom_lines:
                sub = parts.get(line["sub_part"])
                bom.append({"sub_part": part_ref(sub), **{k: line.get(k) for k in BOM_FIELDS}})
            writer.write(folder / f"{stem}.bom.json", bom, f"({len(bom)} BOM lines)")

    # ------------------------------------------------------------------
    # 5. Stale files (full pull only)
    # ------------------------------------------------------------------
    stale = []
    if not patterns and PARTS_DIR.is_dir():
        stale = [f for f in sorted(PARTS_DIR.rglob("*.json")) if f.resolve() not in writer.kept]
        for f in stale:
            rel = f.relative_to(PARTS_DIR).as_posix()
            if args.prune and not args.dry_run:
                f.unlink()
                print(f"deleted stale {rel}")
            else:
                print(f"{'would delete' if args.prune else 'stale'}: {rel}")
        if args.prune and not args.dry_run:
            for d in sorted((d for d in PARTS_DIR.rglob("*") if d.is_dir()), key=lambda d: len(d.parts), reverse=True):
                if not any(d.iterdir()):
                    d.rmdir()

    c = writer.counts
    print(f"SUMMARY: {selected} parts selected; files: {c['new']} new, {c['changed']} changed, {c['unchanged']} unchanged"
          + (f"; {len(stale)} stale" + (" (deleted)" if args.prune and not args.dry_run else "") if stale else "")
          + ("   (dry run, nothing written)" if args.dry_run else ""))
    debug(f"levels: {dict(sorted(defaultdict(int, {lv: list(levels.values()).count(lv) for lv in set(levels.values())}).items()))}")


if __name__ == "__main__":
    try:
        main()
    except ApiError as e:
        raise SystemExit(f"ERROR: {e}")
