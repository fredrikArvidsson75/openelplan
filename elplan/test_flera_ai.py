"""Flera AI-modeller (egna processer) i samma ritning på en gång: inget får försvinna."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HAR = Path(__file__).resolve().parent
ANTAL = 6
# en "modell": hämtar en kopia, väntar (som när den funderar), lägger in ett objekt, ändrar sin egen grupp och lämnar in
MODELL = """
import json, subprocess, sys, time
prog, proj, db, kopia, n = sys.argv[1:]
def kor(*a):
    r = subprocess.run([sys.executable, prog, "--projekt", proj, "--databas", db, *a], capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode:      # felets egen text, annars syns bara att kommandot misslyckades
        sys.exit(f"modell {n}: {a[0]} misslyckades: {(r.stderr or r.stdout)[-1500:]}")
for varv in range(2):
    kor("--hamta", kopia)
    time.sleep(1)
    d = json.load(open(kopia, encoding="utf-8"))
    d.setdefault("objekt", []).append({"id": f"AI{n}{varv}", "typ": "uttag1", "x": 1000 + int(n) * 400, "y": 1000 + varv * 400,
                                       "rot": 0, "anm": f"modell{n}-{varv}"})
    json.dump(d, open(kopia, "w", encoding="utf-8"), ensure_ascii=False)
    kor("--lamna", kopia, "--vem", f"modell{n}")
"""


def run(projektfil):
    tmp = Path(tempfile.mkdtemp(prefix="elplan_ai_"))
    try:
        miljo = dict(os.environ, HOME=str(tmp), USERPROFILE=str(tmp), PYTHONIOENCODING="utf-8")
        shutil.copytree(Path(projektfil).parent, tmp / "p")
        (tmp / "p" / "projekt_id.txt").unlink(missing_ok=True)
        proj, db = tmp / "p" / Path(projektfil).name, tmp / "e.db"
        prog = HAR / "elplan.py"
        (tmp / "modell.py").write_text(MODELL, encoding="utf-8")
        alla = [subprocess.Popen([sys.executable, str(tmp / "modell.py"), str(prog), str(proj), str(db), str(tmp / f"k{n}.json"), str(n)],
                                 env=miljo) for n in range(ANTAL)]
        assert [p.wait(timeout=600) for p in alla] == [0] * ANTAL
        kor = lambda *a: subprocess.run([sys.executable, str(prog), "--projekt", str(proj), "--databas", str(db), *a], env=miljo,
                                        check=True, capture_output=True, text=True, encoding="utf-8").stdout
        kor("--hamta", str(tmp / "slut.json"))
        anm = sorted(o["anm"] for o in json.loads((tmp / "slut.json").read_text(encoding="utf-8"))["objekt"] if o.get("anm"))
        assert anm == sorted(f"modell{n}-{v}" for n in range(ANTAL) for v in range(2)), anm
        historik = kor("--historik")
        assert all(f"modell{n}" in historik for n in range(ANTAL)), historik
        # en halvskriven fil: den förra versionen ska gå att lägga tillbaka
        ritning = next((tmp / "p").rglob("placering.json"))
        sista = int(historik.split()[0])
        ritning.write_text('{"objekt": [{"id": ', encoding="utf-8")
        kor("--aterstall", str(sista))
        assert len(json.loads(ritning.read_text(encoding="utf-8"))["objekt"]) == len(json.loads((tmp / "slut.json").read_text(encoding="utf-8"))["objekt"])
        assert list(ritning.parent.glob("placering.trasig-*.json"))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    fil = Path(sys.argv[1]) if len(sys.argv) > 1 else Path.home() / "elplan_provkorningsmapp/elplan_projekt/Testlagenhet/elplan_projekt.json"
    if fil.is_dir():
        fil = fil / "elplan_projekt.json"
    if not fil.is_file():
        print("Hoppas över: ange ett exempelprojekts elplan_projekt.json")
    else:
        run(fil)
        print("Alla tester klarade")
