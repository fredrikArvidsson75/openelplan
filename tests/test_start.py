"""Startar OpenElplan mot en kopia av exempelprojektet, placerar ett uttag och exporterar. Kör: python tests/test_start.py"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

ROT = Path(__file__).resolve().parent.parent
PORT = 8797


def anrop(vag, data=None):
    kropp = None if data is None else json.dumps(data).encode()
    r = urllib.request.Request(f"http://127.0.0.1:{PORT}{vag}", kropp, {"Content-Type": "application/json"})
    with urllib.request.urlopen(r, timeout=60) as svar:
        return svar.read()


def main():
    with tempfile.TemporaryDirectory() as tmp:
        projekt = Path(tmp) / "exempel"
        shutil.copytree(ROT / "projekt" / "exempel", projekt, ignore=shutil.ignore_patterns("placering.json", "Exempel_El_plan*"))
        egna = Path(tmp) / "egna_symboler.json"
        egna.write_text(json.dumps({"symboler": [{"id": "kamera", "namn": "Kamera", "kategori": "tele", "lager": "E-TELE",
                                                  "geom": [["c", 0, 0, 1.5]]}]}), encoding="utf-8")
        miljo = {**os.environ, "ELPLAN_UTAN_FOLJDER": "1", "ELPLAN_PROJEKT": tmp, "ELPLAN_MINA_PROJEKT": tmp, "PYTHONUTF8": "1", "ELPLAN_EGNA_SYMBOLER": str(egna)}
        p = subprocess.Popen([sys.executable, str(ROT / "elplan" / "elplan.py"), "--projekt", str(projekt), "--port", str(PORT),
                              "--ingen-webblasare"], env=miljo)
        try:
            for _ in range(60):
                try:
                    anrop("/")
                    break
                except OSError:
                    assert p.poll() is None, "servern avslutades"
                    time.sleep(0.5)
            assert any(x["id"] == "kamera" for x in json.loads(anrop("/api/symboler"))["symboler"]), "egen symbol saknas"
            nu = json.loads(anrop("/api/placering"))
            data = nu.get("data", nu)
            data["objekt"] = [{"typ": "uttag1", "x": 3000, "y": 3000, "rot": 0, "grupp": "", "id": "XD102-01"},
                              {"typ": "kamera", "x": 4000, "y": 3000, "rot": 0, "grupp": "", "id": "K-01"}]
            anrop("/api/placering", {"data": data, "mtime": nu.get("mtime")})
            ut = json.loads(anrop("/api/export", {}))
            assert Path(ut["pdf"]).stat().st_size > 1000, "ingen PDF"
            assert Path(ut["dxf"]).stat().st_size > 100, "ingen DXF"
            for flaggor in (["--underlag-spara"], ["--underlag"], ["--fragor"], ["--innehall"], ["--regler"], ["--dorrar"]):
                k = subprocess.run([sys.executable, str(ROT / "elplan" / "elplan.py"), "--projekt", str(projekt), *flaggor],
                                   env=miljo, capture_output=True, text=True, encoding="utf-8", timeout=120)
                assert "Traceback" not in k.stdout + k.stderr, f"{flaggor[0]} kraschade: {k.stderr[-600:]}"
            print("OK: start, egen symbol, spara, export och underlagskommandona")
        finally:
            p.terminate()
            p.wait(timeout=20)


if __name__ == "__main__":
    main()
