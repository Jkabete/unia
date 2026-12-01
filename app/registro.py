"""Registro di ciò che Unia sta seguendo: i TEMI della chat (con un peso che si ricalibra), la coda delle VOCI da
studiare, le TESI da verificare e il tetto di spesa settimanale."""
import datetime as dt
import json
import logging

from pydantic import BaseModel, Field

import config
import db
import memoria
import modelli
import prompts

log = logging.getLogger("unia")
STESSO_TEMA = 0.7    # somiglianza oltre la quale due temi sono lo stesso tema
STESSA_VOCE = 0.8    # somiglianza oltre la quale un argomento è già una voce della base


# ---------------------------------------------------------------- temi
# Il peso di un tema cresce ogni giorno in cui se ne parla (segnale da 1 a 3) e cala da solo quando non se ne parla più.
PESO_ATTUALE = "peso * power(%s::numeric, GREATEST(0, EXTRACT(EPOCH FROM (now() - ultima_menzione)) / 86400.0)::numeric)"


async def _tema_esistente(nome: str, descrizione: str) -> dict | None:
    r = await db.uno("SELECT id, nome FROM temi WHERE lower(nome) = lower(%s) AND stato <> 'archiviato'", nome.strip())
    if r:
        return r
    try:
        for x in await memoria.simili("temi", f"{nome}: {descrizione}", 3):
            if x["somiglianza"] >= STESSO_TEMA:
                r = await db.uno("SELECT id, nome FROM temi WHERE id = %s AND stato <> 'archiviato'", x["id"])
                if r:
                    return r
    except Exception as e:
        log.warning("Ricerca di temi simili non riuscita: %s", e)
    return None


async def tocca_tema(nome: str, descrizione: str = "", segnale: int = 2) -> dict:
    """Registra che di un tema si è parlato: lo crea, oppure ne aggiorna il peso. Restituisce il tema con il peso attuale."""
    segnale = max(1, min(3, int(segnale)))
    t = await _tema_esistente(nome, descrizione)
    if t:
        r = await db.uno(
            f"UPDATE temi SET peso = round(({PESO_ATTUALE}) + %s, 2), menzioni = menzioni + 1, ultima_menzione = now(), "
            "descrizione = CASE WHEN %s <> '' THEN %s ELSE descrizione END WHERE id = %s RETURNING id, nome, descrizione, peso, menzioni, stato",
            config.DECADIMENTO_TEMA, segnale, descrizione.strip(), descrizione.strip(), t["id"])
    else:
        r = await db.uno("INSERT INTO temi (nome, descrizione, peso, menzioni) VALUES (%s, %s, %s, 1) "
                         "RETURNING id, nome, descrizione, peso, menzioni, stato", nome.strip(), descrizione.strip(), segnale)
    try:
        await memoria.salva_tema(r["id"], r["nome"], r["descrizione"] or "")
    except Exception as e:
        log.warning("Tema non salvato nella memoria semantica: %s", e)
    return {**r, "peso": float(r["peso"]), "nuovo": not t}


async def temi_attivi(n: int = 10) -> list[dict]:
    righe = await db.tutti(
        f"SELECT id, nome, descrizione, round({PESO_ATTUALE}, 2) AS peso, menzioni, stato, voce_id, ultima_menzione FROM temi "
        "WHERE stato <> 'archiviato' ORDER BY 4 DESC, ultima_menzione DESC LIMIT %s", config.DECADIMENTO_TEMA, n)
    return [{**r, "peso": float(r["peso"])} for r in righe]


async def promuovi_temi() -> list[dict]:
    """I temi che hanno superato la soglia diventano voci da studiare (una scheda con posizione, nel tetto settimanale)."""
    promossi = []
    for t in await temi_attivi(50):
        if t["stato"] != "aperto" or t["peso"] < config.SOGLIA_TEMA:
            continue
        vid, nuova = await accoda_voce(t["nome"], "", t["descrizione"] or "", "tema", t["peso"])
        await db.tutti("UPDATE temi SET stato = 'in_studio', voce_id = %s WHERE id = %s", vid, t["id"])
        promossi.append({**t, "voce_id": vid, "voce_nuova": nuova})
        await db.diario(f"Il tema «{t['nome']}» ha raggiunto peso {t['peso']} (soglia {config.SOGLIA_TEMA:g}): "
                        + ("lo metto in coda per una scheda." if nuova else f"esiste già la voce {vid}."), "tema")
    return promossi


# ---------------------------------------------------------------- voci
async def voce_esistente(titolo: str) -> dict | None:
    r = await db.uno("SELECT id, titolo, stato FROM voci WHERE lower(titolo) = lower(%s)", titolo.strip())
    if r:
        return r
    try:
        for x in await memoria.simili("voci", titolo, 3):
            if x["somiglianza"] >= STESSA_VOCE:
                r = await db.uno("SELECT id, titolo, stato FROM voci WHERE id = %s", x["id"])
                if r:
                    return r
    except Exception as e:
        log.warning("Ricerca di voci simili non riuscita: %s", e)
    return None


async def accoda_voce(titolo: str, area: str, contesto: str, origine: str, peso: float = 1) -> tuple[int, bool]:
    """Mette una voce in coda, se non esiste già. Restituisce (id, nuova)."""
    v = await voce_esistente(titolo)
    if v:
        return v["id"], False
    area = area if area in config.AREE else ""
    r = await db.uno("INSERT INTO voci (titolo, area, contesto, origine, peso) VALUES (%s, %s, %s, %s, %s) RETURNING id",
                     titolo.strip(), area, contesto.strip(), origine, peso)
    try:
        await memoria.salva_voce(r["id"], area, titolo.strip(), "")
    except Exception as e:
        log.warning("Voce non salvata nella memoria semantica: %s", e)
    return r["id"], True


async def carica_iniziali() -> int:
    """Al primo avvio mette in coda le voci dell'elenco iniziale di jk. Restituisce quante ne ha aggiunte."""
    if await db.leggi_stato("voci_iniziali_caricate"):
        return 0
    voci = json.loads((config.RISORSE / "voci_iniziali.json").read_text())
    nuove = 0
    for n, v in enumerate(voci):
        if not await db.uno("SELECT 1 AS x FROM voci WHERE lower(titolo) = lower(%s)", v["titolo"]):
            r = await db.uno("INSERT INTO voci (titolo, area, contesto, origine, peso) VALUES (%s, %s, %s, 'iniziale', %s) RETURNING id",
                             v["titolo"], v["area"], v.get("contesto", ""), len(voci) - n)
            await memoria.salva_voce(r["id"], v["area"], v["titolo"], "")
            nuove += 1
    await db.scrivi_stato("voci_iniziali_caricate", True)
    return nuove


async def prossime(origini: list[str], n: int) -> list[dict]:
    return await db.tutti("SELECT * FROM voci WHERE stato = 'in_coda' AND origine = ANY(%s) ORDER BY peso DESC, id LIMIT %s", origini, n)


async def accoda_collegamenti(voce: dict, nomi: list[str]) -> list[str]:
    """Crescita autonoma: gli argomenti a cui una scheda porta, se non sono già voci, entrano in coda (pochi per volta)."""
    in_coda = await coda_autonoma()
    aggiunte = []
    for nome in nomi:
        nome = (nome or "").strip()
        if not 3 <= len(nome) <= 90 or len(aggiunte) >= config.COLLEGAMENTI_PER_VOCE or in_coda + len(aggiunte) >= config.CODA_AUTONOMA_MAX:
            continue
        # senza area: la sceglie il modello quando studia la voce, guardando il titolo. Con l'area della voce madre (fino al 26/11/2026)
        # la domanda di ricerca restava nel campo della madre.
        _, nuova = await accoda_voce(nome, "", f"Argomento a cui porta la voce «{voce['titolo']}».", "collegamento", 1)
        if nuova:
            aggiunte.append(nome)
    return aggiunte


async def coda_autonoma() -> int:
    """Quante voci aspettano la crescita autonoma (collegamenti e temi)."""
    return (await db.uno("SELECT COUNT(*) AS n FROM voci WHERE stato = 'in_coda' AND origine IN ('collegamento', 'tema')"))["n"]


class ArgomentoNuovo(BaseModel):
    nome: str = Field(description="Nome breve dell'argomento, 2-6 parole, come il titolo di una voce")
    area: str = Field(description="L'area della conoscenza, copiata dall'elenco")
    motivo: str = Field(description="In una riga: da quali voci nasce e perché vale la pena studiarlo")


class ArgomentiNuovi(BaseModel):
    argomenti: list[ArgomentoNuovo]


async def proponi_argomenti_nuovi(fase: str = "autonomo") -> list[str]:
    """Rete di sicurezza della crescita autonoma (21/11/2026): con la coda vuota, una chiamata economica al modello di ricerca legge
    le voci della base con le loro tesi e propone 2 argomenti nuovi, che entrano in coda come "collegamento". Il costo va nella fase
    "<fase>.argomenti" (di notte "autonomo", quindi nella quota della notte). Restituisce i titoli entrati davvero in coda: un
    argomento che è già una voce, anche sotto un altro nome, viene scartato da accoda_voce."""
    voci = await db.tutti("SELECT titolo, posizione->>'tesi' AS tesi FROM voci ORDER BY id")
    utente = ("Aree possibili: " + ", ".join(config.AREE) + "\n\nVoci già nella base:\n"
              + ("\n".join(f"- {v['titolo']}" + (f": {v['tesi'][:160]}" if v["tesi"] else "") for v in voci) or "nessuna"))
    _, istruzioni = await prompts.attivo("argomenti_nuovi")
    llm = modelli.ricerca(max_tokens=4000).with_structured_output(ArgomentiNuovi, method="json_schema")
    r: ArgomentiNuovi = await llm.ainvoke([("system", istruzioni), ("user", utente)], config=modelli.cfg(f"{fase}.argomenti"))
    entrati = []
    for a in r.argomenti[:2]:
        nome = a.nome.strip()
        if not 3 <= len(nome) <= 90 or await coda_autonoma() >= config.CODA_AUTONOMA_MAX:
            continue
        _, nuova = await accoda_voce(nome, a.area, f"Argomento nuovo proposto a coda vuota: {a.motivo.strip()}", "collegamento", 1)
        if nuova:
            entrati.append(nome)
    scartati = [a.nome for a in r.argomenti[:2] if a.nome.strip() not in entrati]
    await db.diario("Coda della crescita autonoma vuota: ho cercato argomenti nuovi a partire dalla base. "
                    + (f"In coda: {', '.join(entrati)}." if entrati else "Nessuno è entrato in coda.")
                    + (f" Scartati perché già nella base o non validi: {', '.join(scartati)}." if scartati else ""), "osservazione")
    return entrati


async def stato_base() -> dict:
    r = await db.tutti("SELECT origine, stato, COUNT(*) AS n FROM voci GROUP BY origine, stato")
    conta = lambda cond: sum(x["n"] for x in r if cond(x))
    return {"iniziali": conta(lambda x: x["origine"] == "iniziale"),
            "iniziali_fatte": conta(lambda x: x["origine"] == "iniziale" and x["stato"] == "studiata"),
            "iniziali_in_coda": conta(lambda x: x["origine"] == "iniziale" and x["stato"] == "in_coda"),
            "studiate": conta(lambda x: x["stato"] == "studiata"), "da_rivedere": conta(lambda x: x["stato"] == "da_rivedere"),
            "coda_autonoma": conta(lambda x: x["origine"] != "iniziale" and x["stato"] == "in_coda")}


# ---------------------------------------------------------------- tesi
async def salva_tesi(testo: str, contesto: str = "") -> int | None:
    """Mette in coda di verifica un'affermazione di jk (o un dubbio di Unia). Niente doppioni tra quelle ancora aperte."""
    testo = (testo or "").strip()
    if len(testo) < 15:
        return None
    if await db.uno("SELECT 1 AS x FROM tesi WHERE lower(testo) = lower(%s) AND creata > now() - interval '30 days'", testo):
        return None
    r = await db.uno("INSERT INTO tesi (testo, contesto) VALUES (%s, %s) RETURNING id", testo, (contesto or "").strip())
    return r["id"]


async def tesi_uguale(testo: str) -> dict | None:
    """La tesi con lo stesso testo registrata negli ultimi 30 giorni (è il motivo per cui salva_tesi non la duplica)."""
    return await db.uno("SELECT id, stato FROM tesi WHERE lower(testo) = lower(%s) AND creata > now() - interval '30 days' ORDER BY id DESC LIMIT 1",
                        (testo or "").strip())


async def tesi_aperte(n: int) -> list[dict]:
    return await db.tutti("SELECT * FROM tesi WHERE stato = 'aperta' ORDER BY id LIMIT %s", n)


# ---------------------------------------------------------------- post del lunedì (proposta del venerdì, dal 26/11/2026)
# Unia propone 3 argomenti tra le schede degli ultimi 7 giorni e jk ne sceglie uno con un pulsante. Dal 28/11/2026, dopo la scelta,
# Unia offre di preparare il carosello (caroselli.offerta, chiamata dal bot): parte solo se jk preme il pulsante.
# Tutto sta nella tabella `proposte` con tipo 'post' (la tabella `post` è l'archivio del sistema precedente e non si tocca):
#   in_attesa (aspetta la scelta) -> approvata (dati.scelta = voce, dati.scelta_il = data) ; sostituita (ne è arrivata una nuova).
# Non sono proposte di Unia sul proprio processo: non passano da proposte.decidi, la riflessione non le legge tra le rifiutate e
# nel diario non hanno il tipo «proposta». Con proposte.json arrivano nell'osservatorio senza toccare pubblica.sh.
class ArgomentoPost(BaseModel):
    voce: int = Field(description="Il numero della voce, copiato dall'elenco")
    perche: str = Field(description="Una riga: il fatto concreto o il comportamento umano riconoscibile che può fermare chi scorre")


class ArgomentiPost(BaseModel):
    argomenti: list[ArgomentoPost]


def lunedi_dopo(giorno: dt.date) -> dt.date:
    """Il primo lunedì dopo il giorno indicato (dal venerdì: tre giorni dopo)."""
    return giorno + dt.timedelta(days=(7 - giorno.weekday()) or 7)


def _data(iso: str) -> str:
    return dt.date.fromisoformat(iso).strftime("%d/%m")


async def voci_gia_scelte_per_un_post() -> list[int]:
    """Le voci già usate per un post: scelte in una proposta del venerdì, oppure con un carosello approvato (anche nato da /carosello N)."""
    return [r["voce"] for r in await db.tutti("SELECT (dati->>'scelta')::int AS voce FROM proposte WHERE tipo = 'post' AND stato = 'approvata' AND dati ? 'scelta' "
                                              "UNION SELECT voce_id FROM caroselli WHERE stato = 'approvato'")]


async def candidati_post() -> list[dict]:
    """Le voci con una scheda scritta negli ultimi 7 giorni, mai scelte per un post. «Preferire le solide» lo applica il codice:
    se le solide sono almeno 3 il modello vede solo quelle, altrimenti tutte, con le solide in testa."""
    voci = await db.tutti("SELECT v.id, v.titolo, v.posizione->>'solidita' AS solidita, v.posizione->>'tesi' AS tesi FROM voci v JOIN schede s ON s.id = v.scheda_id "
                          "WHERE v.stato = 'studiata' AND s.creata > now() - interval '7 days' AND NOT (v.id = ANY(%s)) ORDER BY v.id", await voci_gia_scelte_per_un_post())
    solide = [v for v in voci if v["solidita"] == "solida"]
    return solide if len(solide) >= 3 else solide + [v for v in voci if v["solidita"] != "solida"]


def _testo_proposta_post(d: dict) -> str:
    return (f"Per il post di lunedì {_data(d['per_lunedi'])} propongo " + ("un argomento" if len(d["candidati"]) == 1 else f"{len(d['candidati'])} argomenti")
            + ", tra le schede degli ultimi 7 giorni:\n"
            + "\n".join(f"{n}. [{c['voce']}] {c['titolo']} ({c['solidita']}): {c['perche']}" for n, c in enumerate(d["candidati"], 1))
            + "\nScegli con i pulsanti qui sotto: dopo la scelta ti dico quanto costa preparare il carosello.")


def _bottoni_post(pid: int, d: dict) -> list[list[tuple[str, str]]]:
    return [[(f"{n}. {c['titolo']}"[:48], f"post|{pid}|{c['voce']}")] for n, c in enumerate(d["candidati"], 1)]


async def proponi_post(origine: str = "venerdì") -> tuple[str, list | None]:
    """Una sola chiamata al modello economico (fase "post.proposta", pagata con i lavori). Restituisce il testo per jk e i pulsanti
    (None se non c'è nulla da scegliere). Se il budget dei lavori non basta non chiama il modello e lo dice in una riga.
    Titolo ed etichetta di solidità li mette il codice dal database; dal modello arrivano solo il numero della voce e la riga."""
    oggi = dt.datetime.now(config.TZ).date()
    lunedi = lunedi_dopo(oggi)
    resta = await modelli.residuo("post")
    if resta < config.STIMA_POST_USD:
        return (f"Per il post di lunedì {lunedi:%d/%m} oggi non propongo argomenti: il budget dei lavori non basta "
                f"(restano {_usd(max(0.0, resta))}, la proposta costa circa {_usd(config.STIMA_POST_USD)}). /post nuova per riprovare più avanti."), None
    voci = await candidati_post()
    if not voci:
        return f"Per il post di lunedì {lunedi:%d/%m} non ho argomenti da proporre: negli ultimi 7 giorni non ci sono schede nuove che non siano già state scelte per un post.", None
    utente = "Voci studiate negli ultimi 7 giorni:\n" + "\n".join(f"- [{v['id']}] {v['titolo']} ({v['solidita']}): {(v['tesi'] or '')[:400]}" for v in voci)
    _, istruzioni = await prompts.attivo("post_argomenti")
    llm = modelli.ricerca(max_tokens=3000).with_structured_output(ArgomentiPost, method="json_schema")
    r: ArgomentiPost = await llm.ainvoke([("system", istruzioni), ("user", utente)], config=modelli.cfg("post.proposta"))
    per_id, candidati = {v["id"]: v for v in voci}, []
    for a in r.argomenti:   # solo voci dell'elenco, ognuna una volta, al massimo 3
        v, perche = per_id.pop(a.voce, None), " ".join(a.perche.replace("!", ".").split())
        if v and perche and len(candidati) < 3:
            candidati.append({"voce": v["id"], "titolo": v["titolo"], "solidita": v["solidita"], "perche": perche[:300]})
    if not candidati:
        await db.diario("Proposta per il post del lunedì non riuscita: il modello non ha indicato voci dell'elenco.", "errore")
        return f"Per il post di lunedì {lunedi:%d/%m} la proposta non è riuscita: nessuna voce valida tra quelle indicate. /post nuova per riprovare.", None
    d = {"testo": "argomenti per il post di lunedì " + lunedi.strftime("%d/%m/%Y"), "per_lunedi": lunedi.isoformat(), "candidati": candidati, "origine": origine}
    await db.tutti("UPDATE proposte SET stato = 'sostituita' WHERE tipo = 'post' AND stato = 'in_attesa'")   # una sola proposta aperta alla volta
    pid = (await db.uno("INSERT INTO proposte (tipo, dati) VALUES ('post', %s::jsonb) RETURNING id", db.j(d)))["id"]
    await db.diario(f"Argomenti proposti a jk per il post di lunedì {lunedi:%d/%m}: " + "; ".join(f"«{c['titolo']}» [{c['voce']}]" for c in candidati) + ".", "post")
    return _testo_proposta_post(d), _bottoni_post(pid, d)


async def scegli_post(pid: int, voce: int) -> str:
    """jk ha premuto uno dei pulsanti: la scelta (voce, data) si salva nella proposta. Una scelta precedente per lo stesso lunedì
    viene sostituita, così la sua voce torna disponibile; le voci scelte per gli altri lunedì non si ripropongono più."""
    p = await db.uno("SELECT id, dati, stato FROM proposte WHERE id = %s AND tipo = 'post'", pid)
    c = next((c for c in (p or {}).get("dati", {}).get("candidati", []) if c["voce"] == voce), None)
    if not p or not c:
        return "Non trovo più questa proposta."
    if p["stato"] != "in_attesa":
        return "Questa proposta non è più aperta: /post per vedere com'è la situazione."
    oggi = dt.datetime.now(config.TZ).date()
    await db.tutti("UPDATE proposte SET stato = 'sostituita' WHERE tipo = 'post' AND stato = 'approvata' AND dati->>'per_lunedi' = %s", p["dati"]["per_lunedi"])
    await db.tutti("UPDATE proposte SET stato = 'approvata', dati = dati || %s::jsonb WHERE id = %s",
                   db.j({"scelta": voce, "titolo_scelto": c["titolo"], "scelta_il": oggi.isoformat()}), pid)
    await db.diario(f"jk ha scelto l'argomento del post di lunedì {_data(p['dati']['per_lunedi'])}: «{c['titolo']}» [{voce}] ({c['solidita']}).", "decisione")
    return f"Scelto per il post di lunedì {_data(p['dati']['per_lunedi'])}: [{voce}] {c['titolo']} ({c['solidita']}). /voce {voce} per rileggere la scheda."


async def testo_post() -> tuple[str, list | None]:
    """/post senza modello: l'ultima scelta fatta e, se c'è, la proposta ancora aperta con i suoi pulsanti."""
    scelta = await db.uno("SELECT dati FROM proposte WHERE tipo = 'post' AND stato = 'approvata' ORDER BY id DESC LIMIT 1")
    aperta = await db.uno("SELECT id, dati FROM proposte WHERE tipo = 'post' AND stato = 'in_attesa' ORDER BY id DESC LIMIT 1")
    righe = []
    if scelta:
        d = scelta["dati"]
        righe.append(f"Ultima scelta: per il post di lunedì {_data(d['per_lunedi'])} hai scelto [{d['scelta']}] {d['titolo_scelto']}, il {_data(d['scelta_il'])}.")
    else:
        righe.append("Non hai ancora scelto nessun argomento per un post.")
    if aperta:
        righe.append(_testo_proposta_post(aperta["dati"]))
    else:
        righe.append("Nessuna proposta aperta: la prossima arriva venerdì nel resoconto del mattino. /post nuova per averne una adesso "
                     f"(una chiamata al modello, circa {_usd(config.STIMA_POST_USD)}, pagata con i lavori).")
    return "\n\n".join(righe), _bottoni_post(aperta["id"], aperta["dati"]) if aperta else None


# ---------------------------------------------------------------- tetto settimanale
async def aggiungi_budget(usd: float) -> dict:
    """/budget N: N dollari in più per i lavori, validi 7 giorni. Riapre anche l'avviso, che così può tornare se finiscono di nuovo."""
    extra = (await db.leggi_stato("budget_extra", []) or []) + [{"giorno": dt.datetime.now(config.TZ).date().isoformat(), "usd": usd}]
    await db.scrivi_stato("budget_extra", extra[-20:])
    await db.scrivi_stato("avviso-budget", None)
    return await modelli.conti()


async def avviso_gia_mandato() -> bool:
    """L'avviso di tetto raggiunto parte al massimo una volta ogni 7 giorni (la finestra è mobile, non c'è più il lunedì)."""
    oggi = dt.datetime.now(config.TZ).date()
    v = await db.leggi_stato("avviso-budget")
    if v and dt.date.fromisoformat(v) > oggi - dt.timedelta(days=7):
        return True
    await db.scrivi_stato("avviso-budget", oggi.isoformat())
    return False


async def testo_spesa() -> str:
    """La spesa rispetto al tetto, per /stato, /costo, /budget e il resoconto del mattino. La base, finché è fuori tetto, si mostra
    a parte: l'eccezione deve restare visibile (richiesta di jk del 18/11/2026)."""
    c = await modelli.conti()
    if c["dal"] > c["oggi"]:
        righe = [f"Il tetto settimanale parte il {c['dal']:%d/%m}: la spesa di prima non conta."]
    else:
        righe = [f"Tetto della settimana (dal {c['dal']:%d/%m}, ultimi 7 giorni): chat {_usd(c['chat'])} su {_usd(config.RISERVA_CHAT_SETTIMANA_USD)}, "
                 f"lavori {_usd(c['resto'])} su {_usd(c['tetto_resto'])}" + (f" (compresi {_usd(c['extra'])} aggiunti con /budget)" if c["extra"] else "") + "."]
    righe.append(f"Oggi chat e lavori insieme: {_usd(c['oggi_fuori_base'])} su {_usd(config.LIMITE_GIORNO_USD)} di limite del giorno.")
    if c["base_completa"] is None:
        righe.append(f"Elenco iniziale, fuori tetto finché non è completo: oggi {_usd(c['oggi_base'])} su {_usd(config.TETTO_BASE_GIORNO_USD)} al giorno"
                     + (f", {_usd(c['base'])} dal {c['dal']:%d/%m}" if c["dal"] <= c["oggi"] else "") + ".")
    else:
        righe.append(f"Elenco iniziale completo dal {c['base_completa']:%d/%m}: da allora la sua spesa conta nei lavori.")
    return "\n".join(righe)


async def registra_costo_voce(voce_id: int, usd: float) -> None:
    """Costo reale di una scheda riuscita: serve al preventivo. Si tengono le ultime 20 (in `stato`, senza tabelle nuove)."""
    storia = (await db.leggi_stato("costi_voci", []) or []) + [{"voce": voce_id, "usd": round(usd, 4)}]
    await db.scrivi_stato("costi_voci", storia[-20:])


async def stima_voce() -> dict:
    """Preventivo di una scheda: media del costo reale delle ultime schede. Con meno di 3 misure vale la stima fissa di riserva."""
    ultime = [x["usd"] for x in (await db.leggi_stato("costi_voci", []) or [])][-config.VOCI_PER_STIMA:]
    if len(ultime) < 3:
        return {"usd": config.STIMA_VOCE_USD, "misurate": len(ultime), "testo": "stima fissa: " + ("nessuna scheda ancora misurata" if not ultime else f"solo {len(ultime)} schede misurate")}
    media = sum(ultime) / len(ultime)
    return {"usd": round(media, 2), "misurate": len(ultime), "testo": f"media reale delle ultime {len(ultime)} schede"}


RIMANDATA = "rimandata: tetto di spesa del giorno"   # nota delle voci in coda che non sono partite per il tetto


async def rimanda(voci: list[dict]) -> None:
    """Voci che non partono per il tetto: restano in coda, segnate, e lo studio notturno le prende per prime."""
    if voci:
        await db.tutti("UPDATE voci SET stato = 'in_coda', nota = %s WHERE id = ANY(%s)", RIMANDATA, [v["id"] for v in voci])


def _usd(x: float) -> str:
    return f"{x:.2f}".replace(".", ",") + " $"


async def testo_stato() -> str:
    """Lo stato dei lavori, letto solo dal database: nessun modello, quindi risponde anche a tetto raggiunto."""
    import studio  # import locale: studio importa registro
    righe = []
    if studio.IN_CORSO:
        for v in await db.tutti("SELECT id, titolo FROM voci WHERE id = ANY(%s)", list(studio.IN_CORSO)):
            righe.append(f"In corso adesso: «{v['titolo']}» [{v['id']}].")
    else:
        righe.append("In questo momento non sto studiando nulla.")
    rimandate = await db.tutti("SELECT id, titolo FROM voci WHERE stato = 'in_coda' AND nota = %s ORDER BY id", RIMANDATA)
    if rimandate:
        righe.append("Rimandate per il tetto di spesa, riprendono stanotte alle " + config.ORA_STUDIO + ": "
                     + ", ".join(f"«{v['titolo']}» [{v['id']}]" for v in rimandate) + ".")
    chieste = await db.tutti("SELECT id, titolo FROM voci WHERE stato = 'in_coda' AND origine = 'jk' AND COALESCE(nota, '') <> %s ORDER BY id", RIMANDATA)
    if chieste:
        righe.append("Chieste da te e in coda per stanotte: " + ", ".join(f"«{v['titolo']}» [{v['id']}]" for v in chieste) + ".")
    ultime = await db.tutti("SELECT id, titolo, stato, nota FROM voci WHERE aggiornata > now() - interval '24 hours' "
                            "AND stato IN ('studiata', 'da_rivedere') ORDER BY aggiornata DESC LIMIT 3")
    for v in ultime:
        righe.append(f"Ultime 24 ore: [{v['id']}] {v['titolo']}: " + ("scheda pronta, /voce " + str(v["id"]) if v["stato"] == "studiata" else f"non riuscita ({v['nota']})") + ".")
    base, stima = await stato_base(), await stima_voce()
    righe.append(f"In coda in tutto: {base['iniziali_in_coda'] + base['coda_autonoma']} voci ({base['iniziali_in_coda']} dell'elenco iniziale). "
                 f"Prossimo studio: stanotte alle {config.ORA_STUDIO}. Una scheda costa circa {_usd(stima['usd'])} ({stima['testo']}).")
    righe.append(await testo_spesa())
    return "\n".join(righe)

