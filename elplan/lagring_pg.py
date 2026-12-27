"""Samma databas i Postgres, till exempel Supabase. OPROVAD mot en riktig Postgres: bara översättningen av frågorna är testad.

    pip install "psycopg[binary]"        kör databas_postgres.sql en gång        elplan.py --databas postgresql://…

Anslutningssträngen är en serverhemlighet: ge den i miljövariabeln ELPLAN_DATABAS, lägg den aldrig i ett projekt eller i git."""
import lagring


class Anslutning:
    """Får en psycopg-anslutning att se ut som den sqlite3-anslutning lagring.py använder."""

    def __init__(self, c):
        self.c = c

    def execute(self, sql, arg=()):
        return self.c.execute(sql.replace("?", "%s"), tuple(arg))

    def executemany(self, sql, rader):
        rader = [tuple(r) for r in rader]
        if rader:
            with self.c.cursor() as k:
                k.executemany(sql.replace("?", "%s"), rader)

    def close(self):
        self.c.close()


class Databas(lagring.Databas):
    BORJA = ("BEGIN", "SELECT pg_advisory_xact_lock(271828)")      # en skrivare i taget, också från flera servrar

    def __init__(self, adress):
        self.adress = adress
        self._sist = {}
        self._trad = lagring.threading.local()
        self._anslutning()      # fel direkt om adressen inte går att nå

    def _anslutning(self):
        c = getattr(self._trad, "c", None)
        if c is None:
            try:
                import psycopg
            except ImportError:
                raise ValueError('Postgres kräver paketet psycopg: pip install "psycopg[binary]"')
            c = self._trad.c = Anslutning(psycopg.connect(self.adress, autocommit=True, prepare_threshold=None))
        return c

    def kopiera_till(self, mal):
        raise ValueError("Postgres säkerhetskopieras med databasens egna verktyg (pg_dump eller Supabase backup)")
