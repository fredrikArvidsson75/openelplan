"""Databasen (SQLite): varje sparning som en version med vem, när och vad, och dagens innehåll som rader att ställa frågor mot.

Ritningsfilen (placering.json) är fortfarande arbetskopian som ritmotorn, skripten och AI:n läser. Databasen följer den: varje
sparning från programmet skrivs hit, och en direktändring i filen noteras nästa gång den läses. Ingenting raderas ur historiken;
en återställning blir en ny version. Ligg på en lokal disk, aldrig i en synkad mapp."""
import datetime
import json
import sqlite3
import threading
import time
from pathlib import Path

import operationer

HEL_VAR = 50      # så ofta sparas hela ritningen, däremellan bara åtgärderna

SCHEMA = """
CREATE TABLE IF NOT EXISTS projekt (id TEXT PRIMARY KEY, namn TEXT NOT NULL, mapp TEXT NOT NULL, andrad TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS version (
    projekt TEXT NOT NULL REFERENCES projekt(id), nr INTEGER NOT NULL, tid TEXT NOT NULL, vem TEXT NOT NULL,
    vad TEXT NOT NULL, atgarder TEXT NOT NULL, hel TEXT, PRIMARY KEY (projekt, nr));
CREATE TABLE IF NOT EXISTS post (
    projekt TEXT NOT NULL REFERENCES projekt(id), sort TEXT NOT NULL, nyckel TEXT NOT NULL, ordning INTEGER NOT NULL,
    typ TEXT, grupp TEXT, data TEXT NOT NULL, PRIMARY KEY (projekt, sort, nyckel));
CREATE INDEX IF NOT EXISTS post_typ ON post (sort, typ);
"""


def _j(v):
    return json.dumps(v, ensure_ascii=False, separators=(",", ":"))


def oppna(plats):
    """En fil ger SQLite. postgresql://… ger Postgres (Supabase), se lagring_pg.py."""
    if str(plats).startswith(("postgres://", "postgresql://")):
        import lagring_pg
        return lagring_pg.Databas(str(plats))
    return Databas(plats)


class Databas:
    BORJA = ("BEGIN IMMEDIATE",)

    def __init__(self, sokvag):
        self.sokvag = Path(sokvag)
        self.sokvag.parent.mkdir(parents=True, exist_ok=True)
        self._trad = threading.local()
        self._sist = {}      # projekt -> (nr, ritningen som text): senaste versionen, så att historiken inte spelas upp vid varje sparning
        with self._skriv() as c:
            for sats in SCHEMA.split(";"):
                if sats.strip():
                    c.execute(sats)

    def _anslutning(self):
        c = getattr(self._trad, "c", None)
        if c is None:
            c = self._trad.c = sqlite3.connect(self.sokvag, timeout=30, isolation_level=None)
            slut = time.monotonic() + 30
            while True:
                try:
                    c.execute("PRAGMA journal_mode=WAL")
                    break
                except sqlite3.OperationalError:
                    if time.monotonic() > slut:
                        raise
                    time.sleep(0.02)
            c.execute("PRAGMA foreign_keys=ON")
        return c

    def _skriv(self):
        c, databas = self._anslutning(), self

        class Transaktion:
            def __enter__(self):
                for sats in databas.BORJA:
                    c.execute(sats)
                return c

            def __exit__(self, typ, v, tb):
                c.execute("COMMIT" if typ is None else "ROLLBACK")

        return Transaktion()

    def stang(self):
        c = getattr(self._trad, "c", None)
        if c is not None:
            c.close()
            self._trad.c = None

    # ------------------------------------------------------------- läsa
    def senaste(self, projekt):
        r = self._anslutning().execute("SELECT max(nr) FROM version WHERE projekt=?", (projekt,)).fetchone()
        return r[0] or 0

    def las(self, projekt, nr=None):
        """Ritningen så som den var i version nr (senaste om nr saknas), eller None."""
        nr = self.senaste(projekt) if nr is None else int(nr)
        c = self._anslutning()
        start = c.execute("SELECT nr, hel FROM version WHERE projekt=? AND nr<=? AND hel IS NOT NULL ORDER BY nr DESC LIMIT 1",
                          (projekt, nr)).fetchone()
        if not start or not c.execute("SELECT 1 FROM version WHERE projekt=? AND nr=?", (projekt, nr)).fetchone():
            return None
        pl = json.loads(start[1])
        for (a,) in c.execute("SELECT atgarder FROM version WHERE projekt=? AND nr>? AND nr<=? ORDER BY nr", (projekt, start[0], nr)):
            pl = operationer.tillampa(pl, json.loads(a), kopiera=False)      # egen, nyss inläst
        return pl

    def historik(self, projekt, antal=100):
        r = self._anslutning().execute("SELECT nr, tid, vem, vad FROM version WHERE projekt=? ORDER BY nr DESC LIMIT ?",
                                       (projekt, int(antal)))
        return [dict(zip(("nr", "tid", "vem", "vad"), x)) for x in r]

    def mapp(self, projekt):
        r = self._anslutning().execute("SELECT mapp FROM projekt WHERE id=?", (projekt,)).fetchone()
        return r[0] if r else None

    def projekt(self):
        r = self._anslutning().execute("SELECT id, namn, mapp, andrad FROM projekt ORDER BY andrad DESC")
        return [dict(zip(("id", "namn", "mapp", "andrad"), x)) for x in r]

    def mangder(self, projekt=None):
        """Antal per projekt och symboltyp, över alla projekt eller bara de givna (lista med id)."""
        fraga = ("SELECT p.namn, o.typ, count(*) FROM post o JOIN projekt p ON p.id=o.projekt WHERE o.sort='objekt' AND o.typ IS NOT NULL")
        arg = []
        if projekt is not None:
            arg = list(projekt)
            fraga += f" AND o.projekt IN ({','.join('?' * len(arg)) or 'NULL'})"
        fraga += " GROUP BY p.id, o.typ ORDER BY o.typ, p.namn"
        return [{"projekt": a, "typ": b, "antal": c} for a, b, c in self._anslutning().execute(fraga, arg)]

    # ------------------------------------------------------------- skriva
    def spara(self, projekt, pl, vem, namn="", mapp=""):
        """Lägger till en version om något ändrats. Ger versionens nummer."""
        with self._skriv() as c:
            nr = c.execute("SELECT max(nr) FROM version WHERE projekt=?", (projekt,)).fetchone()[0] or 0
            sist = self._sist.get(projekt)
            fore = json.loads(sist[1]) if sist and sist[0] == nr else (self.las(projekt, nr) if nr else {})
            ops = operationer.skillnad(fore, pl)
            if nr and not ops:
                return nr
            tid = datetime.datetime.now().isoformat(timespec="seconds")
            c.execute("INSERT INTO projekt (id, namn, mapp, andrad) VALUES (?,?,?,?) ON CONFLICT(id) DO UPDATE SET "
                      "namn=excluded.namn, mapp=excluded.mapp, andrad=excluded.andrad", (projekt, namn or projekt, str(mapp), tid))
            nr += 1
            c.execute("INSERT INTO version VALUES (?,?,?,?,?,?,?)",
                      (projekt, nr, tid, vem, operationer.beskriv(ops) if nr > 1 else "ritningen lades in", _j(ops),
                       _j(pl) if nr % HEL_VAR == 1 else None))
            self._rader(c, projekt, pl)
        self._sist[projekt] = (nr, _j(pl))      # först när versionen verkligen är sparad
        return nr

    def _rader(self, c, projekt, pl):
        nya = {}
        for i, o in enumerate(pl.get("objekt") or []):
            k = o.get("id") or f"#{i}"
            while ("objekt", k) in nya:
                k += "+"
            nya["objekt", k] = (i, o.get("typ"), o.get("grupp") or None, _j(o))
        for i, (k, g) in enumerate((pl.get("grupper") or {}).items()):
            nya["grupp", k] = (i, None, k, _j(g))
        for i, r in enumerate((pl.get("meta") or {}).get("rum") or []):
            nya["rum", f"{i}"] = (i, r.get("klasskod"), None, _j(r))
        gamla = {(s, k): (o, t, g, d) for s, k, o, t, g, d in
                 c.execute("SELECT sort, nyckel, ordning, typ, grupp, data FROM post WHERE projekt=?", (projekt,))}
        c.executemany("DELETE FROM post WHERE projekt=? AND sort=? AND nyckel=?", [(projekt, *k) for k in gamla if k not in nya])
        c.executemany("INSERT INTO post VALUES (?,?,?,?,?,?,?) ON CONFLICT (projekt, sort, nyckel) DO UPDATE SET "
                      "ordning=excluded.ordning, typ=excluded.typ, grupp=excluded.grupp, data=excluded.data",
                      [(projekt, *k, *v) for k, v in nya.items() if gamla.get(k) != v])

    def kopiera_till(self, mal):
        """Säkerhetskopia medan programmet kör."""
        ut = sqlite3.connect(mal)
        with ut:
            self._anslutning().backup(ut)
        ut.close()
