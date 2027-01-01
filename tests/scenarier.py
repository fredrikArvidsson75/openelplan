"""Scenarier: hela OpenElplan så som en ny användare och dennes AI kör det.

    python tests/scenarier.py                 alla
    python tests/scenarier.py --lista         namnen
    python tests/scenarier.py --bara paket    de vars namn innehåller «paket»

Repot kopieras först (utan egna projekt och regler), och varje scenario får en egen tom mapp som också är hemmapp: inget
skrivs utanför dem. Påhittade ritningar och mått. webb_-scenarierna styr en installerad Chrome eller Edge utan fönster och
kräver paketet websocket-client. ELPLAN_STRIKT=1 gör ett överhoppat scenario till ett fel.
"""
import argparse
import hashlib
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

import pymupdf as fitz

sys.path.insert(0, str(Path(__file__).resolve().parent))
import cdp  # noqa: E402

KALLA = Path(os.environ.get("ELPLAN_TEST_ROT") or Path(__file__).resolve().parent.parent)
ROT = PROGRAM = TESTRIT = None      # kopian som provas; sätts av kopiera_repo()
PRIVAT = {"mina_projekt", "mina_regler", "mitt_trad", "min_projektmall.json", "firma.json", "kabeltabeller_egna.py", "egna_symboler.json",
          ".venv", "verktyg", "__pycache__", ".git"}


def kopiera_repo(mal):
    """Repot som en nedladdare får det, utan det egna (projekt, regler, firma). Testerna skriver bara i kopian."""
    global ROT, PROGRAM, TESTRIT
    ROT = Path(mal) / "repo"
    shutil.copytree(KALLA, ROT, ignore=lambda d, namn: [n for n in namn if n in PRIVAT])
    PROGRAM, TESTRIT = ROT / "elplan" / "elplan.py", ROT / "exempel" / "testritningar"
SCENARIER = []


class Hoppad(Exception):
    pass


# LibreDWG ligger i den riktiga hemmappen; scenarierna byter hemmapp, så den slås upp här
LIBREDWG = os.environ.get("ELPLAN_LIBREDWG") or next(iter(sorted((Path.home() / "verktyg" / "libredwg").glob("*"), reverse=True)), None)


def scenario(f):
    SCENARIER.append(f)
    return f


def ledig_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Ctx:
    def __init__(self, tmp):
        self.tmp = Path(tmp)
        self.projekt = self.tmp / "mina_projekt"
        self.projekt.mkdir()
        self.uppdrag = self.tmp / "projekt"      # motsvarar repots projekt/, med exempelprojektet
        shutil.copytree(ROT / "projekt" / "exempel", self.uppdrag / "exempel")
        self.miljo = {**os.environ, "ELPLAN_UTAN_FOLJDER": "1", "ELPLAN_PROJEKT": str(self.uppdrag), "ELPLAN_MINA_PROJEKT": str(self.projekt),
                      "ELPLAN_EGNA_SYMBOLER": str(self.tmp / "egna_symboler.json"), "PYTHONUTF8": "1",
                      "USERPROFILE": str(self.tmp), "HOME": str(self.tmp), "ELPLAN_LIBREDWG": str(LIBREDWG or self.tmp / "inget")}

    # ---- kommandon
    def cli(self, *a, ok=True, tid=240):
        k = subprocess.run([sys.executable, str(PROGRAM), *map(str, a)], env=self.miljo, capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=tid, cwd=self.tmp)
        ut = k.stdout + k.stderr
        assert "Traceback" not in ut, f"{a[:3]} kraschade:\n{ut[-900:]}"
        if ok:
            assert k.returncode == 0, f"{a[:3]} gav kod {k.returncode}:\n{ut[-600:]}"
        else:
            assert k.returncode != 0, f"{a[:3]} skulle ha vägrats men gick igenom:\n{ut[-600:]}"
        return k.stdout if ok else ut

    def nytt(self, ritning=None, namn="Prov", *extra):
        self.cli("--nytt", ritning or TESTRIT / "block.dxf", "--namn", namn, *extra)
        filer = sorted(self.projekt.glob("*/elplan_projekt.json"), key=lambda p: p.stat().st_mtime)
        assert filer, "inget projekt skapades"
        return filer[-1].parent

    def pa(self, p, *a, **kw):
        return self.cli("--projekt", p, *a, **kw)

    def lagg_in(self, p, **data):
        f = self.tmp / "in.json"
        f.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        return self.pa(p, "--lagg-in", f)

    def lagenhet(self, namn="Lgh"):
        p = self.nytt(namn=namn)
        self.lagg_in(p, rum=[{"namn": "Sovrum", "kontur": [0, 0, 4000, 3000]}, {"namn": "Kök", "kontur": [4000, 0, 8000, 3000]},
                             {"namn": "Badrum", "kontur": [8000, 0, 10000, 3000]}],
                     objekt=[{"typ": "central", "x": 300, "y": 100}, {"typ": "uttag_dubbel", "x": 1500, "y": 100, "grupp": "G1"},
                             {"typ": "uttag_dubbel", "x": 5000, "y": 100, "grupp": "G2"}, {"typ": "brytare", "x": 2500, "y": 100, "grupp": "G3"},
                             {"typ": "lamputtag", "x": 2000, "y": 1500, "grupp": "G3"}, {"typ": "datauttag", "x": 3500, "y": 100}],
                     grupper={"G1": {"sakring": "10"}, "G2": {"sakring": "16"}, "G3": {"sakring": "10"}})
        return p

    # ---- filer
    @staticmethod
    def arbete(p, namn):
        traffar = list(Path(p).rglob(namn))
        assert traffar, f"{namn} finns inte i {Path(p).name}"
        return traffar[0]

    def placering(self, p):
        return json.loads(self.arbete(p, "placering.json").read_text(encoding="utf-8"))

    # ---- server
    def server(self, p):
        return Server(self, p)


class Server:
    def __init__(self, ctx, p):
        self.ctx, self.p, self.port = ctx, p, ledig_port()

    def __enter__(self):
        self.logg = open(self.ctx.tmp / f"server{self.port}.log", "w", encoding="utf-8")
        self.proc = subprocess.Popen([sys.executable, str(PROGRAM), "--projekt", str(self.p), "--port", str(self.port), "--ingen-webblasare"],
                                     env=self.ctx.miljo, stdout=self.logg, stderr=subprocess.STDOUT, cwd=self.ctx.tmp)
        for _ in range(120):
            try:
                self.anrop("/")
                return self
            except OSError:
                assert self.proc.poll() is None, "servern avslutades: " + self.text()[-600:]
                time.sleep(0.25)
        raise AssertionError("servern svarade inte på 30 s")

    def __exit__(self, *a):
        self.proc.terminate()
        self.proc.wait(timeout=20)
        self.logg.close()

    def text(self):
        self.logg.flush()
        return Path(self.logg.name).read_text(encoding="utf-8", errors="replace")

    def anrop(self, vag, data=None, rå=None, huvud=None):
        """(status, kropp). Ett svar med felkod är ett svar; en bruten anslutning är ett undantag."""
        kropp = rå if rå is not None else None if data is None else json.dumps(data).encode()
        r = urllib.request.Request(f"http://127.0.0.1:{self.port}{vag}", kropp, {"Content-Type": "application/json", **(huvud or {})})
        try:
            with urllib.request.urlopen(r, timeout=120) as s:
                return s.status, s.read()
        except urllib.error.HTTPError as e:
            return e.code, e.read()

    def js(self, vag, data=None, kod=200, **kw):
        status, kropp = self.anrop(vag, data, **kw)
        assert status == kod, f"{vag}: {status} i stället för {kod}: {kropp[:300]!r}"
        return json.loads(kropp)


def pdf_text(f):
    with fitz.open(f) as d:
        return "\n".join(s.get_text() for s in d)


def ritning_pdf(mal, mm_bred=10000, mm_hog=6000, skala=50):
    """En rektangel med kända verkliga mått, ritad i given skala, plus några väggar så att den inte ser skannad ut."""
    pt = 72 / 25.4 / skala
    d = fitz.open()
    s = d.new_page(width=842, height=595)
    x0, y0 = 100, 100
    s.draw_rect(fitz.Rect(x0, y0, x0 + mm_bred * pt, y0 + mm_hog * pt))
    for i in range(1, 60):
        s.draw_line((x0 + i * 5, y0), (x0 + i * 5, y0 + 10))
    d.save(mal)
    return x0, y0, x0 + mm_bred * pt, y0 + mm_hog * pt


HELA = "50,50,800,560"


def vaggar_bredd(p):
    """Bredd och höjd i mm på det längsta i underlaget."""
    bak = json.loads(Ctx.arbete(p, "bakgrund.json").read_text(encoding="utf-8"))
    xs, ys = [], []

    def samla(v):
        if isinstance(v, list) and len(v) >= 2 and all(isinstance(t, (int, float)) for t in v[:2]) and len(v) == 2:
            xs.append(v[0])
            ys.append(v[1])
        elif isinstance(v, (list, dict)):
            for t in (v.values() if isinstance(v, dict) else v):
                samla(t)

    samla(bak["figurer"])
    return (max(xs) - min(xs), max(ys) - min(ys), min(xs), min(ys)) if xs else (0, 0, 0, 0)


# ================================================================ start
@scenario
def start_exempelprojektet(c):
    """README: exempelprojektet öppnas, sidan och alla läsanrop svarar utan serverfel."""
    p = c.tmp / "exempel"
    shutil.copytree(ROT / "projekt" / "exempel", p)
    with c.server(p) as s:
        fel = []
        assert s.js("/api/projekt")["har_karta"] == (ROT / "elplan" / "systemkarta.html").exists()
        for v in ("/", "/api/placering", "/api/bakgrund", "/api/symboler", "/api/projekt", "/api/mobler", "/api/tb", "/api/krav",
                  "/api/regelvy", "/api/egenkontroll", "/api/mtime", "/oversikt", "/egenkontroll", "/krav", "/karta", "/3d",
                  "/api/3d/status", "/api/modell/lista", "/api/stallverk/katalog", "/api/uppdrag/info", "/blad/enlinje.pdf",
                  "/blad/kabellista.pdf", "/blad/stallverk.pdf", "/blad/huvudledning.pdf", "/blad/ljusberakning.pdf", "/finns/inte"):
            status, kropp = s.anrop(v)
            if status >= 500:
                fel.append(f"{v}: {status} {kropp[:150]!r}")
        assert not fel, "\n".join(fel)
        assert "Traceback" not in s.text(), s.text()[-600:]


@scenario
def start_alla_skarmanrop(c):
    """De beräkningar sidan gör medan man ritar svarar för en lägenhet."""
    p = c.lagenhet()
    with c.server(p) as s:
        data = s.js("/api/placering")["data"]
        fel = []
        for v, extra in [("/api/rutter", {}), ("/api/tjockisar", {}), ("/api/etiketter", {}), ("/api/material", {}),
                         ("/api/kabellista", {}), ("/api/losa_trad", {}), ("/api/littera", {}), ("/api/handlingar", {}),
                         ("/api/ljus", {}), ("/api/gruppera", {}), ("/api/gruppera_belysning", {}), ("/api/gruppera_styrning", {}),
                         ("/api/metadata", {"i": 1})]:
            status, kropp = s.anrop(v, {"data": data, **extra})
            if status >= 500:
                fel.append(f"{v}: {status} {kropp[:200]!r}")
        assert not fel, "\n".join(fel)


@scenario
def start_tomt_projekt_alla_kommandon(c):
    """Ett nytt projekt utan något inlagt: varje kommando ger ett svar eller ett begripligt fel, ingen krasch."""
    p = c.nytt()
    fel = []
    for a in (["--kontroll"], ["--export"], ["--material"], ["--symboler"], ["--regler"], ["--fragor"], ["--innehall"], ["--dorrar", "--torr"],
              ["--kopplingar"], ["--effekt"], ["--ljusrum"], ["--nodljus"], ["--gruppkabel"], ["--maxa"], ["--fokus"], ["--underlag"],
              ["--underlag"], ["--placera-torr"], ["--skap-torr"], ["--klasskoder-torr"], ["--rikta", "alla"], ["--varfor", "XD102-01"],
              ["--granskning"]):
        k = subprocess.run([sys.executable, str(PROGRAM), "--projekt", str(p), *a], env=c.miljo, capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=240)
        ut = k.stdout + k.stderr
        if "Traceback" in ut:
            fel.append(f"{' '.join(a)}: {ut.strip().splitlines()[-1][:200]}")
    assert not fel, "\n".join(fel)


@scenario
def start_utan_exempelprojektet(c):
    """Den som tagit bort projekt/exempel kan fortfarande lägga upp ett projekt, och sidan kommer upp utan något projekt."""
    shutil.rmtree(c.uppdrag / "exempel")
    c.cli("--help")
    p = c.nytt()
    c.pa(p, "--kontroll")
    shutil.rmtree(c.projekt)
    port = ledig_port()
    proc = subprocess.Popen([sys.executable, str(PROGRAM), "--port", str(port), "--ingen-webblasare"], env=c.miljo, cwd=c.tmp,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for v in ("/", "/api/projekt", "/api/bakgrund", "/api/placering", "/api/symboler"):
            for _ in range(120):
                try:
                    with urllib.request.urlopen(f"http://127.0.0.1:{port}{v}", timeout=30) as r:
                        assert r.status == 200
                    break
                except urllib.error.HTTPError as e:
                    raise AssertionError(f"tom start: {v} gav {e.code}: {e.read()[:200]!r}")
                except OSError:
                    assert proc.poll() is None, "servern utan projekt avslutades"
                    time.sleep(0.25)
    finally:
        proc.terminate()
        proc.wait(timeout=20)


@scenario
def start_fel_projektsokvag(c):
    """Fel sökväg och trasig projektfil ger ett begripligt fel."""
    c.cli("--projekt", c.tmp / "finns_inte", "--kontroll", ok=False)
    t = c.tmp / "trasig"
    t.mkdir()
    (t / "elplan_projekt.json").write_text("{inte json", encoding="utf-8")
    c.cli("--projekt", t, "--kontroll", ok=False)


# ================================================================ underlag
@scenario
def underlag_dxf_matt_i_mm(c):
    p = c.nytt(TESTRIT / "block.dxf", "Block")
    b, h, _, _ = vaggar_bredd(p)
    assert 11000 < b < 13000 and 7000 < h < 9000, (b, h)


@scenario
def underlag_dxf_meter(c):
    p = c.nytt(TESTRIT / "meter.dxf", "Meter")
    b, h, _, _ = vaggar_bredd(p)
    assert 2000 < b < 200000, f"meterritningen blev {b:.0f} x {h:.0f} mm"


@scenario
def underlag_dxf_kartkoordinater(c):
    """Stora koordinater behålls, och exporten ligger kvar i dem."""
    p = c.nytt(TESTRIT / "kartkoordinater.dxf", "Karta")
    b, h, x0, y0 = vaggar_bredd(p)
    assert abs(x0) > 10000 or abs(y0) > 10000, (x0, y0)
    c.lagg_in(p, objekt=[{"typ": "uttag_dubbel", "x": x0 + b / 2, "y": y0 + h / 2}])
    c.pa(p, "--export")
    dxf = c.arbete(p, "*_El_plan_prelim.dxf").read_text(encoding="utf-8", errors="replace").split()
    assert any(t.replace(".", "", 1).lstrip("-").isdigit() and abs(float(t) - (x0 + b / 2)) < 2000 for t in dxf), "objektet ligger inte i filens koordinater"


@scenario
def underlag_dxf_saknad_referens(c):
    ut = c.cli("--nytt", TESTRIT / "referens-saknas.dxf", "--namn", "Ref", ok=False)
    assert "modell.dwg" in ut, "användaren får inte veta vilken fil som saknas:\n" + ut[-600:]


@scenario
def underlag_pdf_skala(c):
    f = c.tmp / "plan.pdf"
    ritning_pdf(f)
    p = c.nytt(f, "Pdf", "--skala", "50", "--visa-pt", HELA)
    b, h, _, _ = vaggar_bredd(p)
    assert abs(b - 10000) < 50 and abs(h - 6000) < 50, f"10 x 6 m blev {b:.0f} x {h:.0f} mm"


@scenario
def underlag_pdf_kalibrering(c):
    f = c.tmp / "plan.pdf"
    x0, y0, x1, _ = ritning_pdf(f)
    p = c.nytt(f, "Kal", "--kal", f"{x0},{y0},{x1},{y0},10000", "--visa-pt", HELA)
    b, h, _, _ = vaggar_bredd(p)
    assert abs(b - 10000) < 60, f"10 m blev {b:.0f} mm"


@scenario
def underlag_pdf_utan_skala_vagras(c):
    f = c.tmp / "plan.pdf"
    ritning_pdf(f)
    ut = c.cli("--nytt", f, "--namn", "X", ok=False)
    assert "skala" in ut.lower() and not any(c.projekt.glob("*/elplan_projekt.json")), ut


@scenario
def underlag_orimliga_varden_vagras(c):
    f = c.tmp / "plan.pdf"
    ritning_pdf(f)
    for extra in (["--skala", "0"], ["--skala", "-50"], ["--skala", "50", "--visa-pt", "1,2"], ["--skala", "50", "--visa-pt", "a,b,c,d"],
                  ["--kal", "1,1,1,1,0", "--visa-pt", HELA], ["--skala", "50", "--ritningsskala", "0.1", "--visa-pt", HELA]):
        c.cli("--nytt", f, "--namn", "X", *extra, ok=False)
    assert not any(c.projekt.glob("*/elplan_projekt.json")), "ett projekt blev kvar efter ett vägrat försök"


@scenario
def underlag_trasiga_filer(c):
    for namn, data in (("tom.dxf", b""), ("skrap.dxf", b"hej\nhopp\n" * 50), ("tom.pdf", b""), ("halv.pdf", b"%PDF-1.7\n%skrap"),
                       ("text.txt", b"inte en ritning"), ("bild.dwg", b"AC1032" + b"\0" * 100)):
        f = c.tmp / namn
        f.write_bytes(data)
        c.cli("--nytt", f, "--namn", "X", "--skala", "50", "--visa-pt", HELA, ok=False)
    c.cli("--nytt", c.tmp / "finns_inte.dxf", "--namn", "X", ok=False)
    kvar = list(c.projekt.glob("*/elplan_projekt.json"))
    assert not kvar, f"projekt blev kvar: {kvar}"


@scenario
def underlag_via_webben(c):
    """Uppladdning och bygge genom serverns anrop, som knappen Nytt projekt."""
    p = c.nytt(namn="Forsta")
    f = c.tmp / "plan.pdf"
    x0, y0, x1, y1 = ritning_pdf(f)
    with c.server(p) as s:
        up = json.loads(s.anrop("/api/underlag/ladda", rå=f.read_bytes(), huvud={"X-Filnamn": "plan.pdf"})[1])
        assert up.get("id"), up
        svar = s.js("/api/underlag/bygg", {"id": up["id"], "namn": "Webbprojekt", "skala": 50, "visa_pt": [x0 - 10, y0 - 10, x1 + 10, y1 + 10]})
        assert "Webbprojekt" in json.dumps(svar, ensure_ascii=False), svar
        assert (c.projekt / "Webbprojekt" / "elplan_projekt.json").exists()
        s.js("/api/underlag/bygg", {"id": up["id"], "namn": "Webbprojekt", "skala": 50, "visa_pt": [x0, y0, x1, y1]}, kod=400)
        for data, namn in ((b"skrap", "x.pdf"), (b"", "tom.dxf")):
            assert s.anrop("/api/underlag/ladda", rå=data, huvud={"X-Filnamn": namn})[0] == 400


# ================================================================ namn och mappar
@scenario
def namn_svenska_tecken_och_mellanslag(c):
    p = c.lagenhet("Östra Ängen, hus Å")
    c.pa(p, "--export")
    c.pa(p, "--leverans", "--skede", "BH")
    assert "ÖSTRA ÄNGEN" in pdf_text(c.arbete(p, "Kraft*.pdf")).upper()


@scenario
def namn_otillatna_tecken(c):
    """Snedstreck, kolon, punkter och mycket långa namn hamnar aldrig utanför projektmappen."""
    for namn in ("Hus A/B: etapp 2?", "..\\..\\utanfor", "CON", "A" * 120):
        k = subprocess.run([sys.executable, str(PROGRAM), "--nytt", str(TESTRIT / "block.dxf"), "--namn", namn], env=c.miljo,
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=200)
        assert "Traceback" not in k.stdout + k.stderr, f"{namn[:30]}: {(k.stdout + k.stderr)[-500:]}"
    ute = [f for f in c.tmp.rglob("elplan_projekt.json") if c.projekt not in f.parents and c.uppdrag not in f.parents]
    assert not ute, ute


@scenario
def namn_samma_tva_ganger(c):
    p = c.lagenhet("Samma")
    fore = c.arbete(p, "placering.json").read_bytes()
    c.cli("--nytt", TESTRIT / "block.dxf", "--namn", "Samma", ok=False)
    assert c.arbete(p, "placering.json").read_bytes() == fore


@scenario
def mapp_struktur_och_lasmig(c):
    p = c.nytt()
    text = (p / "LÄS MIG.md").read_text(encoding="utf-8")
    mall = json.loads((ROT / "elplan" / "projektmall.json").read_text(encoding="utf-8"))
    for roll, mapp in mall["roller"].items():
        assert (p / mapp).is_dir() and mapp in text, f"{roll}: {mapp}"
    assert c.arbete(p, "block.dxf").parent == p / mall["roller"]["underlag"]


@scenario
def mapp_flyttad(c):
    """Hela projektmappen kan flyttas och döpas om."""
    p = c.lagenhet()
    ny = c.tmp / "flyttad hit" / "Annat namn"
    ny.parent.mkdir()
    shutil.move(str(p), str(ny))
    c.pa(ny, "--export")
    assert list(ny.rglob("*_El_plan_prelim.pdf")) and not p.exists()


@scenario
def mapp_gammalt_platt_projekt(c):
    """Ett projekt från före mappstrukturen fungerar oförändrat, också granskning."""
    p = c.tmp / "platt"
    shutil.copytree(ROT / "projekt" / "exempel", p)
    fore = {f.name for f in p.iterdir()}
    c.lagg_in(p, objekt=[{"typ": "uttag1", "x": 3000, "y": 3000}])
    c.pa(p, "--export")
    assert (p / "placering.json").exists() and "bakgrund.json" in fore
    assert not (p / "4 Genomförande").exists()


# ================================================================ projektering
@scenario
def projektering_lagenhet(c):
    p = c.lagenhet()
    ut = json.loads(c.pa(p, "--kontroll"))
    assert {"losa_tradar", "varningar", "inte_kontrollerat"} <= set(ut)
    c.pa(p, "--rikta", "alla")
    pl = c.placering(p)
    assert len(pl["objekt"]) == 6 and len({o["id"] for o in pl["objekt"]}) == 6, "id saknas eller är dubbla"
    assert all(abs(o["x"]) < 20000 and abs(o["y"]) < 20000 for o in pl["objekt"])


@scenario
def projektering_lagg_in_fel(c):
    """Fel indata stoppar allt: inget halvt sparat."""
    p = c.lagenhet()
    fore = c.arbete(p, "placering.json").read_bytes()
    for data in ({"objekt": [{"typ": "uttag_dubbel", "x": 1, "y": 2}, {"typ": "finns_inte", "x": 1, "y": 2}]},
                 {"objekt": [{"typ": "uttag_dubbel"}]}, {"objekt": [{"typ": "uttag_dubbel", "x": "1000", "y": 0}]},
                 {"rum": [{"namn": "R", "kontur": [1, 2]}]}, {"rum": [{"namn": "R", "kontur": ["a", "b", "c", "d"]}]},
                 {"objekt": "fel"}, ["lista"], {"grupper": []}, {"grupper": {"G1": "10"}}):
        f = c.tmp / "fel.json"
        f.write_text(json.dumps(data), encoding="utf-8")
        k = subprocess.run([sys.executable, str(PROGRAM), "--projekt", str(p), "--lagg-in", str(f)], env=c.miljo, capture_output=True,
                           text=True, encoding="utf-8", errors="replace", timeout=120)
        assert "Traceback" not in k.stdout + k.stderr, f"{data}: {(k.stdout + k.stderr).strip().splitlines()[-1][:200]}"
        assert k.returncode != 0, f"{data} togs emot"
    assert c.arbete(p, "placering.json").read_bytes() == fore, "placeringen ändrades"


@scenario
def projektering_handredigerad_placering(c):
    """En AI eller människa skriver i placering.json: saknade fält och null får inte fälla exporten."""
    p = c.nytt()
    f = c.arbete(p, "bakgrund.json").with_name("placering.json")
    fel = []
    for data in ({"objekt": None, "grupper": None, "meta": None}, {}, {"objekt": [{"typ": "okand_sak", "x": 1, "y": 2}]},
                 {"objekt": [{"typ": "uttag_dubbel", "x": 100, "y": 100}], "meta": {"rum": None, "hojder": None}},
                 {"objekt": [{"typ": "uttag_dubbel", "x": 100, "y": 100, "grupp": "saknas", "rot": None}], "grupper": {}},
                 {"objekt": [{"typ": "uttag_dubbel"}]}, {"objekt": [{"typ": "uttag_dubbel", "x": 100, "y": 100}]}, {"meta": {}}):
        f.write_text(json.dumps(data), encoding="utf-8")
        for flagga in ("--kontroll", "--export"):
            k = subprocess.run([sys.executable, str(PROGRAM), "--projekt", str(p), flagga], env=c.miljo, capture_output=True, text=True,
                               encoding="utf-8", errors="replace", timeout=200)
            if "Traceback" in k.stdout + k.stderr:
                fel.append(f"{flagga} {json.dumps(data)[:90]}: {(k.stdout + k.stderr).strip().splitlines()[-1][:150]}")
    f.write_text("{halv", encoding="utf-8")
    k = subprocess.run([sys.executable, str(PROGRAM), "--projekt", str(p), "--export"], env=c.miljo, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=200)
    assert k.returncode != 0 and f.read_text(encoding="utf-8") == "{halv", "trasig placering skrevs över eller togs emot"
    assert not fel, "\n".join(fel)


@scenario
def projektering_alla_symboler(c):
    """Varje symbol i biblioteket går att placera, rita och exportera."""
    p = c.nytt()
    syms = json.loads((ROT / "elplan" / "symboler.json").read_text(encoding="utf-8"))
    syms = syms.get("symboler", syms) if isinstance(syms, dict) else syms
    obj = [{"typ": s["id"], "x": 500 + 1000 * (i % 11), "y": 500 + 900 * (i // 11)} for i, s in enumerate(syms)]
    c.lagg_in(p, objekt=obj)
    c.pa(p, "--export")
    c.pa(p, "--material")
    c.pa(p, "--kontroll")
    assert len(c.placering(p)["objekt"]) == len(syms)


@scenario
def projektering_egna_regler(c):
    """mina_regler ändrar svaret; en trasig regelfil varnar men stoppar inte."""
    regler = ROT / "mina_regler"
    if regler.exists() and any(regler.glob("*.json")):
        raise Hoppad("mina_regler har redan egna filer")
    p = c.lagenhet()
    fore = c.pa(p, "--kontroll")
    fanns = regler.exists()
    regler.mkdir(exist_ok=True)
    try:
        (regler / "prov.json").write_text(json.dumps({"punkter": [{"id": "ALLA-UTT-1", "antal": {"fast": 9}}]}), encoding="utf-8")
        efter = c.pa(p, "--kontroll")
        assert efter != fore and "9" in efter, "egen regel syns inte i kontrollen"
        for skrap in ("{halv", '{"punkter": [{"id": "ALLA-UTT-1", "antal": {"formel": "__import__(1)"}}]}', '{"punkter": "fel"}',
                      '{"regler": [{"id": "finns.inte", "vad": "matt", "varde": "x"}]}', "[]"):
            (regler / "prov.json").write_text(skrap, encoding="utf-8")
            c.pa(p, "--kontroll")
    finally:
        (regler / "prov.json").unlink(missing_ok=True)
        if not fanns:
            regler.rmdir()


@scenario
def projektering_inga_pahittade_kabelvarden(c):
    """Med tomma kabeltabeller får --gruppkabel inte föreslå en area."""
    p = c.lagenhet()
    c.pa(p, "--gruppkabel", "--skriv")
    kablar = {g: v.get("kabel") for g, v in c.placering(p)["grupper"].items() if v.get("kabel")}
    assert not kablar, f"kabel sattes utan tabell: {kablar}"


@scenario
def projektering_stort(c):
    """40 rum och 600 objekt: exporten blir klar inom rimlig tid."""
    p = c.nytt()
    rum = [{"namn": f"Kontor {i + 1}", "kontur": [3000 * (i % 8), 3000 * (i // 8), 3000 * (i % 8) + 2900, 3000 * (i // 8) + 2900]} for i in range(40)]
    obj = [{"typ": ("uttag_dubbel", "datauttag", "lamputtag")[i % 3], "x": rum[i % 40]["kontur"][0] + 200 + (i // 40) * 170,
            "y": rum[i % 40]["kontur"][1] + 100, "grupp": f"G{i % 24 + 1}"} for i in range(600)]
    c.lagg_in(p, rum=rum, objekt=obj, grupper={f"G{i + 1}": {"sakring": "10"} for i in range(24)})
    t = time.time()
    c.pa(p, "--export", tid=900)
    c.tider = f"export {time.time() - t:.0f} s"
    t = time.time()
    c.pa(p, "--kontroll", tid=900)
    c.tider += f", kontroll {time.time() - t:.0f} s"
    assert time.time() - t < 300


# ================================================================ utdata
@scenario
def utdata_pdf_dxf_metadata(c):
    p = c.lagenhet()
    c.pa(p, "--export", "--sb11")
    text = pdf_text(c.arbete(p, "*_El_plan_prelim.pdf")).upper()
    assert "LGH" in text and "FÖRKLARINGAR" in text, text[:300]
    assert "DIN BYRÅ" in text or "DITT NAMN" in text, "namnrutan saknar platshållarna"
    for fel in ("SBKB", "SÖDRA BOHUS", "FREDRIK"):
        assert fel not in text, f"«{fel}» står i en ny användares ritning"
    dxf = c.arbete(p, "*_El_plan_prelim.dxf").read_text(encoding="utf-8", errors="replace")
    assert "ENTITIES" in dxf and dxf.rstrip().endswith("EOF")
    md = json.loads(c.arbete(p, "*_metadata.json").read_text(encoding="utf-8"))
    assert "elplan-metadata" in json.dumps(md)[:400], list(md)[:6]


@scenario
def utdata_dxf_tillbaka_in(c):
    """Den exporterade DXF:en går att läsa in igen som underlag."""
    p = c.lagenhet()
    c.pa(p, "--export")
    q = c.nytt(c.arbete(p, "*_El_plan_prelim.dxf"), "Igen")
    assert vaggar_bredd(q)[0] > 0


@scenario
def utdata_ifc(c):
    try:
        import ifcopenshell  # noqa: F401
    except ImportError:
        raise Hoppad("ifcopenshell är inte installerat (valfritt tillägg)")
    p = c.lagenhet()
    with c.server(p) as s:
        status, kropp = s.anrop("/api/ifc_export", {})
        assert status == 200, kropp[:400]
    f = c.arbete(p, "*.ifc")
    import ifcopenshell as i
    assert len(i.open(str(f)).by_type("IfcElement")) >= 5


@scenario
def utdata_egen_symbol(c):
    (c.tmp / "egna_symboler.json").write_text(json.dumps({"symboler": [{"id": "kamera", "namn": "Kamera", "kategori": "tele", "lager": "E-TELE",
                                                                        "geom": [["c", 0, 0, 1.5]]}]}), encoding="utf-8")
    p = c.nytt()
    c.lagg_in(p, objekt=[{"typ": "kamera", "x": 3000, "y": 3000}])
    c.pa(p, "--export")
    assert "Kamera" in pdf_text(c.arbete(p, "*_El_plan_prelim.pdf"))
    (c.tmp / "egna_symboler.json").write_text("{halv", encoding="utf-8")
    # utan den egna symbolen får kameran den inbyggdas namn: ett utlämnat namn byts inte utan godkännande
    assert "Namn har ändrats" in c.pa(p, "--export", ok=False)
    c.pa(p, "--export", "--godkann-namn")


@scenario
def utdata_firma_json(c):
    """firma.exempel.json går att läsa (mallen användaren kopierar)."""
    json.loads((ROT / "elplan" / "firma.exempel.json").read_text(encoding="utf-8-sig"))


# ================================================================ paket
def leveransmappar(p):
    return sorted(x for x in (p / "6 Leverans").iterdir() if x.is_dir())


def avtryck(mapp):
    return {f.relative_to(mapp).as_posix(): hashlib.md5(f.read_bytes()).hexdigest() for f in mapp.rglob("*") if f.is_file()}


@scenario
def paket_granskning_tva_ganger(c):
    p = c.lagenhet()
    c.pa(p, "--granskning")
    g = p / "5 Granskning" / "Intern Granskning"
    forsta = {f.name for f in g.glob("*.pdf")}
    time.sleep(1.1)
    c.pa(p, "--granskning")
    assert {f.name for f in g.glob("*.pdf")} == forsta
    assert {f.name for f in (g / "old").rglob("*.pdf")} == forsta, "förra omgången finns inte i old"
    assert not (c.placering(p)["meta"].get("stampeldatum")), "granskning stämplade ritningen"


@scenario
def paket_leverans_tva_ganger(c):
    p = c.lagenhet()
    c.pa(p, "--leverans", "--skede", "BH")
    forsta = leveransmappar(p)[0]
    fore = avtryck(forsta)
    stampel = c.placering(p)["meta"]["stampeldatum"]
    c.lagg_in(p, objekt=[{"typ": "uttag_dubbel", "x": 7000, "y": 100}])
    c.pa(p, "--leverans", "--skede", "BH")
    assert len(leveransmappar(p)) == 2 and avtryck(forsta) == fore, "första leveransen ändrades"
    assert c.placering(p)["meta"]["stampeldatum"] == stampel
    for z in (p / "6 Leverans").glob("*.zip"):
        with zipfile.ZipFile(z) as zf:
            assert zf.testzip() is None and any(n.startswith("Handlingsförteckning") for n in zf.namelist()), zf.namelist()
    assert (p / "LEVERANSLOGG.md").read_text(encoding="utf-8").count("skapat, inte skickat") == 2


@scenario
def paket_stampeldatum_ligger_kvar(c):
    p = c.lagenhet()
    f = c.arbete(p, "placering.json")
    pl = c.placering(p)
    pl["meta"]["stampeldatum"] = "2020-01-02"
    f.write_text(json.dumps(pl), encoding="utf-8")
    c.pa(p, "--leverans", "--skede", "BH")
    assert c.placering(p)["meta"]["stampeldatum"] == "2020-01-02"
    assert "2020-01-02" in pdf_text(c.arbete(leveransmappar(p)[0], "Kraft*.pdf"))


@scenario
def paket_godkand_tar_bort_strecket(c):
    p = c.lagenhet()
    ut = c.pa(p, "--leverans", "--skede", "BH")
    assert "överstruken" in ut, ut
    ut = c.pa(p, "--leverans", "--skede", "BH", "--status", "Godkänd")
    assert "överstruken" not in ut, ut


@scenario
def paket_egen_mall(c):
    """min_projektmall.json ersätter strukturen; en felaktig mall vägras utan att något skapas utanför."""
    egen = ROT / "min_projektmall.json"
    if egen.exists():
        raise Hoppad("det finns redan en min_projektmall.json")
    try:
        egen.write_text(json.dumps({"roller": {"underlag": "in", "arbetsfiler": "jobb", "utskrifter": "ut", "granskning": "koll", "leverans": "skickat"}}), encoding="utf-8")
        p = c.lagenhet("Egen")
        c.pa(p, "--leverans", "--skede", "BH")
        assert list((p / "skickat").glob("*.zip")) and not (p / "6 Leverans").exists()
        bra = {r: r for r in ("underlag", "arbetsfiler", "utskrifter", "granskning", "leverans")}
        for skrap in ("{halv", "[]", '{"roller": {}}', json.dumps({"roller": {**bra, "underlag": "../ute"}}),
                      json.dumps({"roller": {**bra, "underlag": "C:/ute" if os.name == "nt" else "//ute"}}), json.dumps({"roller": {**bra, "underlag": "/ute"}}),
                      json.dumps({"roller": {**bra, "underlag": 5}})):
            egen.write_text(skrap, encoding="utf-8")
            c.cli("--nytt", TESTRIT / "block.dxf", "--namn", "Fel", ok=False)
            assert not (c.projekt / "Fel" / "elplan_projekt.json").exists() and not (c.projekt / "ute").exists(), skrap
    finally:
        egen.unlink(missing_ok=True)


@scenario
def paket_fel_mitt_i(c):
    """Går paketet inte att skriva blir inget halvt kvar och placeringen är orörd."""
    p = c.lagenhet()
    lev = p / "6 Leverans"
    lev.rmdir()
    lev.write_text("en fil där mappen ska ligga", encoding="utf-8")
    fore = c.arbete(p, "placering.json").read_bytes()
    c.pa(p, "--leverans", "--skede", "BH", ok=False)
    assert c.arbete(p, "placering.json").read_bytes() == fore, "stämpeldatum sattes fast inget paket skrevs"


# ================================================================ server
@scenario
def server_spara_och_las(c):
    p = c.lagenhet()
    with c.server(p) as s:
        nu = s.js("/api/placering")
        nu["data"]["objekt"].append({"typ": "uttag1", "x": 6000, "y": 100, "rot": 0, "grupp": "G2"})
        svar = s.js("/api/placering", {"data": nu["data"], "mtime": nu["mtime"]})
        assert len(s.js("/api/placering")["data"]["objekt"]) == 7
        s.js("/api/placering", {"data": nu["data"], "mtime": nu["mtime"]}, kod=409)
        s.js("/api/placering", {"data": nu["data"]}, kod=409)
        assert svar["mtime"] != nu["mtime"]


@scenario
def server_gammal_flik_exporterar(c):
    """AI:n lägger in saker medan sidan är öppen. Export från den gamla sidan får inte skriva över dem."""
    p = c.lagenhet()
    with c.server(p) as s:
        gammal = s.js("/api/placering")
        time.sleep(0.05)
        c.lagg_in(p, objekt=[{"typ": "uttag_dubbel", "x": 7000, "y": 100}])
        s.anrop("/api/export", {"data": gammal["data"], "mtime": gammal["mtime"]})
        assert len(c.placering(p)["objekt"]) == 7, "exporten skrev över det AI:n lade in"
        s.anrop("/api/paket", {"data": gammal["data"], "mtime": gammal["mtime"], "sort": "granskning"})
        assert len(c.placering(p)["objekt"]) == 7, "paketet skrev över det AI:n lade in"


@scenario
def server_skrap_in(c):
    """Fel indata till varje skrivande anrop ger ett svar (inte en bruten anslutning) och sparar ingenting."""
    p = c.lagenhet()
    with c.server(p) as s:
        fore = c.arbete(p, "placering.json").read_bytes()
        mt = s.js("/api/mtime")
        mt = mt.get("mtime", mt) if isinstance(mt, dict) else mt
        for v in ("/api/placering", "/api/export", "/api/paket", "/api/projekt/byt", "/api/underlag/bygg", "/api/material", "/api/kabelberakning",
                  "/api/egenkontroll/satt", "/api/tb/bygg", "/api/finns_inte"):
            for rå in (b"{halv", b"[]", b"{}", b'{"data": "x", "mtime": %d}' % mt, b'{"data": [], "mtime": %d}' % mt):
                if v in ("/api/export", "/api/tb/bygg") and rå == b"{}":
                    continue
                status, kropp = s.anrop(v, rå=rå)
                assert status in (200, 400, 404, 409, 500), (v, rå, status)
        assert c.arbete(p, "placering.json").read_bytes() == fore, "skräp sparades i placeringen"
        assert s.js("/api/placering")["data"]["objekt"], "servern svarar inte längre"


@scenario
def server_andra_sajter_stangs_ute(c):
    p = c.lagenhet()
    with c.server(p) as s:
        for huvud in ({"Origin": "http://elak.example"}, {"Host": "elak.example"}, {"Origin": "null"}):
            assert s.anrop("/api/placering", huvud=huvud)[0] == 403, huvud
            assert s.anrop("/api/export", {}, huvud=huvud)[0] == 403, huvud
        for v in ("/../../elplan.py", "/api/underlag/bild?id=../../../secret", "/api/modell/data?fil=C:/Windows/win.ini",
                  "/api/underlag/byt/ny?id=..%2F..%2Fx"):
            status, kropp = s.anrop(v)
            assert status != 200 or b"[fonts]" not in kropp, v


@scenario
def server_byta_projekt(c):
    c.lagenhet("Ett")
    p = c.lagenhet("Tva")
    with c.server(p) as s:
        lista = s.js("/api/projekt")["lista"]
        andra = next(x for x in lista if x.get("id") == "Ett")
        s.js("/api/projekt/byt", {"id": andra["id"]})
        assert s.js("/api/placering")["data"]["objekt"]
        s.js("/api/projekt/byt", {"id": "../../x"}, kod=400)


@scenario
def server_tva_samtidiga_sparningar(c):
    from concurrent.futures import ThreadPoolExecutor
    p = c.lagenhet()
    with c.server(p) as s:
        nu = s.js("/api/placering")
        with ThreadPoolExecutor(8) as pool:
            svar = list(pool.map(lambda i: s.anrop("/api/placering", {"data": nu["data"], "mtime": nu["mtime"]})[0], range(8)))
        assert svar.count(200) == 1 and svar.count(409) == 7, svar
        assert s.js("/api/placering")["data"]["objekt"]


# ================================================================ byte av underlag
@scenario
def underlag_byte(c):
    """Ny revision av underlaget, DXF och PDF: placeringen ligger kvar och förra bakgrunden sparas."""
    f = c.tmp / "plan.pdf"
    ritning_pdf(f)
    for namn, p, ny, val in (("dxf", c.lagenhet("Dxf"), TESTRIT / "block.dxf", {}),
                             ("pdf", c.nytt(f, "Pdf", "--skala", "50", "--visa-pt", HELA), f, {"skala": 50, "visa_pt": [50, 50, 800, 560]})):
        if namn == "pdf":
            c.lagg_in(p, objekt=[{"typ": "uttag_dubbel", "x": 1000, "y": 1000}])
        fore = c.placering(p)["objekt"]
        with c.server(p) as s:
            status, kropp = s.anrop("/api/underlag/ladda", rå=ny.read_bytes(), huvud={"X-Filnamn": ny.name})
            assert status == 200, (namn, kropp[:300])
            uid = json.loads(kropp)["id"]
            svar = s.js("/api/underlag/byt/forbered", {"id": uid, **val})
            s.js("/api/underlag/byt/ny?id=" + uid)
            s.js("/api/underlag/byt/tillampa", {"id": uid, "auto": bool(svar.get("auto"))})
            assert s.js("/api/bakgrund")["figurer"] and s.js("/api/bakgrund?fore=1")["figurer"], namn
            s.js("/api/underlag/byt/tillampa", {"id": "../../x"}, kod=400)
        assert c.placering(p)["objekt"] == fore, f"{namn}: placeringen ändrades"


# ================================================================ minsta installation
@scenario
def paket_utan_valfria(c):
    """Med bara det som står under «Krävs»: allt svarar, och det som behöver mer säger vad som ska installeras."""
    stopp = c.tmp / "utan"
    stopp.mkdir()
    for n in ("numpy", "openpyxl", "docx", "lxml", "shapely", "ezdxf", "ifcopenshell", "PIL", "pyradiance", "pywinauto"):
        (stopp / f"{n}.py").write_text(f"raise ModuleNotFoundError(\"No module named '{n}'\", name='{n}')\n", encoding="utf-8")
    c.miljo["PYTHONPATH"] = str(stopp)
    p = c.lagenhet()
    fel = []
    for a in (["--kontroll"], ["--export"], ["--material"], ["--ljusrum"], ["--nodljus"], ["--effekt"], ["--gruppkabel"],
              ["--leverans", "--skede", "BH"]):
        k = subprocess.run([sys.executable, str(PROGRAM), "--projekt", str(p), *a], env=c.miljo, capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=240)
        if "Traceback" in k.stdout + k.stderr:
            fel.append(f"{a[0]}: {(k.stdout + k.stderr).strip().splitlines()[-1][:200]}")
    assert not fel, "\n".join(fel)
    ut = c.cli("--projekt", p, "--ljusrum", ok=False)
    assert "pip install numpy" in ut, ut[-400:]
    with c.server(p) as s:
        data = s.js("/api/placering")["data"]
        for v, kropp in (("/api/ljus", {"data": data}), ("/api/export", {}), ("/api/ifc_export", {})):
            status, svar = s.anrop(v, kropp)
            assert status in (200, 400), f"{v}: {status} {svar[:200]!r}"
            assert b"ModuleNotFoundError" not in svar, f"{v}: {svar[:300]!r}"


@scenario
def utdata_ljus(c):
    """Ljus- och nödljusberäkningen går att köra när tillägget finns."""
    try:
        import numpy  # noqa: F401
    except ImportError:
        raise Hoppad("numpy är inte installerat (valfritt tillägg)")
    p = c.lagenhet()
    assert c.pa(p, "--ljusrum").strip()


@scenario
def utdata_pdf_utseende(c):
    """Bladet är inte tomt, texten ligger på sidan och ett nytt objekt syns på ritningen."""
    p = c.lagenhet()
    c.pa(p, "--export")
    f = c.arbete(p, "*_El_plan_prelim.pdf")

    def bild():
        with fitz.open(f) as d:
            sida = d[0]
            assert min(sida.rect.width, sida.rect.height) >= 590, sida.rect      # minst A4
            ute = [o[4] for o in sida.get_text("words") if not (sida.rect + (-2, -2, 2, 2)).contains(fitz.Rect(o[:4]))]
            assert not ute, f"text utanför bladet: {ute[:5]}"
            px = sida.get_pixmap(dpi=50, colorspace=fitz.csGRAY, annots=False)
            return px.samples

    fore = bild()
    mork = sum(b < 200 for b in fore) / len(fore)
    assert 0.002 < mork < 0.4, f"andel tryck på bladet: {mork:.4f}"
    c.lagg_in(p, objekt=[{"typ": "uttag_perilex", "x": 6000, "y": 2000}])
    c.pa(p, "--export")
    efter = bild()
    assert len(efter) != len(fore) or sum(a != b for a, b in zip(fore, efter)) > 10, "det nya objektet syns inte"


@scenario
def underlag_dwg(c):
    """En DWG läses via LibreDWG (hämtas med hamta_libredwg.py)."""
    if not LIBREDWG:
        raise Hoppad("LibreDWG finns inte på datorn")
    p = c.nytt(TESTRIT / "block.dwg", "Dwg")
    b, h, _, _ = vaggar_bredd(p)
    assert 11000 < b < 13000 and 7000 < h < 9000, (b, h)


@scenario
def server_oppna_mapp(c):
    """«Öppna mappen» svarar även utan skrivbord (Windows hoppas över: det skulle öppna ett fönster)."""
    if os.name == "nt":
        raise Hoppad("skulle öppna Utforskaren")
    p = c.lagenhet()
    stub = c.tmp / "bin"
    stub.mkdir()
    for n in ("xdg-open", "open"):
        (stub / n).write_text(f"#!/bin/sh\necho \"$1\" >> '{c.tmp}/oppnat.txt'\n", encoding="utf-8")
        (stub / n).chmod(0o755)
    c.miljo["PATH"] = f"{stub}{os.pathsep}{c.miljo['PATH']}"
    with c.server(p) as s:
        s.js("/api/oppna", {"vad": "pdf"})
        assert "Tilläggsfiler" in (c.tmp / "oppnat.txt").read_text(encoding="utf-8")


# ================================================================ i webbläsaren
class Webb:
    """Servern och en riktig webbläsare mot den. Sidans fel fäller scenariot när blocket lämnas."""

    def __init__(self, c, p):
        try:
            import websocket  # noqa: F401
        except ImportError:
            raise Hoppad("websocket-client är inte installerat: python -m pip install websocket-client")
        self.exe = cdp.hitta_webblasare()
        if not self.exe:
            raise Hoppad("ingen Chrome eller Edge på datorn")
        self.c, self.p = c, p

    def __enter__(self):
        self.s = self.c.server(self.p).__enter__()
        try:
            self.f = cdp.Flik(self.exe, self.c.tmp / "profil", f"http://127.0.0.1:{self.s.port}/")
            self.f.vanta("typeof PL==='object' && !!PL && !!BAK && !!INFO && SYM.length>0", vad="att ritningen läses in")
        except BaseException:
            self.__exit__(None, None, None)
            raise
        return self

    def __exit__(self, typ, v, tb):
        fel = []
        if getattr(self, "f", None):
            fel = list(self.f.fel)
            self.f.stang()
        self.s.__exit__(None, None, None)
        if typ is None:
            assert not fel, "fel i sidan:\n" + "\n".join(fel[:5])

    # ritningens mm → sidans pixlar
    def pix(self, x, y):
        return self.f.js(f"(()=>{{const r=cv.getBoundingClientRect(),p=w2s({x},{y});return [r.left+p[0],r.top+p[1]]}})()")

    def antal(self):
        return len(self.c.placering(self.p)["objekt"]) if list(self.p.rglob("placering.json")) else 0

    def vanta_fil(self, n, vad):
        slut = time.time() + 30
        while self.antal() != n:
            assert time.time() < slut, f"{vad}: {self.antal()} objekt i filen, väntade {n}; sidans fel: {self.f.fel[:3]}"
            time.sleep(0.1)


@scenario
def webb_rita_angra_radera(c):
    """Riktiga klick och tangenter: placera, ångra, placera igen, markera, radera, ladda om."""
    p = c.lagenhet()
    with Webb(c, p) as w:
        f = w.f
        n = w.antal()
        f.js("setTool('uttag_dubbel')")
        f.klick(*w.pix(2000, 2000))
        w.vanta_fil(n + 1, "klick med symbol")
        f.tangent("z", "KeyZ", ctrl=True)
        w.vanta_fil(n, "Ctrl+Z")
        f.klick(*w.pix(6000, 2000))
        w.vanta_fil(n + 1, "klick efter ångra")
        f.tangent("Escape", "Escape")
        f.klick(*w.pix(6000, 2000))
        f.vanta("sel>=0", vad="att objektet markeras")
        f.tangent("Delete", "Delete")
        w.vanta_fil(n, "Delete")
        f.skicka("Page.reload")
        f.vanta(f"typeof PL==='object' && !!PL && PL.objekt.length==={n}", vad="samma innehåll efter omladdning")


@scenario
def webb_rita_rum(c):
    p = c.lagenhet()
    with Webb(c, p) as w:
        fore = len(c.placering(p)["meta"]["rum"])
        w.f.js("view.y+=3000;redraw();setTool('rum')")
        w.f.dra(*w.pix(500, 4000), *w.pix(4000, 5500))
        w.f.vanta("PL.meta.rum.length===" + str(fore + 1), vad="att rummet ritas")
        w.f.vanta("!dirty&&!saving", vad="att det sparas")
        assert len(c.placering(p)["meta"]["rum"]) == fore + 1


@scenario
def webb_exportera_och_paket(c):
    """Export och «Till granskning» direkt efter en ändring, medan en sparning pågår."""
    p = c.lagenhet()
    with Webb(c, p) as w:
        f = w.f
        n = w.antal()
        lagg = "pushUndo();PL.objekt.push({typ:'uttag1',x:%d,y:2500,rot:0,grupp:''});dirty=true;"
        f.js(lagg % 2000 + "save();" + lagg % 2500 + "$('#exp').click()")
        f.vanta("$('#res').textContent.startsWith('Klart')", vad="exporten")
        assert w.antal() == n + 2, "exporten tappade en ändring"
        f.js(lagg % 3000 + "save();true")
        w.vanta_fil(n + 3, "ändring direkt efter export")
        f.js(lagg % 3500 + "save();" + lagg % 4000 + "$('#tillgransk').click()")
        f.vanta("/filer i/.test($('#paketstat').textContent)", vad="granskningspaketet")
        assert w.antal() == n + 5, "paketet tappade en ändring"
        assert list((p / "5 Granskning" / "Intern Granskning").glob("*.pdf"))


@scenario
def webb_andring_utifran(c):
    """AI:n lägger in medan sidan är öppen: sidan hämtar det, och nästa klick skriver inte över."""
    p = c.lagenhet()
    with Webb(c, p) as w:
        n = w.antal()
        c.lagg_in(p, objekt=[{"typ": "uttag_dubbel", "x": 7000, "y": 100}])
        w.f.vanta(f"PL.objekt.length==={n + 1}", vad="att sidan hämtar ändringen")
        w.f.js("setTool('uttag1')")
        w.f.klick(*w.pix(2000, 2000))
        w.vanta_fil(n + 2, "klick efter ändring utifrån")


@scenario
def webb_alla_knappar(c):
    """Alla paneler öppnas och varje synlig knapp trycks, utan fel i sidan (de som öppnar fönster eller frågar efter fil hoppas över)."""
    p = c.lagenhet()
    with Webb(c, p) as w:
        f = w.f
        f.js("window.open=()=>null;document.querySelectorAll('details').forEach(d=>d.open=true);true")
        time.sleep(2)      # panelerna hämtar sina kataloger när de öppnas
        syns = "b=>b.checkVisibility()&&!b.disabled"
        namn = f.js(f"[...document.querySelectorAll('button[id]')].filter({syns}).map(b=>b.id)")
        assert len(namn) > 20, namn
        for i in namn:
            if i in ("nytt", "tilllev", "byt", "bollut", "sep"):
                continue
            f.js(f"(()=>{{const b=document.getElementById('{i}');if(b&&({syns})(b))b.click();return true}})()")
            time.sleep(0.4)
            f.tangent("Escape", "Escape")
        f.vanta("!saving", vad="att allt blir klart")
        time.sleep(2)


@scenario
def webb_nytt_projekt(c):
    """Nytt projekt ur en DXF genom dialogen."""
    p = c.lagenhet()
    with Webb(c, p) as w:
        f = w.f
        f.js("$('#nytt').click()")
        f.valj_fil("#dfil", TESTRIT / "block.dxf")
        f.vanta("$('#dbygg').offsetParent!==null && !$('#dbygg').disabled", vad="att filen läses in")
        f.js("$('#dnamn').value='Ur dialogen';$('#dbygg').click()")
        f.vanta("!!INFO && INFO.namn==='Ur dialogen'", tid=120, vad="att projektet byggs")
        assert (c.projekt / "Ur dialogen" / "elplan_projekt.json").exists()


@scenario
def webb_tom_start(c):
    """Utan exempelprojektet och utan egna projekt: sidan visar sig utan fel."""
    shutil.rmtree(c.uppdrag / "exempel")
    try:
        import websocket  # noqa: F401
    except ImportError:
        raise Hoppad("websocket-client är inte installerat")
    exe = cdp.hitta_webblasare()
    if not exe:
        raise Hoppad("ingen Chrome eller Edge på datorn")
    port = ledig_port()
    proc = subprocess.Popen([sys.executable, str(PROGRAM), "--port", str(port), "--ingen-webblasare"], env=c.miljo, cwd=c.tmp,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    f = None
    try:
        for _ in range(120):
            try:
                urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=10).close()
                break
            except OSError:
                time.sleep(0.25)
        f = cdp.Flik(exe, c.tmp / "profil", f"http://127.0.0.1:{port}/")
        f.vanta("typeof INFO==='object' && !!INFO && !!BAK", vad="sidan utan projekt")
        time.sleep(1.5)
        assert not f.fel, f.fel[:3]
    finally:
        if f:
            f.stang()
        proc.terminate()
        proc.wait(timeout=20)


# ================================================================ två användare
def synk(c, w1, w2):
    """Båda sidorna har sparat och hämtat: de ska visa samma sak som filen."""
    for f in (w1.f, w2):
        f.vanta("!dirty&&!saving", vad="att allt sparas")
    nyckel = lambda o: json.dumps([o.get("id"), o.get("x"), o.get("y"), o.get("grupp")])
    slut = time.time() + 30
    while True:
        fil = sorted(map(nyckel, c.placering(w1.p)["objekt"]))
        sidor = [sorted(map(nyckel, f.js("PL.objekt"))) for f in (w1.f, w2)]
        if sidor[0] == fil == sidor[1]:
            return c.placering(w1.p)
        assert time.time() < slut, f"sidorna och filen skiljer sig: {len(sidor[0])}, {len(sidor[1])}, {len(fil)}"
        time.sleep(0.3)


class Tva(Webb):
    """Två webbläsare, var sin profil, mot samma server och projekt. self.f är den ena, self.g den andra."""

    def __enter__(self):
        super().__enter__()
        try:
            self.g = cdp.Flik(self.exe, self.c.tmp / "profil2", f"http://127.0.0.1:{self.s.port}/")
            self.g.vanta("typeof PL==='object' && !!PL && !!BAK && !!INFO && SYM.length>0", vad="att den andra läser in")
        except BaseException:
            self.__exit__(None, None, None)
            raise
        return self

    def __exit__(self, typ, v, tb):
        fel = []
        if getattr(self, "g", None):
            fel = list(self.g.fel)
            self.g.stang()
        super().__exit__(typ, v, tb)
        if typ is None:
            assert not fel, "fel i den andra sidan:\n" + "\n".join(fel[:5])


LAGG = "pushUndo();PL.objekt.push({typ:'uttag1',x:%d,y:%d,rot:0,grupp:'%s',anm:'%s'});changed();true"


def anm(pl):
    return sorted(o["anm"] for o in pl["objekt"] if str(o.get("anm", "")).startswith("t"))


@scenario
def tva_snabba_klick(c):
    """Två klickar om vartannat så fort det går: allt finns kvar och inga id krockar."""
    p = c.lagenhet()
    with Tva(c, p) as w:
        n = w.antal()
        for f in (w.f, w.g):
            f.js("setTool('uttag1')")
        for i in range(20):
            f = (w.f, w.g)[i % 2]
            f.klick(*w.pix(1000 + i * 400, 2000 + (i % 2) * 2000))
            time.sleep(0.15)
        pl = synk(c, w, w.g)
        ids = [o["id"] for o in pl["objekt"] if o.get("id")]
        assert len(pl["objekt"]) == n + 20, f"{len(pl['objekt']) - n} av 20 klick finns kvar"
        assert len(ids) == len(set(ids))


@scenario
def tva_samtidigt_nytt(c):
    """Båda lägger till i samma ögonblick, med samma nya id och samma nya gruppnamn: båda finns kvar, som två grupper."""
    p = c.lagenhet()
    with Tva(c, p) as w:
        for f, a, s in ((w.f, "t1", "C10"), (w.g, "t2", "C16")):
            f.js(f"PL.grupper.U9={{sakring:'{s}'}};" + LAGG % (2000, 2000, "U9", a))
        pl = synk(c, w, w.g)
        assert anm(pl) == ["t1", "t2"]
        grupper = {o["grupp"] for o in pl["objekt"] if o.get("anm") in ("t1", "t2")}
        assert len(grupper) == 2 and {pl["grupper"][g]["sakring"] for g in grupper} == {"C10", "C16"}, (grupper, pl["grupper"])


@scenario
def tva_andra_samma(c):
    """En flyttar och en byter grupp på samma objekt; en tar bort det den andra ändrar."""
    p = c.lagenhet()
    c.lagg_in(p, objekt=[{"typ": "uttag1", "x": 2000, "y": 2000, "anm": "t1"}, {"typ": "uttag1", "x": 3000, "y": 2000, "anm": "t2"}])
    with Tva(c, p) as w:
        hitta = "PL.objekt.find(o=>o.anm==='%s')"
        w.f.js(f"pushUndo();{hitta % 't1'}.x=2500;changed();true")
        w.g.js(f"pushUndo();PL.grupper.K7={{}};{hitta % 't1'}.grupp='K7';changed();true")
        pl = synk(c, w, w.g)
        t1 = next(o for o in pl["objekt"] if o.get("anm") == "t1")
        assert t1["x"] == 2500 and t1["grupp"] == "K7", t1
        w.f.js(f"pushUndo();PL.objekt.splice(PL.objekt.indexOf({hitta % 't2'}),1);changed();true")
        w.g.js(f"pushUndo();{hitta % 't2'}.x=3500;changed();true")
        assert anm(synk(c, w, w.g)) == ["t1", "t2"]


@scenario
def tva_angra(c):
    """Ctrl+Z tar tillbaka det egna och lämnar det den andra har ritat."""
    p = c.lagenhet()
    with Tva(c, p) as w:
        rum = len(c.placering(p)["meta"]["rum"])
        w.f.js(LAGG % (2000, 2000, "", "t1"))
        synk(c, w, w.g)
        w.g.js(LAGG % (3000, 2000, "", "t2"))
        w.g.js("pushUndo();PL.meta.rum.push({namn:'Förråd',kontur:[100,100,900,900]});changed();true")
        synk(c, w, w.g)
        w.f.tangent("z", "KeyZ", ctrl=True)
        w.f.vanta("!angrar", vad="ångringen")
        time.sleep(1)
        pl = synk(c, w, w.g)
        assert anm(pl) == ["t2"] and len(pl["meta"]["rum"]) == rum + 1, (anm(pl), len(pl["meta"]["rum"]))


@scenario
def tva_datorer(c):
    """Den andra användaren sitter vid en annan dator: når programmet på ett webbnamn (--adress), och båda ritar."""
    try:
        import websocket  # noqa: F401
    except ImportError:
        raise Hoppad("websocket-client är inte installerat")
    exe = cdp.hitta_webblasare()
    if not exe:
        raise Hoppad("ingen Chrome eller Edge på datorn")
    p = c.lagenhet()
    port = ledig_port()
    namn = f"elplan.test:{port}"
    proc = subprocess.Popen([sys.executable, str(PROGRAM), "--projekt", str(p), "--port", str(port), "--adress", namn, "--ingen-webblasare"],
                            env=c.miljo, cwd=c.tmp, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def anrop(v, host, data=None, **huvud):
        r = urllib.request.Request(f"http://127.0.0.1:{port}{v}", data=None if data is None else json.dumps(data).encode(),
                                   headers={"Host": host, "Content-Type": "application/json", **huvud})
        try:
            with urllib.request.urlopen(r, timeout=30) as s:
                return s.status, s.read()
        except urllib.error.HTTPError as e:
            return e.code, e.read()

    flikar = []
    try:
        for _ in range(120):
            try:
                anrop("/api/mtime", namn)
                break
            except OSError:
                time.sleep(0.25)
        assert anrop("/api/mtime", namn)[0] == 200
        assert anrop("/api/mtime", f"annan.test:{port}")[0] == 403
        assert anrop("/api/fokus", namn, {}, Origin="https://annan.test")[0] == 403
        assert anrop("/api/fokus", namn, {}, Origin=f"https://{namn}")[0] == 200
        st, svar = anrop("/api/oppna", namn, {"vad": "pdf"})
        assert st == 400 and "datorn" in svar.decode(), (st, svar)
        flikar.append(cdp.Flik(exe, c.tmp / "profil", f"http://127.0.0.1:{port}/"))
        flikar.append(cdp.Flik(exe, c.tmp / "profil2", f"http://{namn}/", extra=["--host-resolver-rules=MAP elplan.test 127.0.0.1"]))
        for f in flikar:
            f.vanta("typeof PL==='object' && !!PL && !!BAK && !!INFO && SYM.length>0", vad="att ritningen läses in")
        n = len(c.placering(p)["objekt"]) if list(p.rglob("placering.json")) else 0
        for i in range(6):
            f = flikar[i % 2]
            f.js(LAGG % (1000 + i * 400, 2000, "", f"t{i}"))
            time.sleep(0.2)
        for f in flikar:
            f.vanta(f"!dirty&&!saving&&PL.objekt.length==={n + 6}", vad="att båda ser allt")
            assert not f.fel, f.fel[:3]
        assert anm(c.placering(p)) == [f"t{i}" for i in range(6)]
    finally:
        for f in flikar:
            f.stang()
        proc.terminate()
        proc.wait(timeout=20)


def _kor(c, namn, *arg):
    r = subprocess.run([sys.executable, str(PROGRAM.with_name(namn))], env=c.miljo, cwd=c.tmp, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=900, input=None) if not arg else subprocess.run(
        [sys.executable, str(PROGRAM.with_name(namn)), *arg], env=c.miljo, cwd=c.tmp, capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=900)
    assert r.returncode == 0 and "klarade" in r.stdout, (r.stdout + r.stderr)[-1500:]


@scenario
def tva_flera_ai(c):
    """Sex modeller i egna processer arbetar i samma ritning: allt kommer med och står i historiken under rätt namn."""
    _kor(c, "test_flera_ai.py", str(c.lagenhet()))


@scenario
def tva_nav(c):
    """Navet: inloggning, roller, två projekt, historik och återställning."""
    _kor(c, "test_nav.py", str(c.lagenhet()))


@scenario
def webb_tappat_svar(c):
    """Sparningen når servern men svaret tappas: sidan försöker själv igen, och det som flyttats däremellan blir inte två."""
    try:
        import websocket  # noqa: F401
    except ImportError:
        raise Hoppad("websocket-client är inte installerat")
    exe = cdp.hitta_webblasare()
    if not exe:
        raise Hoppad("ingen Chrome eller Edge på datorn")
    p = c.lagenhet()
    port = ledig_port()
    proc = subprocess.Popen([sys.executable, str(PROGRAM), "--projekt", str(p), "--port", str(port), "--ingen-webblasare"], env=c.miljo,
                            cwd=c.tmp, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    f = None
    try:
        for _ in range(120):
            try:
                socket.create_connection(("127.0.0.1", port), timeout=0.2).close()
                break
            except OSError:
                time.sleep(0.25)
        f = cdp.Flik(exe, c.tmp / "profil", f"http://127.0.0.1:{port}/")
        f.vanta("typeof PL==='object'&&!!PL&&!!BAK&&!!INFO&&SYM.length>0", vad="inläsning")
        f.js("window.__f=window.fetch;window.__tapp=1;window.fetch=async(u,o)=>{const r=await window.__f(u,o);"
             "if(u==='/api/placering'&&o&&o.method==='POST'&&window.__tapp){window.__tapp--;throw new TypeError('tappat')}return r};true")
        f.js("pushUndo();PL.objekt.push({typ:'uttag1',x:1000,y:1000,rot:0,anm:'tappat'});changed();true")
        f.vanta("TAPPADE.length===1", vad="att svaret tappas")
        f.js("PL.objekt.find(o=>o.anm==='tappat').x=2000;changed();true")
        f.vanta("!dirty&&!saving&&TAPPADE.length===0", vad="omförsöket")
        pl = json.loads(next(p.parent.rglob("placering.json")).read_text(encoding="utf-8"))
        fick = [o["x"] for o in pl["objekt"] if o.get("anm") == "tappat"]
        assert fick == [2000], f"skulle vara ett objekt på 2000, är {fick}"
        assert f.js("PL.objekt.filter(o=>o.anm==='tappat').length") == 1
        # samma sak när svaret är ett serverfel (navet svarar 500 när projektets process inte hinner): sparningen kan ha gått fram
        f.js("window.__tapp=1;const h=window.__f;window.fetch=async(u,o)=>{const r=await h(u,o);if(u==='/api/placering'&&o&&o.method==='POST'&&window.__tapp)"
             "{window.__tapp--;return new Response(JSON.stringify({fel:'serverfel'}),{status:502})}return r};true")
        f.js("pushUndo();PL.objekt.push({typ:'uttag1',x:1000,y:2000,rot:0,anm:'fel502'});changed();true")
        f.vanta("TAPPADE.length===1", vad="att serverfelet tas emot")
        f.js("PL.objekt.find(o=>o.anm==='fel502').x=2500;changed();true")
        f.vanta("!dirty&&!saving&&TAPPADE.length===0", vad="omförsöket efter serverfel")
        pl = json.loads(next(p.parent.rglob("placering.json")).read_text(encoding="utf-8"))
        assert [o["x"] for o in pl["objekt"] if o.get("anm") == "fel502"] == [2500]
        # många snabba ändringar får inte köa en omräkning var: sparningen fastnade bakom kön
        f.js("window.__p=0;window.__max=0;const g=window.fetch;window.fetch=async(u,o)=>{const r=u==='/api/rutter';if(r)__max=Math.max(__max,++__p);"
             "try{return await g(u,o)}finally{if(r)__p--}};true")
        for i in range(20):
            f.js("pushUndo();PL.objekt.push({typ:'uttag1',x:%d,y:3000,rot:0,anm:'snabb'});changed();true" % (500 + i * 100))
            time.sleep(0.25)
        f.vanta("!dirty&&!saving", vad="sparningen efter många ändringar")
        assert f.js("__max") == 1, f"omräkningar samtidigt: {f.js('__max')}"
    finally:
        if f:
            f.stang()
        proc.terminate()
        proc.wait(timeout=30)


@scenario
def webb_historik(c):
    """Historiken på sidan: ändringen står där och den förra versionen går att lägga tillbaka."""
    try:
        import websocket  # noqa: F401
    except ImportError:
        raise Hoppad("websocket-client är inte installerat")
    exe = cdp.hitta_webblasare()
    if not exe:
        raise Hoppad("ingen Chrome eller Edge på datorn")
    p = c.lagenhet()
    port = ledig_port()
    proc = subprocess.Popen([sys.executable, str(PROGRAM), "--projekt", str(p), "--port", str(port), "--databas", str(c.tmp / "e.db"),
                             "--vem", "anna", "--ingen-webblasare"], env=c.miljo, cwd=c.tmp,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    f = None
    try:
        for _ in range(120):
            try:
                socket.create_connection(("127.0.0.1", port), timeout=0.2).close()
                break
            except OSError:
                time.sleep(0.25)
        f = cdp.Flik(exe, c.tmp / "profil", f"http://127.0.0.1:{port}/")
        f.vanta("typeof PL==='object' && !!PL && !!BAK && !!INFO && SYM.length>0", vad="att ritningen läses in")
        f.vanta("$('#histbtn').style.display!=='none'", vad="historikknappen")
        fore = f.js("PL.objekt.length")
        f.js(LAGG % (1000, 2000, "", "h1"))
        f.vanta("!dirty&&!saving", vad="sparningen")
        f.js(LAGG % (1600, 2000, "", "h2"))
        f.vanta("!dirty&&!saving", vad="sparningen")
        f.js("window.confirm=()=>true;$('#histbtn').click()")
        f.vanta("$('#histpanel').querySelectorAll('button').length>=2", vad="historiken")
        assert "anna" in f.js("$('#histpanel').textContent"), f.js("$('#histpanel').textContent")[:600]
        f.js("$('#histpanel').querySelectorAll('button')[0].click()")
        f.vanta(f"PL.objekt.length==={fore + 1}&&!dirty&&!saving", vad="den förra versionen")
        assert [o["anm"] for o in c.placering(p)["objekt"] if str(o.get("anm", "")).startswith("h")] == ["h1"]
        assert not f.fel, f.fel[:3]
    finally:
        if f:
            f.stang()
        proc.terminate()
        proc.wait(timeout=20)


@scenario
def tva_export_ar_ingen_andring(c):
    """En export ger inget nytt ångrasteg, och den andras ritning går inte att ångra bort efter att den exporterat."""
    p = c.lagenhet()
    with Tva(c, p) as w:
        w.f.js(LAGG % (2000, 2000, "", "t1"))
        synk(c, w, w.g)
        steg = w.f.js("undo.length")
        w.f.js("$('#exp').click()")
        w.f.vanta("$('#res').textContent.startsWith('Klart')", vad="exporten")
        time.sleep(3.5)
        assert w.f.js("undo.length") == steg, "exporten gav ett nytt ångrasteg"
        w.g.js(LAGG % (3000, 2000, "", "t2") + ";$('#exp').click()")
        w.g.vanta("$('#res').textContent.startsWith('Klart')", vad="den andras export")
        synk(c, w, w.g)
        w.f.tangent("z", "KeyZ", ctrl=True)
        w.f.vanta("!angrar", vad="ångringen")
        time.sleep(1)
        assert anm(synk(c, w, w.g)) == ["t2"]


@scenario
def tva_angra_tva_steg(c):
    """Ett steg utan changed() (grupptabellen) följt av ett ritat: båda ångras och den andras finns kvar."""
    p = c.lagenhet()
    c.lagg_in(p, objekt=[{"typ": "uttag1", "x": 2000, "y": 4000, "anm": "t1"}])
    with Tva(c, p) as w:
        w.f.js("pushUndo();PL.grupper.K8={sakring:'C10'};dirty=true;save();true")
        w.f.vanta("!dirty&&!saving", vad="sparningen")
        w.f.js(LAGG % (2500, 4000, "", "t2"))
        synk(c, w, w.g)
        w.g.js(LAGG % (3000, 2000, "", "t3"))
        synk(c, w, w.g)
        for _ in range(2):
            w.f.tangent("z", "KeyZ", ctrl=True)
            w.f.vanta("!angrar&&!dirty&&!saving", vad="ångringen")
            time.sleep(1)
        pl = synk(c, w, w.g)
        assert anm(pl) == ["t1", "t3"] and "K8" not in pl["grupper"], (anm(pl), list(pl["grupper"]))


@scenario
def tva_rum_samma_namn(c):
    """Båda ritar ett rum med musen samtidigt: två rum."""
    p = c.lagenhet()
    with Tva(c, p) as w:
        fore = len(c.placering(p)["meta"]["rum"])
        for f in (w.f, w.g):
            f.js("view.y+=3000;redraw();setTool('rum')")
        w.f.dra(*w.pix(500, 4000), *w.pix(2000, 5500))
        w.g.dra(*w.pix(4000, 4000), *w.pix(6000, 5500))
        w.f.vanta(f"!dirty&&!saving&&PL.meta.rum.length==={fore + 2}", vad="båda rummen")
        namn = [r["namn"] for r in c.placering(p)["meta"]["rum"]]
        assert len(namn) == fore + 2 and len(set(namn)) == len(namn), namn


@scenario
def tva_dragning_medan_andra_sparar(c):
    """Den ena drar ett objekt medan den andra lägger till: båda gäller."""
    p = c.lagenhet()
    c.lagg_in(p, objekt=[{"typ": "uttag1", "x": 2000, "y": 4000, "anm": "t1"}])
    with Tva(c, p) as w:
        w.f.js("setTool('select')")
        x0, y0 = w.pix(2000, 4000)
        x1, y1 = w.pix(5000, 4000)
        w.f.skicka("Input.dispatchMouseEvent", type="mousePressed", x=x0, y=y0, button="left", clickCount=1)
        w.f.skicka("Input.dispatchMouseEvent", type="mouseMoved", x=(x0 + x1) / 2, y=y0, button="left", buttons=1)
        w.g.js(LAGG % (3000, 2000, "", "t2"))
        time.sleep(2.5)
        w.f.skicka("Input.dispatchMouseEvent", type="mouseMoved", x=x1, y=y1, button="left", buttons=1)
        w.f.skicka("Input.dispatchMouseEvent", type="mouseReleased", x=x1, y=y1, button="left", clickCount=1)
        pl = synk(c, w, w.g)
        assert anm(pl) == ["t1", "t2"]
        t1 = next(o for o in pl["objekt"] if o.get("anm") == "t1")
        assert t1["x"] > 4000, f"dragningen försvann: {t1}"


@scenario
def tva_export_samtidigt(c):
    """Tio exporter och paket på en gång, medan någon sparar: alla lyckas och inget försvinner."""
    import threading
    p = c.lagenhet()
    with c.server(p) as s:
        svar = []

        def en(v, kropp):
            svar.append((v, *s.anrop(v, kropp)))

        def rita():
            for i in range(10):
                j = s.js("/api/placering")
                bas = json.loads(json.dumps(j["data"]))
                j["data"]["objekt"].append({"typ": "uttag1", "x": 1000 + i * 100, "y": 2000, "rot": 0, "grupp": "", "anm": f"t{i}"})
                s.js("/api/placering", {"data": j["data"], "bas": bas})

        T = [threading.Thread(target=en, args=("/api/export" if i % 3 else "/api/paket", {} if i % 3 else {"sort": "granskning"}))
             for i in range(10)] + [threading.Thread(target=rita)]
        for t in T:
            t.start()
        for t in T:
            t.join(300)
        fel = [(v, st, k[:200]) for v, st, k in svar if st != 200]
        assert len(svar) == 10 and not fel, fel[:3]
    assert anm(c.placering(p)) == sorted(f"t{i}" for i in range(10))


@scenario
def tva_projektbyte(c):
    """Den ena byter projekt: den andras sparning och export avvisas i stället för att hamna i fel projekt, även i nya projekt."""
    p = c.lagenhet()
    c.miljo["ELPLAN_MINA_PROJEKT"] = str(c.projekt)
    shutil.copytree(p, c.projekt / "Andra")
    for f in (p, c.projekt / "Andra"):
        for x in f.rglob("placering.json"):
            x.unlink()
    with c.server(p) as s:
        info = s.js("/api/projekt")
        a = s.js("/api/placering")
        andra = next(x["id"] for x in info["lista"] if x["id"] != info["aktivt"])
        s.js("/api/projekt/byt", {"id": andra})
        data = json.loads(json.dumps(a["data"]))
        data.setdefault("objekt", []).append({"typ": "uttag1", "x": 1, "y": 1, "anm": "t1"})
        for v, kropp in (("/api/placering", {"data": data, "bas": a["data"]}), ("/api/export", {}), ("/api/paket", {"sort": "granskning"})):
            s.js(v, {**kropp, "projekt": info["aktivt"]}, kod=409)
        assert not s.js("/api/placering")["data"]["objekt"] or anm(s.js("/api/placering")["data"]) == []


@scenario
def tva_ai_och_sida(c):
    """AI:n lägger in med kommandot medan två sidor sparar: allt finns kvar."""
    p = c.lagenhet()
    with Tva(c, p) as w:
        for i in range(3):
            w.f.js(LAGG % (1000 + i * 500, 2000, "", f"t{i}a"))
            w.g.js(LAGG % (1000 + i * 500, 4000, "", f"t{i}b"))
            c.lagg_in(p, objekt=[{"typ": "uttag1", "x": 1000 + i * 500, "y": 5000, "anm": f"t{i}c"}])
        time.sleep(3)
        assert anm(synk(c, w, w.g)) == sorted(f"t{i}{x}" for i in range(3) for x in "abc")


@scenario
def webb_angra_gruppering(c):
    """Ctrl+Z efter «Gruppera» tar tillbaka grupperna och lämnar rummen."""
    p = c.lagenhet()
    c.lagg_in(p, objekt=[{"typ": "uttag_dubbel", "x": 2000, "y": 200}])
    with Webb(c, p) as w:
        rum = len(c.placering(p)["meta"]["rum"])
        fore = w.f.js("JSON.stringify(PL.objekt.map(o=>o.grupp||''))")
        w.f.js("$('#ggrp').click()")
        w.f.vanta("!dirty && !saving && PL.objekt.at(-1).grupp", vad="grupperingen")
        w.f.tangent("z", "KeyZ", ctrl=True)
        w.f.vanta(f"!dirty && !saving && JSON.stringify(PL.objekt.map(o=>o.grupp||''))==={json.dumps(fore)}", vad="ångringen")
        assert len(c.placering(p)["meta"]["rum"]) == rum


# ================================================================ dokumentation
@scenario
def dok_lankar(c):
    """Länkar i md-filerna pekar på filer som finns."""
    import re
    fel = []
    for md in [*ROT.glob("*.md"), *(ROT / "trad_mall").rglob("*.md")]:
        for m in re.findall(r"\]\(([^)#]+)(?:#[^)]*)?\)", md.read_text(encoding="utf-8")):
            if "://" not in m and not m.startswith("mailto:") and not (md.parent / m.replace("%20", " ")).exists():
                fel.append(f"{md.name}: {m}")
    assert not fel, "\n".join(fel)


@scenario
def dok_flaggor_finns(c):
    """Varje --flagga som AGENTS.md och README.md nämner för elplan.py finns."""
    import re
    hjalp = c.cli("--help")
    fel = []
    for md in ("AGENTS.md", "README.md"):
        for rad in (ROT / md).read_text(encoding="utf-8").splitlines():
            for flagga in re.findall(r"`(--[a-z0-9-]+)", rad):
                if flagga not in hjalp and flagga not in ("--system-site-packages", "--export-ifc", "--koll"):
                    fel.append(f"{md}: {flagga}")
    assert not fel, "\n".join(sorted(set(fel)))


@scenario
def dok_sidans_element_finns(c):
    """Sidan sätter aldrig något på ett element som inte finns (då stannar hela inläsningen)."""
    import re
    html = (ROT / "elplan" / "index.html").read_text(encoding="utf-8")
    finns = set(re.findall(r"""id=["']([\w-]+)["']""", html)) | set(re.findall(r"""\.id\s*=\s*["']([\w-]+)["']""", html))
    satta = set(re.findall(r"""\$\('#([\w-]+)'\)\.(?:hidden|disabled|title|textContent|value|checked|innerHTML|onclick|onchange|oninput)\b\s*=(?!=)""", html))
    assert not satta - finns, sorted(satta - finns)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--lista", action="store_true")
    ap.add_argument("--bara", action="append", default=[])
    a = ap.parse_args()
    val = [f for f in SCENARIER if not a.bara or any(b in f.__name__ for b in a.bara)]
    if a.lista:
        print("\n".join(f"{f.__name__}: {(f.__doc__ or '').strip()}" for f in val))
        return
    # ELPLAN_STRIKT=1 (sätts i GitHubs fulla körning): ett överhoppat scenario är ett fel, utom de i ELPLAN_FAR_HOPPAS
    strikt = os.environ.get("ELPLAN_STRIKT") == "1"
    far = set(filter(None, os.environ.get("ELPLAN_FAR_HOPPAS", "").split(",")))
    repo = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
    kopiera_repo(repo.name)
    fel = hoppade = 0
    for f in val:
        t = time.time()
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            c = Ctx(tmp)
            c.tider = ""
            try:
                f(c)
                print(f"OK     {f.__name__} ({time.time() - t:.0f} s) {c.tider}", flush=True)
            except Hoppad as e:
                if strikt and f.__name__ not in far:
                    fel += 1
                    print(f"FEL    {f.__name__}: hoppades över i strikt läge: {e}", flush=True)
                else:
                    hoppade += 1
                    print(f"HOPPAD {f.__name__}: {e}", flush=True)
            except Exception as e:      # noqa: BLE001 - ett fallet scenario stoppar inte resten
                fel += 1
                print(f"FEL    {f.__name__}: {type(e).__name__}: {str(e)[:1200]}", flush=True)
    repo.cleanup()
    print(f"\n{len(val)} scenarier: {len(val) - fel - hoppade} OK, {fel} FEL, {hoppade} hoppade")
    sys.exit(1 if fel else 0)


if __name__ == "__main__":
    main()
