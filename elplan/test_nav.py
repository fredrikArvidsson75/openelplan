"""Navet: inloggning, roller, två projekt, historik med namn. Kör riktiga processer mot två tomma exempelprojekt."""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import nav as N

HAR = Path(__file__).resolve().parent


class UtanOmdirigering(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a):
        return None


def run(projektfil):
    """projektfil: ett exempelprojekts elplan_projekt.json. Det kopieras, originalet rörs inte."""
    tmp = Path(tempfile.mkdtemp(prefix="elplan_nav_"))
    proc = None
    try:
        miljo = dict(os.environ, HOME=str(tmp), USERPROFILE=str(tmp), PYTHONIOENCODING="utf-8")
        for k in ("ett", "tva"):
            shutil.copytree(Path(projektfil).parent, tmp / k)
            (tmp / k / "projekt_id.txt").unlink(missing_ok=True)
        fil = tmp / "nav" / "nav.json"

        def kommando(*a):
            return subprocess.run([sys.executable, str(HAR / "nav.py"), "--fil", str(fil), *a], env=miljo, capture_output=True,
                                  text=True, encoding="utf-8", check=True).stdout

        nycklar = {}
        for k in ("ett", "tva"):
            kommando("projekt", k, str(tmp / k / Path(projektfil).name))
        for u in ("anna", "bo", "lisa"):
            nycklar[u] = re.search(r": (\S+)\n", kommando("anvandare", u)).group(1)
        kommando("ge", "anna", "ett", "agare")
        kommando("ge", "anna", "tva", "agare")
        kommando("ge", "bo", "ett", "ritar")
        kommando("ge", "lisa", "ett", "laser")
        assert not any(n in fil.read_text(encoding="utf-8") for n in nycklar.values()), "nyckeln sparades i klartext"
        port = N.ledig_port()
        proc = subprocess.Popen([sys.executable, str(HAR / "nav.py"), "--fil", str(fil), "kor", "--port", str(port)], env=miljo,
                                stdout=subprocess.DEVNULL)

        def anrop(vem, vag, data=None, huvud=None, ra=None):
            h = {"Cookie": f"elplan={nycklar.get(vem, vem)}", **(huvud or {})}
            kropp = ra if ra is not None else None if data is None else json.dumps(data).encode()
            r = urllib.request.Request(f"http://127.0.0.1:{port}{vag}", data=kropp, headers=h)
            try:
                with urllib.request.build_opener(UtanOmdirigering).open(r, timeout=120) as s:
                    b = s.read()
                    return s.status, json.loads(b) if s.headers["Content-Type"].startswith("application/json") else b.decode("utf-8", "replace")
            except urllib.error.HTTPError as e:
                return e.code, e.read().decode("utf-8", "replace")

        for _ in range(80):
            try:
                anrop(None, "/")
                break
            except OSError:
                time.sleep(0.25)
        assert anrop("fel", "/p/ett/api/placering")[0] == 401
        assert anrop("anna", "/logga-in", ra=b"fel")[0] == 403
        assert anrop("anna", "/logga-in", ra=nycklar["anna"].encode())[0] == 200
        assert anrop("anna", "/", huvud={"Host": "annan.test"})[0] == 403
        st, sida = anrop("bo", "/")
        assert "/p/ett/" in sida and "/p/tva/" not in sida
        assert anrop("bo", "/p/tva/api/placering")[0] == 404
        st, sida = anrop("anna", "/p/ett/")
        assert st == 200 and "'/p/ett/api/placering" in sida and "'/api/" not in sida
        st, info = anrop("anna", "/p/ett/api/projekt")
        assert len(info["lista"]) == 1, "andra projekt syns i listan"
        aktivt = info["aktivt"]
        ids = {k: anrop("anna", f"/p/{k}/api/projekt")[1]["aktivt"] for k in ("ett", "tva")}

        def lagg(vem, x, proj="ett"):
            _, p = anrop(vem, f"/p/{proj}/api/placering")
            ny = json.loads(json.dumps(p["data"]))
            ny.setdefault("objekt", []).append({"id": f"T{x}", "typ": "uttag1", "x": x, "y": 1000, "rot": 0, "anm": vem})
            return anrop(vem, f"/p/{proj}/api/placering", {"data": ny, "bas": p["data"], "mtime": p["mtime"], "projekt": ids[proj]})

        # ett objekt med ett eget påhittat id får programmets id, och avsändaren får veta det även när ingen annan ändrat något
        _, p = anrop("anna", "/p/ett/api/placering")
        ny = json.loads(json.dumps(p["data"]))
        ny.setdefault("objekt", []).append({"id": "pahittat", "typ": "uttag1", "x": 500, "y": 1000, "rot": 0})
        _, svar = anrop("anna", "/p/ett/api/placering", {"data": ny, "bas": p["data"], "mtime": p["mtime"], "projekt": aktivt})
        assert svar.get("data") == anrop("anna", "/p/ett/api/placering")[1]["data"], "avsändaren fick inte de nya id:na"
        andrad = svar["data"]
        andrad["objekt"].pop()
        anrop("anna", "/p/ett/api/placering", {"data": andrad, "bas": svar["data"], "mtime": svar["mtime"], "projekt": aktivt})
        assert lagg("anna", 1000)[0] == 200
        assert lagg("bo", 2000)[0] == 200
        assert lagg("lisa", 3000)[0] == 403
        assert lagg("anna", 4000, "tva")[0] == 200
        assert anrop("lisa", "/p/ett/api/material", {"data": anrop("lisa", "/p/ett/api/placering")[1]["data"]})[0] == 200
        assert anrop("bo", "/p/ett/api/oppna", {"vad": "pdf"})[0] == 403
        assert anrop("bo", "/p/ett/api/projekt/byt", {"id": aktivt})[0] == 400
        _, h = anrop("bo", "/p/ett/api/historik")
        vem = [r["vem"] for r in h["rader"]]
        assert "anna" in vem and "bo" in vem and "lisa" not in vem, vem
        forsta_bo = next(r["nr"] for r in h["rader"] if r["vem"] == "anna")
        aktivt_objekt = lambda: [o.get("anm") for o in anrop("anna", "/p/ett/api/placering")[1]["data"]["objekt"] if o.get("anm")]
        assert sorted(aktivt_objekt()) == ["anna", "bo"]
        assert anrop("bo", "/p/ett/api/historik/aterstall", {"nr": forsta_bo, "projekt": aktivt})[0] == 403
        assert anrop("anna", "/p/ett/api/historik/aterstall", {"nr": forsta_bo, "projekt": aktivt})[0] == 200
        assert aktivt_objekt() == ["anna"]
        _, m = anrop("anna", "/p/ett/api/mangder")
        _, mb = anrop("bo", "/p/ett/api/mangder")
        antal = lambda k: len([o for o in anrop("anna", f"/p/{k}/api/placering")[1]["data"]["objekt"] if o.get("typ")])
        assert sum(r["antal"] for r in m) == antal("ett") + antal("tva"), (m, antal("ett"), antal("tva"))
        assert sum(r["antal"] for r in mb) == antal("ett"), "bo ser mängder från ett projekt utan behörighet"
        # programmet bakom navet tar inte emot någon annan
        kommando("ge", "bo", "ett", "ingen")
        assert anrop("bo", "/p/ett/api/placering")[0] == 404
    finally:
        if proc:
            if os.name == "nt":
                subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True)
            else:
                import signal
                proc.send_signal(signal.SIGINT)
            proc.wait(timeout=30)
        time.sleep(1)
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
