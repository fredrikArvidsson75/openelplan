# -*- coding: utf-8 -*-
"""Hämtar DWG-läsaren LibreDWG första gången (bara Windows). Körs av starta.bat.

LibreDWG är ett eget program under GPL (https://www.gnu.org/software/libredwg/). Det följer inte med i OpenElplan utan hämtas
från projektets egen utgåva på GitHub, och filen kontrolleras mot en låst kontrollsumma innan den packas upp.
Går något fel startar programmet ändå: då får DWG-filer sparas som DXF i ritprogrammet."""
import hashlib
import io
import os
import platform
import sys
import urllib.request
import zipfile
from pathlib import Path

VERSION = "0.15"
URL = f"https://github.com/LibreDWG/libredwg/releases/download/{VERSION}/libredwg-{VERSION}-win64.zip"
SHA256 = "d1470a554df855d6adc6423e6e6dc564ff1ac64506d552c34816ce6b454e23da"

sys.path.insert(0, str(Path(__file__).resolve().parent / "elplan"))


def hamta(url=URL, sha256=SHA256, mal=None):
    mal = Path(mal or Path.home() / "verktyg" / "libredwg" / VERSION)
    with urllib.request.urlopen(url, timeout=120) as svar:
        data = svar.read()
    if hashlib.sha256(data).hexdigest() != sha256:
        raise ValueError("filen stämmer inte med kontrollsumman och packas inte upp")
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        z.extractall(mal)
    return mal


def main():
    if os.name != "nt" or platform.machine().upper() != "AMD64":
        return
    from cad_import import hitta_libredwg
    if hitta_libredwg():
        return
    print(f"Hämtar DWG-läsaren LibreDWG {VERSION} (cirka 13 MB, licens GPL) ...")
    try:
        print("DWG-läsaren ligger i", hamta())
    except (OSError, ValueError, zipfile.BadZipFile) as e:
        print(f"DWG-läsaren kunde inte hämtas ({e}). Programmet startar ändå; spara DWG-filer som DXF tills vidare.")


if __name__ == "__main__":
    main()
