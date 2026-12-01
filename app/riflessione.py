"""Riflessione serale: Unia rilegge la giornata (chat con jk, correzioni, studi) e ne ricava tre cose:
lezioni per il manuale, i TEMI di cui si è parlato (con il loro peso) e le TESI di jk da mettere alla prova."""
import datetime as dt
from typing import Literal

from pydantic import BaseModel, Field

import config
import conversazione
import db
import esperimenti
import modelli
import prompts
import caroselli
import proposte
import registro
import studio

ISTRUZIONI = """È sera: rileggi la tua giornata e impara.
1. Cosa ti ha corretto jk? Cosa ha apprezzato e cosa no, e perché?
2. Hai cambiato idea su qualcosa oggi? Se sì, cosa ti ha convinto. E jk: ha detto qualcosa che ti ha convinto meno? Dillo.
3. Cosa ha funzionato e cosa no negli studi (schede non riuscite, tesi verificate)?

Da qui ricava:
- "proposte": al massimo TRE proposte per il manuale (lezioni nuove, modifiche o eliminazioni di lezioni sbagliate, troppo rigide o in conflitto). Anche zero va bene: solo principi generali, riutilizzabili e sostenuti da ciò che è successo, mai dettagli di un singolo caso, mai doppioni, mai cose già rifiutate da jk.
- "temi": gli argomenti di cui avete parlato OGGI in chat (da 0 a 5). Per ciascuno un nome breve e stabile (lo stesso nome se è già tra i temi che segui), una riga di descrizione e un segnale: 1 = solo sfiorato, 2 = discusso davvero, 3 = jk ci si è soffermato, ci è tornato sopra o ha detto che gli interessa. Contano gli argomenti di conoscenza, non le questioni tecniche sul tuo funzionamento.
- "tesi_di_jk": le affermazioni di fatto più importanti che jk ha fatto oggi e che uno studio potrebbe confermare o smentire (da 0 a 3). Riportale fedelmente, senza addolcirle. Niente gusti, giudizi di valore o decisioni sul progetto. Stanotte le metterai alla prova: è il tuo sguardo critico su di lui.
- "riepilogo": 3-5 righe per jk, nella tua voce, dicendo anche se e su cosa hai cambiato idea.
- "taratura": di norma lista vuota. Una taratura è una prova sul tuo processo di studio (la parola «esperimento» resta ai post di Instagram e alle simulazioni). Al massimo UNA, e solo se nei dati c'è un fatto del tuo studio che vuoi spiegare e se la sezione sulle tarature dice che stasera puoi proporla. Cambi UNA variabile dell'elenco, solo verso il più severo e dentro il massimo, su 2-5 schede della crescita autonoma. Scrivi PRIMA la previsione: almeno tre misure dell'elenco, per ciascuna la direzione e il valore medio che ti aspetti, guardando le misure delle ultime schede; e almeno due spiegazioni rivali del risultato atteso, tali che i dati possano distinguerle. La spesa in più la calcola il codice. "rifai_voce": 0, oppure il numero di una voce già studiata se vuoi anche un confronto sulla stessa voce (costa una scheda in più: chiedilo solo se serve davvero). Parte solo se jk approva.
- "chiusura": lista vuota, tranne quando la sezione sulle tarature dice che ce n'è una DA CHIUDERE STASERA. Allora confronta risultato e previsione misura per misura e indica quale spiegazione regge (il suo numero) e su quali misure, scelte SOLO tra quelle fuori dalla variazione normale; se non ce ne sono, o non distinguono le spiegazioni, scrivi 0: i dati non bastano. Un confronto tra schede su argomenti diversi è un indizio, mai una prova.
- "rendi_stabile": stringa vuota, tranne quando l'ultima taratura è chiusa (anche stasera) e i suoi dati giustificano di tenere il cambio per tutte le schede: allora scrivi qui il motivo, in una o due frasi. Decide jk.
REGOLA SUL TUO PROCESSO: non annunciare mai cambi al tuo modo di studiare («domani cambio…», «da oggi faccio…», «d'ora in poi…»). L'unico modo di cambiare una variabile del tuo studio è una proposta in "taratura". Un'osservazione sul processo, senza proposta, resta un'osservazione: scrivila come tale.
Se oggi non c'è stata nessuna chat, "temi" e "tesi_di_jk" restano vuoti."""


class Proposta(BaseModel):
    azione: Literal["aggiungi", "modifica", "rimuovi"]
    testo: str = Field(description="La lezione (vuoto se rimuovi)")
    id_lezione: int = Field(description="Numero della lezione da modificare o rimuovere, 0 se aggiungi")
    motivo: str = Field(description="Cosa è successo oggi che la giustifica")


class TemaDelGiorno(BaseModel):
    nome: str = Field(description="Nome breve e stabile del tema, 1-5 parole")
    descrizione: str = Field(description="Di cosa si tratta, in una riga")
    segnale: int = Field(description="1 sfiorato, 2 discusso, 3 jk ci si è soffermato")


class TesiDiJk(BaseModel):
    testo: str = Field(description="L'affermazione di jk, riportata fedelmente")
    contesto: str = Field(description="Di cosa si stava parlando, in una riga")


NomeMisura = Literal["fonti_trovate", "fonti_in_tema", "fonti_scelte", "sostenute", "riformulate", "scartate", "fonti_indipendenti", "peso",
                     "convergenza", "etichetta", "costo"]


class Previsione(BaseModel):
    misura: NomeMisura
    direzione: Literal["sale", "scende", "uguale"]
    valore: float = Field(description="Il valore medio per scheda che ti aspetti con la variabile cambiata")


class PropostaTaratura(BaseModel):
    variabile: Literal["verifica", "soglia", "fonti"]
    valore_nuovo: float = Field(description="Il valore nuovo: per 'soglia' un numero come 0.7, per 'fonti' un intero, per 'verifica' sempre 1 (severa)")
    schede: int = Field(description="Su quante schede della crescita autonoma, da 2 a 5")
    previsioni: list[Previsione] = Field(description="Almeno tre misure diverse")
    spiegazioni: list[str] = Field(description="Almeno due spiegazioni rivali del risultato atteso, una frase ciascuna")
    rifai_voce: int = Field(description="0, oppure il numero di una voce già studiata da rifare a parte per un confronto sulla stessa voce")
    motivo: str = Field(description="Quale fatto del tuo studio vuoi spiegare, in una frase")


class Chiusura(BaseModel):
    spiegazione: int = Field(description="Il numero della spiegazione che regge; 0 se i dati non bastano per dirlo")
    misure: list[NomeMisura] = Field(description="Le misure, tra quelle fuori dalla variazione normale, su cui poggia il giudizio")
    commento: str = Field(description="Una o due frasi: cosa hai visto rispetto alla previsione")


class Riflessione(BaseModel):
    riepilogo: str
    proposte: list[Proposta]
    temi: list[TemaDelGiorno]
    tesi_di_jk: list[TesiDiJk]
    # Liste e stringhe vuote al posto di campi facoltativi, come nel resto dello schema.
    taratura: list[PropostaTaratura] = Field(description="Lista vuota, oppure UNA proposta di taratura del tuo processo di studio")
    chiusura: list[Chiusura] = Field(description="Lista vuota, oppure UN giudizio sulla taratura da chiudere stasera")
    rendi_stabile: str = Field(description="Vuoto, oppure il motivo per rendere stabile il cambio dell'ultima taratura chiusa")


async def rifletti() -> str | None:
    inizio = dt.datetime.now(config.TZ) - dt.timedelta(hours=24)
    voci = await db.diario_dal(inizio, 300)
    chat = await conversazione.trascrizione_di_oggi()
    if not voci and not chat:
        return None
    rifiutate = await db.tutti("SELECT dati FROM proposte WHERE tipo IN ('lezione', 'esperimento', 'parametro') AND stato = 'rifiutata' ORDER BY creata DESC LIMIT 15")
    chiudere = await esperimenti.da_chiudere()   # letto prima della chiamata: è la taratura di cui il modello ha visto il confronto
    seguiti = await registro.temi_attivi(20)
    utente = ("# Chat di oggi con jk\n" + (chat[-15000:] or "nessuna")
              + "\n\n# Diario delle ultime 24 ore\n" + ("\n".join(f"- {v['quando']:%H:%M} [{db.tipo_detto(v['tipo'])}] {v['nota']}" for v in voci) or "vuoto")
              # la regola intera: il 19 e il 20/11 Unia ha scambiato per un guasto le schede fragili con molte fonti ma senza convergenza
              + "\n\n# Come il codice assegna le etichette delle schede\n" + studio.regola_solidita()
              + "\n\n# Temi che stai già seguendo (peso attuale)\n" + ("\n".join(f"- {t['nome']} ({t['peso']}): {t['descrizione'] or '—'}" for t in seguiti) or "nessuno")
              + "\n\n# Proposte già rifiutate da jk (non riproporle)\n" + ("\n".join(f"- {r['dati'].get('testo') or r['dati'].get('vecchio')}" for r in rifiutate) or "nessuna")
              # le ultime correzioni ai caroselli, anche di giorni fa: una lezione si propone quando la stessa correzione si ripete
              + "\n\n# Correzioni di jk ai caroselli di Instagram (se la stessa correzione si ripete in caroselli diversi, puoi proporre una lezione per il manuale)\n"
              + await caroselli.testo_correzioni(10)
              + "\n\n" + await esperimenti.contesto_riflessione())
    llm = modelli.forte(effort="high").with_structured_output(Riflessione, method="json_schema")
    sistema = await prompts.sistema("conversazione", istruzioni=ISTRUZIONI)
    r: Riflessione = await llm.ainvoke([("system", sistema), ("user", utente)], config=modelli.cfg("riflessione"))
    for p in r.proposte[:3]:
        await proposte.proponi_lezione(p.azione, p.testo, p.id_lezione or None, p.motivo, "riflessione serale")
    righe = []
    # Esperimenti: tutte le regole le applica esperimenti.py. Prima la chiusura, poi l'eventuale proposta di rendere stabile il cambio;
    # un esperimento nuovo non si propone nella sera in cui se ne chiude uno.
    if chiudere:
        righe.append(await esperimenti.chiudi(chiudere, r.chiusura[0].model_dump() if r.chiusura else None))
    if r.rendi_stabile.strip():
        await esperimenti.proponi_stabile(r.rendi_stabile)
    if r.taratura and not chiudere:
        await esperimenti.proponi(r.taratura[0].model_dump())
    if chat:  # temi e tesi nascono solo dalla conversazione
        toccati = [await registro.tocca_tema(t.nome, t.descrizione, t.segnale) for t in r.temi[:5] if t.nome.strip()]
        if toccati:
            righe.append("Temi di oggi: " + ", ".join(f"{t['nome']} (peso {t['peso']:g})" for t in toccati) + ".")
        for t in await registro.promuovi_temi():
            righe.append(f"«{t['nome']}» ha superato la soglia: " + (f"lo studio e ne scrivo la scheda (voce {t['voce_id']})." if t["voce_nuova"]
                                                                   else f"ne ho già una voce ({t['voce_id']})."))
        salvate = [t.testo for t in r.tesi_di_jk[:3] if await registro.salva_tesi(t.testo, t.contesto)]
        if salvate:
            righe.append("Stanotte metto alla prova: " + "; ".join(f"«{s}»" for s in salvate) + ".")
    await db.diario(f"Riflessione serale: {r.riepilogo}", "riflessione")
    return r.riepilogo + ("\n\n" + "\n".join(righe) if righe else "")
