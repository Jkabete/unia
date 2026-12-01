"""Database di Unia (Postgres + pgvector): tabelle proprie e store semantico di LangGraph."""
import datetime as dt
import json
from typing import Any

from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool

import config

POOL: AsyncConnectionPool | None = None

SCHEMA = """
CREATE TABLE IF NOT EXISTS prompt_versioni (
  id SERIAL PRIMARY KEY, nome TEXT NOT NULL, versione INT NOT NULL, testo TEXT NOT NULL,
  attivo BOOLEAN NOT NULL DEFAULT FALSE, motivo TEXT DEFAULT '', metriche JSONB DEFAULT '{}'::jsonb,
  creato TIMESTAMPTZ NOT NULL DEFAULT now(), UNIQUE (nome, versione));
CREATE TABLE IF NOT EXISTS lezioni (
  id SERIAL PRIMARY KEY, testo TEXT NOT NULL, motivo TEXT DEFAULT '', attiva BOOLEAN NOT NULL DEFAULT TRUE,
  creata TIMESTAMPTZ NOT NULL DEFAULT now());
CREATE TABLE IF NOT EXISTS proposte (
  id SERIAL PRIMARY KEY, tipo TEXT NOT NULL, dati JSONB NOT NULL, stato TEXT NOT NULL DEFAULT 'in_attesa',
  creata TIMESTAMPTZ NOT NULL DEFAULT now());
CREATE TABLE IF NOT EXISTS schede (
  id SERIAL PRIMARY KEY, ramo TEXT NOT NULL, domanda TEXT NOT NULL, sintesi TEXT NOT NULL,
  affermazioni JSONB NOT NULL, fonti JSONB NOT NULL, verifica JSONB NOT NULL DEFAULT '{}'::jsonb,
  creata TIMESTAMPTZ NOT NULL DEFAULT now());
CREATE TABLE IF NOT EXISTS intuizioni (
  id SERIAL PRIMARY KEY, ramo TEXT NOT NULL, nome TEXT NOT NULL, descrizione TEXT NOT NULL,
  perche_zona_grigia TEXT DEFAULT '', base JSONB NOT NULL DEFAULT '[]'::jsonb, scheda_id INT REFERENCES schede(id),
  punteggi JSONB NOT NULL DEFAULT '{}'::jsonb, voto_previsto INT, voto_jk INT, motivo_jk TEXT DEFAULT '',
  stato TEXT NOT NULL DEFAULT 'candidata', creata TIMESTAMPTZ NOT NULL DEFAULT now(), aggiornata TIMESTAMPTZ);
CREATE TABLE IF NOT EXISTS diario (
  id SERIAL PRIMARY KEY, quando TIMESTAMPTZ NOT NULL DEFAULT now(), tipo TEXT NOT NULL, nota TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS costi (
  giorno DATE NOT NULL, ora SMALLINT NOT NULL DEFAULT -1, fase TEXT NOT NULL, usd NUMERIC NOT NULL DEFAULT 0, PRIMARY KEY (giorno, ora, fase));
-- Dal 17/11/2026 la spesa si registra anche per ora (0-23). Le righe di prima restano con ora = -1 ("ora non registrata").
ALTER TABLE costi ADD COLUMN IF NOT EXISTS ora SMALLINT NOT NULL DEFAULT -1;
DO $$ BEGIN
  IF NOT EXISTS (SELECT 1 FROM information_schema.key_column_usage WHERE table_name = 'costi' AND constraint_name = 'costi_pkey' AND column_name = 'ora') THEN
    ALTER TABLE costi DROP CONSTRAINT costi_pkey;
    ALTER TABLE costi ADD PRIMARY KEY (giorno, ora, fase);
  END IF;
END $$;
CREATE TABLE IF NOT EXISTS stato (chiave TEXT PRIMARY KEY, valore JSONB NOT NULL);
CREATE TABLE IF NOT EXISTS voci (
  id SERIAL PRIMARY KEY, titolo TEXT NOT NULL, area TEXT NOT NULL DEFAULT '', contesto TEXT DEFAULT '',
  origine TEXT NOT NULL DEFAULT 'iniziale', stato TEXT NOT NULL DEFAULT 'in_coda', peso NUMERIC NOT NULL DEFAULT 1,
  scheda_id INT REFERENCES schede(id), posizione JSONB NOT NULL DEFAULT '{}'::jsonb, nota TEXT DEFAULT '',
  tentativi INT NOT NULL DEFAULT 0, creata TIMESTAMPTZ NOT NULL DEFAULT now(), aggiornata TIMESTAMPTZ);
CREATE TABLE IF NOT EXISTS temi (
  id SERIAL PRIMARY KEY, nome TEXT NOT NULL, descrizione TEXT DEFAULT '', peso NUMERIC NOT NULL DEFAULT 0,
  menzioni INT NOT NULL DEFAULT 0, stato TEXT NOT NULL DEFAULT 'aperto', voce_id INT REFERENCES voci(id),
  creato TIMESTAMPTZ NOT NULL DEFAULT now(), ultima_menzione TIMESTAMPTZ NOT NULL DEFAULT now());
CREATE TABLE IF NOT EXISTS tesi (
  id SERIAL PRIMARY KEY, testo TEXT NOT NULL, contesto TEXT DEFAULT '', stato TEXT NOT NULL DEFAULT 'aperta',
  esito JSONB NOT NULL DEFAULT '{}'::jsonb, creata TIMESTAMPTZ NOT NULL DEFAULT now(), verificata TIMESTAMPTZ);
-- Dal 22/11/2026: le misure di ogni scheda (fonti trovate, in tema, scelte; affermazioni; prove; etichetta; costo) e gli esperimenti.
ALTER TABLE schede ADD COLUMN IF NOT EXISTS misure JSONB;
CREATE TABLE IF NOT EXISTS esperimenti (
  id SERIAL PRIMARY KEY, proposta_id INT REFERENCES proposte(id), stato TEXT NOT NULL DEFAULT 'in_attesa',
  variabile TEXT NOT NULL, valore_prima NUMERIC NOT NULL, valore_nuovo NUMERIC NOT NULL,
  schede_previste INT NOT NULL, schede JSONB NOT NULL DEFAULT '[]'::jsonb, fallite JSONB NOT NULL DEFAULT '[]'::jsonb,
  notti INT NOT NULL DEFAULT 0, previsione JSONB NOT NULL DEFAULT '[]'::jsonb, spiegazioni JSONB NOT NULL DEFAULT '[]'::jsonb,
  stima JSONB NOT NULL DEFAULT '{}'::jsonb, rifai_voce INT REFERENCES voci(id), rifatta JSONB,
  esito JSONB NOT NULL DEFAULT '{}'::jsonb, creato TIMESTAMPTZ NOT NULL DEFAULT now(), avviato TIMESTAMPTZ, chiuso TIMESTAMPTZ);
-- Dal 28/11/2026: i caroselli di Instagram preparati da Unia (testi e scene in dati, correzioni di jk, costi). Vedi caroselli.py.
CREATE TABLE IF NOT EXISTS caroselli (
  id SERIAL PRIMARY KEY, voce_id INT NOT NULL REFERENCES voci(id), scheda_id INT REFERENCES schede(id), numero INT NOT NULL,
  stato TEXT NOT NULL DEFAULT 'in_preparazione', titolo TEXT NOT NULL DEFAULT '', copertina TEXT NOT NULL DEFAULT '', lunghezza INT,
  dati JSONB NOT NULL DEFAULT '{}'::jsonb, correzioni JSONB NOT NULL DEFAULT '[]'::jsonb, costi JSONB NOT NULL DEFAULT '{}'::jsonb,
  cartella TEXT NOT NULL DEFAULT '', creato TIMESTAMPTZ NOT NULL DEFAULT now(), deciso TIMESTAMPTZ);
"""
# Voci (la base di conoscenza): in_coda -> studiata (scheda con posizione) ; da_rivedere (studio non riuscito).
#   origine: iniziale (elenco di jk) · jk (chiesta con /studia) · tema (nata da un tema pesante) · collegamento (crescita autonoma).
# Temi (di cosa si parla in chat): aperto -> in_studio (ha superato la soglia di peso ed è diventato una voce).
# Tesi (affermazioni di jk o dubbi di Unia da verificare): aperta -> sostenuta | contestata | incerta | senza_prove | non_verificabile.
# Esperimenti (nei testi «tarature»: una variabile dello studio cambiata su poche schede): in_attesa -> in_corso -> da_chiudere -> chiuso ;
#   rifiutato (jk) · fermato (/taratura ferma) · non_concluso (7 notti senza finire). Vedi esperimenti.py.
# Caroselli: in_preparazione -> in_attesa (inviato a jk) -> approvato ; sostituito (ne è arrivato uno nuovo) ; fallito.
# Le tabelle intuizioni, lenti e post appartengono al sistema precedente (Atlante): restano come archivio.


async def apri() -> None:
    global POOL
    POOL = AsyncConnectionPool(config.DATABASE_URL, min_size=1, max_size=6, open=False,
                               kwargs={"autocommit": True, "row_factory": dict_row, "prepare_threshold": 0,
                                       "options": "-c TimeZone=Europe/Rome"})  # orari del diario in ora italiana
    await POOL.open()
    async with POOL.connection() as c:
        await c.execute("CREATE EXTENSION IF NOT EXISTS vector")
        await c.execute(SCHEMA, prepare=False)


async def tutti(sql: str, *args: Any) -> list[dict]:
    async with POOL.connection() as c:
        cur = await c.execute(sql, args)
        return await cur.fetchall() if cur.description else []


async def uno(sql: str, *args: Any) -> dict | None:
    righe = await tutti(sql, *args)
    return righe[0] if righe else None


def j(x: Any) -> str:
    return json.dumps(x, ensure_ascii=False, default=str)


# ---------------------------------------------------------------- diario e stato
async def diario(nota: str, tipo: str = "nota") -> None:
    await tutti("INSERT INTO diario (tipo, nota) VALUES (%s, %s)", tipo, nota.strip())


def tipo_detto(tipo: str) -> str:
    """Il tipo di una voce del diario o di una proposta come lo leggono jk e Unia: dal 26/11/2026 le prove sul processo di studio si
    chiamano «tarature», ma nel database il tipo resta 'esperimento' (nessuna migrazione)."""
    return "taratura" if tipo == "esperimento" else tipo


async def diario_dal(quando: dt.datetime, limite: int = 200) -> list[dict]:
    return await tutti("SELECT quando, tipo, nota FROM diario WHERE quando >= %s ORDER BY quando LIMIT %s", quando, limite)


async def leggi_stato(chiave: str, predefinito: Any = None) -> Any:
    r = await uno("SELECT valore FROM stato WHERE chiave = %s", chiave)
    return r["valore"] if r else predefinito


async def scrivi_stato(chiave: str, valore: Any) -> None:
    await tutti("INSERT INTO stato (chiave, valore) VALUES (%s, %s::jsonb) "
                "ON CONFLICT (chiave) DO UPDATE SET valore = EXCLUDED.valore", chiave, j(valore))


# ---------------------------------------------------------------- costi
CHAT = "conversazione%"   # le fasi della chat: pagano con la riserva della chat, non con il tetto dei lavori


async def aggiungi_costo(fase: str, usd: float) -> None:
    ora = dt.datetime.now(config.TZ)
    await tutti("INSERT INTO costi (giorno, ora, fase, usd) VALUES (%s, %s, %s, %s) "
                "ON CONFLICT (giorno, ora, fase) DO UPDATE SET usd = costi.usd + EXCLUDED.usd", ora.date(), ora.hour, fase, usd)


async def costo_oggi(chat: bool | None = None) -> float:
    """Spesa di oggi: tutta (chat=None), solo la chat (True) o solo i lavori (False)."""
    filtro = "" if chat is None else ("AND fase LIKE %s" if chat else "AND fase NOT LIKE %s")
    args = () if chat is None else (CHAT,)
    r = await uno(f"SELECT COALESCE(SUM(usd), 0) AS t FROM costi WHERE giorno = %s {filtro}", dt.datetime.now(config.TZ).date(), *args)
    return float(r["t"])


async def costo_lavori_totale() -> float:
    """Tutta la spesa non di chat, di sempre: la differenza prima/dopo uno studio dà il costo della scheda anche a cavallo della mezzanotte."""
    r = await uno("SELECT COALESCE(SUM(usd), 0) AS t FROM costi WHERE fase NOT LIKE %s", CHAT)
    return float(r["t"])


BASE = "base.%"   # le fasi dell'elenco iniziale: fuori dal tetto settimanale finché la base non è completa


async def spesa_per_gruppo(dal: dt.date, base_completa: dt.date | None = None) -> dict:
    """Spesa da `dal` a oggi in tre gruppi: chat, base (fuori tetto) e resto. Le fasi "base." passano nel resto solo per i giorni
    dopo quello in cui la base è stata completata (base_completa); senza quella data restano sempre fuori."""
    fuori = "(fase LIKE %s AND (%s::date IS NULL OR giorno <= %s::date))"
    r = await uno(f"SELECT COALESCE(SUM(usd) FILTER (WHERE fase LIKE %s), 0) AS chat, "
                  f"COALESCE(SUM(usd) FILTER (WHERE {fuori}), 0) AS base, "
                  f"COALESCE(SUM(usd) FILTER (WHERE fase NOT LIKE %s AND NOT {fuori}), 0) AS resto "
                  f"FROM costi WHERE giorno >= %s",
                  CHAT, BASE, base_completa, base_completa, CHAT, BASE, base_completa, base_completa, dal)
    return {k: float(r[k]) for k in ("chat", "base", "resto")}


# ---------------------------------------------------------------- lezioni (manuale)
async def lezioni_attive() -> list[dict]:
    return await tutti("SELECT id, testo, motivo FROM lezioni WHERE attiva ORDER BY id")


async def testo_manuale() -> str:
    lez = await lezioni_attive()
    if not lez:
        return "# Manuale di Unia\nAncora nessuna lezione."
    return "# Manuale di Unia (lezioni approvate da jk)\n" + "\n".join(f"- [{l['id']}] {l['testo']}" for l in lez)
