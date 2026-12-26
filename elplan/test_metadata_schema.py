"""Metadata-dokumentet stämmer med metadata_schema.json, på ett projekt med objekt, befintligt, linje och styrning."""
import json
from pathlib import Path

import kodkopplingar as K
import elplan as E

HERE = Path(__file__).resolve().parent
TYPER = {"object": dict, "array": list, "string": str, "integer": int, "boolean": bool, "null": type(None), "number": (int, float)}


def fel(v, s, plats="$"):
    """Den del av JSON Schema som filen använder; inget extra paket behövs."""
    if "const" in s:
        return [] if v == s["const"] else [f"{plats}: {v!r} != {s['const']!r}"]
    if "enum" in s:
        return [] if v in s["enum"] else [f"{plats}: {v!r} inte i {s['enum']}"]
    t = s.get("type")
    if t and not any(isinstance(v, TYPER[x]) for x in ([t] if isinstance(t, str) else t)):
        return [f"{plats}: fel typ {type(v).__name__}"]
    ut = []
    if isinstance(v, dict):
        ut += [f"{plats}: saknar {n}" for n in s.get("required", []) if n not in v]
        for n, x in v.items():
            under = s.get("properties", {}).get(n, s.get("additionalProperties", True))
            if under is False:
                ut.append(f"{plats}: okänt fält {n}")
            elif isinstance(under, dict):
                ut += fel(x, under, f"{plats}.{n}")
    if isinstance(v, list) and "items" in s:
        for i, x in enumerate(v):
            ut += fel(x, s["items"], f"{plats}[{i}]")
    return ut


schema = json.loads((HERE / "metadata_schema.json").read_text(encoding="utf-8"))
pl = E.tom_placering()
pl["objekt"] = [{"typ": "uttag_dubbel", "x": 0, "y": 0, "rot": 0, "grupp": "G1"}, {"typ": "uttag1", "x": 500, "y": 0, "rot": 0, "bef": True},
                {"typ": "brytare", "x": 900, "y": 0, "rot": 0, "egenskaper": {"styr": "LU-01"}},
                {"typ": "kabelstege", "bredd": 300, "pts": [[0, 0], [3000, 0]]}, {"typ": "markror", "dim": 110, "pts": [[0, 0], [3000, 0]]}]
pl["grupper"] = {"G1": {"sakring": "10 A"}}
pl["meta"]["rum"] = [{"namn": "Kök", "kontur": [-100, -100, 4000, 4000]}]
doc = json.loads(json.dumps(K.dokument(E, pl, "prov")))
brister = fel(doc, schema)
assert not brister, brister[:10]
assert len(doc["objekt"]) == 5 and doc["objekt"][0]["nyckel"]
assert fel({**doc, "schema": "x"}, schema), "kontrollen ska kunna slå"
print("ok: metadata_schema")
