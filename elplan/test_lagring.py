"""Databasen ska ge tillbaka exakt det som sparades, i varje version."""
import copy
import random
import json
import tempfile
from pathlib import Path

import lagring
import operationer


def slump(rnd, pl):
    pl = copy.deepcopy(pl)
    obj = pl.setdefault("objekt", [])
    for _ in range(rnd.randint(1, 4)):
        v = rnd.randrange(8)
        if v == 0 or not obj:
            obj.insert(rnd.randint(0, len(obj)), {"id": f"Q{rnd.randrange(10**6)}", "typ": "uttag1", "x": rnd.randrange(9000), "y": 1})
        elif v == 1:
            obj.pop(rnd.randrange(len(obj)))
        elif v == 2:
            rnd.choice(obj)["x"] = rnd.randrange(9000)
        elif v == 3:
            pl.setdefault("grupper", {})[f"U{rnd.randrange(5)}"] = {"sakring": rnd.choice(["C10", "C16"])}
        elif v == 4 and pl.get("grupper"):
            del pl["grupper"][rnd.choice(list(pl["grupper"]))]
        elif v == 5:
            pl.setdefault("meta", {})["rum"] = [{"namn": "Kök", "kontur": [0, 0, rnd.randrange(9), 1]}]
        elif v == 6:
            obj.append({"typ": "uttag1", "x": rnd.randrange(9), "y": 0, "bef": True})
        else:
            rnd.shuffle(obj)
    return pl


def run():
    rnd = random.Random(2)
    for _ in range(400):
        a = slump(rnd, slump(rnd, {}))
        if rnd.random() < 0.5:
            a["objekt"] = [o for o in a["objekt"] if o.get("id")]
        b = slump(rnd, a)
        assert operationer.tillampa(a, operationer.skillnad(a, b)) == b
        assert not operationer.skillnad(a, a)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        db = lagring.Databas(Path(tmp) / "elplan.db")
        versioner, pl = [], {"objekt": [], "grupper": {}, "meta": {}}
        for i in range(130):      # förbi två hela kopior
            pl = slump(rnd, pl)
            nr = db.spara("p1", pl, "anna" if i % 2 else "bo", "Projekt ett")
            if nr > len(versioner):
                versioner.append(copy.deepcopy(pl))
        for nr, v in enumerate(versioner, 1):
            assert db.las("p1", nr) == v, f"version {nr}"
        assert db.spara("p1", pl, "anna") == len(versioner), "samma innehåll gav en ny version"
        h = db.historik("p1", 5)
        assert h[0]["nr"] == len(versioner) and h[0]["vem"] in ("anna", "bo") and h[0]["vad"]
        db.spara("p2", {"objekt": [{"id": "Q1", "typ": "uttag1"}]}, "bo", "Projekt två")
        antal = {(m["projekt"], m["typ"]): m["antal"] for m in db.mangder()}
        assert antal[("Projekt ett", "uttag1")] == len(pl["objekt"]) and antal[("Projekt två", "uttag1")] == 1
        assert [m["projekt"] for m in db.mangder(["p2"])] == ["Projekt två"] and not db.mangder([])
        db.kopiera_till(Path(tmp) / "kopia.db")
        assert lagring.Databas(Path(tmp) / "kopia.db").las("p1") == pl
        db.stang()


def postgres_oversattning():
    """Kör lagring_pg genom en låtsasanslutning ovanpå SQLite: visar att frågorna och gränssnittet hänger ihop, inte att Postgres godtar dem."""
    import sqlite3

    import lagring_pg
    ratt = sqlite3.connect(":memory:", isolation_level=None)
    ratt.executescript(lagring.SCHEMA)

    class Markor:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            pass

        def executemany(self, sql, rader):
            assert "?" not in sql
            ratt.executemany(sql.replace("%s", "?"), rader)

    class Latsas:
        def execute(self, sql, arg=()):
            assert "?" not in sql
            if "pg_advisory" in sql:
                return None
            return ratt.execute(sql.replace("%s", "?"), arg)

        def cursor(self):
            return Markor()

    db = lagring_pg.Databas.__new__(lagring_pg.Databas)
    db._trad, db._sist = lagring.threading.local(), {}
    db._trad.c = lagring_pg.Anslutning(Latsas())
    pl = {"objekt": [{"id": "a", "typ": "uttag1", "grupp": "U1", "x": 1}], "grupper": {"U1": {}}, "meta": {}}
    assert db.spara("p", pl, "anna", "P") == 1 and db.las("p") == pl
    assert db.historik("p")[0]["vem"] == "anna" and db.mangder()[0]["antal"] == 1 and db.projekt()[0]["id"] == "p"


def samtidig_oppning():
    """"""
    import subprocess
    import sys
    import tempfile
    import time
    from pathlib import Path
    kod = "import sys,time; sys.path.insert(0, sys.argv[1]); import lagring\nwhile time.time() < float(sys.argv[3]): pass\nlagring.oppna(sys.argv[2])"
    for _ in range(8):
        with tempfile.TemporaryDirectory() as d:
            nar = str(time.time() + 0.5)
            p = [subprocess.Popen([sys.executable, "-c", kod, str(Path(__file__).resolve().parent), str(Path(d) / "e.db"), nar],
                                  stderr=subprocess.PIPE, text=True) for _ in range(12)]
            fel = [x.communicate()[1] for x in p]
            assert all(x.returncode == 0 for x in p), [f[-300:] for f in fel if f][:1]


def sparkontroll():
    """Ett trasigt värde stoppas innan filen skrivs, annars går projektet inte att öppna efteråt."""
    import elplan
    elplan.kontrollera_fore_sparning({"objekt": [{"typ": "uttag1", "x": 1, "y": 2}, {"typ": "kabelstege", "pts": [[0, 0], [1, 1]]}],
                                      "grupper": {"G1": {}}, "meta": {"rum": [{"namn": "Kök", "kontur": [0, 0, 1, 1]}]}})
    trasiga = [{"objekt": [{"typ": "uttag1", "x": "abc", "y": 2}]}, {"objekt": [{"typ": "uttag1"}]},
               {"objekt": [{"typ": "uttag1", "x": float("nan"), "y": 2}]}, {"objekt": [{"typ": "kabelstege", "pts": [[0, "a"]]}]},
               {"objekt": [], "grupper": {"G1": 3}}, {"objekt": [], "meta": {"rum": [{"namn": "Fel", "kontur": [1]}]}}]
    for pl in trasiga:
        try:
            elplan.spara_placering(pl)      # stoppas före filen, så inget skrivs
        except ValueError as e:
            assert "Sparningen stoppades" in str(e) or "saknar x och y" in str(e), e
        else:
            raise AssertionError(f"godkändes: {pl}")


def kabellaskontroll():
    """Ctrl+Z och återställning sparar en version utan låset; numren ska ligga kvar ändå."""
    import elplan
    fil = elplan.PLACERING_FIL
    with tempfile.TemporaryDirectory() as d:
        elplan.PLACERING_FIL = Path(d) / "placering.json"
        try:
            elplan.PLACERING_FIL.write_text(json.dumps({"meta": {"kabel_las": {"G1": {"a|b": 1}}}}), encoding="utf-8")
            for data in ({"objekt": []}, {"objekt": [], "meta": {"kabel_las": {"G1": {"c|d": 2}}}}):
                elplan.behall_kabellas(data)
                assert data["meta"]["kabel_las"]["G1"]["a|b"] == 1, data
        finally:
            elplan.PLACERING_FIL = fil


def avsandarkontroll():
    """En sida som frågar mitt i en annans sparning ska få veta vem som sparade: annars hamnar den andres ändring i min ångrastack."""
    import threading, time, urllib.request
    import elplan
    fil, senast, logga, port = elplan.PLACERING_FIL, elplan._SENAST["post"], elplan.logga_andringar, elplan.PORT
    with tempfile.TemporaryDirectory() as d:
        elplan.PLACERING_FIL = Path(d) / "placering.json"
        skriven = threading.Event()

        def sen_logg(*a):
            skriven.set()
            time.sleep(1)
        elplan.logga_andringar = sen_logg
        server = elplan.Server(("127.0.0.1", 0), elplan.Hanterare)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            elplan.PORT = server.server_address[1]
            adr = f"http://127.0.0.1:{elplan.PORT}"
            tom = {"meta": {}, "grupper": {}, "objekt": []}
            kropp = json.dumps({"data": tom, "bas": tom, "klient": "andra", "projekt": elplan.CFG.get("_id", elplan.STANDARD_UPPDRAG)})
            fel = []
            spara = threading.Thread(target=lambda: fel.append(urllib.request.urlopen(urllib.request.Request(
                adr + "/api/placering", kropp.encode(), {"Content-Type": "application/json"}), timeout=30).read()))
            spara.start()
            assert skriven.wait(20), ("sparningen kom aldrig fram", fel)
            svar = json.load(urllib.request.urlopen(adr + "/api/mtime", timeout=30))
            spara.join()
            assert svar["klient"] == "andra", svar
        finally:
            server.shutdown()
            server.server_close()
            elplan.PLACERING_FIL, elplan._SENAST["post"], elplan.logga_andringar, elplan.PORT = fil, senast, logga, port


if __name__ == "__main__":
    run()
    samtidig_oppning()
    postgres_oversattning()
    sparkontroll()
    kabellaskontroll()
    avsandarkontroll()
    print("Alla tester klarade")
