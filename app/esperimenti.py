"""Tarature del processo di studio (fino al 26/11/2026 si chiamavano «esperimenti»: il nome è cambiato nei testi che leggono jk e
Unia, perché «esperimento» resta ai post di Instagram e alle simulazioni; modulo, tabella `esperimenti`, tipo di proposta e file
pubblicati tengono il nome vecchio, senza migrazioni). Unia cambia UNA variabile su poche schede della crescita autonoma, dopo l'approvazione di jk,
e confronta il risultato con una previsione scritta prima. Tutte le regole (elenco chiuso delle variabili, limiti, direzione,
un esperimento alla volta, confronto con la variazione normale) le applica questo codice, non il modello.

Non si toccano mai da qui: tetto di spesa e quota della notte, MIN_FONTI_INDIPENDENTI, MIN_PESO_PROVE, la regola di solidità, i modelli.
Il valore cambiato viaggia con la singola scheda (studio.studia_voce(..., esperimento=...)): nessuna impostazione globale cambia,
quindi a fine schede, dopo un riavvio o dopo «/taratura ferma» i valori sono di nuovo quelli normali senza fare nulla."""
import datetime as dt

import config
import db
import fonti
import notifica
import prompts
import registro
import studio

# L'elenco chiuso. Minimo = valore normale scritto nel codice; ci si muove solo verso il massimo (più severo).
VARIABILI = {
    "verifica": {"nome": "severità della verifica", "minimo": 0, "massimo": 1},
    "soglia": {"nome": "soglia di pertinenza delle fonti (parte della media delle cinque fonti migliori)",
               "minimo": fonti.LIMITI["soglia"][0], "massimo": fonti.LIMITI["soglia"][1]},
    "fonti": {"nome": "fonti scelte per scheda", "minimo": fonti.LIMITI["fonti"][0], "massimo": fonti.LIMITI["fonti"][1]},
}
MIN_SCHEDE, MAX_SCHEDE = 2, 5
NOTTI_MAX = 7                 # dopo 7 notti senza finire le schede previste l'esperimento si chiude come "non concluso"
MIN_PREVISIONI = 3            # la previsione deve riguardare almeno tre misure
NORMALI_PER_INTERVALLO = 10   # la variazione normale: minimo, massimo e media delle ultime 10 schede studiate in modo normale
MIN_NORMALI = 3               # con meno schede normali misurate l'intervallo non si calcola: la misura è "non disponibile"
TENTATIVI_RIFATTA = 2
# Stime della spesa (le calcola il codice, non il modello). Misura del 20-22/11/2026: una scheda costa circa 0,22 $, di cui circa
# 0,09 $ (scrittura e verifica) crescono con il numero di fonti; una scheda che si ferma alla verifica costa circa metà scheda.
PARTE_CHE_CRESCE_CON_LE_FONTI = 0.4
EXTRA_VERIFICA_SEVERA_USD = 0.01   # la verifica severa riporta le frasi degli abstract: un po' di testo in più
PARTE_SCHEDA_FALLITA = 0.5

MISURE = {"fonti_trovate": "fonti trovate", "fonti_in_tema": "fonti in tema", "fonti_scelte": "fonti scelte", "sostenute": "affermazioni sostenute",
          "riformulate": "affermazioni riformulate", "scartate": "affermazioni scartate", "fonti_indipendenti": "fonti indipendenti",
          "peso": "peso delle prove", "convergenza": "schede con convergenza (da 0 a 1)", "etichetta": "schede solide (da 0 a 1)", "costo": "costo in dollari"}
ATTIVI = ("in_attesa", "in_corso", "da_chiudere")
LIMITE_CONFRONTO = "Le schede a confronto trattano argomenti diversi: è un indizio, non una prova."
NESSUN_INDIZIO = "dentro la variazione normale, nessun indizio"
# Gli stati come li leggono jk e Unia («taratura» è femminile; nel database restano i nomi di prima).
STATI_DETTI = {"in_attesa": "in attesa", "in_corso": "in corso", "da_chiudere": "da chiudere", "chiuso": "chiusa", "non_concluso": "non conclusa",
               "fermato": "fermata", "rifiutato": "rifiutata"}


def stato_detto(stato: str) -> str:
    return STATI_DETTI.get(stato, stato.replace("_", " "))


def _n(x) -> str:
    """Numero all'italiana, al massimo due decimali."""
    return "n.d." if x is None else f"{round(float(x), 2):g}".replace(".", ",")


def _usd(x: float) -> str:
    return f"{x:.2f}".replace(".", ",") + " $"


def come_si_dice(variabile: str, valore) -> str:
    if variabile == "verifica":
        return "severa" if float(valore) >= 1 else "normale"
    return str(int(valore)) if variabile == "fonti" else _n(valore)


def riga(e: dict) -> str:
    """Il riassunto in una riga: variabile, da quanto a quanto, su quante schede. È il campo "testo" che legge il cruscotto."""
    return (f"{VARIABILI[e['variabile']]['nome']}: da {come_si_dice(e['variabile'], e['valore_prima'])} a "
            f"{come_si_dice(e['variabile'], e['valore_nuovo'])}, su {e['schede_previste']} schede")


def valore(m: dict | None, misura: str) -> float | None:
    """Una misura come numero: convergenza ed etichetta diventano 1 o 0, così se ne può fare la media."""
    x = (m or {}).get(misura)
    if x is None:
        return None
    if misura == "etichetta":
        return 1.0 if x == "solida" else 0.0
    return float(x)


def _media(xs: list[float]) -> float | None:
    return round(sum(xs) / len(xs), 3) if xs else None


# ---------------------------------------------------------------- stato
async def valore_attuale(variabile: str) -> float:
    if variabile == "verifica":
        severa = await prompts.versione_di("verifica", prompts.MOTIVO_VERIFICA_SEVERA)
        return 1.0 if severa and (await prompts.attivo("verifica"))[0] == severa else 0.0
    return float((await studio.parametri())[variabile])


async def leggi(eid: int) -> dict | None:
    return await db.uno("SELECT * FROM esperimenti WHERE id = %s", eid)


async def attivo() -> dict | None:
    """L'esperimento in attesa di jk, in corso o da chiudere: finché c'è, non se ne propongono altri."""
    return await db.uno("SELECT * FROM esperimenti WHERE stato = ANY(%s) ORDER BY id DESC LIMIT 1", list(ATTIVI))


async def in_corso() -> dict | None:
    return await db.uno("SELECT * FROM esperimenti WHERE stato = 'in_corso' ORDER BY id DESC LIMIT 1")


async def da_chiudere() -> dict | None:
    return await db.uno("SELECT * FROM esperimenti WHERE stato = 'da_chiudere' ORDER BY id LIMIT 1")


async def ultimo() -> dict | None:
    return await db.uno("SELECT * FROM esperimenti WHERE stato <> 'rifiutato' ORDER BY id DESC LIMIT 1")


def dichiarazione(e: dict) -> dict:
    """Ciò che la scheda porta con sé: quale variabile, quale valore. Finisce nel diario, nelle misure della scheda e in /voce."""
    v = float(e["valore_nuovo"])
    return {"id": e["id"], "variabile": e["variabile"], "valore": int(v) if e["variabile"] != "soglia" else v,
            "testo": f"{VARIABILI[e['variabile']]['nome']} {come_si_dice(e['variabile'], v)} (di norma {come_si_dice(e['variabile'], e['valore_prima'])})"}


# ---------------------------------------------------------------- misure delle schede normali
async def schede_normali(prima_di: dt.datetime | None = None, n: int = NORMALI_PER_INTERVALLO) -> list[dict]:
    """Le ultime schede studiate in modo normale (nessun esperimento), dalla più recente, con titolo e misure."""
    return await db.tutti("SELECT s.id, s.creata, s.misure, v.titolo FROM schede s LEFT JOIN voci v ON v.id = (s.misure->>'voce')::int "
                          "WHERE s.misure IS NOT NULL AND NOT (s.misure ? 'esperimento') AND s.creata < %s ORDER BY s.creata DESC, s.id DESC LIMIT %s",
                          prima_di or dt.datetime.now(config.TZ) + dt.timedelta(minutes=1), n)


async def compila_misure_vecchie() -> int:
    """All'avvio: calcola le misure delle schede studiate prima del 22/11/2026, da ciò che è già salvato (non costa nulla). Fonti trovate
    e fonti in tema allora stavano solo nei log: restano vuote. Il costo c'è solo per le ultime 20 schede (stato `costi_voci`)."""
    costi = {x["voce"]: x["usd"] for x in (await db.leggi_stato("costi_voci", []) or [])}
    fatte = 0
    for r in await db.tutti("SELECT v.id AS voce, v.posizione, s.id, s.fonti, s.verifica FROM voci v JOIN schede s ON s.id = v.scheda_id "
                            "WHERE v.stato = 'studiata' AND s.misure IS NULL"):
        pos = r["posizione"] or {}
        m = {**studio.misure_scheda(len(r["fonti"] or []), (r["verifica"] or {}).get("esiti") or [], pos.get("prove"), pos.get("solidita")),
             "costo": costi.get(r["voce"]), "voce": r["voce"]}
        await db.tutti("UPDATE schede SET misure = %s::jsonb WHERE id = %s", db.j(m), r["id"])
        fatte += 1
    return fatte


async def tasso_fallite(dal: dt.datetime | None = None, al: dt.datetime | None = None) -> dict:
    """Quante schede non riescono di norma: dal diario (schede riuscite e non riuscite), ultimi 30 giorni se non si indica altro."""
    al = al or dt.datetime.now(config.TZ) + dt.timedelta(minutes=1)
    dal = dal or al - dt.timedelta(days=30)
    r = await db.uno("SELECT COUNT(*) FILTER (WHERE tipo = 'studio' AND nota LIKE 'Scheda sulla voce%%') AS riuscite, "
                     "COUNT(*) FILTER (WHERE tipo = 'errore' AND nota LIKE 'Scheda non riuscita%%') AS fallite "
                     "FROM diario WHERE quando >= %s AND quando < %s AND nota NOT LIKE '%%Esperimento %%' AND nota NOT LIKE '%%Taratura %%'", dal, al)
    tot = r["riuscite"] + r["fallite"]
    return {"riuscite": r["riuscite"], "fallite": r["fallite"], "tasso": round(r["fallite"] / tot, 3) if tot else 0.0}


# ---------------------------------------------------------------- stima della spesa in più
async def extra_per_scheda(variabile: str, nuovo: float, prima: float) -> float:
    base = (await registro.stima_voce())["usd"]
    if variabile == "fonti":
        return round(base * PARTE_CHE_CRESCE_CON_LE_FONTI * (nuovo / prima - 1), 3)
    return EXTRA_VERIFICA_SEVERA_USD if variabile == "verifica" else 0.0


async def stima(variabile: str, nuovo: float, prima: float, schede: int, rifai: bool) -> dict:
    """La spesa in più rispetto allo studio normale: il sovrapprezzo delle schede, una riserva per le schede che potrebbero fallire
    (non contano tra quelle previste, ma si pagano) e l'eventuale scheda rifatta."""
    base, extra = (await registro.stima_voce())["usd"], await extra_per_scheda(variabile, nuovo, prima)
    # una verifica più stretta può far fallire una scheda («meno di due affermazioni hanno superato la verifica»): se ne mette in conto una
    attese = schede * (await tasso_fallite())["tasso"] + (1 if variabile == "verifica" else 0)
    s = {"scheda_normale": base, "per_scheda": extra, "schede": round(schede * extra, 3),
         "riserva_fallite": round(attese * base * PARTE_SCHEDA_FALLITA, 3), "rifatta": round(base + extra, 3) if rifai else 0.0}
    s["totale"] = round(s["schede"] + s["riserva_fallite"] + s["rifatta"], 2)
    return s


def testo_stima(s: dict) -> str:
    parti = [f"{_usd(s['schede'])} per le schede"]
    if s["riserva_fallite"] >= 0.005:
        parti.append(f"{_usd(s['riserva_fallite'])} di riserva per le schede che potrebbero non riuscire")
    if s["rifatta"]:
        parti.append(f"{_usd(s['rifatta'])} per la scheda rifatta, pagata con i lavori")
    return f"circa {_usd(s['totale'])} ({', '.join(parti)})"


# ---------------------------------------------------------------- proposta
async def motivo_per_non_proporre() -> str:
    """Perché adesso non si può proporre un esperimento ("" se si può)."""
    a = await attivo()
    if a:
        return f"c'è già la taratura {a['id']} ({stato_detto(a['stato'])}): una sola alla volta"
    if await db.uno("SELECT 1 AS x FROM proposte WHERE tipo = 'parametro' AND stato = 'in_attesa' LIMIT 1"):
        return "jk deve ancora decidere se rendere stabile il cambio dell'ultima taratura"
    if not await registro.coda_autonoma():
        return "la coda della crescita autonoma è vuota: non ci sono schede su cui farlo"
    return ""


async def _rifiuta(motivo: str) -> tuple[bool, str]:
    await db.diario(f"Proposta di taratura non inviata a jk: {motivo}.", "esperimento")
    return False, motivo


async def proponi(p: dict, origine: str = "riflessione serale") -> tuple[bool, str]:
    """Controlla la proposta di esperimento e, se è in regola, la manda a jk con i pulsanti. Restituisce (inviata, motivo o riassunto)."""
    blocco = await motivo_per_non_proporre()
    if blocco:
        return await _rifiuta(blocco)
    var = p.get("variabile")
    if var not in VARIABILI:
        return await _rifiuta(f"la variabile «{var}» non è nell'elenco ({', '.join(VARIABILI)})")
    lim, prima = VARIABILI[var], await valore_attuale(var)
    nuovo = 1.0 if var == "verifica" else float(p.get("valore_nuovo") or 0)
    if var == "fonti":
        nuovo = float(round(nuovo))
    if var == "verifica" and not await prompts.versione_di("verifica", prompts.MOTIVO_VERIFICA_SEVERA):
        return await _rifiuta("la variante severa della verifica non è salvata")
    if not lim["minimo"] <= nuovo <= lim["massimo"]:
        return await _rifiuta(f"valore fuori dai limiti: {come_si_dice(var, nuovo)} non sta tra {come_si_dice(var, lim['minimo'])} e {come_si_dice(var, lim['massimo'])}")
    if nuovo <= prima:
        return await _rifiuta(f"una variabile si cambia solo verso il più severo: {come_si_dice(var, nuovo)} non è più severo di {come_si_dice(var, prima)}")
    schede = int(p.get("schede") or 0)
    if not MIN_SCHEDE <= schede <= MAX_SCHEDE:
        return await _rifiuta(f"le schede devono essere da {MIN_SCHEDE} a {MAX_SCHEDE}, non {schede}")
    previsione, viste = [], set()
    for x in p.get("previsioni") or []:
        if x.get("misura") in MISURE and x["misura"] not in viste and x.get("direzione") in ("sale", "scende", "uguale"):
            viste.add(x["misura"])
            previsione.append({"misura": x["misura"], "direzione": x["direzione"], "valore": float(x.get("valore") or 0)})
    if len(previsione) < MIN_PREVISIONI:
        return await _rifiuta(f"la previsione deve riguardare almeno {MIN_PREVISIONI} misure dell'elenco")
    spiegazioni = [s.strip() for s in p.get("spiegazioni") or [] if s and s.strip()][:4]
    if len(spiegazioni) < 2:
        return await _rifiuta("servono almeno due spiegazioni rivali del risultato atteso")
    rifai = None
    if p.get("rifai_voce"):
        rifai = await db.uno("SELECT id, titolo FROM voci WHERE id = %s AND stato = 'studiata' AND scheda_id IS NOT NULL", int(p["rifai_voce"]))
        if not rifai:
            return await _rifiuta(f"la voce {p['rifai_voce']} da rifare non esiste o non ha una scheda")
    st = await stima(var, nuovo, prima, schede, bool(rifai))
    e = await db.uno("INSERT INTO esperimenti (variabile, valore_prima, valore_nuovo, schede_previste, previsione, spiegazioni, stima, rifai_voce) "
                     "VALUES (%s,%s,%s,%s,%s::jsonb,%s::jsonb,%s::jsonb,%s) RETURNING *",
                     var, prima, nuovo, schede, db.j(previsione), db.j(spiegazioni), db.j(st), rifai["id"] if rifai else None)
    dati = {"testo": riga(e), "esperimento": e["id"], "variabile": var, "prima": prima, "nuovo": nuovo, "schede": schede, "previsione": previsione,
            "spiegazioni": spiegazioni, "stima": st, "rifai_voce": rifai["id"] if rifai else None, "motivo": (p.get("motivo") or "").strip(), "origine": origine}
    pr = await db.uno("INSERT INTO proposte (tipo, dati) VALUES ('esperimento', %s::jsonb) RETURNING id", db.j(dati))
    await db.tutti("UPDATE esperimenti SET proposta_id = %s WHERE id = %s", pr["id"], e["id"])
    # nel messaggio la previsione parte dalla media delle ultime schede normali, così «da quanto a quanto» si legge subito
    pari = [r["misure"] for r in await schede_normali(n=schede)]
    def prevista(x: dict) -> str:
        ora = _media([v for v in (valore(m, x["misura"]) for m in pari) if v is not None])
        return f"{MISURE[x['misura']]} {x['direzione']}" + (f", da {_n(ora)} a {_n(x['valore'])}" if ora is not None else f", a {_n(x['valore'])}")
    confronto = (f"Confronto con le ultime {schede} schede normali, su argomenti diversi: sarà un indizio, non una prova."
                 + (f" In più rifaccio a parte «{rifai['titolo']}» [{rifai['id']}] per un confronto sulla stessa voce: la scheda che c'è nella base non cambia." if rifai else ""))
    await notifica.invia(
        "Propongo una taratura del mio studio.\n"
        f"Variabile: {VARIABILI[var]['nome']}, da {come_si_dice(var, prima)} a {come_si_dice(var, nuovo)}, sulle prossime {schede} schede della crescita autonoma.\n"
        f"Prevedo (medie per scheda): {'; '.join(prevista(x) for x in previsione)}.\n"
        f"Spiegazioni rivali: {' '.join(f'({i}) {s[:160]}' for i, s in enumerate(spiegazioni, 1))}\n"
        f"Spesa in più: {testo_stima(st)}.\n{confronto}"
        + (f"\nMotivo: {dati['motivo'][:200]}" if dati["motivo"] else "") + f"\n(proposta {pr['id']} · {origine})",
        [[("Approva", f"prop|{pr['id']}|si"), ("Rifiuta", f"prop|{pr['id']}|no")]])
    await db.diario(f"Proposta {pr['id']}: taratura {e['id']} ({riga(e)}). Spesa in più stimata: {testo_stima(st)}.", "proposta")
    return True, riga(e)


async def decisa(dati: dict, approvata: bool) -> str:
    """jk ha premuto Approva o Rifiuta sulla proposta di un esperimento (chiamata da proposte.decidi)."""
    e = await leggi(dati.get("esperimento") or 0)
    if not e or e["stato"] != "in_attesa":
        return "Questa taratura non è più in attesa."
    if not approvata:
        await db.tutti("UPDATE esperimenti SET stato = 'rifiutato', chiuso = now() WHERE id = %s", e["id"])
        return "Rifiutata: non cambio nulla nel mio studio. Se vuoi, scrivimi il perché: è materiale per imparare."
    await db.tutti("UPDATE esperimenti SET stato = 'in_corso', avviato = now() WHERE id = %s", e["id"])
    return (f"Approvata. Parte stanotte alle {config.ORA_STUDIO} sulle schede della crescita autonoma. "
            "/taratura per vedere a che punto è, /taratura ferma per interromperla.")


# ---------------------------------------------------------------- svolgimento (lo studio notturno)
async def registra(eid: int, voce: dict, esito: dict) -> None:
    """Dopo ogni scheda della crescita autonoma studiata con la variabile cambiata. Una scheda fallita non conta tra quelle previste,
    ma resta scritta nell'esperimento con il motivo e il costo. Finite le schede previste l'esperimento aspetta la chiusura."""
    e = await leggi(eid)
    if not e or e["stato"] != "in_corso" or esito.get("non_partita"):
        return   # fermato nel frattempo, oppure la scheda non è partita per il tetto
    if esito.get("errore") or not esito.get("scheda_id"):
        fallite = list(e["fallite"]) + [{"voce": voce["id"], "titolo": voce["titolo"], "motivo": esito.get("errore") or "?", "costo": esito.get("costo")}]
        await db.tutti("UPDATE esperimenti SET fallite = %s::jsonb WHERE id = %s", db.j(fallite), eid)
        return
    m = (await db.uno("SELECT misure FROM schede WHERE id = %s", esito["scheda_id"]))["misure"]
    schede = list(e["schede"]) + [{"voce": voce["id"], "titolo": voce["titolo"], "scheda_id": esito["scheda_id"], "misure": m}]
    finito = len(schede) >= e["schede_previste"]
    await db.tutti("UPDATE esperimenti SET schede = %s::jsonb, stato = %s WHERE id = %s", db.j(schede), "da_chiudere" if finito else "in_corso", eid)
    if finito:
        await db.diario(f"Taratura {eid}: studiate le {len(schede)} schede previste. I valori dello studio sono di nuovo quelli normali; "
                        "il confronto con la previsione arriva alla prossima riflessione.", "esperimento")


def rifatta_da_fare(e: dict) -> bool:
    return bool(e.get("rifai_voce")) and not e.get("rifatta") and sum(bool(f.get("rifatta")) for f in e["fallite"]) < TENTATIVI_RIFATTA


async def registra_rifatta(eid: int, voce: dict, esito: dict) -> None:
    """La scheda rifatta a parte: si conserva qui (tesi, etichetta, misure) per leggerla accanto all'originale. La voce non cambia."""
    e = await leggi(eid)
    if not e or esito.get("non_partita"):
        return
    if esito.get("errore") or not esito.get("scheda_id"):
        fallite = list(e["fallite"]) + [{"voce": voce["id"], "titolo": voce["titolo"], "motivo": esito.get("errore") or "?", "costo": esito.get("costo"), "rifatta": True}]
        await db.tutti("UPDATE esperimenti SET fallite = %s::jsonb WHERE id = %s", db.j(fallite), eid)
        return
    p = esito["posizione"]
    m = (await db.uno("SELECT misure FROM schede WHERE id = %s", esito["scheda_id"]))["misure"]
    await db.tutti("UPDATE esperimenti SET rifatta = %s::jsonb WHERE id = %s", db.j(
        {"voce": voce["id"], "titolo": voce["titolo"], "scheda_id": esito["scheda_id"], "tesi": p["tesi"], "riassunto": p.get("riassunto", ""),
         "solidita": p["solidita"], "motivo_solidita": studio.motivo_solidita(p["solidita"], p["prove"]), "misure": m}), eid)


async def fine_notte() -> None:
    """A fine studio notturno: una notte in più per l'esperimento in corso; alla settima senza aver finito si chiude come non concluso."""
    e = await in_corso()
    if not e:
        return
    notti = e["notti"] + 1
    await db.tutti("UPDATE esperimenti SET notti = %s WHERE id = %s", notti, e["id"])
    if notti >= NOTTI_MAX:
        await _chiudi_senza_confronto(e, "non_concluso", f"dopo {NOTTI_MAX} notti le schede fatte sono {len(e['schede'])} su {e['schede_previste']}")


async def _chiudi_senza_confronto(e: dict, stato: str, motivo: str) -> None:
    await db.tutti("UPDATE esperimenti SET stato = %s, chiuso = now(), esito = %s::jsonb WHERE id = %s", stato, db.j({"verdetto": motivo}), e["id"])
    await db.diario(f"Taratura {e['id']} ({riga(e)}) chiusa come «{stato_detto(stato)}»: {motivo}. I valori dello studio sono quelli normali. "
                    "Nessuna conclusione: le schede previste non sono state completate.", "esperimento")


async def ferma() -> str:
    """/esperimento ferma: jk interrompe subito. Dalla prossima scheda lo studio è di nuovo normale."""
    e = await attivo()
    if not e:
        return "Non c'è nessuna taratura da fermare."
    if e["stato"] == "da_chiudere":
        return f"La taratura {e['id']} ha già finito le sue schede e i valori sono tornati normali: stasera scrivo il confronto."
    if e["stato"] == "in_attesa":
        await db.tutti("UPDATE esperimenti SET stato = 'rifiutato', chiuso = now() WHERE id = %s", e["id"])
        await db.tutti("UPDATE proposte SET stato = 'rifiutata' WHERE id = %s AND stato = 'in_attesa'", e["proposta_id"])
        await db.diario(f"jk ha rifiutato la taratura {e['id']} ({riga(e)}) con /taratura ferma.", "decisione")
        return f"La taratura {e['id']} era ancora in attesa: l'ho annullata."
    await _chiudi_senza_confronto(e, "fermato", f"jk lo ha fermato dopo {len(e['schede'])} schede su {e['schede_previste']}")
    return f"Taratura {e['id']} fermata. Dalla prossima scheda studio di nuovo con i valori normali."


# ---------------------------------------------------------------- confronto e chiusura
async def confronto(e: dict) -> dict:
    """Misura per misura: la media delle schede dell'esperimento, quella delle ultime schede normali in pari numero e l'intervallo
    (minimo, massimo, media) delle ultime 10 normali. "fuori" dice se la media dell'esperimento esce da quell'intervallo."""
    normali = [r["misure"] for r in await schede_normali(e["avviato"])]
    fatte = [s["misure"] for s in e["schede"]]
    previste = {x["misura"]: x for x in e["previsione"]}
    misure = {}
    for k in MISURE:
        xs = [v for v in (valore(m, k) for m in fatte) if v is not None]
        tutte = [v for v in (valore(m, k) for m in normali) if v is not None]
        pari = [v for v in (valore(m, k) for m in normali[:len(fatte)]) if v is not None]
        r = {"esperimento": _media(xs), "pari": _media(pari), "normali": len(tutte), "minimo": min(tutte) if tutte else None,
             "massimo": max(tutte) if tutte else None, "media": _media(tutte), "fuori": None, "prevista": previste.get(k), "azzeccata": None}
        if xs and len(tutte) >= MIN_NORMALI:
            r["fuori"] = not r["minimo"] <= r["esperimento"] <= r["massimo"]
        if xs and pari:
            diff, tolleranza = r["esperimento"] - r["pari"], 0.05 * max(abs(r["pari"]), 1)
            r["osservata"] = "uguale" if abs(diff) <= tolleranza else "sale" if diff > 0 else "scende"
            if r["prevista"]:
                r["azzeccata"] = r["prevista"]["direzione"] == r["osservata"]
        misure[k] = r
    prima = await tasso_fallite(al=e["avviato"])
    c = {"schede": len(fatte), "misure": misure, "fuori": [k for k, r in misure.items() if r["fuori"]],
         "fallite": {"esperimento": sum(not f.get("rifatta") for f in e["fallite"]), "normali": prima,
                     "costo": round(sum(f.get("costo") or 0 for f in e["fallite"]), 3)}}
    if e.get("rifatta"):
        orig = await db.uno("SELECT v.posizione, s.misure FROM voci v LEFT JOIN schede s ON s.id = v.scheda_id WHERE v.id = %s", e["rifatta"]["voce"])
        c["rifatta"] = {"originale": (orig or {}).get("misure"), "rifatta": e["rifatta"]["misure"]}
    return c


def testo_confronto(c: dict) -> str:
    righe = []
    for k, r in c["misure"].items():
        if r["esperimento"] is None:
            continue
        t = f"· {MISURE[k]}: {_n(r['esperimento'])} con la taratura, {_n(r['pari'])} nelle ultime {c['schede']} normali"
        if r["fuori"] is None:
            t += "; variazione normale non disponibile (troppo poche schede normali misurate)"
        else:
            t += (f"; nelle ultime {r['normali']} normali da {_n(r['minimo'])} a {_n(r['massimo'])} (media {_n(r['media'])}): "
                  + ("FUORI dalla variazione normale" if r["fuori"] else "dentro la variazione normale"))
        if r["prevista"]:
            t += (f". Previsto: {r['prevista']['direzione']}, a {_n(r['prevista']['valore'])}"
                  + ("" if r["azzeccata"] is None else ": direzione giusta" if r["azzeccata"] else f": direzione sbagliata ({r.get('osservata')})"))
        righe.append(t)
    f = c["fallite"]
    righe.append(f"· schede non riuscite: {f['esperimento']} su {f['esperimento'] + c['schede']} con la taratura (costo {_usd(f['costo'])}); "
                 f"di norma {f['normali']['fallite']} su {f['normali']['fallite'] + f['normali']['riuscite']}")
    if c.get("rifatta"):
        o, n = c["rifatta"]["originale"] or {}, c["rifatta"]["rifatta"] or {}
        righe.append("· stessa voce rifatta (originale → rifatta): " + "; ".join(
            f"{MISURE[k]} {_n(valore(o, k))} → {_n(valore(n, k))}" for k in MISURE if valore(n, k) is not None))
    return "\n".join(righe)


async def chiudi(e: dict, giudizio: dict | None = None) -> str:
    """Chiusura alla prima riflessione dopo l'ultima scheda. Il confronto lo calcola il codice. Il giudizio del modello («regge la
    spiegazione N») vale solo per le misure che escono dalla variazione normale: se nessuna esce, l'esito è «nessun indizio» comunque."""
    c = await confronto(e)
    g, spiegazioni = giudizio or {}, e["spiegazioni"]
    a_sostegno = [k for k in g.get("misure") or [] if k in c["fuori"]]
    n = int(g.get("spiegazione") or 0)
    if not c["fuori"]:
        verdetto = f"{NESSUN_INDIZIO}. Nessuna misura esce dall'intervallo delle ultime schede normali, quindi nessuna spiegazione regge più delle altre."
    elif 1 <= n <= len(spiegazioni) and a_sostegno:
        verdetto = (f"regge la spiegazione {n} («{spiegazioni[n - 1]}»), come indizio e solo per: {', '.join(MISURE[k] for k in a_sostegno)}. "
                    + (g.get("commento") or "").strip())
    else:
        verdetto = (f"i dati non bastano per dire quale spiegazione regge. Escono dalla variazione normale: {', '.join(MISURE[k] for k in c['fuori'])}. "
                    + (g.get("commento") or "").strip())
    verdetto = verdetto.strip()
    await db.tutti("UPDATE esperimenti SET stato = 'chiuso', chiuso = now(), esito = %s::jsonb WHERE id = %s",
                   db.j({"confronto": c, "verdetto": verdetto, "spiegazione": n if a_sostegno else 0, "misure_a_sostegno": a_sostegno}), e["id"])
    await db.diario(f"Taratura {e['id']} chiusa ({riga(e)}). Risultato e previsione, misura per misura:\n{testo_confronto(c)}\n"
                    f"Esito: {verdetto}\nLimite: {LIMITE_CONFRONTO}", "esperimento")
    return f"Taratura {e['id']} chiusa ({riga(e)}): {verdetto} {LIMITE_CONFRONTO} Il confronto completo è in /taratura."


# ---------------------------------------------------------------- rendere stabile un cambio (proposta separata)
async def proponi_stabile(motivo: str, origine: str = "riflessione serale") -> tuple[bool, str]:
    """Solo dopo la chiusura di un esperimento concluso, una volta sola: propone a jk di tenere il valore provato. Il valore si salva
    nel database (verifica: versione attiva; soglia e fonti: stato `parametri_studio`), mai nel file .env."""
    e = await ultimo()
    if not e or e["stato"] != "chiuso":
        return await _rifiuta("si può proporre di rendere stabile un cambio solo dopo una taratura chiusa con il suo confronto")
    if e["esito"].get("proposta_stabile"):
        return await _rifiuta(f"per la taratura {e['id']} la proposta di rendere stabile il cambio è già stata fatta")
    var, nuovo = e["variabile"], float(e["valore_nuovo"])
    testo = f"rendere stabile {VARIABILI[var]['nome']}: da {come_si_dice(var, e['valore_prima'])} a {come_si_dice(var, nuovo)}"
    dati = {"testo": testo, "esperimento": e["id"], "variabile": var, "valore": nuovo, "motivo": motivo.strip(), "origine": origine}
    pr = await db.uno("INSERT INTO proposte (tipo, dati) VALUES ('parametro', %s::jsonb) RETURNING id", db.j(dati))
    await db.tutti("UPDATE esperimenti SET esito = esito || %s::jsonb WHERE id = %s", db.j({"proposta_stabile": pr["id"]}), e["id"])
    await notifica.invia(f"Propongo di {testo}, per tutte le schede, dopo la taratura {e['id']}.\nEsito della taratura: {e['esito'].get('verdetto', '')}\n"
                         f"Motivo: {motivo.strip()[:300]}\nPer tornare indietro: "
                         + ("/ripristina verifica" if var == "verifica" else "/taratura ripristina") + f".\n(proposta {pr['id']} · {origine})",
                         [[("Approva", f"prop|{pr['id']}|si"), ("Rifiuta", f"prop|{pr['id']}|no")]])
    await db.diario(f"Proposta {pr['id']}: {testo} (taratura {e['id']}).", "proposta")
    return True, testo


async def applica_stabile(dati: dict) -> str:
    """jk ha approvato: il valore provato diventa quello normale. I limiti si ricontrollano anche qui."""
    var, nuovo = dati.get("variabile"), float(dati.get("valore") or 0)
    if var not in VARIABILI or not VARIABILI[var]["minimo"] <= nuovo <= VARIABILI[var]["massimo"]:
        return "Valore fuori dai limiti scritti nel codice: non applicato."
    if var == "verifica":
        severa = await prompts.versione_di("verifica", prompts.MOTIVO_VERIFICA_SEVERA)
        if not severa:
            return "La variante severa della verifica non è salvata: non applicato."
        await prompts.attiva("verifica", severa)
        return "Approvata: da ora la verifica severa vale per tutte le schede. /ripristina verifica per tornare a quella di prima."
    salvati = await db.leggi_stato("parametri_studio", {}) or {}
    await db.scrivi_stato("parametri_studio", {**salvati, var: int(nuovo) if var == "fonti" else nuovo})
    return f"Approvata: da ora {VARIABILI[var]['nome']} vale {come_si_dice(var, nuovo)} per tutte le schede. /taratura ripristina per tornare ai valori del codice."


async def ripristina() -> str:
    """/esperimento ripristina: soglia e numero di fonti tornano ai valori scritti nel codice."""
    if not await db.leggi_stato("parametri_studio", {}):
        return "Soglia e numero di fonti sono già quelli scritti nel codice."
    await db.scrivi_stato("parametri_studio", {})
    await db.diario("jk ha riportato soglia di pertinenza e numero di fonti ai valori scritti nel codice.", "decisione")
    return (f"Fatto: soglia {come_si_dice('soglia', fonti.FATTORE_SOGLIA)} e {fonti.MAX_FONTI} fonti per scheda, come nel codice. "
            "La verifica si riporta indietro con /ripristina verifica.")


# ---------------------------------------------------------------- testi: riflessione, /esperimento, resoconto del mattino
def _riga_misure(m: dict) -> str:
    return (f"fonti {_n(m.get('fonti_trovate'))} trovate, {_n(m.get('fonti_in_tema'))} in tema, {_n(m.get('fonti_scelte'))} scelte; affermazioni "
            f"{_n(m.get('sostenute'))} sostenute, {_n(m.get('riformulate'))} riformulate, {_n(m.get('scartate'))} scartate"
            + (f", {m['senza_citazione']} senza citazione trovata" if m.get("senza_citazione") else "")
            + f"; {_n(m.get('fonti_indipendenti'))} fonti indipendenti, peso {_n(m.get('peso'))}, convergenza {'sì' if m.get('convergenza') else 'no'}, "
            f"{m.get('etichetta') or '?'}; costo {_n(m.get('costo'))} $")


async def contesto_riflessione() -> str:
    """Ciò che la riflessione serale deve sapere per proporre o chiudere un esperimento: quello in corso o l'ultimo chiuso, le
    variabili con valori e limiti, le misure delle ultime schede."""
    parti = ["# Tarature del tuo processo di studio (prove su una sola variabile; fino al 26/11/2026 le chiamavi «esperimenti»)"]
    e, chiudere = await ultimo(), await da_chiudere()
    if chiudere:
        c = await confronto(chiudere)
        parti.append(f"DA CHIUDERE STASERA: taratura {chiudere['id']} ({riga(chiudere)}). Il confronto l'ha calcolato il codice:\n{testo_confronto(c)}\n"
                     "Spiegazioni rivali scritte prima:\n" + "\n".join(f"{i}. {s}" for i, s in enumerate(chiudere["spiegazioni"], 1))
                     + "\nMisure fuori dalla variazione normale: " + (", ".join(c["fuori"]) or "nessuna")
                     + ". Compila \"chiusura\": puoi dire che una spiegazione regge solo indicando misure di questo elenco; se è vuoto, i dati non dicono nulla.")
    elif e:
        fatto = f"{len(e['schede'])} schede su {e['schede_previste']}, {len(e['fallite'])} non riuscite, notte {e['notti']} di {NOTTI_MAX}"
        parti.append(f"Ultima taratura: {e['id']} ({riga(e)}), stato «{stato_detto(e['stato'])}», {fatto}."
                     + (f" Esito: {e['esito']['verdetto']}" if e["esito"].get("verdetto") else ""))
    else:
        parti.append("Nessuna taratura finora.")
    blocco = await motivo_per_non_proporre()
    parti.append("Stasera NON puoi proporre una taratura: " + blocco + "." if blocco else
                 f"Stasera puoi proporre una taratura (al massimo una), su {MIN_SCHEDE}-{MAX_SCHEDE} schede della crescita autonoma.")
    righe = []
    for k, v in VARIABILI.items():
        ora = await valore_attuale(k)
        righe.append(f"- \"{k}\": {v['nome']}. Adesso {come_si_dice(k, ora)}; massimo {come_si_dice(k, v['massimo'])}"
                     + (" (già al massimo)" if ora >= v["massimo"] else "") + ". Solo verso il più severo.")
    parti.append("Variabili che puoi cambiare (elenco chiuso):\n" + "\n".join(righe))
    normali = await schede_normali()
    parti.append("Misure delle ultime schede studiate in modo normale (dalla più recente):\n"
                 + ("\n".join(f"- {r['titolo'] or 'scheda ' + str(r['id'])}: {_riga_misure(r['misure'])}" for r in normali) or "nessuna"))
    parti.append("Nomi delle misure per le previsioni: " + ", ".join(f"{k} ({v})" for k, v in MISURE.items()) + ".")
    return "\n".join(parti)


async def testo_comando() -> str:
    """/esperimento: c'è un esperimento, a che punto è, e la scheda rifatta accanto all'originale."""
    e = await ultimo()
    if not e:
        return "Nessuna taratura finora. Ne propongo una, se ne vedo il motivo, nella riflessione della sera: parte solo se la approvi."
    stati = {"in_attesa": "in attesa della tua decisione", "in_corso": "in corso", "da_chiudere": "schede finite, confronto alla prossima riflessione",
             "chiuso": "chiusa", "non_concluso": "non conclusa", "fermato": "fermata da te"}
    righe = [f"Taratura {e['id']}: {stati.get(e['stato'], e['stato'])}.", riga(e) + ".",
             f"Schede fatte: {len(e['schede'])} su {e['schede_previste']}" + (f" · notte {e['notti']} di {NOTTI_MAX}" if e["stato"] == "in_corso" else "")
             + f" · spesa in più stimata: {testo_stima(e['stima'])}."]
    for s in e["schede"]:
        righe.append(f"· [{s['voce']}] {s['titolo']}: {_riga_misure(s['misure'])}")
    for f in e["fallite"]:
        righe.append(f"· [{f['voce']}] {f['titolo']}: non riuscita" + (" (scheda rifatta)" if f.get("rifatta") else "") + f", non conta. Motivo: {f['motivo']} Costo {_n(f.get('costo'))} $.")
    if e["stato"] in ("in_attesa", "in_corso"):
        righe.append("Previsione: " + "; ".join(f"{MISURE[x['misura']]} {x['direzione']} a {_n(x['valore'])}" for x in e["previsione"]) + ".")
    if e.get("rifai_voce"):
        if e.get("rifatta"):
            r = e["rifatta"]
            v = await db.uno("SELECT v.posizione, s.misure FROM voci v LEFT JOIN schede s ON s.id = v.scheda_id WHERE v.id = %s", r["voce"])
            p = (v or {}).get("posizione") or {}
            righe.append(f"\nVoce rifatta a parte: «{r['titolo']}» [{r['voce']}]. La scheda nella base non è cambiata.\n"
                         f"ORIGINALE ({studio.motivo_solidita(p.get('solidita'), p.get('prove'))}): {p.get('tesi', '—')}\n  {_riga_misure((v or {}).get('misure') or {})}\n"
                         f"RIFATTA ({r['motivo_solidita']}): {r['tesi']}\n  {_riga_misure(r['misure'])}")
        else:
            righe.append(f"Voce da rifare a parte: [{e['rifai_voce']}], non ancora fatta.")
    if e["esito"].get("confronto"):
        righe.append("\nConfronto:\n" + testo_confronto(e["esito"]["confronto"]))
    if e["esito"].get("verdetto"):
        righe.append(f"Esito: {e['esito']['verdetto']}" + (f"\n{LIMITE_CONFRONTO}" if e["stato"] == "chiuso" else ""))
    if e["stato"] in ("in_attesa", "in_corso"):
        righe.append("/taratura ferma per interromperla subito.")
    return "\n".join(righe)


async def riga_mattino() -> str:
    """Una riga per il resoconto del mattino, solo se c'è un esperimento in corso o appena chiuso (ultime 24 ore)."""
    e = await ultimo()
    if not e:
        return ""
    if e["stato"] == "in_corso":
        return (f"Taratura {e['id']} in corso ({riga(e)}): {len(e['schede'])} schede fatte su {e['schede_previste']}"
                + (f", {len(e['fallite'])} non riuscite" if e["fallite"] else "") + ". /taratura per i dettagli.")
    if e["stato"] == "da_chiudere":
        return f"Taratura {e['id']} ({riga(e)}): schede finite, i valori sono tornati normali. Stasera scrivo il confronto con la previsione."
    if e["stato"] in ("chiuso", "non_concluso", "fermato") and e["chiuso"] and e["chiuso"] >= dt.datetime.now(config.TZ) - dt.timedelta(hours=24):
        return f"Taratura {e['id']} {stato_detto(e['stato'])}: {e['esito'].get('verdetto', '')} /taratura per i dettagli."
    return ""
