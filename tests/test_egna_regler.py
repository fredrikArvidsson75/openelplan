# -*- coding: utf-8 -*-
"""Egna regler i mina_regler läggs ovanpå de inbyggda. Körs: python tests/test_egna_regler.py"""
import json
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "elplan"))
import egna_regler  # noqa: E402
import regler  # noqa: E402

with tempfile.TemporaryDirectory() as t:
    os.environ["OPENELPLAN_MINA_REGLER"] = t
    (Path(t) / "a.json").write_text(json.dumps({"punkter": [{"id": "KOK-2", "hojd_mm": 123}, {"id": "EGEN-1", "rumstyp": "KOK", "text": "x"}],
                                                "regler": [{"id": "avstand.uttag_innerhorn", "vad": "matt", "varde": 199}]}), encoding="utf-8")
    (Path(t) / "trasig.json").write_text("{", encoding="utf-8")
    kok = {p["id"]: p for p in egna_regler.checklistor()["rumstyper"]["KOK"]["punkter"]}
    assert kok["KOK-2"]["hojd_mm"] == 123 and kok["KOK-2"]["text"], "fältet skrivs över, resten står kvar"
    assert "EGEN-1" in kok, "ny punkt läggs till"
    assert any(p["varde"] == 199 and p["niva"] == "firma" for p in regler._grund()), "egen regelpost"
    # det antalsformat AGENTS.md visar går att räkna, och ett kontor utan indata kraschar inte kontrollen
    import rumskrav
    (Path(t) / "a.json").write_text(json.dumps({"punkter": [{"id": "KT-1", "antal": {"fast": 4}}, {"id": "ALLA-UTT-1", "antal": {"min": 3}}]}), encoding="utf-8")
    pl = {"meta": {"rum": [{"namn": "Kontor", "kontur": [0, 0, 3000, 3000]}]}, "objekt": []}
    fel = rumskrav.rumskrav(pl, lambda p, x, y: None, {})
    assert any("kravet är 4" in b for r in fel for b in r["brister"]), "fyra uttagsbrunnar saknas"
print("OK: egna regler")
