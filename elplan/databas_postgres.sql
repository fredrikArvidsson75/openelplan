-- Elplans databas i Postgres/Supabase. Genererad ur lagring.py. OPROVAD mot en riktig Postgres.
-- Radskyddet slås på utan några regler: Supabases publika nycklar når då ingenting. Bara servern (ägaren) läser och skriver.

CREATE TABLE IF NOT EXISTS projekt (id TEXT PRIMARY KEY, namn TEXT NOT NULL, mapp TEXT NOT NULL, andrad TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS version (
    projekt TEXT NOT NULL REFERENCES projekt(id), nr INTEGER NOT NULL, tid TEXT NOT NULL, vem TEXT NOT NULL,
    vad TEXT NOT NULL, atgarder TEXT NOT NULL, hel TEXT, PRIMARY KEY (projekt, nr));
CREATE TABLE IF NOT EXISTS post (
    projekt TEXT NOT NULL REFERENCES projekt(id), sort TEXT NOT NULL, nyckel TEXT NOT NULL, ordning INTEGER NOT NULL,
    typ TEXT, grupp TEXT, data TEXT NOT NULL, PRIMARY KEY (projekt, sort, nyckel));
CREATE INDEX IF NOT EXISTS post_typ ON post (sort, typ);

ALTER TABLE projekt ENABLE ROW LEVEL SECURITY;
ALTER TABLE version ENABLE ROW LEVEL SECURITY;
ALTER TABLE post ENABLE ROW LEVEL SECURITY;
