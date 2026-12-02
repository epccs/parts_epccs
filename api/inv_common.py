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
