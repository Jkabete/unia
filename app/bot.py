"""Unia: avvio, Telegram e appuntamenti automatici (studio notturno delle voci in coda, resoconto del mattino, riflessione serale)."""
import asyncio
import datetime as dt
import logging
import re
from logging.handlers import TimedRotatingFileHandler
from pathlib import Path

from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from langgraph.store.postgres.aio import AsyncPostgresStore
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, InputMediaDocument, InputMediaPhoto, LinkPreviewOptions, Update
from telegram.constants import ChatAction
from telegram.error import Conflict, NetworkError
from telegram.ext import Application, ApplicationHandlerStop, CallbackQueryHandler, CommandHandler, ContextTypes, MessageHandler, TypeHandler, filters

import caroselli
import config
import conversazione
import db
import esperimenti
import memoria
import modelli
import notifica
import prompts
import proposte
import registro
import riflessione
import sicurezza
import studio

FORMATO_LOG = "%(asctime)s %(levelname)s %(name)s %(message)s"
TOKEN_TELEGRAM = re.compile(r"bot\d+:[A-Za-z0-9_-]+")


class FormatoOscurato(logging.Formatter):
    """Il token Telegram compare negli indirizzi delle richieste (…/bot<token>/getUpdates) e nei messaggi d'errore: si oscura
    in ogni riga, sia nel file sia in docker logs, come già faceva pubblica.sh prima di pubblicare."""
    def format(self, record: logging.LogRecord) -> str:
        return TOKEN_TELEGRAM.sub("bot***", super().format(record))


logging.basicConfig(level=logging.INFO, format=FORMATO_LOG)
for _h in logging.getLogger().handlers:
    _h.setFormatter(FormatoOscurato(FORMATO_LOG))
logging.getLogger("httpx").setLevel(logging.WARNING)
log = logging.getLogger("unia")


def prepara_log(cartella: Path | None = None) -> Path:
    """Log anche su file, nel volume dei dati (/opt/unia/dati/log sul server): docker logs si azzera a ogni riavvio del contenitore,
    il file no. Un file al giorno (unia.log, poi unia.log.AAAA-MM-GG a mezzanotte), tenuti 14 giorni. pubblica.sh legge da qui."""
    cartella = cartella or config.DATA_DIR / "log"
    cartella.mkdir(parents=True, exist_ok=True)
    gestore = TimedRotatingFileHandler(cartella / "unia.log", when="midnight", backupCount=14, encoding="utf-8")
    gestore.setFormatter(FormatoOscurato(FORMATO_LOG))
    logging.getLogger().addHandler(gestore)
    return cartella / "unia.log"
APP: Application | None = None
LOCK_CHAT = asyncio.Lock()
LOCK_STUDIO = asyncio.Lock()   # uno studio alla volta: di notte o su richiesta, mai insieme


# ---------------------------------------------------------------- invio messaggi
async def invia(testo: str, bottoni: list[list[tuple[str, str]]] | None = None) -> int | None:
    if not config.CHAT_ID:
        return None
    testo = testo.strip() or "…"
    pezzi = spezza(testo)
    ultimo = None
    for n, pezzo in enumerate(pezzi):
        tastiera = None
        if bottoni and n == len(pezzi) - 1:
            tastiera = InlineKeyboardMarkup([[InlineKeyboardButton(t, callback_data=d) for t, d in riga] for riga in bottoni])
        msg = await APP.bot.send_message(config.CHAT_ID, pezzo, reply_markup=tastiera, link_preview_options=LinkPreviewOptions(is_disabled=True))
        ultimo = msg.message_id
    return ultimo


def spezza(testo: str, limite: int = 3900) -> list[str]:
    """Divide un testo lungo in più messaggi senza tagliare a metà una riga (Telegram accetta al massimo 4096 caratteri)."""
    pezzi, corrente = [], ""
    for riga in testo.split("\n"):
        while len(riga) > limite:  # una riga sola più lunga del limite: si taglia sull'ultimo spazio
            taglio = riga.rfind(" ", 0, limite)
            taglio = taglio if taglio > 0 else limite
            if corrente:
                pezzi.append(corrente)
                corrente = ""
            pezzi.append(riga[:taglio])
            riga = riga[taglio:].lstrip()
        if corrente and len(corrente) + 1 + len(riga) > limite:
            pezzi.append(corrente)
            corrente = riga
        else:
            corrente = f"{corrente}\n{riga}" if corrente else riga
    if corrente.strip():
        pezzi.append(corrente)
    return [p for p in pezzi if p.strip()] or ["…"]


async def album(percorsi: list[str], documenti: bool = False) -> None:
    """Immagini in gruppi da 10: come foto (anteprima) o come documenti (qualità piena)."""
    for i in range(0, len(percorsi), 10):
        gruppo = []
        for p in percorsi[i:i + 10]:
            with open(p, "rb") as f:
                dati = f.read()
            nome = p.rsplit("/", 1)[-1]
            gruppo.append(InputMediaDocument(dati, filename=nome) if documenti else InputMediaPhoto(dati, filename=nome))
        await APP.bot.send_media_group(config.CHAT_ID, gruppo, read_timeout=120, write_timeout=120)


async def con_indicatore(coro):
    """Mostra "sta scrivendo…" finché il lavoro non finisce."""
    fatto = asyncio.Event()

    async def anima():
        while not fatto.is_set():
            try:
                await APP.bot.send_chat_action(config.CHAT_ID, ChatAction.TYPING)
            except Exception:
                pass
            try:
                await asyncio.wait_for(fatto.wait(), 4)
            except asyncio.TimeoutError:
                pass

    t = asyncio.create_task(anima())
    try:
        return await coro
    finally:
        fatto.set()
        await t


def solo_jk(update: Update) -> bool:
    return bool(update.effective_chat) and update.effective_chat.id == config.CHAT_ID


async def guardia(update: Update, _: ContextTypes.DEFAULT_TYPE) -> None:
    """Controllo unico davanti a tutti gli altri gestori (30/11/2026): un aggiornamento che non viene dalla chat di jk si ferma qui,
    senza risposta. Nel log resta una riga fissa, senza il testo ricevuto: la legge la Sentinella (sicurezza/regole.py), e il testo
    di un estraneo non deve finire né nel log né, da lì, nel contesto di un modello. I controlli solo_jk dei singoli gestori restano.
    Senza TELEGRAM_CHAT_ID non blocca nulla: serve a /start nelle installazioni nuove."""
    if not config.CHAT_ID:
        return
    chat = update.effective_chat.id if update.effective_chat else update.effective_user.id if update.effective_user else 0
    if chat == config.CHAT_ID:
        return
    testo = (update.effective_message.text or "") if update.effective_message else ""
    tipo = "pulsante" if update.callback_query else "comando" if testo.startswith("/") else "messaggio"
    log.warning("SICUREZZA estraneo chat=%d tipo=%s", chat, tipo)
    raise ApplicationHandlerStop


def _usd(x: float) -> str:
    return f"{x:.2f}".replace(".", ",") + " $"


# ---------------------------------------------------------------- studio
def fase_di(v: dict, fase: str) -> str:
    """Le voci dell'elenco iniziale pagano sempre come base (il loro limite, fuori tetto finché la base non è completa), chiunque le
    studi; tutte le altre con la fase di chi le studia: "richiesta" per jk, "autonomo" per la crescita autonoma."""
    return "base" if v.get("origine") == "iniziale" else fase


async def studia_in_fila(voci: list[dict], fase: str) -> list[dict]:
    """Studia le voci una dopo l'altra. Una voce parte solo se il residuo di chi paga basta per finirla (preventivo = costo medio reale):
    così nessuna scheda resta a metà. Le voci che non partono restano in coda, segnate come rimandate, e riprendono di notte."""
    esiti = []
    for n, v in enumerate(voci):
        if await modelli.residuo(fase_di(v, fase)) < (await registro.stima_voce())["usd"]:
            await registro.rimanda(voci[n:])
            break
        esiti.append(await studio.studia_voce(v, fase_di(v, fase)))
    return esiti


def _testo_residuo(gruppo: str, c: dict) -> str:
    if gruppo == "base":
        return f"per l'elenco iniziale oggi restano {_usd(max(0.0, c['residuo_base']))} (fuori dal tetto settimanale)"
    return (f"per i lavori restano {_usd(max(0.0, c['resta_resto_settimana']))} nel tetto della settimana "
            f"e {_usd(max(0.0, c['resta_giorno']))} nel limite di oggi")


async def preventivo(fasi: list[str]) -> tuple[bool, str, int]:
    """Preventivo di una scheda per ogni fase, confrontato con il residuo di chi paga (settimana e giorno per i lavori, limite del
    giorno per l'elenco iniziale). Restituisce (basta, testo per jk, quante schede il residuo coprirebbe)."""
    stima, c = await registro.stima_voce(), await modelli.conti()
    gruppi: dict[str, int] = {}
    for f in fasi:
        g = modelli.gruppo(f, c["base_completa"])
        gruppi[g] = gruppi.get(g, 0) + 1
    basta, possibili, parti = True, 0, []
    for g, n in gruppi.items():
        resta = max(0.0, c["residuo_" + g])
        basta = basta and resta >= n * stima["usd"]
        possibili += min(n, int(resta // stima["usd"])) if stima["usd"] > 0 else n
        parti.append(_testo_residuo(g, c))
    return basta, f"costo stimato circa {_usd(len(fasi) * stima['usd'])} ({stima['testo']}); " + "; ".join(parti), possibili


async def controlla_base_completa() -> bool:
    """Quando nell'elenco iniziale non resta nessuna voce in coda, la base è completa: si segna il giorno (da lì le fasi "base."
    contano nel tetto settimanale), lo studio notturno dell'elenco si ferma e jk riceve un messaggio, una volta sola."""
    if await modelli.base_completa():
        return False
    b = await registro.stato_base()
    if not b["iniziali"] or b["iniziali_in_coda"]:
        return False
    oggi = dt.datetime.now(config.TZ).date()
    await db.scrivi_stato("base_completa", oggi.isoformat())
    non_riuscite = b["iniziali"] - b["iniziali_fatte"]
    await db.diario(f"Base completa: {b['iniziali_fatte']} voci su {b['iniziali']} dell'elenco iniziale studiate. "
                    "Da domani la spesa della base conta nel tetto settimanale.", "decisione")
    await invia(f"La base è completa: ho studiato {b['iniziali_fatte']} voci su {b['iniziali']} dell'elenco iniziale"
                + (f" ({non_riuscite} non riuscite: le trovi con /base e si riprovano con /rifai)" if non_riuscite else "") + ".\n"
                f"Lo studio notturno dell'elenco si ferma qui. Da domani tutto rientra nel tetto unico di {_usd(config.TETTO_SETTIMANALE_USD)} ogni 7 giorni.")
    return True


def resoconto_studio(voci: list[dict], esiti: list[dict]) -> str:
    """Messaggio di fine /studia: «Fatto» solo se tutto è riuscito; altrimenti cosa è stato fatto, cosa no e come riprende."""
    righe, interrotto = [], len(esiti) < len(voci) or any(e.get("errore") for e in esiti)
    for e in esiti:
        v = e["voce"]
        if e.get("errore"):
            passi = studio.passi_completati(e)
            righe.append(f"· [{v['id']}] {v['titolo']}: non riuscita al passo «{studio.PASSI[min(passi, len(studio.PASSI) - 1)][0]}» "
                         f"({passi} passi su {len(studio.PASSI)}), nessuna scheda salvata. Motivo: {e['errore']}. /rifai {v['id']} per riprovare.")
        else:
            p = e["posizione"]
            righe.append(f"· [{v['id']}] {v['titolo']} ({p['solidita']}), scheda {e['scheda_id']} salvata: {p.get('riassunto') or p['tesi']}")
    for v in voci[len(esiti):]:
        righe.append(f"· [{v['id']}] {v['titolo']}: non partita, 0 passi su {len(studio.PASSI)}, nessuna scheda salvata. "
                     f"Resta in coda e riprende stanotte alle {config.ORA_STUDIO}.")
    riuscite = [e for e in esiti if not e.get("errore")]
    if not interrotto:
        testa = "Fatto."
    else:
        testa = (f"Interrotta: {len(riuscite)} sched{'a salvata' if len(riuscite) == 1 else 'e salvate'} su {len(voci)}." if len(voci) > 1
                 else "Interrotta: nessuna scheda salvata." if not riuscite else "Fatto.")
        if len(esiti) < len(voci):
            testa += " Le voci che il tetto di spesa non copriva non sono partite."
    ids = [e["voce"]["id"] for e in riuscite]
    coda = (f"\n\n/voce {ids[0]} per leggere la scheda" + "".join(f", /voce {i}" for i in ids[1:]) + ".") if ids else ""
    return testa + "\n" + "\n".join(righe) + coda


async def lavoro_notte(_: ContextTypes.DEFAULT_TYPE | None = None) -> None:
    """Lo studio notturno: le voci chieste da jk, l'elenco iniziale (finché non è completo), poi la crescita autonoma (verifiche
    delle tesi, voci da temi e collegamenti) entro la quota della notte e il tetto settimanale."""
    async with LOCK_STUDIO:
        try:
            # Le voci chieste da jk (anche quelle rimandate di giorno per il tetto) partono sempre, anche con la base in pausa:
            # la pausa ferma l'elenco iniziale, non le sue richieste. Pagano con i lavori e non tolgono posti all'elenco.
            await studia_in_fila(await registro.prossime(["jk"], config.VOCI_PER_NOTTE), "richiesta")
            if not await db.leggi_stato("base_in_pausa") and not await modelli.base_completa():
                await studia_in_fila(await registro.prossime(["iniziale"], config.VOCI_PER_NOTTE), "base")
                await controlla_base_completa()
            # Taratura in corso con una voce da rifare a parte: si paga con i lavori come /rifai (settimana e limite del giorno),
            # prima di misurare la quota della crescita autonoma, che così non la conta. La scheda nella base non cambia.
            esp = await esperimenti.in_corso()
            if esp and esperimenti.rifatta_da_fare(esp):
                v = await db.uno("SELECT * FROM voci WHERE id = %s", esp["rifai_voce"])
                if v and await modelli.residuo("richiesta") >= (await registro.stima_voce())["usd"] + float(esp["stima"].get("per_scheda") or 0):
                    await esperimenti.registra_rifatta(esp["id"], v, await studio.studia_voce(v, "richiesta", esperimenti.dichiarazione(esp), a_parte=True))
            # Crescita autonoma: al massimo QUOTA_AUTONOMA_NOTTE_USD a notte, perché il tetto si distribuisca sulla settimana.
            # Si misura la spesa della notte dalla differenza dei totali; la prima voce parte comunque, se il tetto lo permette.
            inizio = await db.costo_lavori_totale()
            def resta_quota(spesa: float, stima: float) -> bool:
                return spesa == 0 or spesa + stima <= config.QUOTA_AUTONOMA_NOTTE_USD
            # verifiche: lo sguardo critico sulle affermazioni di jk e sui dubbi nati in chat
            for t in await registro.tesi_aperte(config.TESI_PER_NOTTE):
                if not resta_quota(await db.costo_lavori_totale() - inizio, config.STIMA_TESI_USD) or await modelli.residuo("autonomo") < config.STIMA_TESI_USD:
                    break
                try:
                    testo = await studio.verifica_tesi(t, "autonomo")
                    if testo:
                        await db.scrivi_stato("verifiche_da_riferire", (await db.leggi_stato("verifiche_da_riferire", []) or []) + [testo])
                except Exception as e:
                    log.exception("Verifica della tesi fallita")
                    await db.tutti("UPDATE tesi SET stato = 'senza_prove', esito = %s::jsonb, verificata = now() WHERE id = %s",
                                   db.j({"errore": str(e)}), t["id"])
            # Rete di sicurezza (21/11/2026): se nessuna scheda ha portato argomenti nuovi, la crescita autonoma si fermerebbe. Una
            # chiamata economica ne propone 2 a partire dalla base; la spesa è della fase "autonomo" e sta nella quota della notte.
            if (not await registro.coda_autonoma() and resta_quota(await db.costo_lavori_totale() - inizio, config.STIMA_ARGOMENTI_USD)
                    and await modelli.residuo("autonomo") >= config.STIMA_ARGOMENTI_USD):
                try:
                    await registro.proponi_argomenti_nuovi("autonomo")
                except Exception:
                    log.exception("Proposta di argomenti nuovi fallita")
            while True:
                coda = await registro.prossime(["tema", "collegamento"], 1)
                if not coda:
                    break
                # Solo qui, sulle schede della crescita autonoma, vale la taratura in corso: si rilegge a ogni scheda, così finite
                # le schede previste (o dopo /taratura ferma) la successiva è di nuovo normale. Con la variabile cambiata la
                # scheda può costare di più: se due non stanno nella quota se ne studia una, e la taratura dura una notte in più.
                esp = await esperimenti.in_corso()
                stima = (await registro.stima_voce())["usd"] + (float(esp["stima"].get("per_scheda") or 0) if esp else 0)
                if not resta_quota(await db.costo_lavori_totale() - inizio, stima):
                    break
                c = await modelli.conti()
                if c["residuo_resto"] < stima:
                    # avviso solo se è finito il tetto della settimana; il limite del giorno si riapre domani da solo
                    if c["resta_resto_settimana"] < stima and not await registro.avviso_gia_mandato():
                        attesa = await registro.prossime(["tema", "collegamento"], 5)
                        await invia(f"Avviso di budget. Negli ultimi 7 giorni i lavori hanno speso {_usd(c['resto'])} su {_usd(c['tetto_resto'])}, "
                                    "e ho ancora argomenti in coda: " + ", ".join(f"«{v['titolo']}»" for v in attesa) + ".\n"
                                    "Mi fermo finché la spesa degli ultimi 7 giorni non scende sotto il tetto. Se vuoi che continui, "
                                    "scrivi /budget seguito dai dollari da aggiungere per i prossimi 7 giorni (per esempio /budget 3).")
                    break
                if esp:
                    await esperimenti.registra(esp["id"], coda[0], await studio.studia_voce(coda[0], "autonomo", esperimenti.dichiarazione(esp)))
                else:
                    await studio.studia_voce(coda[0], "autonomo")
        except Exception:
            log.exception("Studio notturno fallito")
        try:
            await esperimenti.fine_notte()   # conta la notte; alla settima senza finire la taratura si chiude come non conclusa
        except Exception:
            log.exception("Conteggio delle notti della taratura fallito")


def e_venerdi() -> bool:
    return dt.datetime.now(config.TZ).weekday() == 4


async def lavoro_buongiorno(_: ContextTypes.DEFAULT_TYPE | None = None) -> None:
    """Un solo messaggio al mattino: cosa è entrato nella base stanotte, quali affermazioni sono state verificate, quanto è costato.
    Il venerdì porta anche la proposta degli argomenti per il post del lunedì, e per questo parte anche dopo una notte vuota."""
    da = dt.datetime.now(config.TZ) - dt.timedelta(hours=12)
    nuove = await db.tutti("SELECT id, titolo, origine, posizione->>'tesi' AS tesi, posizione->>'riassunto' AS riassunto, posizione->>'solidita' AS solidita FROM voci "
                           "WHERE stato = 'studiata' AND aggiornata >= %s AND scheda_id IS NOT NULL AND NOT (posizione ? 'storia') ORDER BY id", da)
    fallite = await db.tutti("SELECT id, titolo, nota FROM voci WHERE stato = 'da_rivedere' AND aggiornata >= %s ORDER BY id", da)
    verifiche = await db.leggi_stato("verifiche_da_riferire", []) or []
    venerdi = e_venerdi()
    # Una sola riga sulla sicurezza del server (frasi fisse da sicurezza.py, mai dal modello). Dopo una notte vuota il messaggio
    # parte lo stesso, breve, solo se ci sono eventi non lievi, la Sentinella è ferma o è domenica con il rapporto del Revisore.
    riga_sicurezza, sicurezza_da_dire = sicurezza.riga_mattino()
    if not nuove and not fallite and not verifiche and not venerdi:
        if sicurezza_da_dire:
            await invia("Buongiorno.\n\n" + riga_sicurezza)
        return
    base = await registro.stato_base()
    parti = ["Buongiorno."]
    if nuove:
        parti.append(f"Stanotte ho scritto {len(nuove)} sched{'a' if len(nuove) == 1 else 'e'} "
                     f"(elenco iniziale: {base['iniziali_fatte']} su {base['iniziali']}).\n"
                     + "\n".join(f"· [{v['id']}] {v['titolo']}" + (f" ({v['solidita']})" if v["solidita"] not in (None, "solida") else "") + f": {v['riassunto'] or (v['tesi'] or '')[:170]}" for v in nuove))
    if fallite:
        parti.append("Non riuscite:\n" + "\n".join(f"· [{v['id']}] {v['titolo']}: {v['nota']}" for v in fallite))
    if verifiche:
        parti.append("Affermazioni messe alla prova:\n\n" + "\n\n".join(verifiche))
    if not await registro.coda_autonoma():
        parti.append("La coda della crescita autonoma è vuota: stanotte cerco due argomenti nuovi partendo dalla base.")
    riga_taratura = await esperimenti.riga_mattino()   # solo se ce n'è una in corso o appena chiusa
    if riga_taratura:
        parti.append(riga_taratura)
    esempio = (nuove or fallite)[0]["id"] if (nuove or fallite) else None
    parti.append(await registro.testo_spesa()
                 + (f"\n/voce {esempio} per leggere la prima scheda (o un altro numero tra quelli qui sopra)." if esempio else ""))
    if riga_sicurezza:
        parti.append(riga_sicurezza)
    # Il venerdì, in coda allo stesso messaggio (non uno in più): 3 argomenti per il post del lunedì, con i pulsanti per scegliere.
    bottoni = None
    if venerdi:
        try:
            testo_post, bottoni = await registro.proponi_post("venerdì")
            parti.append(testo_post)
        except Exception:
            log.exception("Proposta per il post del lunedì fallita")
            parti.append("Per il post di lunedì la proposta non è riuscita per un errore tecnico: /post nuova per riprovare.")
    await invia("\n\n".join(parti), bottoni)
    await db.scrivi_stato("verifiche_da_riferire", [])


async def lavoro_riflessione(_: ContextTypes.DEFAULT_TYPE | None = None, forzata: bool = False) -> None:
    """Riflessione serale. Quella automatica parte solo se oggi c'è stato qualcosa su cui riflettere (chat o schede nuove):
    in una giornata vuota costerebbe senza imparare nulla. /rifletti la forza."""
    if not await modelli.entro_il_tetto("riflessione"):  # conta nei lavori come tutto il resto
        await db.diario("Riflessione serale saltata: tetto di spesa dei lavori raggiunto.", "errore")
        return
    if not forzata:
        oggi = dt.datetime.now(config.TZ).replace(hour=0, minute=0, second=0, microsecond=0)
        chat = (await db.spesa_per_gruppo(oggi.date()))["chat"]
        schede = (await db.uno("SELECT COUNT(*) AS n FROM schede WHERE creata >= %s", oggi))["n"]
        if not chat and not schede:
            log.info("Riflessione serale saltata: oggi nessuna chat e nessuna scheda nuova")
            return
    try:
        r = await riflessione.rifletti()
        if r:
            await invia(f"Riflessione di stasera.\n\n{r}")
    except Exception:
        log.exception("Riflessione fallita")


# ---------------------------------------------------------------- comandi
AIUTO = ("Unia è in ascolto: scrivimi di qualsiasi argomento.\n\n"
         "/base a che punto è la base di conoscenza · /base pausa · /base riprendi\n"
         "/voce N leggi la scheda numero N\n"
         "/studia argomento scrivi subito una scheda su un argomento nuovo · /studia 5 studia ora le prossime 5 in coda\n"
         "/rifai N riscrivi da capo la scheda numero N\n"
         "/temi i temi che sto seguendo e il loro peso · /tema nome dai più peso a un tema\n"
         "/tesi le tue affermazioni che ho messo alla prova\n"
         "/budget spesa rispetto al tetto settimanale · /budget 3 aggiungi 3 $ ai lavori per 7 giorni\n"
         "/stato cosa sto facendo, cosa è in coda e quanto resta da spendere\n"
         "/taratura la taratura del mio studio, se ce n'è una · /taratura ferma la interrompe subito · /taratura ripristina soglia e fonti come nel codice\n"
         "/post l'argomento scelto per il post del lunedì e la proposta aperta · /post nuova una proposta nuova adesso\n"
         "/carosello a che punto è l'ultimo carosello · /carosello rifai lo rifà da capo · /carosello N lo prepara sulla voce N\n"
         "/manuale · /rifletti · /prompt [nome] · /ripristina nome\n"
         "/sicurezza stato della Sentinella, eventi della settimana e ultimo rapporto del Revisore\n"
         "/nuova nuova conversazione · /costo spesa")


async def cmd_start(update: Update, _: ContextTypes.DEFAULT_TYPE) -> None:
    if not config.CHAT_ID:
        await update.message.reply_text(f"Il tuo chat id è {update.effective_chat.id}. Inseriscilo in TELEGRAM_CHAT_ID nel file .env e riavvia.")
    elif solo_jk(update):
        await update.message.reply_text(AIUTO)


async def cmd_base(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not solo_jk(update):
        return
    arg = (context.args[0].lower() if context.args else "")
    if arg in ("pausa", "riprendi"):
        await db.scrivi_stato("base_in_pausa", arg == "pausa")
        await update.message.reply_text("Studio notturno dell'elenco iniziale in pausa." if arg == "pausa" else "Riprendo stanotte.")
        return
    s = await registro.stato_base()
    righe = await db.tutti("SELECT id, titolo, area, stato, origine, posizione->>'solidita' AS solidita FROM voci ORDER BY area, id")
    testo, area = [], None
    segno = {"studiata": "", "in_coda": " · in coda", "da_rivedere": " · non riuscita"}
    for r in righe:
        if (r["area"] or "da decidere") != area:
            area = r["area"] or "da decidere"
            testo.append(f"\n{area.upper()}")
        testo.append(f"[{r['id']}] {r['titolo']}{segno.get(r['stato'], '')}{' · ' + r['solidita'] if r['solidita'] not in (None, 'solida') else ''}")
    resta = s["iniziali_in_coda"]
    await invia(f"Base di conoscenza: {s['studiate']} voci studiate, {resta + s['coda_autonoma']} in coda, {s['da_rivedere']} non riuscite.\n"
                f"Elenco iniziale: {s['iniziali_fatte']} su {s['iniziali']}"
                + (f" (per le {resta} che mancano stimo circa {_usd(resta * (await registro.stima_voce())['usd'])}, {config.VOCI_PER_NOTTE} per notte)" if resta else "")
                + (". Studio notturno in pausa." if await db.leggi_stato("base_in_pausa") else ".")
                + "\n" + "\n".join(testo))


async def cmd_voce(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not solo_jk(update):
        return
    if not context.args or not context.args[0].isdigit():
        await update.message.reply_text("Uso: /voce 12 (il numero tra parentesi quadre; /base per l'elenco)")
        return
    v = await db.uno("SELECT * FROM voci WHERE id = %s", int(context.args[0]))
    if not v:
        await update.message.reply_text("Voce non trovata.")
        return
    sc = await db.uno("SELECT * FROM schede WHERE id = %s", v["scheda_id"]) if v["scheda_id"] else None
    avviso = ("ATTENZIONE: sto riscrivendo questa voce proprio adesso. Quella qui sotto è la versione di prima: "
              "aspetta il mio «Fatto» e poi richiedila.\n\n") if v["id"] in studio.IN_CORSO else ""
    await invia(avviso + conversazione.testo_voce(v, sc))


async def cmd_studia(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not solo_jk(update):
        return
    if LOCK_STUDIO.locked():
        await update.message.reply_text("Sto già studiando: riprova tra qualche minuto.")
        return
    arg = " ".join(context.args).strip()
    if not arg or arg.isdigit():
        n = max(1, min(15, int(arg or 3)))
        voci = await registro.prossime(["iniziale", "jk", "tema", "collegamento"], n)
        if not voci:
            await update.message.reply_text("Non ho voci in coda. Scrivi /studia seguito da un argomento.")
            return
        basta, testo, possibili = await preventivo([fase_di(v, "richiesta") for v in voci])
        if not basta:
            await update.message.reply_text(f"Preventivo per {len(voci)} voci: {testo}. Non basta, quindi non parto: le voci restano in coda e le studio "
                                            f"stanotte alle {config.ORA_STUDIO}." + (f" Adesso posso coprirne {possibili}: scrivi /studia {possibili} se vuoi." if possibili else ""))
            return
        await update.message.reply_text(f"Studio ora {len(voci)} voc{'e' if len(voci) == 1 else 'i'}: {testo}. Qualche minuto ciascuna, ti scrivo alla fine.")
    else:
        vid, nuova = await registro.accoda_voce(arg, "", "Argomento chiesto da jk.", "jk", 100)
        v = await db.uno("SELECT * FROM voci WHERE id = %s", vid)
        if not nuova and v["stato"] == "studiata":
            await update.message.reply_text(f"Ne ho già una scheda: «{v['titolo']}». Leggila con /voce {vid}.")
            return
        if v["stato"] == "da_rivedere":  # nuovo tentativo
            await db.tutti("UPDATE voci SET stato = 'in_coda' WHERE id = %s", vid)
        voci = [v]
        basta, testo, _ = await preventivo([fase_di(v, "richiesta")])
        if not basta:
            await registro.rimanda(voci)
            await update.message.reply_text(f"Preventivo per «{v['titolo']}» [{vid}]: {testo}. Non basta, quindi non parto. La voce è in coda e la studio "
                                            f"stanotte alle {config.ORA_STUDIO}: domattina la trovi nel resoconto, poi /voce {vid}.")
            return
        await update.message.reply_text(f"Vado in biblioteca per «{v['titolo']}» [{vid}]: {testo}. Qualche minuto.")
    async with LOCK_STUDIO:
        esiti = await con_indicatore(studia_in_fila(voci, "richiesta"))
    await invia(resoconto_studio(voci, esiti))
    await controlla_base_completa()   # /studia N può chiudere l'elenco iniziale anche di giorno


async def cmd_rifai(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Riscrive da capo la scheda di una voce già studiata (nuova ricerca delle fonti, nuova posizione)."""
    if not solo_jk(update):
        return
    if not context.args or not context.args[0].isdigit():
        await update.message.reply_text("Uso: /rifai 12 (riscrivo da capo la scheda della voce 12)")
        return
    if LOCK_STUDIO.locked():
        await update.message.reply_text("Sto già studiando: riprova tra qualche minuto.")
        return
    v = await db.uno("SELECT * FROM voci WHERE id = %s", int(context.args[0]))
    if not v:
        await update.message.reply_text("Voce non trovata.")
        return
    basta, testo, _ = await preventivo(["richiesta"])   # /rifai paga con i lavori anche per le voci dell'elenco iniziale
    if not basta:  # /rifai non tocca la coda: la scheda vecchia resta valida, jk riprova domani
        await update.message.reply_text(f"Preventivo per rifare «{v['titolo']}»: {testo}. Non basta, quindi non parto: la scheda di adesso resta com'è. "
                                        f"Riprova più avanti con /rifai {v['id']}.")
        return
    await update.message.reply_text(f"Rifaccio da capo «{v['titolo']}»: {testo}. Qualche minuto. "
                                    f"Ti scrivo «Fatto» quando la scheda nuova è pronta: fino ad allora /voce {v['id']} mostra quella vecchia.")
    async with LOCK_STUDIO:
        e = await con_indicatore(studio.studia_voce(v, "richiesta"))
    if e.get("errore"):
        await invia(f"«{v['titolo']}» [{v['id']}]: non riuscita al passo «{studio.PASSI[min(studio.passi_completati(e), len(studio.PASSI) - 1)][0]}» "
                    f"({studio.passi_completati(e)} passi su {len(studio.PASSI)}), nessuna scheda nuova salvata. Motivo: {e['errore']}. "
                    f"La voce è segnata come da rivedere: /rifai {v['id']} per riprovare.")
    else:
        await invia(f"Fatto. [{v['id']}] {v['titolo']} ({e['posizione']['solidita']}), scheda {e['scheda_id']} salvata: "
                    f"{e['posizione'].get('riassunto') or e['posizione']['tesi']}\n\n/voce {v['id']} per leggerla.")


async def cmd_taratura(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """/taratura: a che punto è · /taratura ferma: la interrompe · /taratura ripristina: soglia e fonti ai valori del codice.
    /esperimento (il nome fino al 26/11/2026) resta come sinonimo."""
    if not solo_jk(update):
        return
    arg = (context.args[0].lower() if context.args else "")
    if arg == "ferma":
        await invia(await esperimenti.ferma())
    elif arg == "ripristina":
        await invia(await esperimenti.ripristina())
    else:
        await invia(await esperimenti.testo_comando())


async def cmd_post(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """/post: la scelta fatta e la proposta aperta, senza modello · /post nuova: una proposta nuova (una chiamata al modello economico)."""
    if not solo_jk(update):
        return
    if (context.args[0].lower() if context.args else "") == "nuova":
        try:
            testo, bottoni = await con_indicatore(registro.proponi_post("/post nuova"))
        except Exception as e:
            log.exception("Proposta per il post del lunedì fallita")
            testo, bottoni = f"La proposta per il post non è riuscita per un errore tecnico: {e}", None
    else:
        testo, bottoni = await registro.testo_post()
    await invia(testo, bottoni)


async def avvia_carosello(voce_id: int) -> None:
    """Prepara il carosello e, se non parte o non arriva in fondo, dice perché. Quando riesce, album e testi li manda caroselli.py."""
    esito = await con_indicatore(caroselli.prepara(voce_id))
    if esito:
        await invia(esito)


async def cmd_carosello(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """/carosello: lo stato dell'ultimo, senza modello · /carosello rifai: lo rifà da capo · /carosello N: lo prepara sulla voce N ·
    /carosello annulla: lascia perdere una correzione chiesta con il pulsante. Come /rifai: dice la stima e parte se il budget basta."""
    if not solo_jk(update):
        return
    arg = (context.args[0].lower() if context.args else "")
    if not arg:
        testo, bottoni = await caroselli.testo_stato()
        await invia(testo, bottoni)
        return
    if arg == "annulla":
        await db.scrivi_stato("carosello_in_correzione", None)
        await update.message.reply_text("Va bene: nessuna correzione in corso. I tuoi messaggi tornano alla chat.")
        return
    if arg == "rifai":
        p = await caroselli.ultimo()
        if not p:
            await update.message.reply_text("Non c'è ancora un carosello da rifare: /carosello seguito dal numero di una voce.")
            return
        if p["stato"] == "approvato":
            await update.message.reply_text(f"L'ultimo carosello è già approvato. Per farne uno nuovo: /carosello seguito dal numero di una voce (per esempio /carosello {p['voce_id']}).")
            return
        voce_id = p["voce_id"]
    elif arg.isdigit():
        voce_id = int(arg)
    else:
        await update.message.reply_text("Uso: /carosello (stato dell'ultimo) · /carosello rifai · /carosello 50 (lo preparo sulla voce 50)")
        return
    m = await caroselli.materiale_voce(voce_id)
    if isinstance(m, str):
        await update.message.reply_text(m)
        return
    basta, testo, _ = await caroselli.preventivo()
    if not basta:
        await update.message.reply_text(f"Il carosello su «{m['voce']['titolo']}» {testo}. Non basta, quindi non parto.")
        return
    await db.scrivi_stato("carosello_in_correzione", None)
    await update.message.reply_text(f"Preparo il carosello su «{m['voce']['titolo']}» [{voce_id}]: {testo}. Qualche minuto, poi ti mando tutto qui.")
    await avvia_carosello(voce_id)


async def cmd_temi(update: Update, _: ContextTypes.DEFAULT_TYPE) -> None:
    if not solo_jk(update):
        return
    temi = await registro.temi_attivi(20)
    if not temi:
        await update.message.reply_text("Non seguo ancora nessun tema: nascono dalle nostre conversazioni, ogni sera.")
        return
    stato = lambda t: f" → voce {t['voce_id']}" if t["voce_id"] else ""
    await invia(f"Temi che sto seguendo (oltre peso {config.SOGLIA_TEMA:g} diventano voci da studiare; il peso cala se non ne parliamo):\n\n"
                + "\n".join(f"{t['peso']:g} · {t['nome']}{stato(t)}" + (f"\n   {t['descrizione']}" if t["descrizione"] else "") for t in temi))


async def cmd_tema(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not solo_jk(update):
        return
    nome = " ".join(context.args).strip()
    if not nome:
        await update.message.reply_text("Uso: /tema nome del tema (gli do più peso; se non esiste lo creo)")
        return
    t = await registro.tocca_tema(nome, "", 3)
    promossi = await registro.promuovi_temi()
    extra = f" Ha superato la soglia: lo studio stanotte (voce {promossi[0]['voce_id']})." if any(p["id"] == t["id"] for p in promossi) else ""
    await update.message.reply_text(f"«{t['nome']}»: peso {t['peso']:g}.{extra}")


async def cmd_tesi(update: Update, _: ContextTypes.DEFAULT_TYPE) -> None:
    if not solo_jk(update):
        return
    righe = await db.tutti("SELECT testo, stato, esito FROM tesi WHERE stato <> 'non_verificabile' ORDER BY id DESC LIMIT 12")
    if not righe:
        await update.message.reply_text("Nessuna affermazione messa alla prova finora.")
        return
    nomi = {"aperta": "in attesa", "sostenuta": "sostenuta dagli studi", "contestata": "contestata dagli studi", "incerta": "prove poche o divise",
            "senza_prove": "nessuno studio la tocca"}
    await invia("Affermazioni messe alla prova (le più recenti):\n\n" + "\n\n".join(
        f"«{r['testo']}»\n{nomi.get(r['stato'], r['stato'])}" + (f": {(r['esito'] or {}).get('conclusione', '')}" if r["stato"] != "aperta" else "")
        for r in righe))


async def cmd_budget(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not solo_jk(update):
        return
    if context.args:
        try:
            usd = float(context.args[0].replace(",", "."))
            assert 0 < usd <= 50
        except Exception:
            await update.message.reply_text("Uso: /budget 3 (dollari da aggiungere ai lavori per i prossimi 7 giorni, al massimo 50)")
            return
        c = await registro.aggiungi_budget(usd)
        await update.message.reply_text(f"Aggiunti {_usd(usd)} ai lavori per i prossimi 7 giorni: il tetto dei lavori ora è {_usd(c['tetto_resto'])} "
                                        f"(spesi {_usd(c['resto'])}). Il limite di {_usd(config.LIMITE_GIORNO_USD)} al giorno resta.")
        return
    coda = await registro.prossime(["tema", "collegamento"], 8)
    await update.message.reply_text(
        await registro.testo_spesa()
        + f"\nLa crescita autonoma spende al massimo {_usd(config.QUOTA_AUTONOMA_NOTTE_USD)} a notte, dentro i lavori.\n"
        + ("In coda: " + ", ".join(f"«{v['titolo']}»" for v in coda) if coda else "Nessun argomento in coda per la crescita autonoma."))


async def cmd_manuale(update: Update, _: ContextTypes.DEFAULT_TYPE) -> None:
    if solo_jk(update):
        await invia(await db.testo_manuale())


async def cmd_prompt(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not solo_jk(update):
        return
    nome = (context.args[0].lower() if context.args else "")
    if nome not in prompts.PREDEFINITI:
        righe = await db.tutti("SELECT nome, MAX(versione) FILTER (WHERE attivo) AS attiva, COUNT(*) AS versioni FROM prompt_versioni "
                               "WHERE nome = ANY(%s) GROUP BY nome ORDER BY nome", list(prompts.PREDEFINITI))
        await invia("Istruzioni dei passaggi (versione attiva / versioni totali):\n" + "\n".join(f"- {r['nome']}: v{r['attiva']} / {r['versioni']}" for r in righe)
                    + "\n\nUsa /prompt nome per leggerne una.")
        return
    v, testo = await prompts.attivo(nome)
    await invia(f"«{nome}», versione attiva {v}:\n\n{testo}")


async def cmd_ripristina(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not solo_jk(update):
        return
    nome = context.args[0].lower() if context.args else ""
    if nome not in prompts.PREDEFINITI:
        await update.message.reply_text("Uso: /ripristina nome (es. /ripristina conversazione)")
        return
    v = await prompts.torna_indietro(nome)
    await update.message.reply_text(f"«{nome}» riportato alla versione {v}." if v else "Non c'è una versione precedente.")
    if v:
        await db.diario(f"jk ha ripristinato la versione {v} di «{nome}»", "decisione")


async def cmd_rifletti(update: Update, _: ContextTypes.DEFAULT_TYPE) -> None:
    if solo_jk(update):
        await con_indicatore(lavoro_riflessione(forzata=True))


async def cmd_nuova(update: Update, _: ContextTypes.DEFAULT_TYPE) -> None:
    if solo_jk(update):
        chiave = f"nuove-{conversazione.giorno_logico()}"
        await db.scrivi_stato(chiave, await db.leggi_stato(chiave, 0) + 1)
        await update.message.reply_text("Nuova conversazione. Manuale, base di conoscenza e diario restano.")


async def cmd_costo(update: Update, _: ContextTypes.DEFAULT_TYPE) -> None:
    if solo_jk(update):
        righe = await db.tutti("SELECT giorno, SUM(usd) AS usd FROM costi WHERE giorno > CURRENT_DATE - 7 GROUP BY giorno ORDER BY giorno")
        fasi = await db.tutti("SELECT fase, SUM(usd) AS usd FROM costi WHERE giorno > CURRENT_DATE - 7 GROUP BY fase ORDER BY usd DESC LIMIT 10")
        ore = await db.tutti("SELECT ora, SUM(usd) AS usd FROM costi WHERE giorno = CURRENT_DATE GROUP BY ora ORDER BY ora")
        await update.message.reply_text(
            "Spesa API degli ultimi 7 giorni:\n" + ("\n".join(f"{r['giorno']}: ${float(r['usd']):.2f}" for r in righe) or "nessuna")
            + "\n\n" + await registro.testo_spesa()
            + "\nOggi per ora:\n" + ("\n".join(f"{_ora(r['ora'])}: ${float(r['usd']):.2f}" for r in ore) or "nessuna")
            + "\n\nPer fase (7 giorni):\n" + ("\n".join(f"{r['fase']}: ${float(r['usd']):.2f}" for r in fasi) or "—"))


def _ora(h: int) -> str:
    return "ora non registrata" if h < 0 else f"{h:02d}:00-{h:02d}:59"  # -1: spese di prima del 17/11/2026, quando l'ora non si salvava


async def cmd_stato(update: Update, _: ContextTypes.DEFAULT_TYPE) -> None:
    """Stato dei lavori senza modello: risponde anche quando la chat è ferma per il tetto."""
    if solo_jk(update):
        await invia(await registro.testo_stato())


async def cmd_sicurezza(update: Update, _: ContextTypes.DEFAULT_TYPE) -> None:
    """Stato della Sentinella, eventi della settimana, ultimo rapporto del Revisore. Senza modello e senza database: legge i file
    di /data/sicurezza. Il testo non passa dalla chat e non si salva nello storico né nel diario."""
    if solo_jk(update):
        await invia(sicurezza.testo())


# ---------------------------------------------------------------- pulsanti e messaggi
async def pulsante(update: Update, _: ContextTypes.DEFAULT_TYPE) -> None:
    q = update.callback_query
    await q.answer()
    if not solo_jk(update):
        return
    tipo, ident, valore = q.data.split("|")
    if tipo == "prop":
        esito = await proposte.decidi(int(ident), valore == "si")
        await q.edit_message_text(f"{q.message.text}\n\n→ {esito}")
    elif tipo == "post":   # uno dei tre argomenti per il post del lunedì
        esito = await registro.scegli_post(int(ident), int(valore))
        await q.edit_message_text(f"{q.message.text}\n\n→ {esito}")
        if esito.startswith("Scelto"):   # subito dopo la scelta: stima di spesa e pulsante per far preparare il carosello
            await invia(*await caroselli.offerta(int(valore)))
    elif tipo == "caro":   # carosello: prepara (ident = voce), approva e correggi (ident = carosello)
        if valore == "prepara":
            await q.edit_message_text(f"{q.message.text}\n\n→ Parto: qualche minuto.")
            await avvia_carosello(int(ident))
        elif valore == "approva":
            await q.edit_message_reply_markup(None)
            await invia(await caroselli.approva(int(ident)))
        elif valore == "correggi":
            await db.scrivi_stato("carosello_in_correzione", int(ident))
            await invia("Scrivimi che cosa non va, in un solo messaggio (per esempio «la slide 4 è macchinosa»): il tuo prossimo messaggio lo prendo come correzione, "
                        f"non come chat. Riscrivo solo quello che serve: circa {_usd(config.STIMA_CORREZIONE_USD)}, più {_usd(config.PREZZO_VIGNETTA)} per ogni vignetta "
                        "di cui cambia la scena. /carosello annulla per lasciar perdere.")
    else:  # pulsanti di messaggi del sistema precedente (voti, vecchi caroselli)
        await q.edit_message_text(f"{q.message.text}\n\n(Questo pulsante apparteneva al vecchio sistema e non è più attivo.)")


async def messaggio(update: Update, _: ContextTypes.DEFAULT_TYPE) -> None:
    if not solo_jk(update) or not update.message or not update.message.text:
        return
    # Dopo il pulsante «Correggi» il messaggio successivo è la correzione del carosello, non un messaggio per la chat.
    cid = await db.leggi_stato("carosello_in_correzione")
    if cid:
        await db.scrivi_stato("carosello_in_correzione", None)
        esito = await con_indicatore(caroselli.correggi(int(cid), update.message.text))
        if esito:
            await invia(esito)
        return
    await messaggio_a_unia(update.message.text)


async def messaggio_a_unia(testo: str) -> None:
    async with LOCK_CHAT:
        try:
            risposte = await con_indicatore(conversazione.rispondi(testo))
            for r in risposte:
                await invia(r)
        except Exception as e:
            log.exception("Errore nella conversazione")
            await invia(f"(Errore tecnico: {e})")


# ---------------------------------------------------------------- avvio
async def all_avvio(app: Application) -> None:
    config.prepara_file()
    await db.apri()
    memoria.EMB = memoria.EmbeddingLocali()
    memoria.STORE = AsyncPostgresStore(db.POOL, index=memoria.config_indice(memoria.EMB))
    await memoria.STORE.setup()
    conversazione.CHECKPOINTER = AsyncPostgresSaver(db.POOL)
    await conversazione.CHECKPOINTER.setup()
    await prompts.semina()
    notifica.INVIA = invia
    notifica.ALBUM = album
    nuove = await registro.carica_iniziali()
    ricalcolate = await studio.ricalcola_solidita()
    misurate = await esperimenti.compila_misure_vecchie()   # dopo il ricalcolo: le misure usano le prove aggiornate
    if misurate:
        log.info("Misure calcolate per %s schede studiate prima del 22/11/2026", misurate)
    if ricalcolate:
        log.info("Regola delle fonti riapplicata: %s voci hanno cambiato etichetta", ricalcolate)
    if config.CHAT_ID:
        jq = app.job_queue
        ora = lambda s: dt.time(*map(int, s.split(":")), tzinfo=config.TZ)
        jq.run_daily(lavoro_notte, ora(config.ORA_STUDIO), name="studio")
        jq.run_daily(lavoro_buongiorno, ora(config.ORA_BUONGIORNO), name="buongiorno")
        jq.run_daily(lavoro_riflessione, ora(config.ORA_RIFLESSIONE), name="riflessione")
    log.info("Unia avviata · modelli %s / %s · chat %s · Langfuse %s", config.MODELLO_FORTE, config.MODELLO_RICERCA,
             "configurata" if config.CHAT_ID else "non configurata", "attivo" if config.LANGFUSE_ATTIVO else "spento")
    if nuove:
        notti = -(-nuove // max(1, config.VOCI_PER_NOTTE))
        await invia(f"Nuova versione installata: da oggi sono il tuo assistente di ricerca.\n\n"
                    f"Ho messo in coda le {nuove} voci del tuo elenco iniziale. Preventivo: circa {_usd(config.STIMA_VOCE_USD)} a scheda, quindi intorno a "
                    f"{_usd(nuove * config.STIMA_VOCE_USD)} in tutto. Ne studio {config.VOCI_PER_NOTTE} per notte alle {config.ORA_STUDIO} "
                    f"(circa {notti} nott{'e' if notti == 1 else 'i'}), con un limite di {_usd(config.TETTO_BASE_GIORNO_USD)} al giorno, "
                    f"fuori dal tetto settimanale di {_usd(config.TETTO_SETTIMANALE_USD)} finché l'elenco non è finito.\n\n"
                    "Se preferisci cominciare subito: /studia 3 scrive ora le prime tre. /base pausa ferma tutto. /start per l'elenco dei comandi.")


async def alla_chiusura(_: Application) -> None:
    if config.LANGFUSE_ATTIVO:
        try:
            from langfuse import get_client
            get_client().flush()
        except Exception:
            pass
    if db.POOL:
        await db.POOL.close()


async def errore(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Le interruzioni di rete verso Telegram (connessione caduta, server lento) sono normali e la libreria riprova da sola:
    basta una riga di avviso. Gli altri errori restano nel log con il traceback completo, perché servono a trovare il guasto."""
    if isinstance(context.error, NetworkError):
        log.warning("Telegram: problema di rete (%s), riprovo da solo", context.error)
        return
    if isinstance(context.error, Conflict):   # un altro programma sta usando lo stesso token: riga fissa per la Sentinella
        log.warning("SICUREZZA conflict")
    log.error("Errore non gestito", exc_info=context.error)


def registra_gestori(app: Application) -> None:
    """Tutti i gestori, con la guardia davanti (gruppo -1: viene valutata prima degli altri e può fermare l'aggiornamento).
    Funzione a parte perché la usa anche la prova delle chat estranee (sicurezza/prova_estraneo.py)."""
    comandi = {"start": cmd_start, "base": cmd_base, "voce": cmd_voce, "studia": cmd_studia, "rifai": cmd_rifai, "temi": cmd_temi, "tema": cmd_tema,
               "tesi": cmd_tesi, "budget": cmd_budget, "manuale": cmd_manuale, "prompt": cmd_prompt, "ripristina": cmd_ripristina,
               "rifletti": cmd_rifletti, "nuova": cmd_nuova, "costo": cmd_costo, "stato": cmd_stato, "taratura": cmd_taratura, "esperimento": cmd_taratura, "post": cmd_post,
               "carosello": cmd_carosello, "sicurezza": cmd_sicurezza}
    app.add_handler(TypeHandler(Update, guardia), group=-1)
    for nome, fn in comandi.items():
        app.add_handler(CommandHandler(nome, fn))
    app.add_handler(CallbackQueryHandler(pulsante))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, messaggio))
    app.add_error_handler(errore)


def main() -> None:
    global APP
    if not config.TELEGRAM_TOKEN:
        raise SystemExit("Manca TELEGRAM_BOT_TOKEN nel file .env")
    prepara_log()
    APP = (Application.builder().token(config.TELEGRAM_TOKEN).concurrent_updates(True)
           .post_init(all_avvio).post_shutdown(alla_chiusura).build())
    registra_gestori(APP)
    APP.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
