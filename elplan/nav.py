"""Navet: en server för flera projekt och flera användare. Varje öppet projekt körs av ett eget elplan.py bakom navet.

    python nav.py --fil nav.json projekt <kortnamn> <projektfil>       registrera ett projekt
    python nav.py --fil nav.json anvandare <namn>                      ny användare (eller ny nyckel); nyckeln visas en gång
    python nav.py --fil nav.json ge <namn> <kortnamn> agare|ritar|laser|ingen
    python nav.py --fil nav.json kor [--port 8800] [--adress namn]

Lyssnar bara på den här datorn. Utifrån nås det genom en tunnel (--adress). Varje användare loggar in med en slumpad nyckel;
bara nyckelns kontrollsumma sparas. Historiken ligger i databasen (lagring.py) bredvid nav.json."""
import argparse
import hashlib
import html
import http.client
import http.server
import json
import os
import re
import secrets
import socket
import subprocess
import sys
import threading
import time
import urllib.parse
from pathlib import Path

HAR = Path(__file__).resolve().parent
ROLLER = ("agare", "ritar", "laser")
# POST som bara räknar på det sidan skickar med, och därför får göras av den som bara läser
LAS_POST = {"/api/rutter", "/api/etiketter", "/api/littera", "/api/kabellista", "/api/ljus", "/api/material", "/api/tjockisar",
            "/api/metadata", "/api/handlingar", "/api/losa_trad", "/api/stallverk/fotavtryck", "/api/slaihop"}
AGARE_POST = {"/api/historik/aterstall"}
# adresser i sidorna som måste få projektets prefix
ADRESSER = re.compile(r"""(["'`])/(api/|blad/|krav\b|karta\b|oversikt\b|egenkontroll\b|3d\b|modell\b)""")
INLOGGNING = """<!DOCTYPE html><meta charset="utf-8"><title>OpenElplan</title><body style="font-family:sans-serif;margin:3em">
<p id="t">Loggar in …</p><form id="f" hidden><p>Klistra in din nyckel:</p><input id="n" size="50" type="password">
<button>Logga in</button></form><script>
async function in_(n){const r=await fetch('/logga-in',{method:'POST',body:n});if(r.ok){history.replaceState(null,'','/');location.reload()}
else{document.getElementById('t').textContent='Nyckeln stämmer inte.';document.getElementById('f').hidden=false}}
document.getElementById('f').onsubmit=e=>{e.preventDefault();in_(document.getElementById('n').value.trim())};
if(location.hash.length>1)in_(location.hash.slice(1));else{document.getElementById('t').textContent='';document.getElementById('f').hidden=false}
</script>"""


class Nav:
    def __init__(self, fil):
        self.fil = Path(fil).resolve()
        self.las_fil = threading.Lock()

    def las(self):
        d = json.loads(self.fil.read_text(encoding="utf-8")) if self.fil.exists() else {}
        d.setdefault("databas", "elplan.db")
        d.setdefault("projekt", {})
        d.setdefault("anvandare", {})
        return d

    def skriv(self, d):
        self.fil.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.fil.with_suffix(".tmp")
        tmp.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, self.fil)

    def databas(self):
        d = os.environ.get("ELPLAN_DATABAS") or self.las()["databas"]
        return d if d.startswith(("postgres://", "postgresql://")) else (self.fil.parent / d).resolve()

    def idfil(self, kort):
        return self.fil.with_name(f"nav_{kort}.id")

    def vem(self, nyckel):
        h = hashlib.sha256((nyckel or "").encode()).hexdigest()
        for namn, a in self.las()["anvandare"].items():
            if secrets.compare_digest(a["nyckel_sha256"], h):
                return namn, a["projekt"]
        return None, {}


def ledig_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Barn:
    """Ett elplan.py per öppet projekt, startat vid första besöket."""

    def __init__(self, nav):
        self.nav, self.lop, self.las = nav, {}, threading.Lock()
        self.nyckel = secrets.token_urlsafe(32)

    def port(self, kort):
        with self.las:
            p = self.lop.get(kort)
            if p and p[0].poll() is None:
                return p[1]
            port = ledig_port()
            miljo = dict(os.environ, ELPLAN_NAVNYCKEL=self.nyckel, PYTHONIOENCODING="utf-8",
                         ELPLAN_DATABAS=str(self.nav.databas()))      # i miljön, inte på kommandoraden (kan innehålla lösenord)
            miljo["ELPLAN_NAVIDFIL"] = str(self.nav.idfil(kort))      # programmet skriver sitt id i databasen där
            logg = open(self.nav.fil.with_name(f"nav_{kort}.log"), "ab")
            proc = subprocess.Popen([sys.executable, str(HAR / "elplan.py"), "--projekt", self.nav.las()["projekt"][kort],
                                     "--port", str(port), "--ingen-webblasare"],
                                    env=miljo, stdout=logg, stderr=logg)
            logg.close()
            for _ in range(240):
                if proc.poll() is not None:
                    raise RuntimeError(f"Projektet {kort} kunde inte öppnas, se nav_{kort}.log")
                try:
                    socket.create_connection(("127.0.0.1", port), timeout=0.2).close()
                    break
                except OSError:
                    time.sleep(0.25)
            self.lop[kort] = (proc, port)
            return port

    def stang(self):
        for proc, _ in self.lop.values():
            proc.terminate()


def hanterare(nav, barn, port, adress):
    class H(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def svara(self, kod, kropp, typ="application/json", huvud=()):
            if not isinstance(kropp, bytes):
                kropp = (kropp if isinstance(kropp, str) else json.dumps(kropp, ensure_ascii=False)).encode("utf-8")
            self.send_response(kod)
            self.send_header("Content-Type", typ + ("; charset=utf-8" if typ.startswith("text") else ""))
            self.send_header("Content-Length", str(len(kropp)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Referrer-Policy", "same-origin")
            for k, v in huvud:
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(kropp)

        def tillaten(self):
            egna = {f"127.0.0.1:{port}", f"localhost:{port}"} | ({adress} if adress else set())
            host = (self.headers.get("Host") or "").lower()
            ursprung = self.headers.get("Origin")
            return host in egna and (ursprung is None or ursprung.lower() in {f"{s}://{h}" for h in egna for s in ("http", "https")})

        def anvandare(self):
            for bit in (self.headers.get("Cookie") or "").split(";"):
                k, _, v = bit.strip().partition("=")
                if k == "elplan":
                    return (*nav.vem(v), v)
            return None, {}, None

        def do_GET(self):
            self.hantera("GET")

        def do_POST(self):
            self.hantera("POST")

        def hantera(self, metod):
            try:
                langd = int(self.headers.get("Content-Length") or 0)
                if langd > 200 * 1024 * 1024:
                    return self.svara(413, {"fel": "För stor fil"})
                kropp = self.rfile.read(langd)
                if not self.tillaten():
                    return self.svara(403, {"fel": "Fel adress"})
                url = urllib.parse.urlsplit(self.path)
                if url.path == "/logga-in" and metod == "POST":
                    nyckel = kropp.decode("utf-8", "replace").strip()
                    if not nav.vem(nyckel)[0]:
                        time.sleep(1)
                        return self.svara(403, {"fel": "Fel nyckel"})
                    kaka = f"elplan={nyckel}; Path=/; HttpOnly; SameSite=Strict; Max-Age=2592000"
                    if (self.headers.get("Host") or "").lower() == adress:
                        kaka += "; Secure"
                    return self.svara(200, {"ok": True}, huvud=[("Set-Cookie", kaka)])
                namn, projekt, _ = self.anvandare()
                if not namn:
                    if metod == "GET" and url.path == "/":
                        return self.svara(200, INLOGGNING, "text/html")
                    return self.svara(401, {"fel": "Inte inloggad"})
                if url.path == "/":
                    return self.startsida(namn, projekt)
                m = re.match(r"^/p/([a-z0-9_-]+)(/.*)?$", url.path)
                if not m:
                    return self.svara(404, {"fel": "Finns inte"})
                kort, resten = m.group(1), m.group(2)
                roll = projekt.get(kort)
                if roll not in ROLLER or kort not in nav.las()["projekt"]:
                    return self.svara(404, {"fel": "Finns inte"})
                if resten is None:
                    return self.svara(302, b"", huvud=[("Location", f"/p/{kort}/")])
                if metod == "POST":
                    if roll == "laser" and resten not in LAS_POST:
                        return self.svara(403, {"fel": "Du har bara läsbehörighet i det här projektet"})
                    if resten in AGARE_POST and roll != "agare":
                        return self.svara(403, {"fel": "Bara projektets ägare får återställa en tidigare version"})
                    if resten == "/api/oppna":
                        return self.svara(403, {"fel": "Mappen kan bara öppnas på datorn där programmet körs"})
                if resten == "/api/mangder":
                    return self.mangder(projekt)
                self.vidare(metod, namn, kort, resten + ("?" + url.query if url.query else ""), kropp)
            except (BrokenPipeError, ConnectionError):
                pass
            except Exception as e:      # noqa: BLE001
                print(f"Navet: {type(e).__name__}: {e}", file=sys.stderr, flush=True)
                self.svara(500, {"fel": "Navet kunde inte hantera förfrågan"})

        def vidare(self, metod, namn, kort, vag, kropp):
            p = barn.port(kort)
            huvud = {"Host": f"127.0.0.1:{p}", "X-OpenElplan-Nav": barn.nyckel, "X-OpenElplan-Vem": urllib.parse.quote(namn)}
            for k in ("Content-Type", "X-Filnamn"):
                if self.headers.get(k):
                    huvud[k] = self.headers[k]
            c = http.client.HTTPConnection("127.0.0.1", p, timeout=600)
            try:
                c.request(metod, vag, body=kropp if metod == "POST" else None, headers=huvud)
                r = c.getresponse()
                data, typ = r.read(), r.getheader("Content-Type") or "application/octet-stream"
                extra = [(k, r.getheader(k)) for k in ("Content-Disposition",) if r.getheader(k)]
                if typ.startswith("text/html"):
                    data = ADRESSER.sub(rf"\1/p/{kort}/\2", data.decode("utf-8")).encode("utf-8")
                self.svara(r.status, data, typ.split(";")[0], extra)
            finally:
                c.close()

        def mangder(self, projekt):
            import lagring
            db = lagring.oppna(nav.databas())
            try:
                ids = []
                for kort in nav.las()["projekt"]:      # ett projekt kommer med när det öppnats en gång
                    fil = nav.idfil(kort)
                    if projekt.get(kort) in ROLLER and fil.exists():
                        ids.append(fil.read_text(encoding="utf-8").strip())
                self.svara(200, db.mangder(ids))
            finally:
                db.stang()

        def startsida(self, namn, projekt):
            d = nav.las()
            rader = "".join(f'<li><a href="/p/{k}/">{html.escape(k)}</a> ({projekt[k].replace("agare", "ägare").replace("laser", "läser")})</li>'
                            for k in d["projekt"] if projekt.get(k) in ROLLER) or "<li>Inga projekt än.</li>"
            self.svara(200, f'<!DOCTYPE html><meta charset="utf-8"><title>OpenElplan</title><body style="font-family:sans-serif;margin:3em">'
                            f'<h1>OpenElplan</h1><p>Inloggad som {html.escape(namn)}</p><ul>{rader}</ul>', "text/html")

    return H


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--fil", default="nav.json", help="navets inställningar (lägg den på en lokal disk)")
    ap.add_argument("vad", choices=["kor", "projekt", "anvandare", "ge"])
    ap.add_argument("arg", nargs="*")
    ap.add_argument("--port", type=int, default=8800)
    ap.add_argument("--adress", default="", help="webbnamnet genom tunneln")
    a = ap.parse_args()
    nav = Nav(a.fil)
    d = nav.las()
    if a.vad == "projekt":
        if len(a.arg) != 2 or not re.fullmatch(r"[a-z0-9_-]+", a.arg[0]) or not Path(a.arg[1]).is_file():
            sys.exit("Fel: projekt <kortnamn med a-z, siffror, - och _> <projektfil som finns>")
        d["projekt"][a.arg[0]] = str(Path(a.arg[1]).resolve())
        nav.skriv(d)
        print(f"Projektet {a.arg[0]} är registrerat")
    elif a.vad == "anvandare":
        if len(a.arg) != 1:
            sys.exit("Fel: anvandare <namn>")
        nyckel = secrets.token_urlsafe(24)
        u = d["anvandare"].setdefault(a.arg[0], {"projekt": {}})
        u["nyckel_sha256"] = hashlib.sha256(nyckel.encode()).hexdigest()
        nav.skriv(d)
        print(f"Nyckel för {a.arg[0]} (visas bara nu): {nyckel}\nLänk: http://127.0.0.1:{a.port}/#{nyckel}")
    elif a.vad == "ge":
        if len(a.arg) != 3 or a.arg[0] not in d["anvandare"] or a.arg[1] not in d["projekt"] or a.arg[2] not in (*ROLLER, "ingen"):
            sys.exit("Fel: ge <användare> <projekt> agare|ritar|laser|ingen")
        p = d["anvandare"][a.arg[0]]["projekt"]
        p.pop(a.arg[1], None)
        if a.arg[2] != "ingen":
            p[a.arg[1]] = a.arg[2]
        nav.skriv(d)
        print(f"{a.arg[0]} i {a.arg[1]}: {a.arg[2]}")
    else:
        adress = a.adress.strip().lower().removeprefix("https://").removeprefix("http://").rstrip("/")
        barn = Barn(nav)
        class Server(http.server.ThreadingHTTPServer):
            request_queue_size = 128      # se Server i elplan.py

        srv = Server(("127.0.0.1", a.port), hanterare(nav, barn, a.port, adress))
        print(f"OpenElplan-navet: http://127.0.0.1:{a.port}" + (f" (och {adress})" if adress else ""), flush=True)
        try:
            srv.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            barn.stang()


if __name__ == "__main__":
    main()
