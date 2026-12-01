"""Conversazione con jk: agente LangChain (create_agent) con strumenti, memoria della chat su Postgres.

Qui vive la regola del contraddittorio: Unia può contraddire jk su un fatto solo con una fonte appena recuperata, una voce
della base o un ragionamento controllabile. Il codice controlla ogni risposta data senza consultare fonti: se contraddice
jk o cita dati di ricerca, aggiunge una nota e mette l'affermazione in coda per la verifica notturna."""
import datetime as dt
import json
import logging
import re
from typing import Literal

from langchain.agents import create_agent
from langchain.agents.middleware.types import AgentMiddleware
from langchain_anthropic.middleware import AnthropicPromptCachingMiddleware
from langchain_core.messages import AIMessage, HumanMessage
from langchain_core.tools import tool
from pydantic import BaseModel, Field

import config
import db
import fonti
import memoria
import modelli
import prompts
import proposte
import registro
import studio  # studio non importa conversazione: nessun ciclo (prima l'import era locale)

log = logging.getLogger("unia")
CHECKPOINTER = None  # AsyncPostgresSaver, impostato all'avvio


def giorno_logico() -> str:
    """Il giorno di Unia inizia alle 5: una chat alle 2 di notte appartiene al giorno prima."""
    return (dt.datetime.now(config.TZ) - dt.timedelta(hours=5)).date().isoformat()


async def thread_di_oggi() -> str:
    """Una conversazione al giorno; /nuova ne apre un'altra nello stesso giorno."""
    n = await db.leggi_stato(f"nuove-{giorno_logico()}", 0)
    return f"chat-{giorno_logico()}" + (f"-{n}" if n else "")


# ---------------------------------------------------------------- strumenti
def testo_voce(v: dict, sc: dict | None, completo: bool = True) -> str:
    """Una voce della base in forma leggibile: posizione, fatti verificati e fonti."""
    p = v.get("posizione") or {}
    if v["stato"] != "studiata":
        return f"[{v['id']}] «{v['titolo']}» ({v.get('area') or 'area da decidere'}): {'in coda, non ancora studiata' if v['stato'] == 'in_coda' else 'studio non riuscito: ' + (v.get('nota') or '')}"
    pr = p.get("prove") or {}
    righe = [f"[{v['id']}] {(v.get('area') or 'altro').upper()} · «{v['titolo']}»", f"Domanda: {p.get('domanda', '—')}"]
    if sc:
        righe.append(f"In breve: {sc['sintesi']}")
    # il motivo dell'etichetta, non solo i numeri: con "6 fonti indipendenti, peso 9" Unia leggeva un «fragile» come un guasto (19-20/11)
    righe.append(f"\nLa mia posizione ({studio.motivo_solidita(p.get('solidita'), pr)}; {pr.get('indipendenti', '?')} fonti indipendenti, peso {pr.get('peso', '?')}):\n{p.get('tesi', '—')}")
    if p.get("riassunto"):
        righe.append(f"In una riga: {p['riassunto']}")
    if p.get("argomenti"):
        righe.append("Perché:\n" + "\n".join(f"- {a['testo']} (fatti {', '.join(map(str, a['affermazioni']))})" for a in p["argomenti"]))
    righe.append(f"Obiezione più forte: {p.get('obiezione_piu_forte', '—')}")
    righe.append(f"Cosa mi farebbe cambiare idea: {p.get('cosa_mi_farebbe_cambiare_idea', '—')}")
    if p.get("dubbi_aperti"):
        righe.append("Dubbi aperti:\n" + "\n".join(f"- {d}" for d in p["dubbi_aperti"]))
    if p.get("collegamenti"):
        righe.append("Porta a: " + ", ".join(p["collegamenti"]))
    for c in (p.get("storia") or [])[-2:]:
        righe.append(f"Posizione cambiata il {c.get('quando', '?')}: {c.get('motivo', '')}")
    esp = ((sc or {}).get("misure") or {}).get("esperimento")
    if esp:   # la scheda dichiara di essere stata studiata con una variabile cambiata
        righe.append(f"Scheda studiata durante la taratura {esp.get('id')}: {esp.get('testo')}.")
    if sc and completo:
        ver = studio.verificate_da_scheda(sc)
        righe.append("\nFatti verificati:\n" + "\n".join(f"{i}. [{a['livello']}] {a['testo']} ({', '.join(a['fonti'])})" for i, a in enumerate(ver)))
        citati = {f for a in ver for f in a["fonti"]}
        righe.append("Fonti:\n" + "\n".join(
            f"{s['id']} · {s.get('autori') or '—'} ({s.get('anno') or 's.d.'}), {s.get('titolo', '')}. {s.get('rivista') or s.get('origine', '')}. "
            f"{('https://doi.org/' + s['doi']) if s.get('doi') else s.get('url', '')}" for s in (sc.get("fonti") or []) if s.get("id") in citati))
        if (sc.get("verifica") or {}).get("limiti"):
            righe.append(f"Limiti degli studi: {sc['verifica']['limiti']}")
    return "\n".join(righe)


@tool
async def cerca_base(argomento: str) -> str:
    """Cerca nella base di conoscenza di Unia le voci (con la sua posizione) e le schede di studio più vicine a un argomento."""
    righe = []
    for x in await memoria.simili("voci", argomento, 6):
        v = await db.uno("SELECT id, titolo, area, stato, posizione FROM voci WHERE id = %s", x["id"])
        if not v:
            continue
        p = v["posizione"] or {}
        righe.append(f"Voce [{v['id']}] «{v['titolo']}» ({v['area'] or 'altro'}, somiglianza {x['somiglianza']}): "
                     + (f"posizione {studio.motivo_solidita(p.get('solidita'), p.get('prove'))}. Tesi: {p.get('tesi', '')}" if v["stato"] == "studiata" else "non ancora studiata"))
    for x in await memoria.simili_schede(argomento, 3):
        r = await db.uno("SELECT domanda, sintesi FROM schede WHERE id = %s", x["id"])
        if r:
            righe.append(f"Scheda di studio [{x['id']}]: {r['domanda']} → {r['sintesi']}")
    return "\n".join(righe) or "Niente di pertinente nella base di conoscenza."


@tool
async def leggi_voce(id_voce: int) -> str:
    """Legge per intero una voce della base: posizione, argomenti, obiezione, dubbi, fatti verificati e fonti."""
    v = await db.uno("SELECT * FROM voci WHERE id = %s", id_voce)
    if not v:
        return "Voce non trovata."
    sc = await db.uno("SELECT * FROM schede WHERE id = %s", v["scheda_id"]) if v["scheda_id"] else None
    return testo_voce(v, sc)


@tool
async def aggiorna_posizione(id_voce: int, nuova_tesi: str, nuovo_riassunto: str, motivo: str) -> str:
    """Cambia la tua posizione su una voce della base, quando jk (o una fonte) ti ha convinto. Indica cosa ti ha fatto cambiare idea.
    nuovo_riassunto è la nuova tesi in una sola riga capibile al primo ascolto (circa 20 parole): stessa cosa, stesse cautele,
    niente di più. Un controllo lo confronta con la tesi e lo riscrive se serve. La posizione precedente resta nella storia della voce."""
    v = await db.uno("SELECT id, titolo, area, stato, posizione FROM voci WHERE id = %s", id_voce)
    if not v or v["stato"] != "studiata":
        return "Voce non trovata o non ancora studiata."
    p = dict(v["posizione"] or {})
    storia = list(p.get("storia") or []) + [{"quando": dt.datetime.now(config.TZ).strftime("%d/%m/%Y"), "prima": p.get("tesi", ""), "motivo": motivo.strip()}]
    # Il riassunto vecchio descriveva la tesi vecchia: quello nuovo nasce con la tesi nuova e passa lo stesso controllo dello studio.
    riassunto = await studio.riassunto_controllato(nuova_tesi.strip(), nuovo_riassunto, "conversazione", v["titolo"])
    p.update({"tesi": nuova_tesi.strip(), "riassunto": riassunto, "storia": storia[-10:]})
    await db.tutti("UPDATE voci SET posizione = %s::jsonb, aggiornata = now() WHERE id = %s", db.j(p), id_voce)
    await memoria.salva_voce(v["id"], v["area"], v["titolo"], p["tesi"])
    await db.diario(f"Ho cambiato posizione sulla voce «{v['titolo']}» [{v['id']}]. Prima: {storia[-1]['prima']} Ora: {p['tesi']} Motivo: {motivo}", "posizione")
    return "Posizione aggiornata. I fatti verificati e le fonti della scheda restano gli stessi."


@tool
async def cerca_studi_accademici(query_in_inglese: str) -> str:
    """Cerca studi scientifici (OpenAlex, Europe PMC, arXiv e altre banche dati). Scrivi la query in inglese, con parole chiave accademiche.
    Usalo prima di contraddire jk su un fatto o di citare una ricerca."""
    studi = await fonti.cerca_studi([query_in_inglese], massimo=6, istituti=False)
    if not studi:
        return "Nessuno studio pertinente con abstract trovato."
    return "\n\n".join(f"{s['titolo']} ({s['autori']}, {s['anno']}, {s['rivista'] or s['origine']}, {s['tipo']}, citato {s['citazioni']} volte) {s['url']}\n{s['abstract'][:700]}"
                       for s in studi)


@tool
async def registra_dubbio(affermazione: str, perche_dubito: str) -> str:
    """Registra un'affermazione (di jk, o tua) di cui dubiti ma su cui non hai una fonte: stanotte la verifichi sugli studi
    e domattina porti il risultato a jk. Usalo invece di contraddire a memoria."""
    # Ogni ramo dice cosa è successo davvero: prima un testo troppo corto riceveva «Era già in coda di verifica», che era falso.
    if len((affermazione or "").strip()) < 15:
        return "Non registrato: l'affermazione è troppo corta per essere verificata (servono almeno 15 caratteri). Riscrivila per intero."
    tid = await registro.salva_tesi(affermazione, f"Dubbio nato in chat: {perche_dubito}")
    if tid:
        await db.diario(f"Dubbio da verificare: «{affermazione}». {perche_dubito}", "dubbio")
        return "Registrato: lo verifico stanotte."
    gia = await registro.tesi_uguale(affermazione)
    if gia and gia["stato"] == "aperta":
        return "Non registrato di nuovo: era già in coda di verifica per stanotte."
    return (f"Non registrato di nuovo: la stessa affermazione è stata verificata negli ultimi 30 giorni (esito: {gia['stato']}). "
            "Leggi l'esito con /tesi.") if gia else "Non registrato: errore nel salvataggio."


@tool
async def proponi_lezione(azione: Literal["aggiungi", "modifica", "rimuovi"], testo: str, id_lezione: int, motivo: str) -> str:
    """Propone a jk di aggiungere, modificare o eliminare una lezione del manuale (jk approva o rifiuta con un pulsante).
    Usalo solo per principi generali e riutilizzabili. id_lezione è il numero tra parentesi quadre nel manuale (0 se aggiungi)."""
    return await proposte.proponi_lezione(azione, testo, id_lezione or None, motivo, "conversazione")


@tool
async def scrivi_diario(tipo: Literal["correzione", "errore", "osservazione", "idea", "decisione"], nota: str) -> str:
    """Annota nel diario di oggi: correzioni di jk, tuoi errori, osservazioni, idee. Il diario è la base della riflessione serale."""
    await db.diario(nota, tipo)
    return "Annotato."


@tool
async def leggi_diario(giorni: int = 2, tipo: str = "") -> str:
    """Rileggi per intero il diario degli ultimi giorni (al massimo 14), dal più recente. Il contesto ne mostra solo una parte, accorciata:
    usalo quando ti serve il testo completo di una voce o una cosa più vecchia. tipo filtra per tipo (correzione, decisione, errore,
    proposta, studio, riflessione, osservazione, idea, dubbio, tesi); vuoto = tutti."""
    giorni = max(1, min(14, giorni))
    voci = await db.tutti("SELECT quando, tipo, nota FROM diario WHERE quando > now() - make_interval(days => %s) AND (%s = '' OR tipo = %s) "
                          "ORDER BY quando DESC LIMIT 60", giorni, tipo, tipo)
    testo = "\n".join(f"- {v['quando'].astimezone(config.TZ):%d/%m %H:%M} [{db.tipo_detto(v['tipo'])}] {v['nota']}" for v in voci)
    return (testo[:30000] or "Nessuna voce.") + ("\n(solo le 60 più recenti)" if len(voci) == 60 else "")


STRUMENTI = [cerca_base, leggi_voce, aggiorna_posizione, cerca_studi_accademici, registra_dubbio, proponi_lezione, scrivi_diario, leggi_diario,
             {"type": "web_search_20250305", "name": "web_search", "max_uses": 3}]
# Registrare un dubbio non è consultare una fonte: prima registra_dubbio esentava tutto il messaggio dal controllo.
STRUMENTI_CON_FONTI = {"cerca_base", "leggi_voce", "cerca_studi_accademici"}


# ---------------------------------------------------------------- contesto
# Il contesto va in ogni messaggio di jk e resta nello storico (vedi sotto, cache): per questo è corto, circa 1.500 token (prima 4.150).
# Quello che non cambia mai (orari, regole della spesa) sta nelle istruzioni fisse, in cache una volta sola: istruzioni_fisse().
LIMITE_DIARIO = 2000   # caratteri, circa 900 token (il contesto del 18/11 aveva 2,2 caratteri per token)
TAGLIO_VOCE = 200      # caratteri per voce del diario; il testo intero si rilegge con leggi_diario
# Errori tecnici: scritti dal codice quando una procedura non riesce. Tutti gli altri errori sono di ragionamento di Unia (fonti citate
# senza averle recuperate, azioni dichiarate e non fatte, errori annotati da Unia stessa) e contano come le correzioni di jk.
ERRORE_TECNICO = re.compile(r"^(Riassunto non riuscito|Scheda non riuscita|Riflessione serale saltata|Carosello non prodotto|Ricerca fallita|"
                            r"Studio notturno fallito)|timeout|timed out", re.IGNORECASE)
PLURALE = {"solida": "solide", "fragile": "fragili", "indiretta": "indirette"}
SCHEDA = re.compile(r"«(.+?)» \[(\d+)\].*?Posizione (\w+)", re.DOTALL)


def _corto(t: str, n: int) -> str:
    """Accorcia a n caratteri senza spezzare le parole."""
    return t if len(t) <= n else t[:n].rsplit(" ", 1)[0] + " …"


def _priorita(v: dict, gestite: set[int]) -> int:
    """Chi esce per ultimo quando il diario non sta nel limite (regola di jk del 18/11/2026): 3 = correzioni, decisioni ed errori di
    ragionamento; 2 = dubbi, osservazioni, idee, riflessioni, tesi, proposte in attesa; 1 = riga delle schede; 0 = errori tecnici,
    proposte già gestite e voci del sistema precedente. A parità esce prima la più vecchia."""
    t = v["tipo"]
    if t in ("correzione", "decisione") or (t == "errore" and not ERRORE_TECNICO.search(v["nota"])):
        return 3
    if t == "proposta":
        n = re.match(r"Proposta \w+ (\d+)", v["nota"])
        return 0 if n and int(n.group(1)) in gestite else 2
    if t in ("dubbio", "osservazione", "idea", "riflessione", "tesi"):
        return 2
    return 1 if t == "studio" else 0


async def diario_breve(limite: int = LIMITE_DIARIO) -> str:
    """Il diario delle ultime 48 ore per il contesto: le schede della notte in una riga per giorno, le altre voci una per una tagliate
    a TAGLIO_VOCE caratteri, dentro il limite. Prima dell'18/11 prendeva le PRIME 80 voci e ne tagliava la coda: Unia vedeva il diario
    solo fino alle 03:18 di quella notte."""
    voci = await db.tutti("SELECT quando, tipo, nota FROM diario WHERE quando > now() - interval '48 hours' ORDER BY quando")
    gestite = {r["id"] for r in await db.tutti("SELECT id FROM proposte WHERE stato <> 'in_attesa'")}
    righe = []   # (priorità, quando, testo)
    schede: dict[str, tuple[dt.datetime, list[tuple[str, str]]]] = {}   # giorno -> (ora dell'ultima scheda, [(voce, solidità)])
    riflessioni = [v for v in voci if v["tipo"] == "riflessione"]
    for v in voci:
        quando = v["quando"].astimezone(config.TZ)
        if v["tipo"] == "studio":
            m = SCHEDA.search(v["nota"])
            elenco = schede.setdefault(f"{quando:%d/%m}", (quando, []))[1]
            elenco.append((f"[{m.group(2)}] {_corto(m.group(1), 26)}", m.group(3)) if m else (_corto(v["nota"], 40), "?"))
            schede[f"{quando:%d/%m}"] = (quando, elenco)
            continue
        if riflessioni and v is riflessioni[-1]:
            continue   # l'ultima riflessione sta nello spazio fisso
        nota = v["nota"] if len(v["nota"]) <= TAGLIO_VOCE else v["nota"][:TAGLIO_VOCE].rsplit(" ", 1)[0] + " …"
        righe.append((_priorita(v, gestite), quando, f"- {quando:%d/%m %H:%M} [{db.tipo_detto(v['tipo'])}] {nota}"))
    # Spazio fisso (richiesta di jk del 18/11/2026): le schede dell'ultima notte di studio e l'ultima riflessione ci sono sempre, fuori
    # dalla gara delle priorità, così Unia sa da sola cosa ha studiato di recente. Circa 150 token, tolti dal limite del diario.
    fisso = []
    def riga_schede(giorno: str, elenco: list) -> str:
        conta = {}
        for _, sol in elenco:
            conta[sol] = conta.get(sol, 0) + 1
        return (f"{giorno}: {len(elenco)} schede (" + ", ".join(f"{n} {PLURALE.get(sol, sol) if n > 1 else sol}" for sol, n in conta.items()) + "): " + ", ".join(t for t, _ in elenco))
    if schede:
        ultimo = max(schede, key=lambda g: schede[g][0])
        fisso.append("Schede dell'ultima notte di studio, " + riga_schede(ultimo, schede.pop(ultimo)[1]))
    if riflessioni:
        r = riflessioni[-1]
        fisso.append(f"Ultima riflessione ({r['quando'].astimezone(config.TZ):%d/%m %H:%M}): {_corto(r['nota'], 220)}")
    for giorno, (quando, elenco) in schede.items():   # le notti precedenti restano nel diario, con priorità bassa
        righe.append((1, quando, f"- {giorno} [schede] " + riga_schede(giorno, elenco)))
    testo_fisso = "\n".join(fisso)
    limite -= len(testo_fisso)
    # si tolgono le voci a partire dalla priorità più bassa e, a parità, dalla più vecchia, finché il testo sta nel limite
    tenute = sorted(righe, key=lambda r: (r[0], r[1]))
    tolte = 0
    while tenute and sum(len(r[2]) + 1 for r in tenute) > limite:
        tenute.pop(0)
        tolte += 1
    testo = "\n".join(r[2] for r in sorted(tenute, key=lambda r: r[1], reverse=True))   # dal più recente
    return (testo_fisso + "\n\n" if testo_fisso else "") + (testo or "vuoto") + (f"\n({tolte} voci non mostrate: leggi_diario per il testo completo)" if tolte else
                                 "\n(voci lunghe accorciate: leggi_diario per il testo completo)")


def istruzioni_fisse() -> str:
    """La parte del vecchio contesto che non cambia mai: sta nelle istruzioni di sistema, in cache una volta sola."""
    return (f"# Il tuo ritmo automatico (ora italiana)\nAlle {config.ORA_RIFLESSIONE} rileggi la giornata: proponi lezioni, aggiorni il peso dei temi "
            f"e scegli le affermazioni di jk da verificare. Alle {config.ORA_STUDIO} studi: le voci in coda (le richieste di jk, fino a {config.VOCI_PER_NOTTE} "
            f"dell'elenco iniziale, poi quelle nate da temi e collegamenti entro {config.QUOTA_AUTONOMA_NOTTE_USD:g} $ a notte) e le verifiche. "
            f"Alle {config.ORA_BUONGIORNO} mandi a jk un solo messaggio con il resoconto. jk può chiedere una scheda con /studia argomento.\n\n"
            # Chi paga cosa: il 17/11 Unia, senza queste righe, ha detto a jk che /studia rientrava nel budget settimanale, ed era falso.
            f"# Chi paga cosa (regole del codice: non dedurre altro; le cifre del momento sono nel contesto del messaggio)\n"
            f"- Un solo tetto di spesa: {config.TETTO_SETTIMANALE_USD:g} $ ogni 7 giorni (finestra mobile, conteggio dal {config.INIZIO_TETTO:%d/%m}), "
            f"diviso in {config.RISERVA_CHAT_SETTIMANA_USD:g} $ per la chat e {config.RESTO_SETTIMANA_USD:g} $ per i lavori (schede chieste con /studia, /rifai, "
            f"crescita autonoma, verifiche, riflessione); /budget N aggiunge N $ ai lavori per 7 giorni.\n"
            f"- Limite di sicurezza: chat e lavori insieme al massimo {config.LIMITE_GIORNO_USD:g} $ al giorno.\n"
            f"- Le voci dell'elenco iniziale sono fuori dal tetto finché l'elenco non è finito, con un limite loro di {config.TETTO_BASE_GIORNO_USD:g} $ "
            f"al giorno; poi rientrano nel tetto.\n"
            f"- Se il residuo non basta per una scheda, /studia non parte e la voce si studia di notte.\n"
            f"- La crescita autonoma (voci nate da temi che superano il peso {config.SOGLIA_TEMA:g} o da collegamenti, verifiche delle affermazioni) "
            f"spende al massimo {config.QUOTA_AUTONOMA_NOTTE_USD:g} $ a notte, dentro i lavori. jk vede lo stato con /stato e la spesa con /costo e /budget.\n\n"
            "# Il contesto nei messaggi di jk\nIn coda a ogni messaggio di jk il sistema aggiunge una nota con la situazione di quel momento "
            "(ora, base, temi, affermazioni, spesa, diario accorciato). Non l'ha scritta jk. Vale l'ultima: quelle dei messaggi precedenti sono superate.")


async def _contesto() -> str:
    ora = dt.datetime.now(config.TZ)
    giorni = ["lunedì", "martedì", "mercoledì", "giovedì", "venerdì", "sabato", "domenica"]
    mesi = ["gennaio", "febbraio", "marzo", "aprile", "maggio", "giugno", "luglio", "agosto", "settembre", "ottobre", "novembre", "dicembre"]
    oggi = f"{giorni[ora.weekday()]} {ora.day} {mesi[ora.month - 1]} {ora.year}, ore {ora:%H:%M}"
    base = await registro.stato_base()
    temi = await registro.temi_attivi(8)
    c, stima = await modelli.conti(), await registro.stima_voce()
    aperte = await db.tutti("SELECT testo FROM tesi WHERE stato = 'aperta' ORDER BY id DESC LIMIT 5")
    recenti = await db.tutti("SELECT testo, stato, esito->>'conclusione' AS conclusione FROM tesi WHERE verificata > now() - interval '3 days' "
                             "AND stato <> 'non_verificabile' ORDER BY verificata DESC LIMIT 3")
    corto = lambda t, n: (t or "") if len(t or "") <= n else t[:n].rsplit(" ", 1)[0] + " …"
    spesa = (f"Settimana (dal {c['dal']:%d/%m}): chat {c['chat']:.2f} $ su {config.RISERVA_CHAT_SETTIMANA_USD:g}, lavori {c['resto']:.2f} $ su {c['tetto_resto']:g}. "
             f"Oggi chat e lavori {c['oggi_fuori_base']:.2f} $ su {config.LIMITE_GIORNO_USD:g}"
             + (f"; elenco iniziale {c['oggi_base']:.2f} $ su {config.TETTO_BASE_GIORNO_USD:g} (fuori tetto)" if c["base_completa"] is None
                else f"; elenco iniziale completo dal {c['base_completa']:%d/%m}")
             + f". Una scheda costa circa {stima['usd']:.2f} $.")
    return (f"# Situazione\nOggi è {oggi}.\n"
            f"Base di conoscenza: {base['studiate']} voci studiate ({base['iniziali_fatte']} su {base['iniziali']} dell'elenco iniziale di jk), "
            f"{base['iniziali_in_coda'] + base['coda_autonoma']} in coda, {base['da_rivedere']} non riuscite.\n"
            f"Spesa: {spesa}\n\n"
            "# Temi che stai seguendo (peso attuale; oltre " + f"{config.SOGLIA_TEMA:g} un tema diventa una voce da studiare)\n"
            + ("\n".join(f"- {t['nome']} ({t['peso']:g})" + (f": {t['descrizione']}" if t["descrizione"] else "") for t in temi) or "nessuno ancora")
            + "\n\n# Affermazioni in attesa di verifica stanotte\n" + ("\n".join(f"- {t['testo']}" for t in aperte) or "nessuna")
            + "\n\n# Verifiche degli ultimi giorni\n" + ("\n".join(f"- «{corto(t['testo'], 120)}»: {t['stato']}. {corto(t['conclusione'], 150)}" for t in recenti) or "nessuna")
            + f"\n\n# Diario delle ultime 48 ore (dal più recente)\n{await diario_breve()}")


# ---------------------------------------------------------------- cache del prompt (18/11/2026)
# Il 17/11 la chat costava circa 0,18 $ a messaggio: ogni chiamata rileggeva a prezzo pieno istruzioni, strumenti e tutto lo storico,
# perché il contesto (con l'ora al minuto) stava dentro le istruzioni e cambiava a ogni chiamata. Ora l'ordine è stabile:
#   strumenti + istruzioni fisse  [cache]  ->  storico  ->  ultimo messaggio di jk con il suo contesto  [cache]  ->  chiamate del turno [cache in coda]
# Il contesto è salvato nello storico insieme al messaggio di jk, esattamente come è stato mandato (decisione di jk del 18/11/2026):
# la prima versione lo aggiungeva solo nella richiesta, così al turno dopo il messaggio precedente tornava senza contesto e la cache
# si rompeva lì, riscrivendo tutta la risposta precedente di Unia (prova del 18/11: 4.175 token di contesto mancanti a ogni turno).
# Ora lo storico non cambia mai e coincide con quello che il modello ha visto. Durata 5 minuti: jk scrive di solito a pochi minuti
# di distanza e ogni lettura rinnova la cache senza costi (misura del 17/11).
CACHE = {"type": "ephemeral", "ttl": "5m"}
INTESTAZIONE_CONTESTO = ("[Nota del sistema, non scritta da jk: la situazione al momento di questo messaggio. "
                         "Vale l'ultima: quelle dei messaggi precedenti sono superate.]\n")


def messaggio_di_jk(testo: str, contesto: str) -> HumanMessage:
    """Il messaggio di jk come si salva e si manda: il suo testo, poi il contesto in un blocco separato."""
    return HumanMessage(content=[{"type": "text", "text": testo}, {"type": "text", "text": INTESTAZIONE_CONTESTO + contesto}])


def testo_di_jk(m) -> str:
    """Solo le parole di jk di un messaggio salvato (senza il contesto aggiunto dal sistema)."""
    if isinstance(m.content, str):
        return m.content
    return "".join(b.get("text", "") for b in m.content if isinstance(b, dict) and b.get("type") == "text"
                   and not b.get("text", "").startswith(INTESTAZIONE_CONTESTO))


class PuntoDiCache(AgentMiddleware):
    """Mette un punto di cache sull'ultimo messaggio di jk, solo nella richiesta (lo stato salvato non cambia). Serve nei turni con molte
    chiamate di strumenti: la cache automatica in coda cerca il turno precedente al massimo 20 blocchi indietro."""

    def applica(self, request):
        messaggi = list(request.messages)
        umani = [i for i, m in enumerate(messaggi) if m.type == "human"]
        if not umani:
            return request
        i, m = umani[-1], messaggi[umani[-1]]
        blocchi = [dict(b) if isinstance(b, dict) else {"type": "text", "text": b}
                   for b in (m.content if isinstance(m.content, list) else [m.content])]
        blocchi[-1] = {**blocchi[-1], "cache_control": CACHE}
        messaggi[i] = HumanMessage(content=blocchi, id=m.id)
        return request.override(messages=messaggi)

    def wrap_model_call(self, request, handler):
        return handler(self.applica(request))

    async def awrap_model_call(self, request, handler):
        return await handler(self.applica(request))


def middleware_chat() -> list:
    # strumenti e istruzioni fisse con il loro punto di cache, più la cache automatica sulla coda della richiesta
    return [AnthropicPromptCachingMiddleware(ttl=CACHE["ttl"]), PuntoDiCache()]


# ---------------------------------------------------------------- controllo del contraddittorio
class Controllo(BaseModel):
    senza_fonte: bool = Field(description="True se la risposta contraddice o corregge jk su una questione di fatto, oppure riporta risultati di "
                                          "ricerca, statistiche o citazioni di studi come fatti accertati")
    affermazione: str = Field(description="L'affermazione di fatto in questione, in una frase autonoma. Stringa vuota se senza_fonte è false")


NOTA_SENZA_FONTE = ("Nota: qui contraddico o cito dati senza aver consultato una fonte in questo messaggio. Prendilo come un dubbio, non come "
                    "un fatto: l'ho messo in coda e stanotte lo verifico sugli studi.")


def _ha_consultato_fonti(messaggi: list) -> bool:
    for m in messaggi:
        if m.type == "tool" and getattr(m, "name", "") in STRUMENTI_CON_FONTI:
            return True
        if isinstance(m, AIMessage) and isinstance(m.content, list):
            if any(isinstance(b, dict) and b.get("type") in ("server_tool_use", "web_search_tool_result") for b in m.content):
                return True
    return False


async def _controlla(domanda: str, risposta: str) -> str | None:
    """Se la risposta contraddice jk o cita dati senza che in questo turno sia stata consultata una fonte, restituisce l'affermazione."""
    try:
        c: Controllo = await modelli.ricerca(max_tokens=1000).with_structured_output(Controllo, method="json_schema").ainvoke(
            [("system", "Controlli la risposta di un assistente di ricerca. L'assistente in questo turno NON ha consultato fonti. "
                        "Segnala solo due casi: la risposta contraddice o corregge l'interlocutore su una questione di FATTO; oppure riporta "
                        "risultati di ricerca, percentuali, statistiche o studi come fatti accertati. Non segnalare: opinioni dichiarate come "
                        "tali, ragionamenti logici espliciti, domande, cultura generale pacifica, dubbi espressi come dubbi, questioni di gusto, "
                        "di valore o di organizzazione del lavoro."),
             ("user", f"Messaggio dell'interlocutore:\n{domanda[-3000:]}\n\nRisposta dell'assistente:\n{risposta[-4000:]}")],
            config=modelli.cfg("conversazione.controllo"))
        return c.affermazione.strip() if c.senza_fonte and c.affermazione.strip() else None
    except Exception as e:
        log.warning("Controllo del contraddittorio non riuscito: %s", e)
        return None


# ---------------------------------------------------------------- controlli del codice sulla risposta (nessun modello, costo zero)
# 1. Le fonti citate: ogni DOI o link nella risposta deve venire da uno strumento (in questa conversazione) o da una scheda della base.
#    Prima il codice controllava solo che una ricerca ci fosse stata: un DOI inventato accanto a fonti vere passava.
DOI = re.compile(r"\b10\.\d{4,9}/[^\s\"<>()\[\]«»,;]+", re.IGNORECASE)
URL = re.compile(r"https?://[^\s\"<>()\[\]«»]+", re.IGNORECASE)


def _pulisci(x: str) -> str:
    return x.rstrip(".,;:!?'\"").lower()


def _testo_fonti(messaggi: list) -> str:
    """Tutto ciò che gli strumenti hanno restituito nella conversazione: risultati delle banche dati, della base e della ricerca web."""
    parti = []
    for m in messaggi:
        if m.type == "tool":
            parti.append(str(m.content))
        elif isinstance(m, AIMessage) and isinstance(m.content, list):
            parti += [json.dumps(b, ensure_ascii=False) for b in m.content if isinstance(b, dict) and b.get("type") == "web_search_tool_result"]
    return "\n".join(parti).lower()


async def fonti_non_recuperate(risposta: str, messaggi: list) -> list[str]:
    recuperate = _testo_fonti(messaggi)
    dois = {_pulisci(d) for d in DOI.findall(risposta)}
    link = {_pulisci(u) for u in URL.findall(risposta) if "doi.org/" not in u.lower()}  # i link doi.org sono già nei DOI
    mancanti = []
    for x in sorted(dois | link):
        if x in recuperate:
            continue
        if await db.uno("SELECT 1 AS x FROM schede WHERE position(%s in lower(fonti::text)) > 0 LIMIT 1", x):
            continue
        mancanti.append(x)
    return mancanti


# 2. Le azioni dichiarate: se Unia scrive di aver annotato, registrato, proposto o cambiato qualcosa, lo strumento deve essere stato
#    chiamato, con successo, in questo stesso messaggio. Il codice non blocca la risposta: aggiunge una nota in coda (decisione di jk).
DICHIARAZIONI = {
    "scrivi_diario": (re.compile(r"(?<!non )\b(?:ho|l'ho|li ho|le ho) (?:annotat|scritt|segnat|registrat|mess)\w*\b[^.\n]{0,60}\bdiario\b", re.IGNORECASE),
                      "di aver scritto nel diario"),
    "registra_dubbio": (re.compile(r"(?<!non )\b(?:ho|l'ho|li ho|le ho) registrat\w*\b[^.\n]{0,60}\b(?:dubbi|verific)", re.IGNORECASE),
                        "di aver registrato un dubbio da verificare"),
    "proponi_lezione": (re.compile(r"(?<!non )\b(?:ho|l'ho|le ho) propost\w*\b[^.\n]{0,60}\b(?:lezion|manuale)", re.IGNORECASE),
                        "di aver proposto una lezione"),
    "aggiorna_posizione": (re.compile(r"(?<!non )\bho (?:cambiato|aggiornato|modificato) (?:la mia |la )?posizione\b", re.IGNORECASE),
                           "di aver cambiato una posizione"),
}
ESITI_FALLITI = ("Non registrato", "Voce non trovata")   # risposte degli strumenti che dicono: non è stato fatto


def azioni_non_eseguite(risposta: str, turno: list) -> list[str]:
    riuscite = {m.name for m in turno if m.type == "tool" and getattr(m, "status", "success") != "error"
                and not str(m.content).startswith(ESITI_FALLITI)}
    return [frase for nome, (schema, frase) in DICHIARAZIONI.items() if schema.search(risposta) and nome not in riuscite]


async def rispondi(testo: str) -> list[str]:
    """Manda un messaggio di jk all'agente e restituisce i testi della risposta."""
    if not await modelli.entro_riserva_chat():
        # Risposta senza modello: lo stato dei lavori si legge dal database, così jk sa sempre a che punto sono le cose.
        c = await modelli.conti()
        quando = ("riprendiamo a parlare domani: è finito il limite di oggi" if c["resta_giorno"] <= 0 else
                  f"riprendiamo quando la spesa degli ultimi 7 giorni scende sotto la riserva della chat ({registro._usd(config.RISERVA_CHAT_SETTIMANA_USD)})")
        return [f"La spesa per la chat è al limite: {quando}. Gli studi hanno una parte loro del tetto.\n\n" + await registro.testo_stato()]
    # istruzioni senza contesto: restano identiche per tutta la giornata (cambiano solo se jk approva una lezione)
    agente = create_agent(modelli.forte(), STRUMENTI, system_prompt=await prompts.sistema("conversazione", istruzioni_fisse()),
                          middleware=middleware_chat(), checkpointer=CHECKPOINTER, name="conversazione")
    stato = await agente.ainvoke({"messages": [messaggio_di_jk(testo, await _contesto())]},
                                 config={**modelli.cfg("conversazione"), "configurable": {"thread_id": await thread_di_oggi()}, "recursion_limit": 25})
    # Solo i messaggi prodotti in questo turno, dopo l'ultimo messaggio di jk.
    messaggi = stato["messages"]
    ultimo_utente = max(i for i, m in enumerate(messaggi) if m.type == "human")
    turno = messaggi[ultimo_utente + 1:]
    risposte = []
    for m in turno:
        if isinstance(m, AIMessage):
            t = str(m.text)
            if t and t.strip():
                risposte.append(t.strip())
    if not risposte:
        return ["(Nessuna risposta testuale.)"]
    completa = "\n".join(risposte)
    # I due controlli del codice guardano il testo del modello, prima che si aggiungano note.
    mancanti = await fonti_non_recuperate(completa, messaggi)
    non_eseguite = azioni_non_eseguite(completa, turno)
    if len(completa) > 200 and not _ha_consultato_fonti(turno):
        affermazione = await _controlla(testo, completa)
        if affermazione:
            await registro.salva_tesi(affermazione, "Detto da Unia in chat senza consultare fonti")
            risposte[-1] += "\n\n" + NOTA_SENZA_FONTE
    if mancanti:
        risposte[-1] += ("\n\nNota del codice: queste fonti citate non risultano tra quelle recuperate dalle banche dati in questa conversazione "
                         "né tra quelle della base: " + ", ".join(mancanti) + ". Prendile come da verificare.")
        await db.diario(f"Citate in chat fonti non recuperate da nessuno strumento: {', '.join(mancanti)}.", "errore")
    if non_eseguite:
        risposte[-1] += ("\n\nNota del codice: in questa risposta dico " + " e ".join(non_eseguite)
                         + ", ma in questo messaggio non è successo. Quella frase non è vera.")
        await db.diario(f"Ho dichiarato in chat azioni non eseguite: {'; '.join(non_eseguite)}.", "errore")
    return risposte


async def trascrizione_di_oggi() -> str:
    """Testo delle chat di oggi con jk (tutte le conversazioni della giornata), per la riflessione serale."""
    n = await db.leggi_stato(f"nuove-{giorno_logico()}", 0)
    thread = [f"chat-{giorno_logico()}"] + [f"chat-{giorno_logico()}-{i}" for i in range(1, n + 1)]
    righe = []
    for tid in thread:
        cp = await CHECKPOINTER.aget_tuple({"configurable": {"thread_id": tid}})
        if not cp:
            continue
        for m in cp.checkpoint["channel_values"].get("messages", []):
            if m.type in ("human", "ai"):
                t = testo_di_jk(m) if m.type == "human" else str(m.text)   # senza il contesto aggiunto dal sistema
                if t and t.strip():
                    righe.append(f"{'jk' if m.type == 'human' else 'Unia'}: {t.strip()}")
    return "\n".join(righe)
