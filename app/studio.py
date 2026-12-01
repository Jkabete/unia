"""Studio di una voce della base di conoscenza (grafo LangGraph):
voce -> domanda e query -> fonti pertinenti -> scheda -> verifica di ogni affermazione -> posizione di Unia -> salvataggio.

Il risultato è una "scheda con posizione": fatti verificati con le loro fonti, la tesi di Unia, l'obiezione più forte,
i dubbi aperti e i collegamenti verso altri argomenti. La regola delle fonti la applica il codice: una posizione è
"solida" solo se gli argomenti che la reggono poggiano su abbastanza fonti indipendenti; altrimenti è "fragile" e lo dice.

Qui sta anche la verifica delle TESI: un'affermazione di jk (o un dubbio di Unia nato in chat) messa alla prova con studi
cercati apposta."""
import logging
import re
from typing import Literal, TypedDict

from langgraph.graph import END, START, StateGraph
from pydantic import BaseModel, Field

import config
import db
import fonti
import memoria
import modelli
import prompts
import registro

log = logging.getLogger("unia")


# ---------------------------------------------------------------- strutture di output
class Ricerca(BaseModel):
    domanda: str = Field(description="La domanda di ricerca sulla voce, in italiano")
    query: list[str] = Field(description="3 o 4 query in inglese con parole chiave accademiche")
    area: str = Field(description="L'area della conoscenza a cui appartiene la voce, copiata dall'elenco")


class Affermazione(BaseModel):
    testo: str
    fonti: list[str] = Field(description="Id degli studi che la sostengono, es. ['S1', 'S3']")
    livello: Literal["dato", "interpretazione"]


class Scheda(BaseModel):
    sintesi: str = Field(description="Risposta alla domanda in 3-5 frasi semplici")
    affermazioni: list[Affermazione]
    limiti: str = Field(description="Cosa gli studi non dicono o dove si contraddicono")


class Esito(BaseModel):
    indice: int = Field(description="Numero dell'affermazione, partendo da 0")
    esito: Literal["supportata", "parziale", "non_supportata"]
    nota: str
    riformulazione: str = Field(description="Per 'parziale': la versione corretta. Altrimenti stringa vuota")
    fonti_che_sostengono: list[str] = Field(description="Solo gli id degli studi citati il cui abstract sostiene davvero l'affermazione (nella versione riformulata, se c'è)")


class Verifica(BaseModel):
    esiti: list[Esito]


class Argomento(BaseModel):
    testo: str
    affermazioni: list[int] = Field(description="Indici delle affermazioni verificate che lo reggono")


class Posizione(BaseModel):
    tesi: str = Field(description="La posizione di Unia in una o due frasi, chiara e discutibile")
    # Subito dopo la tesi, nella stessa risposta: il riassunto nasce insieme alla tesi, non da una rilettura successiva.
    riassunto: str = Field(description="La tesi in una sola riga, capibile al primo ascolto: stessa cosa, stesse cautele, niente di più")
    argomenti: list[Argomento]
    obiezione_piu_forte: str
    cosa_mi_farebbe_cambiare_idea: str
    dubbi_aperti: list[str]
    collegamenti: list[str] = Field(description="Nomi brevi di altri argomenti a cui questa voce porta")
    fonti_dirette: bool = Field(description="True se almeno alcune affermazioni verificate parlano direttamente della voce; "
                                            "False se gli studi trattano solo temi vicini e della voce in sé non dicono nulla")


# ---------------------------------------------------------------- stato del grafo
class Stato(TypedDict, total=False):
    voce: dict
    fase: str            # prefisso con cui si registrano i costi: "base" (elenco iniziale), "richiesta" (jk) o "autonomo"
    ricerca: dict
    studi: list[dict]
    scheda: dict
    verificate: list[dict]
    tasso_verifica: float
    posizione: dict
    scheda_id: int
    collegamenti_nuovi: list[str]
    errore: str
    # Esperimenti (22/11/2026). "esperimento": {id, variabile, valore, testo} quando la scheda si studia con una variabile cambiata;
    # "a_parte": la scheda si salva per il confronto e NON sostituisce quella della voce (vedi esperimenti.py).
    esperimento: dict
    a_parte: bool
    misure_ricerca: dict
    verifica_versione: int


def _cfg(s: Stato, passo: str) -> dict:
    return modelli.cfg(f"{s.get('fase', 'base')}.{passo}")


async def parametri() -> dict:
    """I valori normali dei parametri che un esperimento può cambiare: quelli del codice, oppure quelli che jk ha reso stabili
    approvando una proposta (tabella `stato`, chiave `parametri_studio`: così non si tocca il file .env). Sempre dentro i limiti."""
    salvati = await db.leggi_stato("parametri_studio", {}) or {}
    p = {"soglia": fonti.FATTORE_SOGLIA, "fonti": fonti.MAX_FONTI}
    for k, (minimo, massimo) in fonti.LIMITI.items():
        if isinstance(salvati.get(k), (int, float)):
            p[k] = min(massimo, max(minimo, salvati[k]))
    p["fonti"] = int(p["fonti"])
    return p


MIN_CITAZIONE = 15   # lettere (senza spazi) che un pezzo di citazione deve avere per contare: «the» si trova in ogni abstract


def _stretto(testo: str) -> str:
    return re.sub(r"\s+", "", testo or "").lower()


def citazione_presente(nota: str, abstract: list[str]) -> bool:
    """Verifica severa: la frase che il verificatore riporta tra virgolette deve comparire davvero in uno degli abstract citati
    (senza badare a maiuscole e spazi). Se la citazione ha dei puntini di sospensione, ogni pezzo deve stare nello stesso abstract."""
    trovate = ["".join(g) for g in re.findall(r'«([^»]+)»|"([^"]+)"|“([^”]+)”', nota or "")]
    citazione = max(trovate, key=len, default="")
    pezzi = [x for x in (_stretto(p) for p in re.split(r"\[?(?:\.\.\.|…)\]?", citazione)) if len(x) >= MIN_CITAZIONE]
    return bool(pezzi) and any(all(p in a for p in pezzi) for a in map(_stretto, abstract))


def misure_scheda(n_fonti: int, esiti: list[dict], prove: dict | None, etichetta: str | None, ricerca: dict | None = None) -> dict:
    """Le misure di una scheda, sempre le stesse: su queste si scrivono le previsioni degli esperimenti e si fanno i confronti."""
    conta = lambda k: sum(e.get("esito") == k and not e.get("senza_citazione") for e in esiti)
    p, r = prove or {}, ricerca or {}
    return {"fonti_trovate": r.get("fonti_trovate"), "fonti_in_tema": r.get("fonti_in_tema"), "fonti_scelte": n_fonti,
            "sostenute": conta("supportata"), "riformulate": conta("parziale"), "scartate": conta("non_supportata"),
            "senza_citazione": sum(bool(e.get("senza_citazione")) for e in esiti),
            "fonti_indipendenti": p.get("indipendenti"), "peso": p.get("peso"), "convergenza": p.get("convergente"), "etichetta": etichetta}


# ---------------------------------------------------------------- nodi
async def prepara_ricerca(s: Stato) -> Stato:
    v = s["voce"]
    vicine = []
    try:
        vicine = [x for x in await memoria.simili("voci", v["titolo"], 6) if x.get("id") != v["id"]][:5]
    except Exception as e:
        log.warning("Voci vicine non disponibili: %s", e)
    opere = config.OPERE.get(v.get("area") or "", [])
    # Per le voci della crescita autonoma il contesto dice solo da quale voce nascono: il 26/11/2026 la voce «Randomizzazione negli
    # studi clinici», nata da una voce sui test di Bell, è stata studiata di nuovo sui test di Bell. L'etichetta lo dice al modello.
    provenienza = "Da dove nasce la voce (solo provenienza, NON è l'argomento da studiare)" if v.get("origine") == "collegamento" else "Contesto"
    utente = (f"Voce (l'argomento da studiare): {v['titolo']}\nArea: {v.get('area') or 'da decidere'}\n{provenienza}: {v.get('contesto') or '—'}\n\n"
              f"Aree disponibili: {', '.join(config.AREE)}\n\n"
              "Voci vicine già nella base:\n" + ("\n".join(f"- {x['testo'][:160]}" for x in vicine) or "nessuna")
              + ("\n\nOpere di riferimento indicate da jk per quest'area:\n" + "\n".join(f"- {o}" for o in opere) if opere else ""))
    llm = modelli.ricerca().with_structured_output(Ricerca, method="json_schema")
    r: Ricerca = await llm.ainvoke([("system", await prompts.sistema("query")), ("user", utente)], config=_cfg(s, "query"))
    ricerca = r.model_dump()
    ricerca["area"] = v.get("area") or (r.area if r.area in config.AREE else "")
    ricerca["query"] = [q for q in ricerca["query"] if q.strip()][:4]
    if not ricerca["query"]:
        return {"ricerca": ricerca, "errore": "Nessuna query di ricerca formulata per questa voce."}
    return {"ricerca": ricerca}


async def cerca(s: Stato) -> Stato:
    r = s["ricerca"]
    # i valori normali, oppure quello dell'esperimento in corso: vale solo per questa scheda, nessuna impostazione globale cambia
    p, esp, misure = await parametri(), s.get("esperimento") or {}, {}
    if esp.get("variabile") in p:
        p[esp["variabile"]] = esp["valore"]
    studi = await fonti.cerca_studi(r["query"], massimo=int(p["fonti"]), tema=f"{s['voce']['titolo']}. {r['domanda']}",
                                    istituti=r["area"] in config.AREE_CON_ISTITUTI, fattore_soglia=p["soglia"], misure=misure)
    if len(studi) < 3:
        return {"studi": studi, "misure_ricerca": misure, "errore": f"Trovate solo {len(studi)} fonti pertinenti con abstract: troppo poche per una scheda seria."}
    return {"studi": studi, "misure_ricerca": misure}


async def scrivi_scheda(s: Stato) -> Stato:
    llm = modelli.ricerca(effort="medium").with_structured_output(Scheda, method="json_schema")
    utente = (f"Voce: {s['voce']['titolo']} ({s['ricerca']['area'] or 'area da decidere'})\nDomanda: {s['ricerca']['domanda']}\n\n"
              f"Studi disponibili:\n{fonti.descrivi(s['studi'])}")
    sc: Scheda = await llm.ainvoke([("system", await prompts.sistema("scheda")), ("user", utente)], config=_cfg(s, "scheda"))
    ids = {st["id"] for st in s["studi"]}
    scheda = sc.model_dump()
    scheda["affermazioni"] = [a for a in scheda["affermazioni"] if set(a["fonti"]) & ids]  # niente fonti inventate
    for a in scheda["affermazioni"]:
        a["fonti"] = [f for f in a["fonti"] if f in ids]
    return {"scheda": scheda}


async def verifica(s: Stato) -> Stato:
    aff = [dict(a) for a in s["scheda"]["affermazioni"]]
    if not aff:
        return {"verificate": [], "tasso_verifica": 0.0, "errore": "La scheda non contiene affermazioni con fonti valide."}
    per_id = {st["id"]: st for st in s["studi"]}
    blocchi = []
    for i, a in enumerate(aff):
        estratti = "\n".join(f"[{f}] {per_id[f]['titolo']}: {per_id[f]['abstract']}" for f in a["fonti"])
        blocchi.append(f"Affermazione {i}: {a['testo']}\nStudi citati:\n{estratti}")
    # Quale versione dell'istruzione: quella attiva, oppure la variante severa se questa scheda fa parte di un esperimento sulla verifica.
    usata, _ = await prompts.attivo("verifica")
    severa, istruzioni = await prompts.versione_di("verifica", prompts.MOTIVO_VERIFICA_SEVERA), None
    if severa and (s.get("esperimento") or {}).get("variabile") == "verifica":
        usata, istruzioni = severa, await prompts.testo_versione("verifica", severa)
    con_citazione = bool(severa) and usata == severa
    llm = modelli.ricerca().with_structured_output(Verifica, method="json_schema")
    v: Verifica = await llm.ainvoke([("system", await prompts.sistema("verifica", istruzioni=istruzioni)), ("user", "\n\n".join(blocchi))], config=_cfg(s, "verifica"))
    esiti = {e.indice: e for e in v.esiti}
    verificate, supportate = [], 0
    for i, a in enumerate(aff):
        e = esiti.get(i)
        if not e or e.esito == "non_supportata":
            a["esito"] = "non_supportata"
            continue
        confermate = [f for f in e.fonti_che_sostengono if f in a["fonti"]]
        if not confermate:  # nessuno studio la sostiene davvero: non conta
            a["esito"] = "non_supportata"
            continue
        esito = e.esito
        # Verifica severa: la regola la applica il codice. Senza la frase dell'abstract tra virgolette, o con una frase che in nessun
        # abstract citato compare, l'affermazione non resta "supportata": scende a "parziale" (testo invariato) e si conta a parte.
        if con_citazione and esito == "supportata" and not citazione_presente(e.nota, [per_id[f]["abstract"] for f in a["fonti"]]):
            esito, a["senza_citazione"] = "parziale", True
        a["fonti_citate"], a["fonti"] = a["fonti"], confermate  # contano come prove solo le fonti confermate
        if e.esito == "parziale" and e.riformulazione:
            a["testo"] = e.riformulazione
        a["esito"] = esito
        supportate += esito == "supportata"
        verificate.append(a)
    tasso = round(supportate / len(aff), 2)
    scheda = {**s["scheda"], "affermazioni": aff, "esiti": [{"testo": a["testo"], "esito": a.get("esito"), **({"senza_citazione": True} if a.get("senza_citazione") else {})} for a in aff]}
    if len(verificate) < 2:
        return {"scheda": scheda, "verificate": verificate, "tasso_verifica": tasso, "verifica_versione": usata, "errore": "Meno di due affermazioni hanno superato la verifica."}
    return {"scheda": scheda, "verificate": verificate, "tasso_verifica": tasso, "verifica_versione": usata}


def verificate_da_scheda(sc: dict) -> list[dict]:
    """Ricostruisce da una scheda salvata le affermazioni che hanno superato la verifica, nello stesso ordine usato dalla posizione."""
    esiti = (sc.get("verifica") or {}).get("esiti") or []
    return [{**a, "testo": e.get("testo") or a["testo"], "esito": e.get("esito")}
            for a, e in zip(sc.get("affermazioni") or [], esiti) if e.get("esito") != "non_supportata"]


def _studi_di(ids: list[str], studi: list[dict]) -> list[dict]:
    per_id = {x["id"]: x for x in studi}
    return [per_id[i] for i in dict.fromkeys(ids) if i in per_id]


def forza_txt(f: dict) -> str:
    extra = ", ".join(x for x in [f"{f['meta_analisi']} meta-analisi" if f.get("meta_analisi") else "",
                                  f"{f['revisioni']} revisioni" if f.get("revisioni") else ""] if x)
    return f"{f.get('indipendenti', 0)} fonti indipendenti, peso {f.get('peso', 0)}" + (f" ({extra})" if extra else "")


async def prendi_posizione(s: Stato) -> Stato:
    ver, studi = s["verificate"], s["studi"]
    aff = "\n".join(f"{i}. [{a['livello']}] {a['testo']} ({', '.join(a['fonti'])} · {forza_txt(fonti.forza(_studi_di(a['fonti'], studi)))})"
                    for i, a in enumerate(ver))
    esistenti = await db.tutti("SELECT titolo, posizione->>'tesi' AS tesi FROM voci WHERE id <> %s ORDER BY (stato = 'studiata') DESC, id LIMIT 80", s["voce"]["id"])
    utente = (f"Voce: {s['voce']['titolo']} ({s['ricerca']['area'] or 'area da decidere'})\nContesto: {s['voce'].get('contesto') or '—'}\n"
              f"Domanda studiata: {s['ricerca']['domanda']}\n\nSintesi: {s['scheda']['sintesi']}\n\nAffermazioni verificate:\n{aff}\n\n"
              f"Limiti degli studi: {s['scheda']['limiti']}\n\nVoci già nella base (per i collegamenti: almeno uno, se la scheda ci porta, deve essere un argomento che qui non c'è):\n"
              + ("\n".join(f"- {e['titolo']}" + (f": {e['tesi'][:140]}" if e["tesi"] else "") for e in esistenti) or "nessuna"))
    llm = modelli.forte(max_tokens=8000).with_structured_output(Posizione, method="json_schema")
    p: Posizione = await llm.ainvoke([("system", await prompts.sistema("posizione")), ("user", utente)], config=_cfg(s, "posizione"))
    pos = p.model_dump()
    # La regola delle fonti, applicata dal codice: valgono solo gli argomenti che poggiano su affermazioni verificate.
    validi, senza_base = [], []
    for a in pos["argomenti"]:
        indici = [i for i in dict.fromkeys(a["affermazioni"]) if 0 <= i < len(ver)]
        (validi if indici else senza_base).append({**a, "affermazioni": indici})
    pos["argomenti"] = validi
    pos["dubbi_aperti"] = pos["dubbi_aperti"] + [f"(Mia deduzione, senza studi a sostegno) {a['testo']}" for a in senza_base]
    pos["solidita"], pos["prove"] = solidita(pos, ver, studi)
    pos["domanda"] = s["ricerca"]["domanda"]
    pos["riassunto"] = await riassunto_controllato(pos["tesi"], pos.get("riassunto", ""), s.get("fase", "base"), s["voce"]["titolo"])
    return {"posizione": pos}


# ---------------------------------------------------------------- riassunto della tesi
# Il riassunto è ciò che Unia dice per prima cosa di una voce: per questo non può dire più della tesi, né dirlo con più sicurezza.
# Il controllo ha due tempi: prima il codice (una riga, breve, cautele conservate), poi un verificatore che confronta il senso.
# Se il controllo fallisce si riscrive SOLO il riassunto: la tesi non si tocca mai.
MAX_PAROLE_RIASSUNTO = 30   # l'istruzione chiede circa 20 parole: il modello non sa contare con precisione, e un margine evita bocciature per una parola
# Riscritture dopo il primo testo; poi il riassunto resta vuoto (meglio niente che un riassunto infedele).
# Era 3: il 17/11/2026 13 riassunti su 15 sono stati bocciati anche al quarto tentativo (0,83 $). Finché la causa non è chiarita,
# jk ha chiesto al massimo 2 tentativi in tutto.
TENTATIVI_RIASSUNTO = 1
# Parole con cui una tesi si dichiara incerta. Se la tesi ne usa almeno una, anche il riassunto deve usarne almeno una.
CAUTELE = re.compile(r"\b(ipotes|ipotizz|forse|probabil|potrebb|può|possono|potrà|sembr|parrebbe|suggerisc|plausibil|verosimil|"
                     r"presumibil|da verificare|non è (?:un fatto|certo|dimostrat)|non (?:lo )?so|credo|ritengo|penso|sospett|dubbi|"
                     r"incert|a mio (?:avviso|parere)|secondo me|in parte|tendenzial|indizi|azzard|scommett)", re.IGNORECASE)


class Riassunto(BaseModel):
    riassunto: str = Field(description="La tesi in una sola riga, capibile al primo ascolto")


class ControlloRiassunto(BaseModel):
    aggiunte: list[str] = Field(description="Ogni cosa che il riassunto dice e la tesi no: fatti, nomi, date, numeri, cause, giudizi. Lista vuota se non ce ne sono")
    piu_netto: bool = Field(description="True se il riassunto è più sicuro o più generale della tesi")
    motivo: str = Field(description="Se piu_netto è True, dove sta la differenza; altrimenti stringa vuota")


def difetti_riassunto(tesi: str, riassunto: str) -> list[str]:
    """La parte del controllo che fa il codice, senza spendere nulla."""
    r = (riassunto or "").strip()
    if not r:
        return ["è vuoto"]
    difetti = []
    if "\n" in r:
        difetti.append("occupa più di una riga")
    if len(r.split()) > MAX_PAROLE_RIASSUNTO:
        difetti.append(f"è troppo lungo ({len(r.split())} parole): deve stare intorno alle 20, quindi taglia una parte intera della tesi")
    if CAUTELE.search(tesi or "") and not CAUTELE.search(r):
        difetti.append(f"la tesi è prudente («{CAUTELE.search(tesi).group(0)}») e il riassunto la presenta come certa")
    return difetti


async def controlla_riassunto(tesi: str, riassunto: str, fase: str) -> list[str]:
    """Restituisce i problemi del riassunto rispetto alla tesi (lista vuota se va bene). Il verificatore elenca, il codice decide."""
    difetti = difetti_riassunto(tesi, riassunto)
    if difetti:
        return difetti  # inutile pagare il verificatore per un riassunto già scartato dal codice
    llm = modelli.ricerca().with_structured_output(ControlloRiassunto, method="json_schema")
    c: ControlloRiassunto = await llm.ainvoke([("system", await prompts.sistema("controllo_riassunto")),
                                               ("user", f"Tesi: {tesi}\n\nRiassunto: {riassunto}")], config=modelli.cfg(f"{fase}.riassunto"))
    return [f"aggiunge qualcosa che la tesi non dice: {a}" for a in c.aggiunte if a.strip()] + \
           ([f"è più netto della tesi: {c.motivo or 'senza motivo indicato'}"] if c.piu_netto else [])


async def scrivi_riassunto(tesi: str, precedente: str, problemi: list[str], fase: str) -> str:
    """Scrive (o riscrive) il riassunto partendo dalla tesi, che resta com'è."""
    utente = f"Tesi: {tesi}"
    if precedente.strip():
        utente += f"\n\nRiassunto scartato: {precedente}\nPerché è stato scartato:\n" + "\n".join(f"- {p}" for p in problemi)
    llm = modelli.ricerca().with_structured_output(Riassunto, method="json_schema")
    r: Riassunto = await llm.ainvoke([("system", await prompts.sistema("riassunto")), ("user", utente)], config=modelli.cfg(f"{fase}.riassunto"))
    return " ".join(r.riassunto.split())  # una riga sola anche se il modello va a capo


async def riassunto_controllato(tesi: str, riassunto: str, fase: str, titolo: str = "") -> str:
    """Controlla il riassunto e lo fa riscrivere finché non è fedele alla tesi. Se non ci riesce, lo lascia vuoto e lo annota."""
    if not (riassunto or "").strip():
        riassunto = await scrivi_riassunto(tesi, "", [], fase)
    for tentativo in range(TENTATIVI_RIASSUNTO + 1):
        problemi = await controlla_riassunto(tesi, riassunto, fase)
        if not problemi:
            return riassunto.strip()
        log.info("Riassunto scartato (%s): %s", titolo, "; ".join(problemi))
        if tentativo < TENTATIVI_RIASSUNTO:
            riassunto = await scrivi_riassunto(tesi, riassunto, problemi, fase)
    await db.diario(f"Riassunto non riuscito per «{titolo}»: dopo {TENTATIVI_RIASSUNTO + 1} tentativi diceva ancora più della tesi "
                    f"({'; '.join(problemi)}). Lo lascio vuoto: vale la tesi.", "errore")
    return ""


async def compila_riassunti(fase: str = "richiesta") -> dict:
    """Scrive il riassunto delle voci già studiate che non ce l'hanno. Tocca solo il campo riassunto: tesi e data restano com'erano."""
    fatte, vuote, al_tetto = 0, 0, False
    for v in await db.tutti("SELECT id, titolo, posizione->>'tesi' AS tesi FROM voci WHERE stato = 'studiata' "
                            "AND COALESCE(posizione->>'tesi', '') <> '' AND COALESCE(posizione->>'riassunto', '') = '' ORDER BY id"):
        if not await modelli.entro_il_tetto(fase):
            log.warning("Riassunti: tetto di spesa raggiunto, compilazione interrotta")
            al_tetto = True
            break
        r = await riassunto_controllato(v["tesi"], "", fase, v["titolo"])
        await db.tutti("UPDATE voci SET posizione = jsonb_set(posizione, '{riassunto}', to_jsonb(%s::text)) WHERE id = %s", r, v["id"])
        fatte, vuote = fatte + bool(r), vuote + (not r)
    if fatte or vuote:
        await db.diario(f"Ho scritto il riassunto di una riga per {fatte} voci già studiate" + (f"; per {vuote} non ho trovato una riga fedele alla tesi e il campo resta vuoto" if vuote else "")
                        + ". Le tesi non sono cambiate.", "decisione")
    return {"fatte": fatte, "vuote": vuote, "fermata_al_tetto": al_tetto}


def solidita(pos: dict, ver: list[dict], studi: list[dict]) -> tuple[str, dict]:
    """La regola delle fonti, applicata dal codice. Una posizione è:
    - "indiretta" se gli studi non parlano direttamente della voce (lo dichiara chi ha scritto la posizione);
    - "solida" se gli argomenti poggiano in tutto su abbastanza fonti indipendenti E almeno un'affermazione è sostenuta
      da due gruppi di ricerca diversi (tre fonti che dicono tre cose diverse non sono tre conferme);
    - "fragile" in tutti gli altri casi."""
    indici = [i for a in pos.get("argomenti") or [] for i in a.get("affermazioni") or [] if 0 <= i < len(ver)]
    prove = fonti.forza(_studi_di([f for i in indici for f in ver[i]["fonti"]], studi))
    convergente = any(fonti.forza(_studi_di(ver[i]["fonti"], studi))["indipendenti"] >= 2 for i in indici)
    prove["convergente"] = convergente
    if pos.get("fonti_dirette") is False:
        return "indiretta", prove
    if prove["indipendenti"] >= config.MIN_FONTI_INDIPENDENTI and prove["peso"] >= config.MIN_PESO_PROVE and convergente:
        return "solida", prove
    return "fragile", prove


def regola_solidita() -> str:
    """La regola delle etichette per intero, in parole semplici: per la riflessione serale. Prima del 21/11 Unia conosceva solo il
    numero di fonti e il peso, e ha scambiato per un guasto le schede fragili con molte fonti ma senza convergenza."""
    return (f"Il codice dà l'etichetta «solida» solo se valgono TUTTE E TRE le condizioni: (1) gli argomenti poggiano su almeno "
            f"{config.MIN_FONTI_INDIPENDENTI} fonti indipendenti, cioè di gruppi di ricerca diversi; (2) il peso delle prove è almeno "
            f"{config.MIN_PESO_PROVE} (meta-analisi 3, revisione 2, studio 1, istituto 1); (3) almeno un'affermazione è confermata da due "
            "gruppi di ricerca diversi (convergenza): sei fonti che dicono sei cose diverse non sono sei conferme. Se ne manca anche una sola, "
            "l'etichetta è «fragile», anche con molte fonti. «Indiretta» vuol dire che gli studi non parlano direttamente della voce. "
            "Una scheda fragile con molte fonti non è un guasto: di solito manca la convergenza.")


def motivo_solidita(etichetta: str | None, prove: dict | None) -> str:
    """Il perché di un'etichetta, in parole semplici: «fragile: nessuna affermazione è confermata da due gruppi di ricerca diversi».
    Per le voci salvate prima che si registrasse la convergenza, quella condizione non si nomina (ricalcola_solidita la aggiunge all'avvio)."""
    p = prove or {}
    if etichetta == "indiretta":
        return "indiretta: gli studi non parlano direttamente di questa voce"
    ind, peso = p.get("indipendenti", 0) or 0, p.get("peso", 0) or 0
    if etichetta == "solida":
        return "solida: abbastanza fonti indipendenti e peso, e almeno un'affermazione confermata da due gruppi di ricerca diversi"
    if etichetta != "fragile":
        return etichetta or "?"
    mancano = []
    if ind < config.MIN_FONTI_INDIPENDENTI:
        mancano.append(f"solo {ind} font{'e' if ind == 1 else 'i'} indipendent{'e' if ind == 1 else 'i'}, ne servono {config.MIN_FONTI_INDIPENDENTI}")
    if peso < config.MIN_PESO_PROVE:
        mancano.append(f"peso delle prove {peso}, ne serve almeno {config.MIN_PESO_PROVE}")
    if p.get("convergente") is False:
        mancano.append("nessuna affermazione è confermata da due gruppi di ricerca diversi"
                       + (f" (le {ind} fonti indipendenti sostengono ciascuna cose diverse)" if ind >= config.MIN_FONTI_INDIPENDENTI else ""))
    return "fragile: " + ("; ".join(mancano) if mancano else "prove poche o non convergenti")


async def ricalcola_solidita() -> int:
    """All'avvio: riapplica la regola delle fonti alle voci già studiate (non costa nulla: usa le schede salvate). Restituisce quante
    hanno cambiato etichetta."""
    cambiate = 0
    for v in await db.tutti("SELECT id, scheda_id, posizione FROM voci WHERE stato = 'studiata' AND scheda_id IS NOT NULL"):
        sc = await db.uno("SELECT affermazioni, fonti, verifica FROM schede WHERE id = %s", v["scheda_id"])
        if not sc:
            continue
        pos = dict(v["posizione"] or {})
        nuova, prove = solidita(pos, verificate_da_scheda(sc), sc["fonti"] or [])
        # si aggiornano anche le sole prove (per esempio "convergente", che le voci più vecchie non hanno): servono a motivo_solidita
        if nuova != pos.get("solidita") or prove != pos.get("prove"):
            cambiate += nuova != pos.get("solidita")
            pos.update({"solidita": nuova, "prove": prove})
            await db.tutti("UPDATE voci SET posizione = %s::jsonb WHERE id = %s", db.j(pos), v["id"])
    return cambiate


async def salva(s: Stato) -> Stato:
    v, sc, pos, area = s["voce"], s["scheda"], s["posizione"], s["ricerca"]["area"]
    esp, a_parte = s.get("esperimento"), bool(s.get("a_parte"))
    misure = {**misure_scheda(len(s["studi"]), sc.get("esiti", []), pos["prove"], pos["solidita"], s.get("misure_ricerca")),
              "verifica_versione": s.get("verifica_versione"), "voce": v["id"]}
    if esp:   # la scheda dichiara di essere stata studiata con una variabile cambiata
        misure["esperimento"] = {**esp, **({"a_parte": True} if a_parte else {})}
    r = await db.uno(
        "INSERT INTO schede (ramo, domanda, sintesi, affermazioni, fonti, verifica, misure) VALUES (%s,%s,%s,%s::jsonb,%s::jsonb,%s::jsonb,%s::jsonb) RETURNING id",
        area or "altro", s["ricerca"]["domanda"], sc["sintesi"], db.j(sc["affermazioni"]), db.j(s["studi"]),
        db.j({"tasso": s.get("tasso_verifica"), "esiti": sc.get("esiti", []), "limiti": sc.get("limiti", "")}), db.j(misure))
    sid = r["id"]
    dichiarazione = f" Taratura {esp['id']}: {esp['testo']}." if esp else ""
    if a_parte:
        # Scheda rifatta per il confronto di un esperimento: resta nella tabella schede, ma la voce, la memoria e la coda non cambiano.
        await db.diario(f"Scheda rifatta a parte sulla voce «{v['titolo']}» [{v['id']}] (scheda {sid}): posizione {motivo_solidita(pos['solidita'], pos['prove'])}; "
                        f"{forza_txt(pos['prove'])}. Tesi: {pos['tesi']}{dichiarazione} La scheda che c'è nella base non cambia.", "esperimento")
        return {"scheda_id": sid, "collegamenti_nuovi": []}
    if v.get("posizione") and (v["posizione"] or {}).get("tesi"):  # voce rifatta: la posizione di prima resta nella storia
        prima = v["posizione"]
        pos["storia"] = (list(prima.get("storia") or []) + [{"quando": __import__("datetime").datetime.now(config.TZ).strftime("%d/%m/%Y"),
                                                            "prima": prima.get("tesi", ""), "motivo": "scheda rifatta da capo"}])[-10:]
    await db.tutti("UPDATE voci SET stato = 'studiata', area = %s, scheda_id = %s, posizione = %s::jsonb, nota = '', "
                   "tentativi = tentativi + 1, aggiornata = now() WHERE id = %s", area, sid, db.j(pos), v["id"])
    await memoria.salva_scheda(sid, area or "altro", s["ricerca"]["domanda"], sc["sintesi"])
    await memoria.salva_voce(v["id"], area, v["titolo"], pos["tesi"])
    nuovi = await registro.accoda_collegamenti(v, pos.get("collegamenti") or [])
    esiti = [e.get("esito") for e in sc.get("esiti", [])]
    conta = lambda k: sum(x == k for x in esiti)
    await db.diario(f"Scheda sulla voce «{v['titolo']}» [{v['id']}]: {len(s['studi'])} fonti; affermazioni: {conta('supportata')} sostenute, "
                    f"{conta('parziale')} riformulate più prudenti, {conta('non_supportata')} scartate. Posizione {motivo_solidita(pos['solidita'], pos['prove'])}; "
                    f"{forza_txt(pos['prove'])}. Tesi: {pos['tesi']}"
                    + (f" In coda per la crescita autonoma: {', '.join(nuovi)}." if nuovi else "") + dichiarazione, "studio")
    return {"scheda_id": sid, "collegamenti_nuovi": nuovi}


async def registra_errore(s: Stato) -> Stato:
    v, esp = s["voce"], s.get("esperimento")
    dichiarazione = f" Taratura {esp['id']}: {esp['testo']}." if esp else ""
    if s.get("a_parte"):   # la voce ha già la sua scheda nella base: resta com'è
        await db.diario(f"Scheda rifatta a parte non riuscita sulla voce «{v['titolo']}» [{v['id']}]: {s.get('errore')}{dichiarazione}", "errore")
        return {}
    await db.tutti("UPDATE voci SET stato = 'da_rivedere', nota = %s, tentativi = tentativi + 1, aggiornata = now() WHERE id = %s",
                   s.get("errore", ""), v["id"])
    await db.diario(f"Scheda non riuscita sulla voce «{v['titolo']}» [{v['id']}]: {s.get('errore')}{dichiarazione}", "errore")
    return {}


def avanti_o_errore(prossimo: str):
    def scelta(s: Stato) -> str:
        return "registra_errore" if s.get("errore") else prossimo
    return scelta


def costruisci():
    g = StateGraph(Stato)
    for nome, fn in [("prepara_ricerca", prepara_ricerca), ("cerca", cerca), ("scrivi_scheda", scrivi_scheda), ("verifica", verifica),
                     ("prendi_posizione", prendi_posizione), ("salva", salva), ("registra_errore", registra_errore)]:
        g.add_node(nome, fn)
    g.add_edge(START, "prepara_ricerca")
    g.add_conditional_edges("prepara_ricerca", avanti_o_errore("cerca"), ["cerca", "registra_errore"])
    g.add_conditional_edges("cerca", avanti_o_errore("scrivi_scheda"), ["scrivi_scheda", "registra_errore"])
    g.add_conditional_edges("scrivi_scheda", avanti_o_errore("verifica"), ["verifica", "registra_errore"])
    g.add_conditional_edges("verifica", avanti_o_errore("prendi_posizione"), ["prendi_posizione", "registra_errore"])
    g.add_edge("prendi_posizione", "salva")
    g.add_edge("salva", END)
    g.add_edge("registra_errore", END)
    return g.compile(name="studio")


GRAFO = costruisci()
IN_CORSO: set[int] = set()   # id delle voci che si stanno studiando in questo momento


# I passi del grafo, nell'ordine, con la chiave dello stato che ciascuno lascia quando riesce: servono al messaggio di fine studio.
PASSI = [("domanda e query", "ricerca"), ("fonti", "studi"), ("scheda", "scheda"), ("verifica", "verificate"), ("posizione", "posizione"), ("salvataggio", "scheda_id")]


def passi_completati(s: Stato) -> int:
    n = 0
    for _, chiave in PASSI:
        if not s.get(chiave):
            break
        n += 1
    return n


async def studia_voce(voce: dict, fase: str = "base", esperimento: dict | None = None, a_parte: bool = False) -> Stato:
    """Studia una voce e ne scrive la scheda con posizione. Restituisce lo stato finale (con "errore" se non è riuscita) e il "costo".
    Una voce iniziata arriva sempre in fondo: il tetto si controlla prima (vedi bot.studia_in_fila), così non restano schede a metà.
    `esperimento` e `a_parte` li passa solo lo studio notturno della crescita autonoma (vedi esperimenti.py): /studia e /rifai mai."""
    if not await modelli.entro_il_tetto(fase):
        return {"voce": voce, "errore": "tetto di spesa raggiunto", "non_partita": True}
    if not a_parte:   # una scheda a parte non tocca la voce: /voce non deve dire che la si sta riscrivendo
        IN_CORSO.add(voce["id"])
    prima = await db.costo_lavori_totale()
    extra = {**({"esperimento": esperimento} if esperimento else {}), **({"a_parte": True} if a_parte else {})}
    try:
        esito = await GRAFO.ainvoke({"voce": dict(voce), "fase": fase, **extra}, config=modelli.cfg(f"{fase}.studio"))
        esito["costo"] = round(await db.costo_lavori_totale() - prima, 4)
        if esito.get("scheda_id"):
            await db.tutti("UPDATE schede SET misure = COALESCE(misure, '{}'::jsonb) || %s::jsonb WHERE id = %s", db.j({"costo": esito["costo"]}), esito["scheda_id"])
            # il preventivo si basa sulle schede riuscite e normali: quelle fallite presto costano poco e abbasserebbero la media,
            # quelle di un esperimento possono costare di più e la alzerebbero
            if not esperimento:
                await registro.registra_costo_voce(voce["id"], esito["costo"])
        return esito
    except Exception as e:
        log.exception("Studio della voce fallito")
        await registra_errore({"voce": voce, "errore": f"errore tecnico: {e}", **extra})
        return {"voce": voce, "errore": f"errore tecnico: {e}", "costo": round(await db.costo_lavori_totale() - prima, 4)}
    finally:
        IN_CORSO.discard(voce["id"])


# ---------------------------------------------------------------- verifica di una tesi
class RicercaTesi(BaseModel):
    verificabile: bool = Field(description="False se è un giudizio di valore, un gusto o una scelta di progetto: niente che uno studio possa misurare")
    riformulazione: str = Field(description="L'affermazione in forma precisa e controllabile, in italiano")
    query: list[str] = Field(description="3 query in inglese: una per le prove a favore, una per le prove contrarie, una per le rassegne sul tema")


class EsitoStudio(BaseModel):
    id: str
    esito: Literal["sostiene", "contraddice", "non_pertinente"]
    motivo: str = Field(description="Cosa dice l'abstract, in una frase")


class GiudizioTesi(BaseModel):
    esiti: list[EsitoStudio]
    conclusione: str


async def verifica_tesi(t: dict, fase: str = "autonomo") -> str:
    """Mette alla prova un'affermazione con studi cercati apposta e restituisce il resoconto per jk."""
    q: RicercaTesi = await modelli.ricerca().with_structured_output(RicercaTesi, method="json_schema").ainvoke(
        [("system", "Prepari la verifica di un'affermazione su database accademici. Le query sono in inglese, con parole chiave tecniche "
                    "e brevi (3-6 parole), nei termini con cui la letteratura chiama il fenomeno."),
         ("user", f"Affermazione: {t['testo']}\nContesto: {t.get('contesto') or '—'}")], config=modelli.cfg(f"{fase}.tesi"))
    if not q.verificabile:
        await db.tutti("UPDATE tesi SET stato = 'non_verificabile', esito = %s::jsonb, verificata = now() WHERE id = %s",
                       db.j({"riformulazione": q.riformulazione}), t["id"])
        return ""
    studi = await fonti.cerca_studi([x for x in q.query if x.strip()][:3], massimo=8, tema=q.riformulazione, istituti=False)
    if not studi:
        esito = {"riformulazione": q.riformulazione, "sostengono": [], "contraddicono": [], "conclusione": "nessuno studio pertinente trovato"}
        await db.tutti("UPDATE tesi SET stato = 'senza_prove', esito = %s::jsonb, verificata = now() WHERE id = %s", db.j(esito), t["id"])
        await db.diario(f"Verifica della tesi «{t['testo']}»: nessuno studio pertinente trovato.", "tesi")
        return f"«{t['testo']}»\nNon ho trovato studi pertinenti: resta né confermata né smentita."
    g: GiudizioTesi = await modelli.ricerca(effort="medium").with_structured_output(GiudizioTesi, method="json_schema").ainvoke(
        [("system", await prompts.sistema("giudice_tesi")),
         ("user", f"Affermazione: {q.riformulazione}\n\nStudi:\n{fonti.descrivi(studi)}")], config=modelli.cfg(f"{fase}.tesi"))
    per_id = {s["id"]: s for s in studi}
    voce = lambda e: {"titolo": per_id[e.id]["titolo"], "autori": per_id[e.id]["autori"], "anno": per_id[e.id]["anno"],
                      "url": per_id[e.id]["url"], "tipo": per_id[e.id]["tipo"], "motivo": e.motivo}
    favore = [voce(e) for e in g.esiti if e.esito == "sostiene" and e.id in per_id]
    contro = [voce(e) for e in g.esiti if e.esito == "contraddice" and e.id in per_id]
    if not favore and not contro:
        stato = "senza_prove"
    elif len(contro) > len(favore):
        stato = "contestata"
    elif len(favore) >= 2 and len(favore) > len(contro):
        stato = "sostenuta"
    else:
        stato = "incerta"
    esito = {"riformulazione": q.riformulazione, "sostengono": favore, "contraddicono": contro, "conclusione": g.conclusione, "studi_letti": len(studi)}
    await db.tutti("UPDATE tesi SET stato = %s, esito = %s::jsonb, verificata = now() WHERE id = %s", stato, db.j(esito), t["id"])
    etichetta = {"sostenuta": "gli studi la sostengono", "contestata": "gli studi la contestano", "incerta": "le prove sono poche o divise",
                 "senza_prove": "nessuno studio la tocca direttamente"}[stato]
    await db.diario(f"Verifica della tesi «{t['testo']}»: {etichetta} ({len(favore)} a favore, {len(contro)} contro su {len(studi)} letti). "
                    f"{g.conclusione}", "tesi")
    riga = lambda x: f"  · {x['autori'] or '—'} ({x['anno'] or 's.d.'}), {x['titolo']}. {x['url']}\n    {x['motivo']}"
    return (f"«{t['testo']}»\nEsito: {etichetta} ({len(favore)} a favore, {len(contro)} contro, {len(studi)} studi letti).\n{g.conclusione}"
            + ("\nA favore:\n" + "\n".join(map(riga, favore[:3])) if favore else "")
            + ("\nContro:\n" + "\n".join(map(riga, contro[:3])) if contro else ""))
