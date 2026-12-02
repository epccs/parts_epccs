#!/usr/bin/env python3
# file name: inv_common.py
# version: 2026-12-02-v1
# --------------------------------------------------------------
# Shared helpers for the api/ scripts:
# * INVENTREE_URL / INVENTREE_TOKEN from the environment (URL with or without trailing /)
# * requests session with auth header and timeout, pagination, error checks
# * repo-relative data paths (scripts can be run from any cwd)
# * filename sanitizing and glob matching
# --------------------------------------------------------------
import fnmatch
import glob
import json
import os
import re
import sys
from pathlib import Path

import requests

REPO_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = REPO_ROOT / "data"
TIMEOUT = 30  # seconds per request

# Windows consoles may not be UTF-8; never crash on a name like "Würth"
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(errors="replace")

VERBOSE = False


def set_verbose(flag: bool):
    global VERBOSE
    VERBOSE = flag


def debug(msg: str):
    if VERBOSE:
        print(f"DEBUG: {msg}")


class ApiError(Exception):
    def __init__(self, msg: str, status: int | None = None, body: str = ""):
        super().__init__(msg)
        self.status = status
        self.body = body


class InvenTreeAPI:
    """Thin wrapper around requests for the InvenTree REST API."""

    def __init__(self, url: str | None = None, token: str | None = None):
        url = url or os.getenv("INVENTREE_URL")
        token = token or os.getenv("INVENTREE_TOKEN")
        if not url:
            raise SystemExit("INVENTREE_URL not set (e.g. export INVENTREE_URL='http://inventree.local/')")
        if not token:
            raise SystemExit("INVENTREE_TOKEN not set (create one in the UI: Account Settings -> Security -> Access Tokens)")
        self.base = url.rstrip("/")
        self.session = requests.Session()
        self.session.headers.update({
            "Authorization": f"Token {token}",
            "Accept": "application/json",
        })

    def url(self, path: str) -> str:
        """'company/' or '/api/company/' -> full URL."""
        if path.startswith("http"):
            return path
        path = path.lstrip("/")
        if not path.startswith("api/"):
            path = "api/" + path
        return f"{self.base}/{path}"

    def _request(self, method: str, path: str, expect: tuple, **kw):
        url = self.url(path)
        try:
            r = self.session.request(method, url, timeout=TIMEOUT, **kw)
        except requests.RequestException as e:
            raise ApiError(f"{method} {url}: network error: {e}")
        debug(f"{method} {url} -> {r.status_code}")
        if r.status_code not in expect:
            raise ApiError(f"{method} {url} -> {r.status_code}: {r.text[:500]}", r.status_code, r.text)
        return r

    def get(self, path: str, params: dict | None = None):
        return self._request("GET", path, (200,), params=params).json()

    def get_all(self, path: str, params: dict | None = None) -> list:
        """GET every item of a list endpoint, following pagination."""
        params = dict(params or {})
        params.setdefault("limit", 500)
        items = []
        url = path
        while url:
            data = self._request("GET", url, (200,), params=params).json()
            if isinstance(data, dict) and "results" in data:
                items.extend(data["results"])
                url = data.get("next")
                params = None  # the "next" URL already carries the query
            else:
                items.extend(data)
                url = None
        return items

    def count(self, path: str, params: dict | None = None) -> int:
        params = dict(params or {})
        params["limit"] = 1
        data = self.get(path, params)
        return data["count"] if isinstance(data, dict) and "count" in data else len(data)

    def post(self, path: str, payload: dict) -> dict:
        return self._request("POST", path, (201,), json=payload).json()

    def patch(self, path: str, payload: dict) -> dict:
        return self._request("PATCH", path, (200,), json=payload).json()

    def delete(self, path: str, payload: dict | None = None):
        self._request("DELETE", path, (204,), **({"json": payload} if payload is not None else {}))


def sanitize_filename(name: str) -> str:
    """Company/part name -> file name stem (spaces -> _, dots removed, invalid chars -> _).
    Only used for file names; the real name is stored inside the JSON."""
    s = name.strip().replace(" ", "_").replace(".", "")
    return re.sub(r'[<>:"/\\|?*]', "_", s)


def glob_match(text: str, patterns: list[str]) -> bool:
    """Case-insensitive glob match against any pattern ('.json' suffix ignored)."""
    for pat in patterns:
        pat = pat.strip().removesuffix(".json")
        if pat and fnmatch.fnmatch(text.lower(), pat.lower()):
            return True
    return False


def norm(value):
    """Treat None and '' as equal when comparing JSON and server values."""
    return "" if value is None else value


# ----------------------------------------------------------------------
# Companies (data/companies/*.json)
# ----------------------------------------------------------------------
COMPANY_DIR = DATA_DIR / "companies"
COMPANY_API = "company/"
ADDRESS_API = "company/address/"
CONTACT_API = "company/contact/"

# Writable Company fields (InvenTree 1.7), in the order they are written to JSON
COMPANY_FIELDS = [
    "name", "description", "website", "phone", "email", "currency", "contact", "link",
    "active", "is_customer", "is_manufacturer", "is_supplier", "is_internal", "tax_id",
]
# Writable Address fields (minus "company")
ADDRESS_FIELDS = [
    "title", "primary", "line1", "line2", "postal_code", "postal_city", "province", "country",
    "phone", "email", "shipping_notes", "internal_shipping_notes", "link",
]
# Fields that identify an address when matching JSON to server (titles alone are not unique)
ADDRESS_KEY = ["title", "line1", "line2", "postal_code", "postal_city", "province", "country"]


# Writable Contact fields (minus "company"); contacts are matched by name within a company
CONTACT_FIELDS = ["name", "phone", "email", "role"]


def address_key(addr: dict) -> tuple:
    return tuple(str(norm(addr.get(k))).strip() for k in ADDRESS_KEY)


def contact_key(contact: dict) -> tuple:
    return (str(norm(contact.get("name"))).strip().lower(),)


def company_file(name: str) -> Path:
    return COMPANY_DIR / f"{sanitize_filename(name)}.json"


def load_company_files(patterns: list[str] | None) -> list[tuple[Path, dict]]:
    """Return (path, data) for data/companies/*.json whose file stem or name matches the patterns
    (all files if no patterns)."""
    if not COMPANY_DIR.is_dir():
        raise SystemExit(f"{COMPANY_DIR} not found")
    out = []
    for path in sorted(COMPANY_DIR.glob("*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception as e:
            print(f"ERROR: cannot read {path.name}: {e}")
            continue
        if isinstance(data, list):
            data = data[0] if data else {}
        if not data.get("name"):
            print(f"WARNING: {path.name} has no name, skipped")
            continue
        if patterns and not (glob_match(path.stem, patterns) or glob_match(data["name"], patterns)):
            continue
        out.append((path, data))
    return out


class CompanyIndex:
    """Server companies looked up by exact name, falling back to the sanitized form
    (older JSON files stored the sanitized name, e.g. 'Bourns_Inc' for 'Bourns Inc.')."""

    def __init__(self, companies: list[dict]):
        self.by_name = {}
        self.by_sanitized = {}
        for c in companies:
            self.by_name.setdefault(c["name"], c)
            self.by_sanitized.setdefault(sanitize_filename(c["name"]).lower(), []).append(c)

    def find(self, name: str) -> dict | None:
        if name in self.by_name:
            return self.by_name[name]
        matches = self.by_sanitized.get(sanitize_filename(name).lower(), [])
        if len(matches) == 1:
            return matches[0]
        if len(matches) > 1:
            print(f"WARNING: '{name}' is ambiguous on the server: {[m['name'] for m in matches]}")
        return None

    def add(self, company: dict):
        self.by_name[company["name"]] = company
        self.by_sanitized.setdefault(sanitize_filename(company["name"]).lower(), []).append(company)


# ----------------------------------------------------------------------
# Parts (data/parts/<level>/<category path>/*.json), JSON format 2
# ----------------------------------------------------------------------
PARTS_DIR = DATA_DIR / "parts"
PART_FORMAT = 2
PART_API = "part/"
CATEGORY_API = "part/category/"
BOM_API = "bom/"
SUPPLIER_PART_API = "company/part/"
MANUFACTURER_PART_API = "company/part/manufacturer/"
PRICE_BREAK_API = "company/price-break/"

# Writable Part fields kept in JSON (instance-specific ones such as default_location,
# responsible, image are left out; variant_of / revision_of / category are stored by name)
PART_FIELDS = [
    "name", "revision", "IPN", "description", "keywords", "units", "link",
    "active", "locked", "assembly", "component", "trackable", "testable", "purchaseable",
    "salable", "virtual", "consumable", "is_template",
    "minimum_stock", "maximum_stock", "default_expiry",
]
CATEGORY_FIELDS = ["name", "description", "default_keywords", "icon", "structural"]
BOM_FIELDS = [
    "quantity", "reference", "note", "optional", "consumable", "allow_variants", "inherited",
    "setup_quantity", "attrition", "rounding_multiple", "validated",
]
SUPPLIER_PART_FIELDS = ["SKU", "description", "link", "note", "packaging", "pack_quantity", "active", "primary"]
MANUFACTURER_PART_FIELDS = ["MPN", "description", "link"]
PRICE_BREAK_FIELDS = ["quantity", "price", "price_currency"]


def sanitize_category_segment(name: str) -> str:
    """Category name -> directory name (spaces -> _, dots removed, invalid chars -> _)."""
    return sanitize_filename(name)


def sanitize_part_stem(name: str, revision: str | None) -> str:
    """Part name + revision -> file stem 'Name[.REV]' (spaces -> _, dots -> ',' so the only '.'
    is the revision separator, invalid chars -> _). File names are never parsed back."""
    def clean(s):
        s = s.strip().replace(" ", "_").replace(".", ",")
        return re.sub(r'[<>:"/\|?*]', "_", s)
    stem = clean(name)
    if revision:
        stem += "." + clean(str(revision))
    return stem


def category_dir(pathstring: str) -> Path:
    """Relative directory for a category pathstring ('Electronics/IC' -> Electronics/IC)."""
    return Path(*[sanitize_category_segment(p) for p in pathstring.split("/")])


def part_key(name: str | None, revision: str | None) -> tuple:
    """Identity of a part across instances: (name, revision), None == ''."""
    return (norm(name).strip(), str(norm(revision)).strip())


def part_ref(part: dict | None) -> dict | None:
    """{'name', 'revision'} reference used for variant_of / revision_of / BOM sub_part."""
    if not part:
        return None
    return {"name": part["name"], "revision": part.get("revision") or ""}


def part_label(name: str, revision: str | None = "") -> str:
    return f"'{name}'" + (f" rev {revision}" if revision else "")


def category_paths(categories: list[dict]) -> dict[str, dict]:
    """Index server categories by the path built from name + parent chain, not the server's
    pathstring: InvenTree 1.7 rebuilds trees in the background worker, so pathstring can lag behind."""
    cats = {c["pk"]: c for c in categories}

    def path(c):
        return (path(cats[c["parent"]]) + "/" if c.get("parent") in cats else "") + c["name"]
    return {path(c): c for c in cats.values()}


def load_part_files(patterns: list[str] | None) -> list[tuple[int, str, dict, list | None]]:
    """(level, path relative to data/parts, part JSON, BOM JSON or None) for the part files matching the
    glob patterns (relative to data/parts, '.json' optional; all files if none), sorted by level and path.
    Exits if a file is not JSON format 2."""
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


def category_files() -> list[tuple[Path, list[dict]]]:
    """(path, entries) of every data/parts/0/**/category.json; each file lists the child categories
    of its directory (the top-level file lists the root categories)."""
    out = []
    for f in sorted((PARTS_DIR / "0").rglob("category.json")):
        out.append((f, json.loads(f.read_text(encoding="utf-8"))))
    return out


def load_category_defs() -> dict[str, dict]:
    """Category JSON entries by pathstring."""
    return {c["pathstring"]: c for _, entries in category_files() for c in entries}


def write_json(path: Path, data, dry_run: bool) -> str:
    """Write data as the pull scripts do (indent 4, UTF-8) only if it changed.
    Returns 'new', 'changed' or 'unchanged'."""
    text = json.dumps(data, indent=4, ensure_ascii=False) + "\n"
    old = path.read_text(encoding="utf-8") if path.exists() else None
    if old == text:
        return "unchanged"
    if not dry_run:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return "new" if old is None else "changed"


# ----------------------------------------------------------------------
# Parameters (InvenTree 1.7: generic parameters on parts, companies, manufacturer parts),
# parameter templates, selection lists, part test templates, category parameter templates
# ----------------------------------------------------------------------
PARAMETERS_DIR = DATA_DIR / "parameters"
PARAMETER_TEMPLATES_FILE = PARAMETERS_DIR / "templates.json"
SELECTION_LISTS_FILE = PARAMETERS_DIR / "selection_lists.json"
PARAMETER_API = "parameter/"
PARAMETER_TEMPLATE_API = "parameter/template/"
SELECTION_LIST_API = "selection/"
TEST_TEMPLATE_API = "part/test-template/"
CATEGORY_PARAMETER_API = "part/category/parameters/"

MODEL_PART = "part.part"
MODEL_COMPANY = "company.company"
MODEL_MANUFACTURER_PART = "company.manufacturerpart"

# Writable fields; the template's "selectionlist" is stored by list name
PARAMETER_TEMPLATE_FIELDS = ["name", "units", "description", "model_type", "checkbox", "choices", "enabled", "unique"]
SELECTION_LIST_FIELDS = ["name", "description", "active", "locked"]
SELECTION_ENTRY_FIELDS = ["value", "label", "description", "active"]
PARAMETER_FIELDS = ["data", "note"]  # + "template" by name
TEST_TEMPLATE_FIELDS = ["test_name", "description", "enabled", "required", "requires_value",
                        "requires_attachment", "choices"]


def same_value(a, b) -> bool:
    """Compare JSON and server values: None == '', 1 == 1.0 == '1.00000'."""
    a, b = norm(a), norm(b)
    if a == b:
        return True
    try:
        return float(a) == float(b)
    except (TypeError, ValueError):
        return False


def changed_fields(payload: dict, server: dict) -> dict:
    return {k: v for k, v in payload.items() if not same_value(v, server.get(k))}


def pull_parameter_files(api: InvenTreeAPI, dry_run: bool) -> dict[int, dict]:
    """Write data/parameters/templates.json (every parameter template) and selection_lists.json
    (the selection lists those templates use). Returns the server templates by pk."""
    templates = api.get_all(PARAMETER_TEMPLATE_API)
    lists = {sl["pk"]: sl for sl in api.get_all(SELECTION_LIST_API)}
    tjson = []
    for t in sorted(templates, key=lambda t: t["name"].lower()):
        entry = {k: t.get(k) for k in PARAMETER_TEMPLATE_FIELDS}
        entry["selectionlist"] = lists[t["selectionlist"]]["name"] if t.get("selectionlist") in lists else None
        tjson.append(entry)
    ljson = []
    for pk in sorted({t["selectionlist"] for t in templates if t.get("selectionlist") in lists},
                     key=lambda pk: lists[pk]["name"].lower()):
        entry = {k: lists[pk].get(k) for k in SELECTION_LIST_FIELDS}
        entries = api.get_all(f"{SELECTION_LIST_API}{pk}/entry/")
        entry["entries"] = [{k: e.get(k) for k in SELECTION_ENTRY_FIELDS}
                            for e in sorted(entries, key=lambda e: e.get("id") or 0)]
        ljson.append(entry)
    for path, data, label in ((PARAMETER_TEMPLATES_FILE, tjson, f"{len(tjson)} parameter templates"),
                              (SELECTION_LISTS_FILE, ljson, f"{len(ljson)} selection lists")):
        state = write_json(path, data, dry_run)
        if state != "unchanged":
            print(f"{'would write' if dry_run else 'wrote'} {state:7} {path.relative_to(DATA_DIR).as_posix()}  ({label})")
    return {t["pk"]: t for t in templates}


def parameters_by_model(api: InvenTreeAPI) -> dict[tuple, list]:
    """All server parameters grouped by (model_type, model_id)."""
    out = {}
    for p in api.get_all(PARAMETER_API):
        out.setdefault((p.get("model_type"), p.get("model_id")), []).append(p)
    return out


def parameters_to_json(params: list[dict], templates: dict[int, dict]) -> list[dict]:
    """Server parameters -> JSON list, by template name."""
    out = [{"template": templates[p["template"]]["name"] if p["template"] in templates else f"#{p['template']}",
            **{k: p.get(k) for k in PARAMETER_FIELDS}} for p in params]
    return sorted(out, key=lambda p: p["template"].lower())


class ParameterSync:
    """Push side: parameter templates (created from data/parameters/ when missing) and the parameters
    of parts, companies and manufacturer parts. Parameters are matched by template; parameters on the
    server that are not in the JSON are reported, never deleted.

    plan() returns (description, action) pairs instead of acting, so a caller can run them with a
    locked part unlocked. Templates and selection lists are created right away (unless dry run)."""

    def __init__(self, api: InvenTreeAPI, dry_run: bool, update: bool):
        self.api, self.dry_run, self.update = api, dry_run, update
        self.templates = {}
        for t in api.get_all(PARAMETER_TEMPLATE_API):
            self.templates.setdefault(t["name"], t)
        self.lists = {sl["name"]: sl for sl in api.get_all(SELECTION_LIST_API)}
        self.params = parameters_by_model(api)
        self.template_defs = {t["name"]: t for t in self._load(PARAMETER_TEMPLATES_FILE)}
        self.list_defs = {sl["name"]: sl for sl in self._load(SELECTION_LISTS_FILE)}
        self.fake_pk = 0
        self.counts = {}
        self.checked = set()  # templates/lists already compared with --update

    @staticmethod
    def _load(path: Path) -> list:
        return json.loads(path.read_text(encoding="utf-8")) if path.exists() else []

    def _say(self, verb: str, text: str):
        print(f"{'would ' + verb if self.dry_run else verb} {text}")

    def _count(self, what: str, n: int = 1):
        self.counts[what] = self.counts.get(what, 0) + n

    def _fake(self) -> int:
        self.fake_pk -= 1
        return self.fake_pk

    # -- selection lists ----------------------------------------------
    def _add_entries(self, list_pk: int, entries: list[dict]):
        for e in entries:
            self.api.post(f"{SELECTION_LIST_API}{list_pk}/entry/",
                          {**{k: e[k] for k in SELECTION_ENTRY_FIELDS if k in e}, "list": list_pk})

    def list_pk(self, name: str) -> int:
        existing = self.lists.get(name)
        spec = self.list_defs.get(name)
        if existing is None:
            if spec is None:
                raise LookupError(f"selection list '{name}' is neither on the server nor in {SELECTION_LISTS_FILE.name}")
            entries = spec.get("entries", [])
            self._say("create", f"selection list '{name}' ({len(entries)} entries)")
            self._count("selection lists created")
            if self.dry_run:
                existing = {**spec, "pk": self._fake()}
            else:
                payload = {k: spec[k] for k in SELECTION_LIST_FIELDS if k in spec}
                payload["locked"] = False  # a locked list takes no entries (and cannot be unlocked): lock last
                existing = self.api.post(SELECTION_LIST_API, payload)
                self._add_entries(existing["pk"], entries)
                if spec.get("locked"):
                    self.api.patch(f"{SELECTION_LIST_API}{existing['pk']}/", {"locked": True})
            self.lists[name] = existing
            self.checked.add(("list", name))  # just made from the JSON: nothing to compare
        elif self.update and spec is not None and ("list", name) not in self.checked:
            self.checked.add(("list", name))
            self._update_list(existing, spec)
        return existing["pk"]

    def _update_list(self, existing: dict, spec: dict):
        name, pk = existing["name"], existing["pk"]
        server_entries = self.api.get_all(f"{SELECTION_LIST_API}{pk}/entry/")
        by_value = {e["value"]: e for e in server_entries}
        json_entries = spec.get("entries", [])
        fields = changed_fields({k: spec[k] for k in SELECTION_LIST_FIELDS if k in spec and k != "locked"}, existing)
        missing = [e for e in json_entries if e["value"] not in by_value]
        differ = [(e, by_value[e["value"]]) for e in json_entries if e["value"] in by_value and changed_fields(
            {k: e[k] for k in SELECTION_ENTRY_FIELDS if k in e}, by_value[e["value"]])]
        extra = set(by_value) - {e["value"] for e in json_entries}
        if extra:
            print(f"  note: selection list '{name}' has {len(extra)} entries that are not in the JSON (left as is)")
        lock = bool(spec.get("locked")) and not existing.get("locked")
        if not (fields or missing or differ or lock):
            return
        if existing.get("locked"):
            print(f"WARNING: selection list '{name}' differs from the JSON but is locked on the server "
                  f"(InvenTree does not allow unlocking it through the API); left as is")
            return
        self._say("update", f"selection list '{name}': {sorted(fields)}, {len(missing)} entries to add, "
                            f"{len(differ)} to update" + (", lock" if lock else ""))
        self._count("selection lists updated")
        if self.dry_run:
            return
        if fields:
            self.api.patch(f"{SELECTION_LIST_API}{pk}/", fields)
        self._add_entries(pk, missing)
        for e, s in differ:
            self.api.patch(f"{SELECTION_LIST_API}{pk}/entry/{s['id']}/",
                           changed_fields({k: e[k] for k in SELECTION_ENTRY_FIELDS if k in e}, s))
        if lock:
            self.api.patch(f"{SELECTION_LIST_API}{pk}/", {"locked": True})

    # -- templates ----------------------------------------------------
    def _template_payload(self, spec: dict) -> dict:
        payload = {k: spec[k] for k in PARAMETER_TEMPLATE_FIELDS if k in spec}
        payload["selectionlist"] = self.list_pk(spec["selectionlist"]) if spec.get("selectionlist") else None
        return payload

    def template_pk(self, name: str) -> int:
        """Server pk of the template with this name, creating it from templates.json when missing
        (and with --update bringing it in line with the JSON, once per run)."""
        existing = self.templates.get(name)
        spec = self.template_defs.get(name)
        if existing is None:
            if spec is None:
                raise LookupError(f"parameter template '{name}' is neither on the server nor in "
                                  f"{PARAMETER_TEMPLATES_FILE.name}")
            payload = self._template_payload(spec)
            self._say("create", f"parameter template '{name}'")
            self._count("parameter templates created")
            existing = {**payload, "pk": self._fake()} if self.dry_run else self.api.post(PARAMETER_TEMPLATE_API, payload)
            self.templates[name] = existing
            self.checked.add(name)
        elif self.update and spec is not None and name not in self.checked:
            self.checked.add(name)
            changes = changed_fields(self._template_payload(spec), existing)
            if changes:
                self._say("update", f"parameter template '{name}': {sorted(changes)}")
                self._count("parameter templates updated")
                if not self.dry_run:
                    self.api.patch(f"{PARAMETER_TEMPLATE_API}{existing['pk']}/", changes)
        return existing["pk"]

    def push_all_templates(self) -> int:
        """Every template in templates.json (a full push carries unused ones too). Returns error count."""
        errors = 0
        for name in self.template_defs:
            try:
                self.template_pk(name)
            except (ApiError, LookupError) as e:
                errors += 1
                print(f"ERROR: parameter template '{name}': {e}")
        return errors

    # -- parameters ---------------------------------------------------
    def plan(self, model_type: str, model_id: int, items: list[dict] | None, label: str) -> list[tuple]:
        """(description, action) pairs that make the server parameters of this object match the JSON.
        items None = the JSON does not manage parameters (older file): nothing to do."""
        if items is None:
            return []
        server = list(self.params.get((model_type, model_id), []))
        actions = []
        for item in items:
            tpk = self.template_pk(item["template"])
            payload = {k: item[k] for k in PARAMETER_FIELDS if k in item}
            match = next((p for p in server if p["template"] == tpk), None)
            if match is None:
                actions.append((f"parameter {item['template']} = {item.get('data')!r}",
                                lambda p={**payload, "template": tpk, "model_type": model_type, "model_id": model_id}:
                                self.api.post(PARAMETER_API, p)))
                continue
            server.remove(match)
            changes = changed_fields(payload, match) if self.update else {}
            if changes:
                actions.append((f"parameter {item['template']}: {sorted(changes)}",
                                lambda pk=match["pk"], c=changes: self.api.patch(f"{PARAMETER_API}{pk}/", c)))
        if self.update:
            names = {t["pk"]: n for n, t in self.templates.items()}
            for extra in server:
                print(f"  note: server parameter {names.get(extra['template'], extra['template'])} of {label} "
                      f"is not in the JSON (left as is)")
        return actions

    def run(self, actions: list[tuple], label: str) -> bool:
        """Print and (unless dry run) perform planned actions. Returns True if there were any."""
        if not actions:
            return False
        if len(actions) > 3:
            self._say("set", f"  {len(actions)} parameters of {label}")
        else:
            for text, _ in actions:
                self._say("set", f"  {text} of {label}")
        self._count("parameters set", len(actions))
        if not self.dry_run:
            for _, fn in actions:
                fn()
        return True
