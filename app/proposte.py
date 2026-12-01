"""Proposte di cambiamento (lezioni del manuale, nuove versioni delle istruzioni, esperimenti sul processo di studio e valori da
rendere stabili dopo un esperimento): nulla cambia senza jk."""
import db
import esperimenti
import notifica
import prompts


async def proponi_lezione(azione: str, testo: str, id_lezione: int | None, motivo: str, origine: str) -> str:
    in_attesa = await db.uno("SELECT COUNT(*) AS n FROM proposte WHERE stato = 'in_attesa' AND tipo = 'lezione'")
    if in_attesa["n"] >= 6:
        return "Ci sono già 6 proposte di lezione in attesa: aspetta che jk le valuti."
    vecchia = None
    if azione in ("modifica", "rimuovi"):
        vecchia = await db.uno("SELECT id, testo FROM lezioni WHERE id = %s AND attiva", id_lezione)
        if not vecchia:
            return f"La lezione {id_lezione} non esiste o non è attiva: controlla il numero nel manuale."
    if azione in ("aggiungi", "modifica") and not testo.strip():
        return "Serve il testo della lezione."
    if len(testo) > 400:
        return "Lezione troppo lunga: massimo 400 caratteri, rendila più essenziale."
    dati = {"azione": azione, "testo": testo.strip(), "id_lezione": id_lezione, "vecchio": vecchia["testo"] if vecchia else "",
            "motivo": motivo.strip(), "origine": origine}
    r = await db.uno("INSERT INTO proposte (tipo, dati) VALUES ('lezione', %s::jsonb) RETURNING id", db.j(dati))
    verbo = {"aggiungi": "aggiungere", "modifica": "modificare", "rimuovi": "eliminare"}[azione]
    corpo = {"aggiungi": f"NUOVA:\n{testo}", "rimuovi": f"DA ELIMINARE:\n{dati['vecchio']}",
             "modifica": f"PRIMA:\n{dati['vecchio']}\n\nDOPO:\n{testo}"}[azione]
    await notifica.invia(f"Unia propone di {verbo} una lezione del manuale.\n\n{corpo}\n\nMotivo: {motivo}\n(proposta {r['id']} · {origine})",
                         [[("Approva", f"prop|{r['id']}|si"), ("Rifiuta", f"prop|{r['id']}|no")]])
    await db.diario(f"Proposta lezione {r['id']} ({azione}): {testo or dati['vecchio']}", "proposta")
    return "Proposta inviata a jk: il manuale cambierà solo se la approva."


async def proponi_prompt(nome: str, testo: str, motivo: str, metriche: dict, riepilogo: str) -> None:
    v = await prompts.nuova_versione(nome, testo, motivo, metriche)
    dati = {"nome": nome, "versione": v, "motivo": motivo, "metriche": metriche}
    r = await db.uno("INSERT INTO proposte (tipo, dati) VALUES ('prompt', %s::jsonb) RETURNING id", db.j(dati))
    await notifica.invia(f"Nuova versione {v} delle istruzioni «{nome}».\n\n{riepilogo}\n\nMotivo: {motivo}\n"
                         f"(proposta {r['id']} · /prompt {nome} per leggerla)",
                         [[("Adotta", f"prop|{r['id']}|si"), ("Rifiuta", f"prop|{r['id']}|no")]])


async def decidi(pid: int, approvata: bool) -> str:
    p = await db.uno("SELECT id, tipo, dati, stato FROM proposte WHERE id = %s", pid)
    if not p or p["stato"] != "in_attesa":
        return "Proposta già gestita."
    d = p["dati"]
    if not approvata:
        await db.tutti("UPDATE proposte SET stato = 'rifiutata' WHERE id = %s", pid)
        await db.diario(f"jk ha rifiutato la proposta {pid} ({db.tipo_detto(p['tipo'])}): {d.get('testo') or d.get('nome')}", "decisione")
        if p["tipo"] == "esperimento":
            return await esperimenti.decisa(d, False)
        return "Rifiutata. Se vuoi, scrivi a Unia il perché: è materiale per imparare."
    esito = "Approvata e applicata."
    if p["tipo"] == "lezione":
        if d["azione"] == "aggiungi":
            await db.tutti("INSERT INTO lezioni (testo, motivo) VALUES (%s, %s)", d["testo"], d["motivo"])
        elif d["azione"] == "modifica":
            await db.tutti("UPDATE lezioni SET attiva = FALSE WHERE id = %s", d["id_lezione"])
            await db.tutti("INSERT INTO lezioni (testo, motivo) VALUES (%s, %s)", d["testo"], d["motivo"])
        else:
            await db.tutti("UPDATE lezioni SET attiva = FALSE WHERE id = %s", d["id_lezione"])
    elif p["tipo"] == "esperimento":   # parte stanotte, sulle schede della crescita autonoma
        esito = await esperimenti.decisa(d, True)
    elif p["tipo"] == "parametro":     # il valore provato in un esperimento chiuso diventa quello normale (nel database, non nel .env)
        esito = await esperimenti.applica_stabile(d)
    elif p["tipo"] == "lente":  # proposta del sistema precedente: le lenti non esistono più
        await db.tutti("UPDATE proposte SET stato = 'rifiutata' WHERE id = %s", pid)
        return "Questa proposta riguardava le lenti del vecchio sistema, che non esistono più: archiviata."
    else:
        await prompts.attiva(d["nome"], d["versione"])
    await db.tutti("UPDATE proposte SET stato = 'approvata' WHERE id = %s", pid)
    await db.diario(f"jk ha approvato la proposta {pid} ({db.tipo_detto(p['tipo'])}): {d.get('testo') or d.get('nome')}", "decisione")
    return esito
