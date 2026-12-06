#!/usr/bin/env python3
# file name: migrate-format1.py
# version: 2026-12-06-v1 (JSON format 1 -> format 2, one-off)
# --------------------------------------------------------------
# Rewrite an old data/ tree (written by the pull scripts before JSON format 2) into format 2,
# offline: no server is needed. Use it where the old JSON is the authority and a fresh pull
# cannot replace it (e.g. a private repo whose files were edited by hand).
# * parts (data/parts/<level>/**/<Name[.REV]>.json): add "format": 2 and the fields format 2 has
#   (defaults as a fresh InvenTree 1.7 part: active, not locked, ...); category from the folder;
#   "validated_bom" -> "bom_validated"; drop image/thumbnail; the manufacturer data that format 1
#   repeated in each supplier entry (manufacturer_name, MPN, mp_description, mp_link) becomes a
#   "manufacturer_parts" list (one per manufacturer + MPN, in order of first use); supplier entries
#   get pack_quantity "1", active true and primary (true for the first supplier, as InvenTree sets
#   it); price breaks are sorted by quantity, as floats. "variant_of": "Name" -> {"name", "revision"}.
#   Files whose level changes (format 2: 1 + highest level of variant_of/revision_of/BOM sub-parts)
#   are moved, together with their .bom.json.
# * BOMs (<Name[.REV]>.bom.json): every format 2 BOM field, defaults where format 1 had none;
#   sub_part becomes {"name", "revision"}.
# * categories (data/parts/0/**/category.json): drop parent/default_location/image; add
#   structural false and parameter_templates [].
# * companies (data/companies/*.json): add is_internal, contacts, parameters; address phone/email;
#   drop address (the one-line text; a WARNING if it is not found in "addresses"), address_count,
#   image, parts_supplied, parts_manufactured. Addresses are sorted as the pull writes them.
# * company names in parts: format 1 sometimes named a supplier/manufacturer by its sanitized
#   file name (e.g. "Bourns_Inc" for "Bourns Inc."); those become the company's real name.
#   A company file whose name is not the sanitized company name is renamed to it (as the pull names it).
# * --company-spaces: '_' -> ' ' in company names (old pulls sanitized them, e.g. "Texas_Instruments");
#   the parts' supplier/manufacturer names follow; file names do not change (the pull writes '_' for ' ').
#   Only for names whose underscores really were spaces; a name with a dot ("Bourns Inc.") is not restored.
# * Leading/trailing spaces are stripped from every text value (InvenTree strips them on save).
# * WARNING when a part lists the same supplier SKU twice (InvenTree refuses the second supplier part).
# * data/parameters/templates.json and selection_lists.json are created empty when missing.
# * Files already in format 2 are left alone, so a second run changes nothing.
# * Key order and formatting are the pull scripts' (indent 4, UTF-8), so a push of the result
#   followed by a pull should give the same files back.
# * --dry-run lists what would change; nothing is written. WARNINGs need a look by hand.
# --------------------------------------------------------------
# Example usage:
# python3 ./api/migrate-format1.py --dry-run                   # this repo's data/
# python3 ./api/migrate-format1.py --data ../parts_epccs_priv/data --company-spaces
# --------------------------------------------------------------
import argparse
import json
import re
import sys
import types
from collections import defaultdict
from pathlib import Path

try:
    import requests  # noqa: F401
except ImportError:  # offline script: inv_common only uses requests for server calls
    sys.modules["requests"] = types.ModuleType("requests")

from inv_common import (  # noqa: E402
    ADDRESS_FIELDS, BOM_FIELDS, CATEGORY_FIELDS, COMPANY_FIELDS, DATA_DIR, MANUFACTURER_PART_FIELDS,
    PART_FIELDS, PART_FORMAT, PRICE_BREAK_FIELDS, SUPPLIER_PART_FIELDS, address_key, category_dir,
    sanitize_filename, sanitize_part_stem,
)

# format 2 values for fields format 1 did not have (a new InvenTree 1.7 part / BOM line / company)
PART_DEFAULTS = {
    "link": None, "active": True, "locked": False, "testable": False, "consumable": False,
    "maximum_stock": 0.0, "default_expiry": 0, "minimum_stock": 0.0,
}
BOM_DEFAULTS = {
    "reference": "", "note": "", "optional": False, "consumable": False, "allow_variants": False,
    "inherited": False, "setup_quantity": 0.0, "attrition": 0.0, "rounding_multiple": None, "validated": False,
}
COMPANY_DEFAULTS = {"is_internal": False}
ADDRESS_DEFAULTS = {"phone": "", "email": ""}
CATEGORY_DEFAULTS = {"structural": False}

warnings = []


def warn(msg):
    warnings.append(msg)
    print(f"WARNING: {msg}")


def load(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def dump(data) -> str:
    return json.dumps(data, indent=4, ensure_ascii=False) + "\n"


def strip_strings(x, label, path=""):
    """Strip leading/trailing whitespace from every string, as InvenTree does on save."""
    if isinstance(x, dict):
        return {k: strip_strings(v, label, f"{path}.{k}" if path else k) for k, v in x.items()}
    if isinstance(x, list):
        return [strip_strings(v, label, f"{path}[{i}]") for i, v in enumerate(x)]
    if isinstance(x, str) and x != x.strip():
        print(f"  {label}: {path} {x!r} -> {x.strip()!r} (InvenTree strips spaces)")
        return x.strip()
    return x


def flat(s) -> str:
    """Text for loose comparison: lower case, letters and digits only."""
    return re.sub(r"[^0-9a-z]", "", str(s or "").lower())


class Plan:
    """Collected file changes; applied at the end (or only listed with --dry-run)."""

    def __init__(self, root: Path):
        self.root = root
        self.writes = {}   # path -> text
        self.deletes = set()

    def write(self, path: Path, data):
        text = dump(data)
        old = path.read_text(encoding="utf-8") if path.exists() else None
        if old != text:
            self.writes[path] = text

    def move(self, old: Path, new: Path, data):
        if old != new:
            self.deletes.add(old)
            self.writes[new] = dump(data)
        else:
            self.write(new, data)

    def apply(self, dry_run: bool):
        for path in sorted(self.deletes):
            if path not in self.writes:
                print(f"{'would delete' if dry_run else 'deleted'} {path.relative_to(self.root).as_posix()}")
                if not dry_run:
                    path.unlink()
        for path, text in sorted(self.writes.items()):
            state = "changed" if path.exists() else "new"
            print(f"{'would write' if dry_run else 'wrote'} {state:7} {path.relative_to(self.root).as_posix()}")
            if not dry_run:
                path.parent.mkdir(parents=True, exist_ok=True)
                with open(path, "w", encoding="utf-8", newline="\n") as f:  # LF, as the pull writes on Linux
                    f.write(text)
        if not dry_run:  # remove directories the moves left empty
            for d in sorted((d for d in (self.root / "parts").rglob("*") if d.is_dir()),
                            key=lambda d: len(d.parts), reverse=True):
                if not any(d.iterdir()):
                    d.rmdir()
        return len(self.writes), len(self.deletes - set(self.writes))


# ----------------------------------------------------------------------
# companies
# ----------------------------------------------------------------------
def convert_company(old: dict, label: str) -> dict:
    if "contacts" in old and "is_internal" in old and "address" not in old:
        return old  # already format 2
    data = {k: old.get(k, COMPANY_DEFAULTS.get(k)) for k in COMPANY_FIELDS}
    addresses = [{k: a.get(k, ADDRESS_DEFAULTS.get(k)) for k in ADDRESS_FIELDS} for a in old.get("addresses") or []]
    data["addresses"] = sorted(addresses, key=lambda a: (not a.get("primary"), address_key(a)))
    data["contacts"] = old.get("contacts") or []
    data["parameters"] = old.get("parameters") or []
    text = old.get("address")
    if text:
        # the street (or, for an address without one, the city) must appear in the old text
        found = any(flat(a.get("line1") or a.get("postal_city")) and flat(a.get("line1") or a.get("postal_city")) in flat(text)
                    for a in addresses)
        if not found:
            warn(f"{label}: old one-line address {text!r} is not in its addresses "
                 f"({', '.join(a.get('line1') or '?' for a in addresses) or 'none'}); dropped")
    return strip_strings(data, label)


def company_names(companies: dict) -> dict:
    """name, file stem, sanitized name (lower case) -> real company name"""
    lookup = {}
    for path, data in companies.items():
        name = data["name"]
        for key in (path.stem, sanitize_filename(name), name):
            lookup.setdefault(key.lower(), name)
    for path, data in companies.items():  # the exact name always wins
        lookup[data["name"].lower()] = data["name"]
    return lookup


def real_company(name, lookup, label, role):
    if not name:
        return name
    real = lookup.get(name.lower())
    if real is None:
        warn(f"{label}: {role} {name!r} matches no company in data/companies")
        return name
    if real != name:
        print(f"  {label}: {role} {name!r} -> {real!r}")
    return real


# ----------------------------------------------------------------------
# categories
# ----------------------------------------------------------------------
def convert_categories(entries: list) -> list:
    out = []
    for c in entries:
        if "parameter_templates" in c and "parent" not in c:
            out.append(c)
            continue
        entry = {k: c.get(k, CATEGORY_DEFAULTS.get(k)) for k in CATEGORY_FIELDS}
        entry["pathstring"] = c["pathstring"]
        entry["parameter_templates"] = c.get("parameter_templates") or []
        out.append(entry)
    return sorted(out, key=lambda c: c["pathstring"].lower())


# ----------------------------------------------------------------------
# parts
# ----------------------------------------------------------------------
def part_ref(value, label, field):
    """format 1 variant_of / sub_part -> {"name", "revision"}"""
    if value is None or value == "":
        return None
    if isinstance(value, dict):
        return {"name": value.get("name"), "revision": value.get("revision") or ""}
    if isinstance(value, str):
        return {"name": value, "revision": ""}
    warn(f"{label}: cannot read {field} {value!r}")
    return None


def price_breaks(items, label):
    out = []
    for pb in items or []:
        entry = {k: pb.get(k) for k in PRICE_BREAK_FIELDS}
        for k in ("quantity", "price"):
            if entry[k] is not None:
                entry[k] = float(entry[k])
        out.append(entry)
    out.sort(key=lambda b: b["quantity"] if b["quantity"] is not None else 0.0)
    qty = [b["quantity"] for b in out]
    if len(qty) != len(set(qty)):
        warn(f"{label}: duplicate price break quantities {qty} (InvenTree allows one per quantity)")
    return out


def convert_part(old: dict, category: str, lookup: dict, label: str) -> dict:
    if old.get("format") == PART_FORMAT:
        return old
    data = {"format": PART_FORMAT}
    for k in PART_FIELDS:
        data[k] = old[k] if k in old else PART_DEFAULTS.get(k)
    data["IPN"] = old.get("IPN") or ""
    data["revision"] = old.get("revision") or ""
    data["category"] = category
    data["variant_of"] = part_ref(old.get("variant_of"), label, "variant_of")
    data["revision_of"] = part_ref(old.get("revision_of"), label, "revision_of")
    data["bom_validated"] = bool(old.get("bom_validated", old.get("validated_bom", False)))

    suppliers = old.get("suppliers") or []
    # a supplier entry without manufacturer_name, but whose MPN another entry of this part names
    # with its manufacturer, belongs to that manufacturer part
    mfr_of_mpn = {s["MPN"]: s["manufacturer_name"] for s in suppliers if s.get("MPN") and s.get("manufacturer_name")}
    mps = {}
    out_suppliers = []
    for i, s in enumerate(suppliers):
        what = f"{label} supplier {s.get('supplier_name')} {s.get('SKU')}"
        mname, mpn = s.get("manufacturer_name"), s.get("MPN")
        if mpn and not mname:
            if mpn in mfr_of_mpn:
                mname = mfr_of_mpn[mpn]
                print(f"  {what}: no manufacturer_name; MPN {mpn} is {mname}'s in this part, linked to it")
            else:
                warn(f"{what}: MPN {mpn!r} without a manufacturer; not linked to a manufacturer part")
        mname = real_company(mname, lookup, label, "manufacturer")
        if mname and mpn:
            spec = {"description": s.get("mp_description"), "link": s.get("mp_link")}
            if (mname, mpn) not in mps:
                mps[(mname, mpn)] = {"manufacturer_name": mname, "MPN": mpn, **spec, "parameters": []}
            else:
                have = mps[(mname, mpn)]
                for k, v in spec.items():
                    if v and not have[k]:
                        have[k] = v
                    elif v and have[k] != v:
                        warn(f"{what}: manufacturer part {mname} {mpn} {k} {v!r} differs from {have[k]!r}; kept the first")
        entry = {"supplier_name": real_company(s.get("supplier_name"), lookup, label, "supplier")}
        for k in SUPPLIER_PART_FIELDS:
            entry[k] = s.get(k)
        entry["pack_quantity"] = s.get("pack_quantity") or "1"
        entry["active"] = s.get("active", True)
        entry["primary"] = s.get("primary", i == 0)
        entry["manufacturer_name"] = mname if (mname and mpn) else ""
        entry["MPN"] = mpn if (mname and mpn) else ""
        entry["price_breaks"] = price_breaks(s.get("price_breaks"), what)
        out_suppliers.append(entry)
    seen = {}
    for s in out_suppliers:  # InvenTree: one supplier part per (part, supplier, SKU)
        key = (s["supplier_name"], s["SKU"])
        if key in seen:
            warn(f"{label}: supplier {key[0]} SKU {key[1]!r} twice ({seen[key]!r} and {s.get('description')!r}); "
                 f"the push will refuse the second; fix the SKU or merge the price breaks")
        seen[key] = s.get("description")
    old_mps = old.get("manufacturer_parts")
    data["manufacturer_parts"] = old_mps if old_mps is not None else [
        {"manufacturer_name": m["manufacturer_name"], **{k: m[k] for k in MANUFACTURER_PART_FIELDS},
         "parameters": m["parameters"]} for m in mps.values()]
    data["suppliers"] = out_suppliers
    data["parameters"] = old.get("parameters") or []
    data["test_templates"] = old.get("test_templates") or []
    return strip_strings(data, label)


def convert_bom(old: list, label: str) -> list:
    out = []
    for line in old:
        entry = {"sub_part": part_ref(line.get("sub_part"), label, "sub_part")}
        for k in BOM_FIELDS:
            entry[k] = line[k] if k in line else BOM_DEFAULTS.get(k)
        if "quantity" not in line:
            warn(f"{label}: BOM line for {entry['sub_part']} has no quantity")
        out.append(entry)
    return out


def compute_levels(deps: dict) -> dict:
    levels = {}

    def visit(key, chain):
        if key in levels:
            return levels[key]
        if key in chain:
            warn(f"dependency loop: {' -> '.join(n for n, _ in chain)} -> {key[0]}")
            return 1
        lv = 1 + max((visit(d, chain + [key]) for d in deps.get(key, ()) if d in deps), default=0)
        levels[key] = lv
        return lv

    for key in deps:
        visit(key, [])
    return levels


def main():
    parser = argparse.ArgumentParser(description="Rewrite a format 1 data/ tree into JSON format 2 (offline)")
    parser.add_argument("--data", type=Path, default=DATA_DIR, help=f"data directory (default {DATA_DIR})")
    parser.add_argument("--dry-run", action="store_true", help="List what would change; write nothing")
    parser.add_argument("--company-spaces", action="store_true",
                        help="Turn '_' into spaces in company names (old pulls wrote 'Texas_Instruments' for "
                             "'Texas Instruments'); part references follow, file names stay the same")
    args = parser.parse_args()
    root = args.data.resolve()
    parts_dir, company_dir = root / "parts", root / "companies"
    if not parts_dir.is_dir() and not company_dir.is_dir():
        raise SystemExit(f"ERROR: {root} has no parts/ or companies/")
    print(f"Data: {root}" + ("   (dry run)" if args.dry_run else ""))
    plan = Plan(root)

    # companies first: parts need their real names
    companies = {p: load(p) for p in sorted(company_dir.glob("*.json"))} if company_dir.is_dir() else {}
    converted = {}
    for path, old in companies.items():
        data = convert_company(old, path.stem)
        if args.company_spaces and "_" in data["name"]:
            name = re.sub(r"\s+", " ", data["name"].replace("_", " ")).strip()
            print(f"  {path.name}: company name {data['name']!r} -> {name!r}")
            data = {**data, "name": name}
        converted[path] = data
    lookup = company_names(converted)  # by the old file names too
    for path, data in converted.items():  # file name as the pull writes it (from the real name)
        new_path = path.with_name(f"{sanitize_filename(data['name'])}.json")
        if new_path != path:
            if new_path in converted or new_path in plan.writes:
                warn(f"{path.name}: would be renamed to {new_path.name}, which exists; left as is")
                new_path = path
            else:
                print(f"  {data['name']}: file name {path.name} -> {new_path.name}")
        plan.move(path, new_path, data)

    # categories: sanitized directory -> real pathstring
    cat_path = {}
    for path in sorted((parts_dir / "0").rglob("category.json")) if (parts_dir / "0").is_dir() else []:
        entries = convert_categories(load(path))
        plan.write(path, entries)
        for c in entries:
            cat_path[category_dir(c["pathstring"]).as_posix().lower()] = c["pathstring"]

    # parts and BOMs
    parts = {}  # (name, revision) -> dict(path, data, bom_path, bom, folder)
    for path in sorted(parts_dir.rglob("*.json")) if parts_dir.is_dir() else []:
        rel = path.relative_to(parts_dir)
        if rel.parts[0] == "0" or path.name.endswith(".bom.json"):
            continue
        folder = Path(*rel.parts[1:-1])
        category = cat_path.get(folder.as_posix().lower())
        if category is None:
            category = folder.as_posix()
            warn(f"{rel.as_posix()}: folder {category} is in no category.json; category set to {category!r}")
        old = load(path)
        label = f"{old.get('name')}" + (f" rev {old['revision']}" if old.get("revision") else "")
        data = convert_part(old, category, lookup, label)
        key = (data["name"], data["revision"])
        if key in parts:
            warn(f"{rel.as_posix()}: part {label} also in {parts[key]['path'].relative_to(parts_dir).as_posix()}")
            continue
        bom_path = path.with_name(path.name[:-len(".json")] + ".bom.json")
        bom = convert_bom(load(bom_path), label) if bom_path.exists() else None
        parts[key] = {"path": path, "data": data, "bom_path": bom_path, "bom": bom, "folder": folder}
    for bom_path in sorted(parts_dir.rglob("*.bom.json")) if parts_dir.is_dir() else []:
        if not any(p["bom_path"] == bom_path for p in parts.values()):
            warn(f"{bom_path.relative_to(parts_dir).as_posix()}: BOM file without its part file")

    # levels (format 2): 1 + highest level of what a part depends on
    deps = defaultdict(set)
    for key, p in parts.items():
        deps[key]
        for field in ("variant_of", "revision_of"):
            ref = p["data"].get(field)
            if ref:
                deps[key].add((ref["name"], ref["revision"]))
        for line in p["bom"] or []:
            if line["sub_part"]:
                deps[key].add((line["sub_part"]["name"], line["sub_part"]["revision"]))
    for key, ds in deps.items():
        for d in ds:
            if d not in parts:
                warn(f"part {key[0]} rev {key[1]!r} depends on {d[0]} rev {d[1]!r}, which is not in data/parts")
    levels = compute_levels(deps)

    for key, p in parts.items():
        stem = sanitize_part_stem(*key)
        new_path = parts_dir / str(levels[key]) / p["folder"] / f"{stem}.json"
        if new_path != p["path"] and p["path"].stem != stem:
            print(f"  {key[0]}: file name {p['path'].name} -> {stem}.json")
        plan.move(p["path"], new_path, p["data"])
        if p["bom"] is not None:
            plan.move(p["bom_path"], new_path.with_name(f"{stem}.bom.json"), p["bom"])

    for name in ("templates.json", "selection_lists.json"):
        path = root / "parameters" / name
        if not path.exists():
            plan.write(path, [])

    written, deleted = plan.apply(args.dry_run)
    print(f"SUMMARY: {len(companies)} companies, {len(parts)} parts; {written} files "
          f"{'would be ' if args.dry_run else ''}written, {deleted} {'would be ' if args.dry_run else ''}deleted; "
          f"{len(warnings)} warnings" + ("   (dry run, nothing written)" if args.dry_run else ""))


if __name__ == "__main__":
    main()
