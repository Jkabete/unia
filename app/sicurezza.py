"""Ciò che il bot sa della sicurezza del server: legge soltanto i file che Sentinella e Revisore scrivono in /data/sicurezza
(i due controlli girano sul server, fuori da questo contenitore: codice in /opt/unia/sicurezza, vedi LEGGIMI.md).

REGOLA: questi file e le righe «SICUREZZA …» del log non entrano MAI nel contesto di un modello (chat, riflessione, diario breve,
caroselli). I log contengono testo scritto da estranei; qui arrivano solo campi fissi, ma la regola vale lo stesso. Per questo il
modulo lo importa solo bot.py, per il comando /sicurezza e per la riga del resoconto, e non scrive nulla nel diario né nel database.
I testi sono frasi fisse composte qui: dai file si prendono solo numeri, orari, indirizzi e nomi di forma controllata.
"""
import datetime as dt
import ipaddress
import json
import re
from pathlib import Path

import config

GRAVITA = ("alta", "media", "bassa")
MINUTI_FERMA = 10   # oltre, il resoconto dice che la Sentinella è ferma

# Devono restare allineati con sicurezza/regole.py (TIPI) e sicurezza/revisore.py (TESTI, A_MANO): lo controlla una prova.
EVENTI = {
    "conflict": "Conflict di Telegram (un altro programma con lo stesso token)",
    "estraneo": "Chat sconosciuta che scrive al bot",
    "ssh_nuovo": "Accesso SSH da un indirizzo mai visto",
    "ssh_forzato": "Accesso SSH riuscito dopo molti tentativi falliti",
    "ssh_falliti": "Tentativi SSH falliti (conteggio del giorno)",
    "file_cambiato": "File delicato cambiato",
    "contenitore_nuovo": "Contenitore fuori dall'elenco di riferimento",
    "contenitore_prova": "Contenitore di prova, poi sparito",
    "contenitore_breve": "Contenitore visto per meno di due giri",
    "immagine_nuova": "Immagine fuori dall'elenco di riferimento",
    "utente_nuovo": "Utente nuovo sul server",
    "porta_nuova": "Porta nuova in ascolto verso internet",
    "unia_ferma": "Contenitore unia fermo o instabile da più di 10 minuti",
    "unia_ripartita": "Contenitore unia ripartito dopo un fermo",
    "pubblicazione_bloccata": "Pubblicazione delle 06:00 bloccata",
    "pubblicazione_mancata": "Pubblicazione delle 06:00 non avvenuta",
}
ROUTINE = ("ssh_falliti",)   # c'è ogni giorno su qualsiasi server raggiungibile da internet: non conta nella riga del mattino
CONTROLLI = {
    "ssh_root_password": "Accesso di root con password",
    "ssh_password": "Accesso SSH con password",
    "blocco_tentativi": "Blocco automatico dopo tentativi falliti",
    "firewall": "Firewall del server",
    "aggiornamenti_sicurezza": "Aggiornamenti di sicurezza in sospeso",
    "aggiornamenti_automatici": "Aggiornamenti automatici",
    "riavvio_richiesto": "Riavvio del server richiesto",
    "orologio": "Orologio del server",
    "porte_aperte": "Porte in ascolto verso internet",
    "servizi_interni": "Postgres e Gotenberg non raggiungibili da fuori",
    "n8n_eta": "n8n: versione ed età dell'immagine",
    "n8n_https": "n8n: risposta in https",
    "n8n_accesso": "n8n: richiesta di accesso",
    "env_permessi": "Permessi del file .env",
    "copie_permessi": "Permessi delle copie del database e degli export",
    "socket_docker": "Socket di docker nei contenitori",
    "segreti_osservatorio": "Chiavi nel repository osservatorio (file e cronologia)",
    "segreti_cronologia": "Chiavi nella cronologia git di /opt/unia",
    "segreti_log": "Chiavi nei log",
    "chiave_anthropic": "Età della chiave Anthropic",
    "chiave_telegram": "Età del token Telegram",
    "chiave_fal": "Età della chiave fal.ai",
    "chiave_openalex": "Età della chiave OpenAlex",
    "chiave_postgres": "Età della password di Postgres",
    "chiave_github": "Età della chiave di pubblicazione su GitHub",
    "pacchetti_vulnerabili": "Vulnerabilità note nei pacchetti Python",
    "immagini_eta": "Età delle immagini docker",
    "docker_versione": "Versione di docker",
    "bot_estranei": "Il bot ignora le chat estranee",
    "copia_database": "Copia recente e integra del database",
    "spazio_disco": "Spazio libero su disco",
    "sentinella_viva": "Sentinella in funzione",
}
A_MANO = ["Console di Anthropic: consumo della chiave e accessi recenti", "Instagram: accessi recenti", "GitHub: accessi recenti",
          "fal.ai: accessi recenti e consumo", "Pannello netcup: accessi recenti", "Verifica in due passaggi attiva su ognuno dei cinque"]

FORMA_ORA = re.compile(r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d$")
FORMA_FILE = re.compile(r"^/[A-Za-z0-9._@/+-]{1,200}$")
FORMA_NOME = re.compile(r"^[A-Za-z0-9._:/-]{1,80}$")


def cartella() -> Path:
    return config.DATA_DIR / "sicurezza"


def _json(percorso: Path):
    try:
        return json.loads(percorso.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _ora(valore) -> dt.datetime | None:
    if isinstance(valore, str) and FORMA_ORA.match(valore):
        try:
            return dt.datetime.strptime(valore, "%Y-%m-%dT%H:%M:%S")
        except ValueError:
            return None
    return None


def _adesso() -> dt.datetime:
    return dt.datetime.now(config.TZ).replace(tzinfo=None, microsecond=0)   # i due controlli scrivono l'ora italiana senza fuso


def _numero(v) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def _ip(v) -> bool:
    try:
        ipaddress.ip_address(v)
        return isinstance(v, str)
    except ValueError:
        return False


def eventi(ore: int, adesso: dt.datetime | None = None) -> list[dict]:
    """Gli eventi delle ultime ore, solo quelli di tipo e gravità noti. Una riga rovinata si salta."""
    limite = (adesso or _adesso()) - dt.timedelta(hours=ore)
    trovati = []
    try:
        righe = (cartella() / "eventi.jsonl").read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    for riga in righe:
        try:
            e = json.loads(riga)
        except ValueError:
            continue
        if isinstance(e, dict) and e.get("tipo") in EVENTI and e.get("gravita") in GRAVITA and (t := _ora(e.get("ora"))) and t >= limite:
            trovati.append(e)
    return trovati


def rapporti() -> list[dict]:
    """I rapporti del Revisore dal più vecchio al più recente, con i soli controlli di identificativo noto."""
    trovati = []
    for percorso in sorted(cartella().glob("audit-????-??-??.json")):
        r = _json(percorso)
        if isinstance(r, dict) and _ora(r.get("ora")) and isinstance(r.get("controlli"), list):
            r["controlli"] = [c for c in r["controlli"] if isinstance(c, dict) and c.get("id") in CONTROLLI and c.get("gravita") in GRAVITA]
            trovati.append(r)
    return trovati


def _dettaglio(e: dict) -> str:
    """L'unico dettaglio di un evento che si mostra, dopo averne ricontrollato la forma."""
    if _ip(e.get("ip")):
        return e["ip"]
    if _numero(e.get("chat")):
        return f"chat {e['chat']}"
    if isinstance(e.get("file"), str) and FORMA_FILE.match(e["file"]):
        return e["file"]
    if _numero(e.get("porta")):
        return f"porta {e['porta']}"
    if isinstance(e.get("nome"), str) and FORMA_NOME.match(e["nome"]):
        return e["nome"]
    if _numero(e.get("n")):
        return f"{e['n']}"
    return ""


def _giorno_ora(t: dt.datetime) -> str:
    return f"{t:%d/%m} alle {t:%H:%M}"


def stato_sentinella(adesso: dt.datetime) -> tuple[str, dt.datetime | None]:
    """('mai' | 'ferma' | 'attiva', ora dell'ultimo giro)."""
    ultimo = _ora((_json(cartella() / "battito.json") or {}).get("ora"))
    if not ultimo:
        return "mai", None
    return ("ferma" if adesso - ultimo > dt.timedelta(minutes=MINUTI_FERMA) else "attiva"), ultimo


def testo(adesso: dt.datetime | None = None) -> str:
    """/sicurezza: stato della Sentinella, eventi degli ultimi 7 giorni per tipo, ultimo rapporto del Revisore. Senza modello."""
    adesso = adesso or _adesso()
    stato, ultimo = stato_sentinella(adesso)
    parti = [{"mai": "Sentinella: nessun giro registrato.",
              "ferma": f"Sentinella: ferma, ultimo giro il {_giorno_ora(ultimo)}." if ultimo else "",
              "attiva": f"Sentinella: attiva, ultimo giro alle {ultimo:%H:%M}." if ultimo else ""}[stato]]
    per_tipo: dict[str, list[dict]] = {}
    for e in eventi(7 * 24, adesso):
        per_tipo.setdefault(e["tipo"], []).append(e)
    if per_tipo:
        peggiore = lambda es: min(GRAVITA.index(e["gravita"]) for e in es)
        righe = []
        for tipo, es in sorted(per_tipo.items(), key=lambda v: (peggiore(v[1]), -len(v[1]))):
            recente = max(es, key=lambda e: e["ora"])
            dettaglio = _dettaglio(recente)
            righe.append(f"· [{GRAVITA[peggiore(es)]}] {EVENTI[tipo]}: {len(es)} (ultimo il {_giorno_ora(_ora(recente['ora']))}" + (f", {dettaglio}" if dettaglio else "") + ")")
        parti.append("Eventi degli ultimi 7 giorni:\n" + "\n".join(righe))
    else:
        parti.append("Eventi degli ultimi 7 giorni: nessuno.")
    tutti = rapporti()
    if not tutti:
        parti.append("Revisore: nessun rapporto.")
    else:
        r = tutti[-1]
        da_sistemare = sorted((c for c in r["controlli"] if c.get("esito") == "da_sistemare"), key=lambda c: GRAVITA.index(c["gravita"]))
        incerti = sum(1 for c in r["controlli"] if c.get("esito") == "non_verificabile")
        nuove = r.get("nuove") if isinstance(r.get("nuove"), list) else []
        testa = f"Revisore: rapporto del {_giorno_ora(_ora(r['ora']))}. Voci da sistemare: {len(da_sistemare)}" + (f", non verificabili: {incerti}" if incerti else "") + "."
        parti.append(testa + ("\n" + "\n".join(f"· [{c['gravita']}] {CONTROLLI[c['id']]}" + (" (nuova)" if c["id"] in nuove else "") for c in da_sistemare) if da_sistemare else ""))
        parti.append("Il rapporto completo, con il significato di ogni voce e come si sistema, si legge sul server con: unia-sicurezza audit")
    return "\n\n".join(parti)


def riga_mattino(adesso: dt.datetime | None = None) -> tuple[str, bool]:
    """La riga del resoconto delle 9:30 e se da sola giustifica un messaggio dopo una notte vuota (eventi di gravità media o alta,
    Sentinella ferma, domenica con il rapporto). Dove i due controlli non sono installati non c'è nessuna riga."""
    adesso = adesso or _adesso()
    if not cartella().is_dir():
        return "", False
    stato, ultimo = stato_sentinella(adesso)
    recenti = [e for e in eventi(24, adesso) if e["tipo"] not in ROUTINE]
    if stato != "attiva":
        riga, forza = (f"Sicurezza: la Sentinella è ferma da {ultimo:%H:%M}." if ultimo else "Sicurezza: la Sentinella non ha ancora fatto un giro."), True
    elif recenti:
        riga = f"Sicurezza: {len(recenti)} event{'o' if len(recenti) == 1 else 'i'} nelle ultime 24 ore (/sicurezza)."
        forza = any(e["gravita"] != "bassa" for e in recenti)
    else:
        riga, forza = "Sicurezza: regolare.", False
    if adesso.weekday() == 6:   # la domenica, dopo il Revisore delle 05:00
        tutti = rapporti()
        if tutti and _ora(tutti[-1]["ora"]).date() == adesso.date():
            r = tutti[-1]
            conta = lambda chiave: len([i for i in r.get(chiave, []) if i in CONTROLLI]) if isinstance(r.get(chiave), list) else 0
            n = sum(1 for c in r["controlli"] if c.get("esito") == "da_sistemare")
            riga += (f"\nRevisore: {n} voc{'e' if n == 1 else 'i'} da sistemare, {conta('nuove')} nuov{'a' if conta('nuove') == 1 else 'e'} e "
                     f"{conta('risolte')} risolt{'a' if conta('risolte') == 1 else 'e'} rispetto alla settimana prima (/sicurezza).")
            if r.get("a_mano") is True:
                riga += "\nControlli a mano di questo mese:\n" + "\n".join("· " + a for a in A_MANO)
        else:
            riga += "\nRevisore: il rapporto di oggi non c'è."
        forza = True
    return riga, forza
