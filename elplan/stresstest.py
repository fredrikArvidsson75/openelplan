"""Stresstest: riktiga processer, riktig HTTP, och efteråt kontrolleras varje kvitterad ändring.

    python stresstest.py <exempelprojekt>/elplan_projekt.json [--anvandare 30] [--projekt 3] [--sekunder 60] [--ai 6]
                         [--avbrott 0] [--objekt 0] [--fro 1]

Varje användare rör bara sina egna objekt (märkta med anm), så att facit är exakt: det som servern kvitterat ska finnas,
på rätt plats, en gång, och det borttagna ska vara borta. Exempelprojektet kopieras, originalet rörs inte."""
import argparse
import json
import os
import random
import shutil
import sqlite3
import statistics
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

import lagring
import nav as N

HAR = Path(__file__).resolve().parent


class Server:
    def __init__(self, tmp, miljo, fil, port):
        self.tmp, self.miljo, self.fil, self.port, self.p = tmp, miljo, fil, port, None

    def start(self):
        logg = open(self.tmp / "server.log", "ab")
        self.p = subprocess.Popen([sys.executable, str(HAR / "nav.py"), "--fil", str(self.fil), "kor", "--port", str(self.port)],
                                  env=self.miljo, stdout=logg, stderr=logg)
        for _ in range(100):
            try:
                urllib.request.urlopen(f"http://127.0.0.1:{self.port}/", timeout=2).read()
                return
            except OSError:
                time.sleep(0.2)
        raise RuntimeError("navet startade inte")

    def dod(self):
        """Skjut av navet och programmen bakom det utan förvarning."""
        if os.name == "nt":
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(self.p.pid)], capture_output=True)
        else:
            subprocess.run(["pkill", "-9", "-f", str(self.tmp)], capture_output=True)
            self.p.kill()
        self.p.wait(timeout=30)


class Anvandare(threading.Thread):
    def __init__(self, nr, kort, nyckel, port, aktivt, slut, fro):
        super().__init__(daemon=True)
        self.nr, self.kort, self.nyckel, self.port, self.aktivt, self.slut = nr, kort, nyckel, port, aktivt, slut
        self.rnd = random.Random(fro * 1000 + nr)
        self.facit = {}             # anm -> x eller None (borttaget): det servern kvitterat
        self.osaker = {}            # anm -> möjliga lägen för det som skickats men inte kvitterats (avbrott)
        self.tider, self.fel, self.kvitton, self.n = [], [], 0, 0
        self.data = self.mtime = None

    def anrop(self, vag, kropp=None):
        r = urllib.request.Request(f"http://127.0.0.1:{self.port}/p/{self.kort}{vag}",
                                   data=None if kropp is None else json.dumps(kropp).encode(),
                                   headers={"Cookie": f"elplan={self.nyckel}", "Content-Type": "application/json"})
        with urllib.request.urlopen(r, timeout=180) as s:
            return json.loads(s.read())

    def hamta(self):
        p = self.anrop("/api/placering")
        self.data, self.mtime = p["data"], p["mtime"]

    def ett_varv(self):
        if self.data is None or self.rnd.random() < 0.1:
            self.hamta()
        ny = json.loads(json.dumps(self.data))
        mina = {o["anm"]: o for o in ny.setdefault("objekt", []) if str(o.get("anm", "")).startswith(f"u{self.nr}-")}
        andrade = {}
        for _ in range(self.rnd.choice((1, 1, 1, 2, 5))):
            val = self.rnd.random()
            if val < 0.55 or not mina:
                self.n += 1
                anm, x = f"u{self.nr}-{self.n}", self.rnd.randrange(500, 9000)
                o = {"id": f"S{self.nr}x{self.n}", "typ": "uttag1", "x": x, "y": 1000 + self.nr * 7, "rot": 0, "anm": anm}
                ny["objekt"].append(o)
                mina[anm], andrade[anm] = o, x
            else:
                anm = self.rnd.choice(sorted(mina))
                if val < 0.85:
                    mina[anm]["x"] = andrade[anm] = self.rnd.randrange(500, 9000)
                else:
                    ny["objekt"].remove(mina.pop(anm))
                    andrade[anm] = None
        for anm, x in andrade.items():
            self.osaker[anm] = {x, self.facit.get(anm, None)}
        t = time.time()
        svar = self.anrop("/api/placering", {"data": ny, "bas": self.data, "mtime": self.mtime, "projekt": self.aktivt,
                                             "klient": f"k{self.nr}"})
        self.tider.append(time.time() - t)
        self.kvitton += 1
        self.facit.update(andrade)
        for anm in andrade:
            self.osaker.pop(anm, None)
        self.data, self.mtime = svar.get("data") or ny, svar["mtime"]

    def run(self):
        while time.time() < self.slut:
            try:
                self.ett_varv()
            except urllib.error.HTTPError as e:
                self.fel.append(f"{e.code} {e.read()[:200]!r}")
                self.data = None
                time.sleep(0.5)
            except OSError as e:
                self.fel.append(f"{type(e).__name__}")
                self.data = None
                time.sleep(0.5)
            except Exception as e:      # noqa: BLE001
                self.fel.append(f"TEST {type(e).__name__}: {e}")
                self.data = None
                time.sleep(0.5)
            time.sleep(self.rnd.random() * 0.4)


AI = """
import json, random, subprocess, sys, time
prog, proj, kopia, n, slut = sys.argv[1], sys.argv[2], sys.argv[3], int(sys.argv[4]), float(sys.argv[5])
kor = lambda *a: subprocess.run([sys.executable, prog, "--projekt", proj, *a], check=True, capture_output=True)
klara, i, rnd = [], 0, random.Random(n)
while time.time() < slut:
    kor("--hamta", kopia)
    time.sleep(rnd.random() * 3)
    d = json.load(open(kopia, encoding="utf-8"))
    i += 1
    d.setdefault("objekt", []).append({"id": f"A{n}x{i}", "typ": "uttag1", "x": 500 + rnd.randrange(8000), "y": 500 + n * 11,
                                       "rot": 0, "anm": f"ai{n}-{i}"})
    json.dump(d, open(kopia, "w", encoding="utf-8"), ensure_ascii=False)
    kor("--lamna", kopia, "--vem", f"ai{n}")
    klara.append(f"ai{n}-{i}")
    print(f"ai{n}-{i}", flush=True)
"""


def kor(a):
    tmp = Path(tempfile.mkdtemp(prefix="elplan_stress_"))
    miljo = dict(os.environ, HOME=str(tmp), USERPROFILE=str(tmp), PYTHONIOENCODING="utf-8")
    miljo.pop("ELPLAN_DATABAS", None)
    server = None
    brister = []
    try:
        fil = tmp / "nav.json"
        d = {"databas": "e.db", "projekt": {}, "anvandare": {}}
        filer = {}
        for k in range(a.projekt):
            kort = f"p{k}"
            shutil.copytree(a.fil.parent, tmp / kort)
            (tmp / kort / "projekt_id.txt").unlink(missing_ok=True)
            filer[kort] = tmp / kort / a.fil.name
            d["projekt"][kort] = str(filer[kort])
        nycklar = []
        for u in range(a.anvandare):
            import hashlib
            n = f"nyckel-{u}-{random.random()}"
            d["anvandare"][f"u{u}"] = {"nyckel_sha256": hashlib.sha256(n.encode()).hexdigest(), "projekt": {f"p{u % a.projekt}": "ritar"}}
            nycklar.append(n)
        fil.write_text(json.dumps(d), encoding="utf-8")
        server = Server(tmp, miljo, fil, N.ledig_port())
        server.start()

        def forfraga(kort, u, vag):
            r = urllib.request.Request(f"http://127.0.0.1:{server.port}/p/{kort}{vag}", headers={"Cookie": f"elplan={nycklar[u]}"})
            return json.loads(urllib.request.urlopen(r, timeout=180).read())

        aktivt = {f"p{k}": forfraga(f"p{k}", k, "/api/projekt")["aktivt"] for k in range(min(a.projekt, a.anvandare))}
        if a.objekt:      # en stor ritning att börja med
            for k in range(a.projekt):
                p = forfraga(f"p{k}", k, "/api/placering")
                ny = dict(p["data"])
                ny["objekt"] = list(ny.get("objekt") or []) + [
                    {"id": f"B{i}", "typ": "uttag1", "x": 500 + (i % 80) * 100, "y": 500 + (i // 80) * 100, "rot": 0, "anm": f"grund{i}"}
                    for i in range(a.objekt)]
                r = urllib.request.Request(f"http://127.0.0.1:{server.port}/p/p{k}/api/placering",
                                           data=json.dumps({"data": ny, "bas": p["data"], "mtime": p["mtime"],
                                                            "projekt": aktivt[f"p{k}"]}).encode(),
                                           headers={"Cookie": f"elplan={nycklar[k]}", "Content-Type": "application/json"})
                urllib.request.urlopen(r, timeout=600).read()
        slut = time.time() + a.sekunder
        anv = [Anvandare(u, f"p{u % a.projekt}", nycklar[u], server.port, aktivt[f"p{u % a.projekt}"], slut, a.fro)
               for u in range(a.anvandare)]
        (tmp / "ai.py").write_text(AI, encoding="utf-8")
        ai = []
        for n in range(a.ai):
            kort = f"p{n % a.projekt}"
            ut = open(tmp / f"ai{n}.txt", "w", encoding="utf-8")
            ai.append((kort, n, subprocess.Popen([sys.executable, str(tmp / "ai.py"), str(HAR / "elplan.py"), str(filer[kort]),
                                                  str(tmp / f"kopia{n}.json"), str(n), str(slut)],
                                                 env=dict(miljo, ELPLAN_DATABAS=str(tmp / "e.db")), stdout=ut, stderr=ut)))
        for u in anv:
            u.start()
        avbrott = 0
        for i in range(a.avbrott):
            time.sleep(a.sekunder / (a.avbrott + 1))
            server.dod()
            avbrott += 1
            for kort, f in filer.items():      # filen ska vara läsbar direkt efter ett avbrott
                for pl in f.parent.rglob("placering.json"):
                    try:
                        json.loads(pl.read_text(encoding="utf-8"))
                    except ValueError:
                        brister.append(f"trasig placering.json efter avbrott {i + 1} i {kort}")
            server.start()
        for u in anv:
            u.join(timeout=a.sekunder + 600)
        for kort, n, p in ai:
            p.wait(timeout=600)
            if p.returncode:
                brister.append(f"ai{n} stannade: " + (tmp / f"ai{n}.txt").read_text(encoding="utf-8", errors="replace")[-600:])

        # facit
        db = lagring.Databas(tmp / "e.db")
        slutlage = {}
        for kort in aktivt:
            u = next(x for x in anv if x.kort == kort)
            u.hamta()
            objekt = u.data.get("objekt") or []
            slutlage[kort] = u.data
            per = {}
            for o in objekt:
                if o.get("anm"):
                    per.setdefault(o["anm"], []).append(o)
            ids = [o.get("id") for o in objekt if o.get("id")]
            if len(ids) != len(set(ids)):
                brister.append(f"{kort}: dubbla id")
            for anm, lista in per.items():
                if len(lista) > 1:
                    brister.append(f"{kort}: {anm} finns {len(lista)} gånger")
            for x in (x for x in anv if x.kort == kort):
                for anm, plats in x.facit.items():
                    finns = per.get(anm, [{}])[0].get("x")
                    if finns != plats and finns not in x.osaker.get(anm, ()):
                        brister.append(f"{kort}: {anm} skulle ha x={plats}, har {finns}")
            for k2, n, _ in ai:
                if k2 == kort:
                    for anm in (tmp / f"ai{n}.txt").read_text(encoding="utf-8", errors="replace").split():
                        if anm.startswith(f"ai{n}-") and anm not in per:
                            brister.append(f"{kort}: {anm} lämnades in men saknas")
            if a.objekt and sum(1 for k in per if k.startswith("grund")) != a.objekt:
                brister.append(f"{kort}: grundobjekt saknas")
        for p in db.projekt():
            kort = Path(p["mapp"]).relative_to(tmp).parts[0]
            if kort in slutlage and db.las(p["id"]) != slutlage[kort]:
                brister.append(f"{kort}: databasen visar inte samma ritning som filen")
            h = db.historik(p["id"], 10 ** 6)
            if [r["nr"] for r in h] != list(range(len(h), 0, -1)):
                brister.append(f"{kort}: hål i historiken")
            for nr in random.Random(1).sample(range(1, len(h) + 1), min(10, len(h))):
                if db.las(p["id"], nr) is None:
                    brister.append(f"{kort}: version {nr} går inte att läsa")
        db.stang()
        c = sqlite3.connect(tmp / "e.db")
        if c.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            brister.append("databasen klarar inte integritetskontrollen")
        c.close()

        tider = sorted(t for u in anv for t in u.tider)
        fel = [f for u in anv for f in u.fel]
        ailam = sum(len((tmp / f"ai{n}.txt").read_text(encoding="utf-8", errors="replace").split()) for _, n, _ in ai)
        servlogg = (tmp / "server.log").read_text(encoding="utf-8", errors="replace")
        for l in (tmp).glob("nav_*.log"):
            servlogg += l.read_text(encoding="utf-8", errors="replace")
        varningar = [r for r in servlogg.splitlines() if "Varning" in r or "Traceback" in r or "Error" in r]
        res = {"anvandare": a.anvandare, "projekt": a.projekt, "ai": a.ai, "sekunder": a.sekunder, "objekt": a.objekt,
               "avbrott": avbrott, "sparningar": sum(u.kvitton for u in anv), "ai_inlamningar": ailam,
               "median_ms": round(statistics.median(tider) * 1000) if tider else None,
               "p95_ms": round(tider[int(len(tider) * 0.95)] * 1000) if tider else None,
               "max_ms": round(tider[-1] * 1000) if tider else None,
               "fel": len(fel), "feltyper": sorted({f[:120] for f in fel})[:6], "serverrader": sorted(set(varningar))[:8],
               "db_mb": round(sum(f.stat().st_size for f in tmp.glob("e.db*")) / 1e6, 1), "brister": brister[:15],
               "antal_brister": len(brister)}
        print(json.dumps(res, ensure_ascii=False), flush=True)
        return not brister
    finally:
        if server and server.p and server.p.poll() is None:
            server.dod()
        time.sleep(1)
        if not brister or not a.behall:
            shutil.rmtree(tmp, ignore_errors=True)
        else:
            print(f"Sparat för felsökning: {tmp}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("fil", type=Path, help="ett exempelprojekts elplan_projekt.json")
    for namn, std in (("anvandare", 30), ("projekt", 3), ("sekunder", 60), ("ai", 6), ("avbrott", 0), ("objekt", 0), ("fro", 1)):
        ap.add_argument(f"--{namn}", type=int, default=std)
    ap.add_argument("--behall", action="store_true", help="spara testmappen om något brister")
    a = ap.parse_args()
    a.fil = (a.fil / "elplan_projekt.json" if a.fil.is_dir() else a.fil).resolve()
    sys.exit(0 if kor(a) else 1)
