#!/usr/bin/env python3
# file name: json_to_inv-parts.py
# version: 2026-12-01-v2 (JSON format 2)
# --------------------------------------------------------------
# Push parts + categories + manufacturer/supplier parts + price breaks + BOMs
# from data/parts/ (format 2, written by inv-parts_to_json.py) to InvenTree.
#
# * Names come from the JSON (part name/revision, category path, company names), never from file names.
# * Parts are matched on (name, revision); companies on exact name with a sanitized fallback.
# * Order: categories (top-down), then parts level by level (1, 2, 3 ...), then BOMs level by level,
#   then BOM validation and locking. variant_of / revision_of / BOM sub-parts must already exist on
#   the server or be pushed in the same run (lower level).
# * Default: create what is missing; existing parts are left alone (with their suppliers and BOM).
#   --update: also bring existing parts, categories, manufacturer/supplier parts, price breaks and
#   BOM lines in line with the JSON. Server items not in the JSON are reported, never deleted.
# * Companies are NOT created here: push them first with json2inv-companies.py.
# * --dry-run shows what would happen without writing to the server.
#
# example usage:
# python3 ./api/json_to_inv-parts.py --dry-run                     # everything, show only
# python3 ./api/json_to_inv-parts.py                               # create all missing
# python3 ./api/json_to_inv-parts.py --update --dry-run            # what would change
# python3 ./api/json_to_inv-parts.py "1/Furniture/*_Top"           # paths under data/parts
# python3 ./api/json_to_inv-parts.py "*/Furniture/**/*"            # one category tree, all levels
# --------------------------------------------------------------
import argparse
import glob
import itertools
import json
import time
from collections import defaultdict
from pathlib import Path

from inv_common import (
    BOM_API, BOM_FIELDS, CATEGORY_API, CATEGORY_FIELDS, COMPANY_API, MANUFACTURER_PART_API,
    MANUFACTURER_PART_FIELDS, PART_API, PART_FIELDS, PART_FORMAT, PARTS_DIR, PRICE_BREAK_API,
    SUPPLIER_PART_API, SUPPLIER_PART_FIELDS,
    ApiError, CompanyIndex, InvenTreeAPI, debug, norm, part_key, part_label, set_verbose,
)


def same(a, b) -> bool:
    """Compare JSON and server values: None == '', 1 == 1.0 == '1.00000'."""
    a, b = norm(a), norm(b)
    if a == b:
        return True
    try:
        return float(a) == float(b)
    except (TypeError, ValueError):
        return False


def diff(payload: dict, server: dict) -> dict:
    return {k: v for k, v in payload.items() if not same(v, server.get(k))}


def group(items, key):
    out = defaultdict(list)
    for it in items:
        out[it[key]].append(it)
    return out


class Pusher:
    def __init__(self, api, dry_run, update):
        self.api, self.dry_run, self.update = api, dry_run, update
        self.fake_pk = itertools.count(-1, -1)  # placeholder pks for dry-run creations
        self.counts = defaultdict(int)
        self.errors = []

    # -- helpers --------------------------------------------------------
    def say(self, verb, text):
        print(f"{'would ' + verb if self.dry_run else verb} {text}")

    def error(self, text):
        self.errors.append(text)
        print(f"ERROR: {text}")

    def create(self, endpoint, payload) -> dict:
        if self.dry_run:
            return {**payload, "pk": next(self.fake_pk)}
        return self.api.post(endpoint, payload)

    def patch(self, endpoint, pk, payload):
        if not self.dry_run:
            self.api.patch(f"{endpoint}{pk}/", payload)

    # -- load -----------------------------------------------------------
    def load_server(self):
        api = self.api
        # Index categories by the path built from name + parent chain, not the server's pathstring:
        # InvenTree 1.7 rebuilds trees in the background worker, so pathstring can lag behind.
        cats = {c["pk"]: c for c in api.get_all(CATEGORY_API)}

        def path(c):
            return (path(cats[c["parent"]]) + "/" if c.get("parent") in cats else "") + c["name"]
        self.categories = {path(c): c for c in cats.values()}
        self.parts = {}
        for p in api.get_all(PART_API):
            k = part_key(p["name"], p.get("revision"))
            if k in self.parts:
                print(f"WARNING: server has two parts {part_label(*k)} (pk {self.parts[k]['pk']}, {p['pk']}); using the first")
                continue
            self.parts[k] = p
        self.companies = CompanyIndex(api.get_all(COMPANY_API))
        self.mp_by_part = group(api.get_all(MANUFACTURER_PART_API), "part")
        self.sp_by_part = group(api.get_all(SUPPLIER_PART_API), "part")
        self.pb_by_sp = group(api.get_all(PRICE_BREAK_API), "part")
        self.bom_by_part = group(api.get_all(BOM_API), "part")
        print(f"Server has {len(self.parts)} parts, {len(self.categories)} categories")

    # -- categories -----------------------------------------------------
    def push_categories(self, needed: set, defs: dict):
        """Create/update every needed category path (and its parents), top-down."""
        paths = set()
        for path in needed:
            segs = path.split("/")
            paths.update("/".join(segs[:i]) for i in range(1, len(segs) + 1))
        for path in sorted(paths, key=lambda p: (p.count("/"), p.lower())):
            d = defs.get(path, {})
            fields = {k: d[k] for k in CATEGORY_FIELDS if k in d and k != "name"}
            existing = self.categories.get(path)
            try:
                if existing is None:
                    parent = self.categories.get(path.rsplit("/", 1)[0]) if "/" in path else None
                    payload = {"name": path.rsplit("/", 1)[-1], "parent": parent["pk"] if parent else None, **fields}
                    self.say("create", f"category '{path}'")
                    created = self.create(CATEGORY_API, payload)
                    self.categories[path] = created
                    self.counts["categories created"] += 1
                    if not self.dry_run:
                        self.wait_for_pathstring(created["pk"], path)
                elif self.update:
                    changes = diff(fields, existing)
                    if changes:
                        self.say("update", f"category '{path}': {sorted(changes)}")
                        self.patch(CATEGORY_API, existing["pk"], changes)
                        self.counts["categories updated"] += 1
            except ApiError as e:
                self.error(f"category '{path}': {e}")

    def wait_for_pathstring(self, pk, path, timeout=30.0):
        """The server rebuilds category trees in its background worker; creating children before
        that has happened gives them a wrong pathstring. Wait until this category's is right."""
        deadline = time.monotonic() + timeout
        while True:
            if self.api.get(f"{CATEGORY_API}{pk}/").get("pathstring") == path:
                return
            if time.monotonic() > deadline:
                print(f"WARNING: server pathstring of category '{path}' is still wrong after {timeout:.0f}s "
                      f"(fix later on the server with: invoke rebuild-models)")
                return
            time.sleep(0.5)

    # -- parts ----------------------------------------------------------
    def resolve(self, ref, what, label):
        if not ref:
            return None
        p = self.parts.get(part_key(ref["name"], ref.get("revision")))
        if p is None:
            raise LookupError(f"{label}: {what} {part_label(ref['name'], ref.get('revision'))} not found on the server")
        return p["pk"]

    def push_part(self, data, rel) -> str:
        """Create or update one part (without BOM). Returns 'created'/'updated'/'unchanged'/'skipped'."""
        key = part_key(data["name"], data.get("revision"))
        label = part_label(*key)
        payload = {k: data[k] for k in PART_FIELDS if k in data and k != "locked"}
        payload["category"] = self.categories[data["category"]]["pk"]
        payload["variant_of"] = self.resolve(data.get("variant_of"), "variant_of", label)
        payload["revision_of"] = self.resolve(data.get("revision_of"), "revision_of", label)
        existing = self.parts.get(key)
        if existing is None:
            self.say("create", f"part {label} ({rel})")
            self.parts[key] = self.create(PART_API, payload)
            self.push_suppliers(data, self.parts[key]["pk"], label)
            return "created"
        if not self.update:
            return "skipped"
        changed = False
        changes = diff(payload, existing)
        if changes:
            self.say("update", f"part {label}: {sorted(changes)}")
            self.with_unlocked(existing, lambda: self.patch(PART_API, existing["pk"], changes))
            changed = True
        changed |= self.push_suppliers(data, existing["pk"], label)
        return "updated" if changed else "unchanged"

    def with_unlocked(self, server_part, action):
        """Locked parts cannot be edited; unlock around the change and lock again."""
        locked = server_part.get("locked") and not self.dry_run
        if locked:
            self.api.patch(f"{PART_API}{server_part['pk']}/", {"locked": False})
        try:
            action()
        finally:
            if locked:
                self.api.patch(f"{PART_API}{server_part['pk']}/", {"locked": True})

    def company_pk(self, name, label, role):
        c = self.companies.find(name) if name else None
        if c is None:
            self.error(f"{label}: {role} '{name}' not found on the server (push companies first)")
            return None
        return c["pk"]

    def push_suppliers(self, data, part_pk, label) -> bool:
        changed = False
        # manufacturer parts: listed ones plus any referenced only by a supplier entry
        mp_specs = {(m["manufacturer_name"], m["MPN"]): m for m in data.get("manufacturer_parts", [])}
        for s in data.get("suppliers", []):
            if s.get("manufacturer_name") and s.get("MPN"):
                mp_specs.setdefault((s["manufacturer_name"], s["MPN"]),
                                    {"manufacturer_name": s["manufacturer_name"], "MPN": s["MPN"]})
        server_mps = list(self.mp_by_part.get(part_pk, []))
        mp_pk = {}
        for (mname, mpn), spec in mp_specs.items():
            mfr = self.company_pk(mname, label, "manufacturer")
            if mfr is None:
                continue
            payload = {k: spec[k] for k in MANUFACTURER_PART_FIELDS if k in spec}
            match = next((m for m in server_mps if m["manufacturer"] == mfr and m["MPN"] == mpn), None)
            if match is None:
                self.say("add", f"  manufacturer part {mname} {mpn}")
                match = self.create(MANUFACTURER_PART_API, {**payload, "part": part_pk, "manufacturer": mfr})
                changed = True
            elif self.update and diff(payload, match):
                self.say("update", f"  manufacturer part {mname} {mpn}: {sorted(diff(payload, match))}")
                self.patch(MANUFACTURER_PART_API, match["pk"], diff(payload, match))
                changed = True
            mp_pk[(mname, mpn)] = match["pk"]

        server_sps = list(self.sp_by_part.get(part_pk, []))
        for s in data.get("suppliers", []):
            sup = self.company_pk(s.get("supplier_name"), label, "supplier")
            if sup is None:
                continue
            payload = {k: s[k] for k in SUPPLIER_PART_FIELDS if k in s}
            payload["manufacturer_part"] = mp_pk.get((s.get("manufacturer_name"), s.get("MPN")))
            what = f"supplier part {s['supplier_name']} {s.get('SKU') or '(no SKU)'}"
            match = next((sp for sp in server_sps if sp["supplier"] == sup and norm(sp["SKU"]) == norm(s.get("SKU"))), None)
            if match is None:
                self.say("add", f"  {what} ({len(s.get('price_breaks', []))} price breaks)")
                match = self.create(SUPPLIER_PART_API, {**payload, "part": part_pk, "supplier": sup})
                changed = True
            else:
                server_sps.remove(match)
                if self.update and diff(payload, match):
                    self.say("update", f"  {what}: {sorted(diff(payload, match))}")
                    self.patch(SUPPLIER_PART_API, match["pk"], diff(payload, match))
                    changed = True
            changed |= self.push_price_breaks(match["pk"], s.get("price_breaks", []), what)
        if self.update:
            for extra in server_sps:
                print(f"  note: server supplier part {extra.get('SKU')} of {label} is not in the JSON (left as is)")
        return changed

    def push_price_breaks(self, sp_pk, price_breaks, what) -> bool:
        changed = False
        server = list(self.pb_by_sp.get(sp_pk, []))
        for pb in price_breaks:
            match = next((s for s in server if same(s["quantity"], pb["quantity"])), None)
            payload = {"quantity": pb["quantity"], "price": pb["price"], "price_currency": pb.get("price_currency") or "USD"}
            if match is None:
                debug(f"add price break {payload} to {what}")
                if not self.dry_run:
                    self.api.post(PRICE_BREAK_API, {**payload, "part": sp_pk})
                changed = True
                continue
            server.remove(match)
            if self.update and diff(payload, match):
                self.say("update", f"  price break qty {pb['quantity']} of {what}: {sorted(diff(payload, match))}")
                self.patch(PRICE_BREAK_API, match["pk"], diff(payload, match))
                changed = True
        if self.update:
            for extra in server:
                print(f"  note: server price break qty {extra['quantity']} of {what} is not in the JSON (left as is)")
        return changed

    # -- BOM ------------------------------------------------------------
    def push_bom(self, data, bom, label) -> bool:
        """Add/update BOM lines, validate the whole BOM if the JSON says so, then set each line's
        validated flag through bom/{id}/validate/ (the 'validated' value sent with a create/PATCH
        is not kept, and validating the whole BOM marks every line)."""
        part = self.parts[part_key(data["name"], data.get("revision"))]
        need_validate = bool(data.get("bom_validated")) and not (
            part["pk"] > 0 and self.api.get(f"{PART_API}{part['pk']}/bom-validate/").get("bom_validated"))
        server = list(self.bom_by_part.get(part["pk"], []))
        actions, wanted = [], []  # wanted: (sub_pk, reference, validated, label, matched server line)
        for line in bom:
            sub_pk = self.resolve(line["sub_part"], "BOM sub-part", label)
            payload = {k: line[k] for k in BOM_FIELDS if k in line and k != "validated"}
            sub = part_label(line["sub_part"]["name"], line["sub_part"].get("revision"))
            match = next((b for b in server if b["sub_part"] == sub_pk
                          and norm(b.get("reference")) == norm(line.get("reference"))), None)
            if match is None:
                match = next((b for b in server if b["sub_part"] == sub_pk), None)
            wanted.append((sub_pk, norm(line.get("reference")), bool(line.get("validated")), sub, match))
            if match is None:
                actions.append(("add", f"BOM line {line.get('quantity')} x {sub}",
                                lambda p={**payload, "part": part["pk"], "sub_part": sub_pk}: self.api.post(BOM_API, p)))
                continue
            server.remove(match)
            changes = diff(payload, match)
            if changes:
                actions.append(("update", f"BOM line {sub}: {sorted(changes)}",
                                lambda pk=match["pk"], c=changes: self.api.patch(f"{BOM_API}{pk}/", c)))
        for extra in server:
            print(f"  note: server BOM line (sub-part pk {extra['sub_part']}) of {label} is not in the JSON (left as is)")
        for verb, text, _ in actions:
            self.say(verb, f"  {text}")
        if need_validate:
            self.say("validate", f"BOM of {label}")

        def apply():
            for _, _, fn in actions:
                fn()
            if need_validate:
                self.api.patch(f"{PART_API}{part['pk']}/bom-validate/", {"valid": True})
            # validation flags, against the server's lines as they are now
            current = [b for b in self.api.get_all(BOM_API, {"part": part["pk"]}) if b["part"] == part["pk"]]
            for sub_pk, ref, valid, sub, _ in wanted:
                line = next((b for b in current if b["sub_part"] == sub_pk and norm(b.get("reference")) == ref), None) \
                    or next((b for b in current if b["sub_part"] == sub_pk), None)
                if line and bool(line.get("validated")) != valid:
                    debug(f"{'validate' if valid else 'unvalidate'} BOM line {sub} of {label}")
                    self.api.patch(f"{BOM_API}{line['pk']}/validate/", {"valid": valid})

        if self.dry_run:
            flips = [w for w in wanted if (bool(w[4].get("validated")) if w[4] else False) != w[2]]
            if flips:
                self.say("set", f"  validated flag on {len(flips)} BOM line(s) of {label}")
            return bool(actions or flips or need_validate)
        in_step = sum(1 for w in wanted if w[4] and bool(w[4].get("validated")) == w[2])
        if not actions and not need_validate and in_step == len(wanted):
            return False
        self.with_unlocked(part, apply)
        return True

    def lock(self, data, label) -> bool:
        part = self.parts[part_key(data["name"], data.get("revision"))]
        if not data.get("locked") or part.get("locked"):
            return False
        self.say("lock", f"part {label}")
        self.patch(PART_API, part["pk"], {"locked": True})
        part["locked"] = True
        return True


def load_files(patterns):
    files = set()
    for pat in patterns or ["**/*"]:
        for g in (pat, pat + ".json"):
            files.update(glob.glob(str(PARTS_DIR / g), recursive=True))
    out = []
    for f in sorted(files):
        if not f.endswith(".json") or f.endswith(".bom.json") or f.endswith("category.json"):
            continue
        path = Path(f).resolve()
        rel = path.relative_to(PARTS_DIR)
        if not rel.parts[0].isdigit() or rel.parts[0] == "0":
            continue
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or data.get("format") != PART_FORMAT:
            raise SystemExit(f"{rel.as_posix()} is not JSON format {PART_FORMAT}; re-pull with inv-parts_to_json.py first")
        bom_path = path.with_name(path.name[:-5] + ".bom.json")
        bom = json.loads(bom_path.read_text(encoding="utf-8")) if bom_path.exists() else None
        out.append((int(rel.parts[0]), rel.as_posix(), data, bom))
    out.sort(key=lambda t: (t[0], t[1].lower()))
    return out


def load_category_defs():
    defs = {}
    for f in (PARTS_DIR / "0").rglob("category.json"):
        for c in json.loads(f.read_text(encoding="utf-8")):
            defs[c["pathstring"]] = c
    return defs


def main():
    parser = argparse.ArgumentParser(description="Push data/parts/ (format 2) to InvenTree")
    parser.add_argument("patterns", nargs="*",
                        help="Glob patterns relative to data/parts (e.g. '1/Furniture/*_Top', '*/Furniture/**/*'). "
                             "Default: everything")
    parser.add_argument("--update", action="store_true",
                        help="Also update existing parts (fields, suppliers, price breaks, BOM) to match the JSON")
    parser.add_argument("--dry-run", action="store_true", help="Show what would be done; change nothing")
    parser.add_argument("-v", "--verbose", action="store_true", help="Print every API request")
    args = parser.parse_args()
    set_verbose(args.verbose)

    files = load_files(args.patterns)
    if not files:
        print("No matching part files under data/parts")
        return
    api = InvenTreeAPI()
    print(f"Server: {api.base}   {len(files)} part files" + ("   (dry run)" if args.dry_run else "")
          + ("   (--update)" if args.update else ""))
    push = Pusher(api, args.dry_run, args.update)
    push.load_server()

    # 1. categories: those the parts need; on a full push also every category in category.json
    defs = load_category_defs()
    needed = {d["category"] for _, _, d, _ in files}
    if not args.patterns:
        needed |= set(defs)
    push.push_categories(needed, defs)

    # 2. parts, level by level
    status = {}
    for level, rel, data, _ in files:
        label = part_label(data["name"], data.get("revision"))
        try:
            status[rel] = push.push_part(data, rel)
        except (ApiError, LookupError) as e:
            status[rel] = "failed"
            push.error(f"{rel}: {e}")

    # 3. BOMs (after all parts exist) and BOM validation, level by level;
    # 4. locking last: a locked variant also blocks changes to its template's (inherited) BOM
    for step in ("bom", "lock"):
        for level, rel, data, bom in files:
            if status[rel] not in ("created", "updated", "unchanged"):
                continue
            label = part_label(data["name"], data.get("revision"))
            try:
                if step == "bom":
                    touched = push.push_bom(data, bom, label) if bom else False
                else:
                    touched = push.lock(data, label)
                if touched and status[rel] == "unchanged":
                    status[rel] = "updated"
            except (ApiError, LookupError) as e:
                status[rel] = "failed"
                push.error(f"{rel} ({step}): {e}")

    counts = defaultdict(int)
    for s in status.values():
        counts[s] += 1
    print("SUMMARY: parts " + ", ".join(f"{counts[k]} {k}" for k in ("created", "updated", "unchanged", "skipped", "failed")
                                       if counts[k] or k in ("created", "failed"))
          + "".join(f"; {v} {k}" for k, v in push.counts.items())
          + (f"; {len(push.errors)} errors" if push.errors else "")
          + ("   (existing parts not checked; use --update)" if counts["skipped"] else "")
          + ("   (dry run, nothing changed)" if args.dry_run else ""))


if __name__ == "__main__":
    try:
        main()
    except ApiError as e:
        raise SystemExit(f"ERROR: {e}")
