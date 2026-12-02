#!/usr/bin/env python3
# file name: json_to_inv-parts.py
# version: 2026-12-02-v2 (JSON format 2)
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
# * Parameters of parts / manufacturer parts, test templates and category default parameters are
#   pushed with them (matched by template / test name). Parameter templates and selection lists are
#   created from data/parameters/ when needed (a full push creates all of them). A part JSON without a
#   "parameters" / "test_templates" key (older file) leaves those alone.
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
import itertools
import time
from collections import defaultdict

from inv_common import (
    BOM_API, BOM_FIELDS, CATEGORY_API, CATEGORY_FIELDS, CATEGORY_PARAMETER_API, COMPANY_API,
    MANUFACTURER_PART_API, MANUFACTURER_PART_FIELDS, MODEL_MANUFACTURER_PART, MODEL_PART, PART_API, PART_FIELDS,
    PRICE_BREAK_API, SUPPLIER_PART_API, SUPPLIER_PART_FIELDS, TEST_TEMPLATE_API, TEST_TEMPLATE_FIELDS,
    ApiError, CompanyIndex, InvenTreeAPI, ParameterSync, category_paths, debug, load_category_defs,
    load_part_files, norm, part_key, part_label, set_verbose,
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
        self.categories = category_paths(api.get_all(CATEGORY_API))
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
        self.params = ParameterSync(api, self.dry_run, self.update)
        self.tests_by_part = group(api.get_all(TEST_TEMPLATE_API), "part")
        self.cat_params = group(api.get_all(CATEGORY_PARAMETER_API), "category")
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
                    self.push_category_parameters(d.get("parameter_templates"), created["pk"], path)
                elif self.update:
                    changes = diff(fields, existing)
                    if changes:
                        self.say("update", f"category '{path}': {sorted(changes)}")
                        self.patch(CATEGORY_API, existing["pk"], changes)
                        self.counts["categories updated"] += 1
                    self.push_category_parameters(d.get("parameter_templates"), existing["pk"], path)
            except (ApiError, LookupError) as e:
                self.error(f"category '{path}': {e}")

    def push_category_parameters(self, items, cat_pk, path):
        """Default parameter templates of a category (matched by template). None = not in the JSON."""
        if items is None:
            return
        server = list(self.cat_params.get(cat_pk, []))
        for item in items:
            tpk = self.params.template_pk(item["template"])
            match = next((c for c in server if c["template"] == tpk), None)
            if match is None:
                self.say("add", f"  default parameter {item['template']} to category '{path}'")
                self.counts["category parameters added"] += 1
                if not self.dry_run:
                    self.api.post(CATEGORY_PARAMETER_API, {"category": cat_pk, "template": tpk,
                                                           "default_value": item.get("default_value") or ""})
                continue
            server.remove(match)
            if self.update and not same(item.get("default_value"), match.get("default_value")):
                self.say("update", f"  default parameter {item['template']} of category '{path}'")
                self.counts["category parameters updated"] += 1
                self.patch(CATEGORY_PARAMETER_API, match["pk"], {"default_value": item.get("default_value") or ""})
        if self.update:
            for extra in server:
                print(f"  note: server default parameter (template pk {extra['template']}) of category '{path}' "
                      f"is not in the JSON (left as is)")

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
            self.push_extras(data, self.parts[key], label)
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
        changed |= self.push_extras(data, existing, label)
        return "updated" if changed else "unchanged"

    def plan_tests(self, data, part_pk, label) -> list:
        """(description, action) pairs for the part's own test templates, matched by test name."""
        if "test_templates" not in data:
            return []
        server = list(self.tests_by_part.get(part_pk, []))
        actions = []
        for t in data["test_templates"]:
            payload = {k: t[k] for k in TEST_TEMPLATE_FIELDS if k in t}
            name = t["test_name"].strip().lower()
            match = next((s for s in server if s["test_name"].strip().lower() == name), None)
            if match is None:
                actions.append((f"add test template '{t['test_name']}'",
                                lambda p={**payload, "part": part_pk}: self.api.post(TEST_TEMPLATE_API, p)))
                continue
            server.remove(match)
            changes = diff(payload, match) if self.update else {}
            if changes:
                actions.append((f"update test template '{t['test_name']}': {sorted(changes)}",
                                lambda pk=match["pk"], c=changes: self.api.patch(f"{TEST_TEMPLATE_API}{pk}/", c)))
        if self.update:
            for extra in server:
                print(f"  note: server test template '{extra['test_name']}' of {label} is not in the JSON (left as is)")
        return actions

    def push_extras(self, data, part, label) -> bool:
        """Parameters and test templates of a part (a locked part is unlocked around the change)."""
        p_actions = self.params.plan(MODEL_PART, part["pk"], data.get("parameters"), label)
        t_actions = self.plan_tests(data, part["pk"], label)
        if not (p_actions or t_actions):
            return False
        for text, _ in t_actions:
            print(f"  {'would ' if self.dry_run else ''}{text}")
            self.counts["test templates set"] += 1

        def apply():
            self.params.run(p_actions, label)
            if not self.dry_run:
                for _, fn in t_actions:
                    fn()
        self.with_unlocked(part, apply)
        return True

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
            mp_label = f"manufacturer part {mname} {mpn}"
            changed |= self.params.run(
                self.params.plan(MODEL_MANUFACTURER_PART, match["pk"], spec.get("parameters"), mp_label), mp_label)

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
        """Add/update BOM lines, validate the whole BOM if the JSON says so (and wait for the background
        worker to finish that), then set each line's validated flag through bom/{id}/validate/ (the
        'validated' value sent with a create/PATCH is not kept, and validating the whole BOM marks every line)."""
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
                self.wait_for_bom_validated(part["pk"], label)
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

    def wait_for_bom_validated(self, pk, label, timeout=30.0):
        """InvenTree 1.7 validates a whole BOM in its background worker, which marks every line
        validated; per-line flags set before that has run are overwritten. Wait for it."""
        deadline = time.monotonic() + timeout
        while not self.api.get(f"{PART_API}{pk}/bom-validate/").get("bom_validated"):
            if time.monotonic() > deadline:
                print(f"WARNING: BOM of {label} still not validated after {timeout:.0f}s; "
                      f"BOM line validated flags may be wrong (check with --update --dry-run)")
                return
            time.sleep(0.5)

    def lock(self, data, label) -> bool:
        part = self.parts[part_key(data["name"], data.get("revision"))]
        if not data.get("locked") or part.get("locked"):
            return False
        self.say("lock", f"part {label}")
        self.patch(PART_API, part["pk"], {"locked": True})
        part["locked"] = True
        return True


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

    files = load_part_files(args.patterns)
    if not files:
        print("No matching part files under data/parts")
        return
    api = InvenTreeAPI()
    print(f"Server: {api.base}   {len(files)} part files" + ("   (dry run)" if args.dry_run else "")
          + ("   (--update)" if args.update else ""))
    push = Pusher(api, args.dry_run, args.update)
    push.load_server()
    if not args.patterns:
        push.counts["parameter template errors"] += push.params.push_all_templates()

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
          + "".join(f"; {v} {k}" for k, v in {**push.counts, **push.params.counts}.items() if v)
          + (f"; {len(push.errors)} errors" if push.errors else "")
          + ("   (existing parts not checked; use --update)" if counts["skipped"] else "")
          + ("   (dry run, nothing changed)" if args.dry_run else ""))


if __name__ == "__main__":
    try:
        main()
    except ApiError as e:
        raise SystemExit(f"ERROR: {e}")
