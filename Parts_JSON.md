# Inventory System Parts JSON Repository

The Inventory Management System Data is saved in a Git Repository. The data shown in this public repository is from an InvenTree developer install instance (it is fictitious).

General rules (InvenTree 1.7, written by the `api/` pull scripts):

- The JSON holds the **real** names (company, part, revision, category path). File and directory names are
  sanitized copies only (spaces -> `_`; dots removed for companies/categories, `.` -> `,` in part names;
  `<>:"/\|?*` -> `_`) and are never parsed back.
- Other records point to parts by `{"name", "revision"}` and to companies by name.
- Instance-specific values (database ids, images, stock, test results, users, locations) are not stored.
- Parameters point to their template by name; the templates are in `data/parameters/`.

## Companies JSON Structure

`data/companies/<Sanitized_Name>.json` (shortened: one address, one contact)

```JSON
{
    "name": "DigiKey",
    "description": "DigiKey Electronics",
    "website": "https://www.digikey.com/",
    "phone": "",
    "email": null,
    "currency": "USD",
    "contact": "",
    "link": "",
    "active": true,
    "is_customer": false,
    "is_manufacturer": false,
    "is_supplier": true,
    "is_internal": false,
    "tax_id": "",
    "addresses": [
        {
            "title": "Primary Address",
            "primary": false,
            "line1": "2038 Carla Tunnel",
            "line2": "",
            "postal_code": "59870",
            "postal_city": "West Robert",
            "province": "Rhode Island",
            "country": "United Kingdom",
            "phone": "",
            "email": "",
            "shipping_notes": "",
            "internal_shipping_notes": "",
            "link": ""
        }
    ],
    "contacts": [
        {
            "name": "Michelle Leblanc",
            "phone": "",
            "email": "michelle.leblanc@digikey.com",
            "role": ""
        }
    ],
    "parameters": [
        { "template": "Payment Terms", "data": "COD", "note": "" },
        { "template": "Supplier ID", "data": "SUP-004", "note": "" }
    ]
}
```

Addresses are written primary first, then by title and street (not in server order, which differs between
instances).

## Parts JSON Structure (format 2)

`data/parts/<level>/<category path>/<Name[.REV]>.json` (shortened: one supplier, two price breaks, two of its four parameters).
The companies (Samsung Electro-Mechanics, DigiKey) must be on the server before this part is pushed.

```JSON
{
    "format": 2,
    "name": "C_100nF_0603",
    "revision": "",
    "IPN": "",
    "description": "Ceramic capacitor, 100nF in 0603 SMD package",
    "keywords": "cap smd ceramic",
    "units": "",
    "link": null,
    "active": true,
    "locked": false,
    "assembly": false,
    "component": true,
    "trackable": false,
    "testable": false,
    "purchaseable": true,
    "salable": false,
    "virtual": false,
    "consumable": false,
    "is_template": false,
    "minimum_stock": 0.0,
    "maximum_stock": 0.0,
    "default_expiry": 0,
    "category": "Electronics/Passives/Capacitors",
    "variant_of": null,
    "revision_of": null,
    "bom_validated": false,
    "manufacturer_parts": [
        {
            "manufacturer_name": "Samsung Electro-Mechanics",
            "MPN": "CL10B104KB8NNNL",
            "description": null,
            "link": null,
            "parameters": []
        }
    ],
    "suppliers": [
        {
            "supplier_name": "DigiKey",
            "SKU": "1276-CL10B104KB8NNNLTR-ND",
            "description": "CAP CER 0.1UF 50V X7R 0603",
            "link": "https://www.digikey.com/product-detail/en/samsung-electro-mechanics/CL10B104KB8NNNL/1276-CL10B104KB8NNNLTR-ND/3894274",
            "note": null,
            "packaging": null,
            "pack_quantity": "1",
            "active": true,
            "primary": true,
            "manufacturer_name": "Samsung Electro-Mechanics",
            "MPN": "CL10B104KB8NNNL",
            "price_breaks": [
                { "quantity": 100.0, "price": 0.5022, "price_currency": "USD" },
                { "quantity": 1000.0, "price": 0.2037, "price_currency": "USD" }
            ]
        }
    ],
    "parameters": [
        { "template": "Capacitance", "data": "100nF", "note": "" },
        { "template": "Package", "data": "0603", "note": "" }
    ],
    "test_templates": []
}
```

- `format`: the push refuses files without `"format": 2` (re-pull older data first).
- `category`: the real category path (`pathstring`).
- `variant_of` / `revision_of`: `null` or a part reference, e.g. a variant and a revision:

  ```JSON
  "variant_of": { "name": "Round Table", "revision": "" }
  "revision_of": { "name": "Encabulator", "revision": "A" }
  ```

- `bom_validated`: whether the part's whole BOM is validated (set on push through `part/{id}/bom-validate/`).
- `locked`: applied last on push (locked parts and their template BOMs cannot be edited).
- `manufacturer_parts`: every manufacturer part of this part; a supplier entry links to one by
  `manufacturer_name` + `MPN`.
- `price_breaks`: belong to that supplier part only.
- `parameters` (part and manufacturer part): `{"template", "data", "note"}`, one per template, sorted by
  template name. `data` is the value as entered (units included, e.g. `"220kohm"`, `"3 m"`).
- `test_templates`: the part's own test templates (variants inherit their template's), e.g.

  ```JSON
  "test_templates": [
      {
          "test_name": "Continuity Checks",
          "description": "Passes all electrical continuity checks",
          "enabled": true,
          "required": true,
          "requires_value": false,
          "requires_attachment": false,
          "choices": ""
      }
  ]
  ```

- A file without `parameters` / `test_templates` (older pull) is still pushed; those are then left alone.

## Assembly JSON Structures

An assembly or template has a BOM file next to its part file: `<Name[.REV]>.bom.json`. It holds only the
part's **own** BOM lines; lines a template passes on to its variants (`"inherited": true`) live only in the
template's BOM file. The sub-parts (here `Leg`) must be on the server, i.e. at a lower level.

Part (`data/parts/2/Furniture/Tables/Round_Table.json`): like any part, with `"assembly": true`
(and here `"is_template": true`).

BOM (`data/parts/2/Furniture/Tables/Round_Table.bom.json`, first line)

```JSON
[
    {
        "sub_part": {
            "name": "Leg",
            "revision": ""
        },
        "quantity": 4.0,
        "reference": "Legs",
        "note": "",
        "optional": false,
        "consumable": false,
        "allow_variants": false,
        "inherited": true,
        "setup_quantity": 0.0,
        "attrition": 0.0,
        "rounding_multiple": null,
        "validated": true
    }
]
```

## Category JSON Structure

`data/parts/0/category.json` lists the top-level categories; `data/parts/0/<category path>/category.json`
lists the categories directly below that path.

```JSON
[
    {
        "name": "Connectors",
        "description": "Connectors, pin headers, etc",
        "default_keywords": null,
        "icon": "",
        "structural": false,
        "pathstring": "Electronics/Connectors",
        "parameter_templates": []
    }
]
```

`parameter_templates`: the category's default parameters, e.g.
`[{ "template": "Package", "default_value": "0805" }, { "template": "Resistance", "default_value": "" }]`.

## Parameter templates

`data/parameters/templates.json` (every template) and `data/parameters/selection_lists.json` (the selection
lists templates use, with their entries). `model_type` limits a template to one kind of object
(`"company.company"`, ...; `null` = any); `selectionlist` is the list's name.

```JSON
[
    {
        "name": "Resistance",
        "units": "ohms",
        "description": "Resistance value",
        "model_type": null,
        "checkbox": false,
        "choices": "",
        "enabled": true,
        "unique": 0,
        "selectionlist": null
    }
]
```

## File system structure

A part's level is 1 + the highest level of what it depends on (`variant_of`, `revision_of`, BOM sub-parts);
parts with no dependencies are level 1. Pushing level 1, then 2, 3 ... therefore always finds every
dependency already on the server. The push script does this ordering itself.

```text
data/
├── companies/                 # Companies (suppliers, manufacturers, customers) from inv-companies2json.py
│   └── DigiKey.json
│
├── parameters/                # parameter templates + selection lists (written by both pull scripts)
│   ├── templates.json
│   └── selection_lists.json
│
├── parts/                     # all parts (templates, assemblies, real parts) from inv-parts_to_json.py
│   ├── 0/category.json                                  # top-level categories
│   ├── 0/Electronics/category.json                      # categories below Electronics
│   │
│   │                          # Level 1 parts have no dependencies
│   ├── 1/Electronics/Passives/Capacitors/C_100nF_0603.json
│   │
│   │                          # Level = 1 + highest level of its dependencies
│   ├── 2/Furniture/Tables/Round_Table.json
│   ├── 2/Furniture/Tables/Round_Table.bom.json          # BOM (own lines only)
│   ├── 3/Furniture/Tables/Blue_Round_Table.json         # variant_of Round Table
│   └── 3/Mechanical/Widgets/Encabulator.B.json          # revision B, revision_of Encabulator rev A
│
```
