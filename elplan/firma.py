"""Dina uppgifter i namnrutor och sidhuvuden. Kopiera firma.exempel.json till firma.json bredvid och fyll i."""
import json
from pathlib import Path

_fil = Path(__file__).resolve().parent / "firma.json"
_d = json.loads(_fil.read_text(encoding="utf-8")) if _fil.exists() else {}
NAMN = _d.get("namn") or "Ditt Namn"
KORT = _d.get("kort") or "FIRMA"
BYRA = _d.get("byra") or "Din byrå"
TEL = _d.get("telefon") or ""
MEJL = _d.get("mejl") or ""
WEBB = _d.get("webb") or ""
LOGO = (_fil.parent / (_d.get("logotyp") or "logotyp.png"))
