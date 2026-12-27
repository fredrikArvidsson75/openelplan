# -*- coding: utf-8 -*-
"""Ett nytt projekt får mapparna ur projektmall.json, och LÄS MIG säger var allt ligger."""
import tempfile
from pathlib import Path

import projektmapp

with tempfile.TemporaryDirectory() as t:
    r = projektmapp.skapa(Path(t), "Prov")
    assert all(p.is_dir() for p in r.values()), r
    text = (Path(t) / projektmapp.LASMIG).read_text(encoding="utf-8")
    assert all(x in text for x in projektmapp.mall()["roller"].values()), text
    (Path(t) / projektmapp.LASMIG).write_text("eget", encoding="utf-8")
    projektmapp.skapa(Path(t), "Prov")
    assert (Path(t) / projektmapp.LASMIG).read_text(encoding="utf-8") == "eget", "LÄS MIG skrevs över"
print("ok: projektmapp")
