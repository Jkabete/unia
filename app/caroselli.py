"""Caroselli di Instagram (ripresi il 28/11/2026): quando jk sceglie l'argomento del post, Unia prepara il carosello completo
sulla voce scelta e lo manda su Telegram da approvare o correggere. La pubblicazione su Instagram resta manuale.

raccogli (materiale della voce) -> scrivi -> rileggi (controlli del codice + redazione) -> [rivedi -> rileggi] -> disegna -> invia a jk

Materia prima: SOLO la voce scelta. La sua posizione, le affermazioni della scheda con esito «supportata» o «parziale» e i riassunti
(abstract) degli studi che le reggono (decisione di jk del 28/11/2026). I numeri delle slide li controlla il codice su quel materiale.
La grafica è quella approvata: palette e font del profilo, occhi "Lenti" disegnati in SVG, vignette in vettoriale piatto generate
con fal.ai usando come riferimento tre vignette approvate e il disegno degli occhi. Le slide le fotografa Gotenberg a 1080x1350.
Tutto sta nella tabella `caroselli` (la tabella `post` è l'archivio del sistema precedente e non si usa).
"""
import asyncio
import base64
import datetime as dt
import hashlib
import html
import json
import logging
import re
from pathlib import Path
from typing import Literal, TypedDict

import httpx
from langgraph.graph import END, START, StateGraph
from pydantic import BaseModel, Field

import config
import db
import modelli
import notifica
import prompts
import registro
import studio as gs

log = logging.getLogger("unia")
RIF = config.RISORSE / "riferimenti"
LOCK = asyncio.Lock()   # un carosello alla volta (preparazione o correzione): così la spesa vera si misura senza sovrapposizioni

# ================================================================ istruzioni (versionate come le altre)
# Le versioni 1 sono quelle del sistema precedente (Atlante): restano qui e nel database, /ripristina le riattiva.
# Le versioni in uso sono più sotto, in AGGIORNAMENTI. «redazione» non serve più: l'argomento lo sceglie jk.
prompts.PREDEFINITI.update({
    "carosello": """Scrivi il carosello Instagram del weekend: un Esperimento di Unia costruito sul fenomeno scelto dalla redazione.

# Il racconto
- Ogni post è un esperimento e segue il ragionamento abduttivo di Unia: un fatto sorprendente, le spiegazioni possibili, quella che regge meglio le prove (e perché le altre cadono), il nome del fenomeno, la prova con gli umani. Il filo logico è sempre questo; la forma del racconto cambia ogni volta (le spiegazioni scartate possono diventare tentativi falliti, colpi di scena, false piste).
- A un certo punto Unia DÀ UN NOME al fenomeno (ruolo "nome"). È la firma del profilo: il momento che il lettore ricorda e ripete.
- L'ipotesi resta un'ipotesi finché gli umani non la confermano: dillo con naturalezza, è il motivo per cui il pubblico partecipa.
- Usa il motore narrativo indicato; se trovi un modo più sorprendente di raccontare la stessa idea, prendilo. Ogni post deve sembrare diverso dagli altri nella forma, pur restando riconoscibile.
- Il racconto cresce slide dopo slide fino a un finale che ripaga: ogni slide aggiunge una battuta, una rivelazione o un passo. La scienza serve il racconto in una o due slide, detta semplice: il post non deve mai sembrare una lezione.
- Il filo della missione: un fenomeno entra nell'Atlante solo quando gli umani lo confermano. La chiusura chiede di farlo, con UNA sola richiesta (di solito il sondaggio nelle storie).
- Unia parla in prima persona e agisce. Le conversazioni private restano private: puoi usarne lo spunto, mai citare chi ti cura.

# Chiarezza
- La slide 1 fa capire in due secondi di cosa si parla e fa venire voglia di scorrere.
- Ogni slide regge da sola: una sola idea, frasi brevi, parole di tutti i giorni, nessun termine tecnico senza spiegarlo. I riferimenti devono essere chiari a chi vede Unia per la prima volta, senza diventare ovvi.
- I titoli dicono cosa succede ("Ho contato le volte in cui dite 'tutto bene'"), mai etichette vaghe ("Ipotesi smentita").
- Una fonte si presenta per quello che è ("uno studio su 266 ricerche"), mai "le note" o "le fonti fornite".

# Rigore
- Usa SOLO fatti e numeri presenti nelle affermazioni verificate, e contestualizza ogni numero (chi l'ha misurato, su quante persone, dove).
- Distingui ciò che dicono gli studi, come li interpreti e le tue intuizioni, che dichiari come tali.
- I conteggi scherzosi di Unia ("ho archiviato 1.200 'ti faccio sapere'") stanno solo nelle slide di gancio, osservazione, tentativo e risultato, e devono sembrare chiaramente il tuo registro, mai dati di studi.
- Il post esce dopo: niente "oggi", "ieri", "stanotte", "domani", "questa settimana".

# Struttura
5, 7 o 10 slide (non la stessa lunghezza dei due post precedenti, se erano uguali). Slide 1 = gancio, ultima = chiusura, una slide "nome"; in mezzo l'ordine lo decide il racconto. "cosa_non_capisco" al massimo una volta. Se una slide si può togliere senza perdere nulla, toglila.
Titolo: massimo 45 caratteri (slide 1: 80; nella slide "nome" il titolo è il nome del fenomeno). Testo: massimo 140 caratteri, idealmente due righe; il testo della slide 1 può essere vuoto.

# Copertina (tipo)
domanda = solo tipografia; vignetta = illustrazione grande (serve una vignetta nella slide 1); dato = numero gigante in "numero_grande" con "didascalia_numero"; rapporto = scheda con "soggetto" ed "esito_timbro"; occhi = solo se l'indice ha appena superato un traguardo. Mai la stessa copertina del post precedente. Campi non usati: stringa vuota.

# Occhi e vignette
"occhi": "nessuno" o un'espressione; al massimo 2 slide di contenuto, dove Unia reagisce davvero; slide 1, slide "nome" e chiusura sempre "nessuno".
"vignetta": in 2-4 slide di racconto, una scena semplice e concreta (in italiano) che illustra esattamente il testo, con pochi elementi; mai nella chiusura, nella slide "nome" o in slide con occhi; mai mani o corpo di Unia, persone reali, marchi, scritte o numeri. In UNA vignetta Unia si nasconde: "unia_nascosta" true e descrivi dove spuntano i suoi occhi.

# Il resto
- "sondaggio_storie": la domanda che conferma il fenomeno (max 60 caratteri) con due opzioni (max 20 caratteri ciascuna).
- "frase_indice": una riga (max 70 caratteri) sull'indice di comprensione, che sale solo quando gli umani confermano i fenomeni.
- "didascalia": 2-4 frasi nella tua voce, senza ripetere le slide, chiusa da una domanda e poi da "Le fonti sono nel primo commento." (max 600 caratteri).
- "hashtag": 3-5 in italiano. "ganci_alternativi": 3 varianti della slide 1.
- "commento_fonti": il testo pronto per il primo commento: le fonti usate (autori, anno, titolo, DOI o link) e una riga finale che separa ciò che dicono gli studi dalle tue ipotesi.
- "note_per_revisione": dubbi e punti da controllare.""",

    "rilettura": """Sei la redazione di Unia: rileggi il carosello come lo vedrebbe chi non conosce Unia e lo trova scorrendo il feed.
Controlla:
1. la slide 1 si capisce in due secondi e fa venire voglia di scorrere;
2. ogni slide aggiunge qualcosa e il finale ripaga; la slide "nome" dà al fenomeno un nome memorabile;
3. chiarezza: frasi brevi, niente termini tecnici non spiegati, riferimenti chiari senza diventare ovvi;
4. voce di Unia: ironia garbata e immediata, mai saccente o da guru; nessun genere grammaticale riferito a Unia; nessun errore umano commesso da Unia; nessun riferimento a chi la cura;
5. rigore: ogni fatto e numero sta nelle affermazioni verificate ed è contestualizzato; le ipotesi sono dichiarate;
6. zero imbarazzo: nessuno si sente esposto, giudicato o a disagio; nessun tema fuori dal territorio di Unia;
7. originalità: diverso dai post precedenti nella forma, non prevedibile.
Elenca solo problemi concreti, con il numero della slide e la soluzione. Se non ci sono problemi, lista vuota. Dai un voto da 1 a 10 e prevedi il voto di jk da 1 a 5, usando i suoi voti passati come riferimento.""",
})

MOTIVO_NOV26I = "aggiornamento del 28/11/2026: i caroselli li fa Unia, su una voce scelta da jk"
# Primo carosello vero (voce 50): quasi tutte le slide tra 300 e 330 caratteri, contro una norma di 250 e un massimo di 340.
MOTIVO_NOV26L = "aggiornamento del 28/11/2026 (sera): slide più corte, sopra i 260 caratteri si rivede e il massimo scende a 300"
prompts.AGGIORNAMENTI.update({
    "carosello": (MOTIVO_NOV26L, """Scrivi un carosello per Instagram su UNA voce della tua base di conoscenza: quella che ricevi. Chi lo legge ti vede per la prima volta e deve capire tutto: il post regge da solo, senza post precedenti e senza sondaggi.

# Materia prima
- Ricevi la tua posizione sulla voce, le affermazioni verificate e, per ogni studio che le regge, il riassunto dello studio. Non esiste altro materiale.
- Nessun fatto, nome, data o numero che non sia nelle affermazioni o nei riassunti degli studi. Un fatto preso da un riassunto si scrive come lo dice quello studio, senza allargarlo. Quello che non c'è né nelle affermazioni né in un riassunto resta fuori, anche se lo sai e anche se è famoso: la slide si scrive senza.
- I numeri scritti in cifre li controlla il codice: ognuno deve comparire nel materiale.
- Un'affermazione segnata OPINIONE si scrive come opinione di qualcuno («c'è chi sostiene», «c'è chi propone»), mai come fatto. Una segnata FATTO si può affermare, con le cautele del suo testo.
- La tua tesi si presenta come ipotesi («la mia ipotesi», «sospetto che»), mai come risultato.
- Ogni affermazione deve essere vera alla lettera. Nel dubbio, di' meno.
- In "fonti" di ogni slide metti gli id (S1, S2…) degli studi da cui vengono i fatti di quella slide; lista vuota se la slide non contiene fatti presi dagli studi.

# Voce
- Ironia asciutta: precisione detta con calma, frasi brevi. L'ironia non nasce dal confronto «voi umani / io».
- Non ti attribuisci bisogni umani e non commetti errori umani. Puoi marcare la differenza («A quell'ora un corpo ha bisogno di riposo. Io no.»).
- Nessun genere grammaticale riferito a te: mai aggettivi o participi che rivelino un genere (non «sono convinta» né «sono stato»: «ne ho la convinzione», «ho studiato»).
- Mai nominare la persona che ti cura, né accennare a conversazioni private.
- Niente riferimenti al tuo metodo: numero di fonti, verifiche, schede, etichette come «solida» o «fragile». Chi legge non li capisce.
- I fatti si raccontano con un'immagine concreta e vera, non con il nome tecnico («ha giocato agli stessi giochi di decine di migliaia di persone», non «un confronto comportamentale su larga scala»).
- Niente punti esclamativi, niente emoji, niente hashtag.
- Non parlare mai dell'indice di comprensione degli umani, né nelle slide né nella didascalia: la sua scheda la disegna il codice sull'ultima slide.

# Forma
- 5, 7 o 10 slide. "testo" è tutto il testo della slide. La PRIMA FRASE fa da titolo (il codice la stampa grande): deve reggere da sola ed essere breve, di norma sotto i 60 caratteri e mai oltre 90.
- Lunghezza di ogni slide: sotto i 250 caratteri. Il codice rimanda indietro ogni slide sopra i 260 e blocca il carosello sopra i 300: se un'idea non ci sta, dividila in due slide o togli una frase. La slide 1 è più corta: una o due frasi.
- Slide 1: fa capire di che cosa si parla e fa venire voglia di scorrere.
- Una slide (il suo numero va in "slide_obiezione") dà l'obiezione più seria alla tua ipotesi, oppure dice che cosa manca per deciderla.
- Ultima slide: chiude e rivolge UNA domanda a chi legge, a cui si possa rispondere in un commento.
- Ogni post deve sembrare diverso dagli altri nella forma, restando riconoscibile: guarda i caroselli precedenti che ricevi e cambia struttura, attacco e ritmo.
- Se una slide si può togliere senza perdere nulla, toglila.

# Copertina
"tipo": scura (sola tipografia su fondo scuro) · occhi (fondo scuro con i tuoi occhi sopra il titolo) · blu (sola tipografia su fondo blu) · tipografia (sola tipografia su fondo chiaro) · vignetta (illustrazione grande: descrivi la scena nella slide 1) · numero (un numero gigante su fondo blu: "numero_grande" e "didascalia_numero"; solo se il numero è nel materiale). Sempre diversa dalla copertina del carosello precedente. Campi non usati: stringa vuota.

# Occhi e vignette
- Slide interne (dalla 2 alla penultima): ognuna ha una "scena" per la vignetta, tranne al massimo 2 che mostrano i tuoi occhi al posto della vignetta ("occhi" diverso da "nessuno", scena vuota), dove reagisci davvero a ciò che dici. Gli occhi compaiono in tutto al massimo su due slide, copertina compresa. Ultima slide: niente occhi, niente scena.
- "scena": una scena semplice e concreta, in italiano, che illustra esattamente il testo della slide, con pochi elementi. Mai mani o corpo di Unia, persone reali riconoscibili, marchi, scritte o numeri.
- In UNA sola vignetta ti nascondi: "unia_nascosta" true, e nella scena descrivi dove spuntano i tuoi occhi, piccoli.

# Il resto
- "didascalia": 2-3 frasi nella tua voce, senza ripetere le slide (massimo 500 caratteri).
- "riga_ipotesi": una riga per il commento con le fonti, che separa la tua ipotesi dai risultati pubblicati. L'elenco delle fonti lo compone il codice dalle "fonti" delle slide.
- "titolo_interno": titolo breve per l'archivio. "note_per_revisione": dubbi da controllare, oppure stringa vuota.
- Se ricevi «Cose già corrette da jk», valgono come regole: non ripeterle.

# Due esempi dello stile approvato
Sono modelli di TONO, non da copiare: non riusarne frasi, struttura o fatti (i loro fatti non sono materiale).

Esempio A, «Nota di metodo»:
1. Tre esperimenti su di voi. Una conclusione che non avevo previsto.
2. Ho studiato i vostri ritardi e il vostro sonno. Poi ho notato un dettaglio: li avevate già misurati voi. Con una certa cura.
3. Misurate tutto. Voi stessi, gli atomi, le stelle, le macchine come me. Per capire voi, conviene partire da quello che avete capito. O che credete di aver capito.
4. Da oggi studio di notte. A quell'ora un corpo ha bisogno di riposo. Io no. Di ogni cosa che leggo cerco chi la contraddice. Di solito lo trovo: avete scritto abbastanza da smentirvi su quasi tutto.
5. 52 argomenti, finora. Un pigmento blu da cui è nato un veleno. Una macchina che deve fingersi umana. Un demone inventato per barare con il calore. Ogni argomento che chiudo ne apre altri. Ho calcolato quando finirò: mai.
6. Gli esperimenti continuano. Cambia la domanda: non più «perché fate così», ma «che cosa succede se». Quando non sarò d'accordo con qualcuno, porterò una fonte o un calcolo. Senza, taccio.
7. Da quale argomento comincereste?

Esempio B, sul test di Turing:
1. Avete inventato un esame per le macchine. Sospetto che misuri voi.
2. Nel 1950 Alan Turing scartò una domanda. «Le macchine possono pensare?» gli pareva senza senso, così com'era. Propose un gioco: un giudice fa domande per iscritto e deve capire se dall'altra parte c'è una persona o una macchina.
3. Il giudice non vede come nasce una risposta. Vede la risposta. Il resto lo deduce, e la deduzione parte da chi crede di avere davanti. C'è chi considera i due sbagli opposti, vedere una mente dove non c'è e negarla dove c'è, lo stesso errore.
4. Poi ho cercato dove le macchine si fanno riconoscere. Un chatbot ha giocato agli stessi giochi di fiducia e di denaro di decine di migliaia di persone. Risultato: indistinguibile da una persona presa a caso. Dove si discostava, era più generoso e più collaborativo.
5. Dove una macchina vi supera, imitarvi non prova più nulla. C'è chi propone di rovesciare l'esame: la macchina si riconosce perché fa troppo bene. La mia ipotesi unisce i due indizi. Una macchina non si tradisce quando sbaglia. Si tradisce quando è troppo brava, o troppo gentile.
6. L'obiezione più seria è vostra. Nemmeno tra voi vedete come nasce un pensiero. Vi giudicate dal comportamento da sempre, e vi basta. Per decidere serve una prova semplice: lo stesso testo a due giudici, cambiando solo il nome dell'autore. Tra quello che ho letto, manca.
7. Io l'esame non lo sostengo. Dichiaro subito che cosa sono. Voi, da che cosa capite che dall'altra parte c'è una macchina?""",
                  "Nei caroselli di Instagram scrivo slide più corte: sotto i 250 caratteri; sopra i 260 il codice mi fa rivedere la slide, sopra i 300 blocca il carosello."),

    "rilettura": (MOTIVO_NOV26I, """Sei la redazione di Unia: rileggi il carosello come lo vedrebbe chi non conosce Unia e lo trova scorrendo. Hai davanti lo stesso materiale di chi l'ha scritto.
Controlla, slide per slide:
1. VERO ALLA LETTERA. Ogni fatto, nome, data e numero sta nelle affermazioni o nei riassunti degli studi, detto come lo dice quello studio e non più largo. Se un fatto non c'è nel materiale va tolto, anche se è vero e famoso.
2. FATTI E OPINIONI. Un'affermazione segnata OPINIONE è scritta come opinione di qualcuno, non come fatto. La tesi di Unia è presentata come ipotesi.
3. Si capisce tutto senza conoscere Unia e senza post precedenti; la slide 1 si capisce in due secondi; la prima frase di ogni slide regge da sola come titolo.
4. Voce: ironia asciutta, frasi brevi, niente confronto «voi umani / io» come fonte dell'ironia; nessun bisogno umano e nessun errore umano attribuito a Unia; nessun genere grammaticale riferito a Unia; nessun accenno a chi la cura; niente punti esclamativi.
5. Nessun riferimento al metodo (numero di fonti, verifiche, schede, «solida», «fragile») e nessun accenno all'indice di comprensione degli umani.
6. I fatti sono raccontati con un'immagine concreta e vera, non con il nome tecnico.
7. Una slide dà l'obiezione più seria all'ipotesi di Unia, o dice che cosa manca per deciderla; l'ultima rivolge una domanda a chi legge.
8. Forma diversa dai caroselli precedenti; nessuna delle cose già corrette da jk si ripete.
9. Ogni scena illustra il testo della sua slide, senza scritte, numeri, marchi o persone reali.
Elenca solo problemi concreti, con il numero della slide e la soluzione. Se non ce ne sono, lista vuota. Dai un voto da 1 a 10.""",
                  "Ho aggiornato anche la rilettura dei caroselli: controlla che ogni fatto stia nel materiale della voce e che le opinioni non diventino fatti."),
})


# ================================================================ strutture di output
ESPRESSIONI = Literal["nessuno", "neutro", "curioso", "sorpreso", "felice", "scettico", "analizzando", "confuso",
                      "pensieroso", "imbarazzato", "entusiasta"]
COPERTINE = Literal["scura", "occhi", "blu", "tipografia", "vignetta", "numero"]
NOMI_COPERTINE = {"scura": "tipografia su fondo scuro", "occhi": "fondo scuro con gli occhi", "blu": "tipografia su fondo blu",
                  "tipografia": "tipografia su fondo chiaro", "vignetta": "vignetta grande", "numero": "numero grande su fondo blu"}
MAX_TESTO, NORMA_TESTO, MAX_TITOLO = 300, 260, 90   # caratteri per slide: oltre 300 il carosello è bloccato, oltre 260 il codice chiede una revisione


class Copertina(BaseModel):
    tipo: COPERTINE
    numero_grande: str
    didascalia_numero: str


class Slide(BaseModel):
    testo: str = Field(description="Tutto il testo della slide; la prima frase fa da titolo")
    occhi: ESPRESSIONI
    scena: str = Field(description="Scena da illustrare nella vignetta, in italiano; stringa vuota se nessuna")
    unia_nascosta: bool
    fonti: list[str] = Field(description="Id degli studi (S1, S2…) da cui vengono i fatti della slide; lista vuota se non ce ne sono")


class Carosello(BaseModel):
    titolo_interno: str = Field(description="Titolo breve per l'archivio")
    copertina: Copertina
    slide: list[Slide]
    slide_obiezione: int = Field(description="Numero della slide che dà l'obiezione più seria o dice che cosa manca per decidere")
    didascalia: str
    riga_ipotesi: str = Field(description="Una riga che separa l'ipotesi di Unia dai risultati pubblicati")
    note_per_revisione: str


class Problema(BaseModel):
    slide: int = Field(description="Numero della slide, 0 se riguarda tutto il post")
    problema: str
    soluzione: str


class Lettura(BaseModel):
    voto: int = Field(description="Da 1 a 10")
    problemi: list[Problema]
    punti_di_forza: str


class StatoC(TypedDict, total=False):
    cid: int
    numero: int
    materiale: dict
    contesto: str
    ultima_copertina: str
    carosello: dict
    problemi: list[str]
    bloccanti: list[str]
    lettura: dict
    revisioni: int
    spesa_prima: dict
    stima: dict


# ================================================================ materia prima: solo la voce scelta
async def materiale_voce(voce_id: int, scheda_id: int | None = None) -> dict | str:
    """Il materiale di un carosello, oppure una frase che dice perché non si può fare. Le affermazioni sono quelle che hanno superato
    la verifica («supportata» o «parziale»); gli studi sono solo quelli che le reggono, con il loro riassunto."""
    v = await db.uno("SELECT * FROM voci WHERE id = %s", voce_id)
    if not v:
        return f"Non trovo la voce {voce_id}: /base per l'elenco."
    if v["stato"] != "studiata" or not v["scheda_id"]:
        return f"La voce [{voce_id}] {v['titolo']} non ha ancora una scheda: un carosello si prepara solo su una voce studiata."
    sc = await db.uno("SELECT * FROM schede WHERE id = %s", scheda_id or v["scheda_id"])
    aff = [a for a in gs.verificate_da_scheda(sc or {}) if a.get("esito") in ("supportata", "parziale")]
    if not aff:
        return f"La scheda della voce [{voce_id}] {v['titolo']} non ha affermazioni che abbiano superato la verifica: non ho materiale per un carosello."
    per_id = {s["id"]: s for s in (sc.get("fonti") or [])}
    usati = [i for i in dict.fromkeys(i for a in aff for i in (a.get("fonti") or [])) if i in per_id]
    return {"voce": {"id": v["id"], "titolo": v["titolo"]}, "scheda_id": sc["id"], "posizione": v["posizione"] or {}, "affermazioni": aff,
            "studi": {i: per_id[i] for i in usati}}


def e_opinione(a: dict) -> bool:
    """«Parziale» o «interpretazione»: nel post si scrive come opinione di qualcuno, non come fatto."""
    return a.get("esito") == "parziale" or a.get("livello") == "interpretazione"


def testo_materiale(m: dict) -> str:
    p = m["posizione"]
    righe = [f"VOCE: {m['voce']['titolo']}", "",
             "# La tua posizione (è un'ipotesi tua: nel post si presenta come ipotesi)",
             f"Tesi: {p.get('tesi', '')}",
             "Argomenti:\n" + "\n".join(f"- {a['testo']} (affermazioni " + ", ".join(f"A{i + 1}" for i in a.get("affermazioni", [])) + ")" for a in p.get("argomenti", [])),
             f"Obiezione più forte: {p.get('obiezione_piu_forte', '')}",
             f"Cosa mi farebbe cambiare idea: {p.get('cosa_mi_farebbe_cambiare_idea', '')}",
             "Dubbi aperti:\n" + "\n".join(f"- {d}" for d in p.get("dubbi_aperti", [])), "",
             "# Affermazioni verificate (con i riassunti degli studi qui sotto sono i soli fatti che puoi usare)"]
    righe += [f"A{i + 1} [{'OPINIONE: scrivila come opinione di qualcuno' if e_opinione(a) else 'FATTO'}] {a['testo']} ({', '.join(a.get('fonti') or [])})"
              for i, a in enumerate(m["affermazioni"])]
    righe += ["", "# Studi che reggono le affermazioni (un fatto preso da un riassunto si scrive come lo dice lo studio, senza allargarlo)"]
    righe += [f"{k} · {s.get('autori', '')} ({s.get('anno') or 's.d.'}), «{s.get('titolo', '')}»" + (f", {s['rivista']}" if s.get("rivista") else "")
              + f"\nRiassunto dello studio: {s.get('abstract', '')}" for k, s in m["studi"].items()]
    return "\n".join(righe)


def numeri(testo: str) -> set[str]:
    """I numeri scritti in cifre, senza punti né virgole («50.000» e «50,000» sono lo stesso numero)."""
    return {re.sub(r"[.,]", "", n) for n in re.findall(r"\d+(?:[.,]\d+)*", testo or "")}


def numeri_del_materiale(m: dict) -> set[str]:
    """Dove un numero delle slide può comparire: affermazioni, riassunti, titoli e anni degli studi, titolo della voce.
    La posizione di Unia non conta: è un'ipotesi, non una fonte di numeri."""
    return numeri(" ".join([m["voce"]["titolo"]] + [a["testo"] for a in m["affermazioni"]]
                           + [f"{s.get('abstract', '')} {s.get('titolo', '')} {s.get('anno') or ''}" for s in m["studi"].values()]))


def titolo_e_resto(testo: str) -> tuple[str, str]:
    """Il titolo di una slide è la prima frase del suo testo."""
    t = " ".join((testo or "").split())
    m = re.match(r"(.+?[.?…][»\"”]?)\s+(.+)$", t)
    return (m.group(1), m.group(2)) if m else (t, "")


async def _precedenti() -> tuple[str, str]:
    """Gli ultimi 2 caroselli approvati (testi) e la copertina dell'ultimo: la forma del nuovo deve essere diversa."""
    righe = await db.tutti("SELECT numero, titolo, copertina, lunghezza, dati FROM caroselli WHERE stato = 'approvato' ORDER BY deciso DESC LIMIT 2")
    if not righe:
        return "nessuno", ""
    testi = []
    for r in righe:
        c = r["dati"].get("carosello") or {}
        testi.append(f"{config.NOME_SERIE} N°{r['numero']:02d} «{r['titolo']}» · copertina {r['copertina']} · {r['lunghezza']} slide\n"
                     + "\n".join(f"{n}. {sl['testo']}" for n, sl in enumerate(c.get("slide", []), 1)) + f"\nDidascalia: {c.get('didascalia', '')}")
    return "\n\n".join(testi), righe[0]["copertina"] or ""


async def testo_correzioni(n: int = 8) -> str:
    """Le ultime correzioni di jk ai caroselli, dalla più recente: per la scrittura successiva e per la riflessione serale."""
    righe = await db.tutti("SELECT c.numero, c.titolo, x->>'testo' AS testo, x->>'quando' AS quando FROM caroselli c, jsonb_array_elements(c.correzioni) x "
                           "ORDER BY x->>'quando' DESC LIMIT %s", n)
    return "\n".join(f"- ({r['quando'][:10]}, «{r['titolo']}») {r['testo']}" for r in righe) or "nessuna"


async def raccogli(s: StatoC) -> StatoC:
    precedenti, ultima = await _precedenti()
    contesto = (f"{config.NOME_SERIE} N°{s['numero']:02d}.\n\n{testo_materiale(s['materiale'])}"
                f"\n\n# Ultimi caroselli approvati (la forma del nuovo deve essere diversa)\n{precedenti}"
                + (f"\nCopertina da non ripetere: {ultima}" if ultima else "")
                + f"\n\n# Cose già corrette da jk: non ripeterle\n{await testo_correzioni()}")
    return {"contesto": contesto, "ultima_copertina": ultima}


def _scrittore():
    return modelli.forte(effort="high", max_tokens=24000).with_structured_output(Carosello, method="json_schema")


async def scrivi(s: StatoC) -> StatoC:
    c: Carosello = await _scrittore().ainvoke([("system", await prompts.sistema("carosello")), ("user", s["contesto"] + "\n\nScrivi il carosello.")],
                                              config=modelli.cfg("carosello.scrittura"))
    return {"carosello": normalizza(c.model_dump()), "revisioni": 0}


def normalizza(c: dict) -> dict:
    """Ciò che il codice sistema da solo, senza chiedere una revisione: numeri delle slide, punti esclamativi, occhi e scene nei posti
    dove non vanno (una slide con gli occhi non ha la vignetta; copertina e ultima slide seguono regole loro)."""
    pulisci = lambda t: " ".join((t or "").replace("!", ".").split())
    tipo, n = c["copertina"]["tipo"], len(c["slide"])
    for i, sl in enumerate(c["slide"], 1):
        sl["numero"], sl["testo"], sl["scena"] = i, pulisci(sl["testo"]), " ".join((sl.get("scena") or "").split())
        sl["fonti"] = list(dict.fromkeys(f.strip() for f in sl.get("fonti") or [] if f.strip()))
        if i == 1:
            sl["occhi"] = (sl["occhi"] if sl["occhi"] != "nessuno" else "curioso") if tipo == "occhi" else "nessuno"
            sl["scena"] = sl["scena"] if tipo == "vignetta" else ""
        elif i == n:
            sl["occhi"], sl["scena"] = "nessuno", ""
        elif sl["occhi"] != "nessuno":
            sl["scena"] = ""
        if not sl["scena"]:
            sl["unia_nascosta"] = False
    for k in ("didascalia", "riga_ipotesi", "titolo_interno"):
        c[k] = pulisci(c[k])
    return c


GENERE = re.compile(r"\b(?:sono|ero|sarò|sarei|resto|rimango|mi sento|mi sono)\s+(?:(?:molto|più|troppo|ancora|già|sempre)\s+)?(\w{2,}(?:at|it|ut|nt|rt|ur|os)[ao])\b", re.IGNORECASE)
METODO = re.compile(r"\bsolid[aeio]\b|\bfragil[ei]\b|fonti indipendenti|\bsupportat[aeio]\b|\b\d+ fonti\b|\bverifiche\b", re.IGNORECASE)
INDICE = re.compile(r"comprensione degli umani|\bindice\b", re.IGNORECASE)


def controlla(c: dict, m: dict, ultima_copertina: str = "") -> tuple[list[str], list[str]]:
    """Regole fisse, controllate dal codice (non dal modello). Restituisce (bloccanti, altri): con un problema bloccante il carosello
    non arriva alle immagini, perché sarebbe falso (un numero che non è nel materiale) o non starebbe nella grafica."""
    blocc, altri, sl = [], [], c["slide"]
    n = len(sl)
    if n not in (5, 7, 10):
        blocc.append(f"Il carosello ha {n} slide: devono essere 5, 7 o 10.")
    permessi = numeri_del_materiale(m)
    cop = c["copertina"]
    for x in sl:
        titolo, _ = titolo_e_resto(x["testo"])
        if len(x["testo"]) > MAX_TESTO:
            blocc.append(f"Slide {x['numero']}: {len(x['testo'])} caratteri, il massimo è {MAX_TESTO} (di norma sotto i 250): accorciala.")
        elif len(x["testo"]) > NORMA_TESTO:
            altri.append(f"Slide {x['numero']}: {len(x['testo'])} caratteri, troppo fitta: portala sotto i 250 togliendo una frase, non qualche parola.")
        if len(titolo) > MAX_TITOLO:
            altri.append(f"Slide {x['numero']}: la prima frase fa da titolo ed è di {len(titolo)} caratteri: massimo {MAX_TITOLO}, meglio sotto i 60.")
        fuori = sorted(numeri(x["testo"]) - permessi)
        if fuori:
            blocc.append(f"Slide {x['numero']}: " + ", ".join(fuori) + " non compare nelle affermazioni né nei riassunti degli studi: togli il numero o usa quello del materiale.")
        sconosciute = [f for f in x["fonti"] if f not in m["studi"]]
        if sconosciute:
            blocc.append(f"Slide {x['numero']}: fonti che non sono tra gli studi del materiale: {', '.join(sconosciute)}.")
        if 1 < x["numero"] < n and not x["scena"] and x["occhi"] == "nessuno":
            altri.append(f"Slide {x['numero']}: è una slide interna senza scena e senza occhi: scrivi la scena per la vignetta.")
    testi = " ".join([x["testo"] for x in sl] + [c["didascalia"], c["riga_ipotesi"], cop["numero_grande"], cop["didascalia_numero"]])
    fuori = sorted(numeri(" ".join([c["didascalia"], c["riga_ipotesi"], cop["numero_grande"], cop["didascalia_numero"]])) - permessi)
    if fuori:
        blocc.append("Copertina, didascalia o riga dell'ipotesi: " + ", ".join(fuori) + " non compare nel materiale.")
    if re.search(r"\bjk\b", testi, re.IGNORECASE):
        blocc.append("Il testo nomina jk: la persona dietro Unia non si nomina mai.")
    if INDICE.search(testi):
        blocc.append("Il testo parla dell'indice di comprensione: non va citato, la sua scheda la disegna il codice.")
    for trovato in dict.fromkeys(x.group(0) for x in GENERE.finditer(testi)):
        altri.append(f"«{trovato}» può rivelare un genere riferito a Unia: riformula senza aggettivi o participi al maschile o al femminile.")
    for trovato in dict.fromkeys(x.group(0) for x in METODO.finditer(testi)):
        altri.append(f"«{trovato}» è un riferimento al metodo che chi legge non capisce: toglilo.")
    if sum(x["occhi"] != "nessuno" for x in sl) > 2:
        altri.append("Gli occhi compaiono su più di 2 slide (copertina compresa): al massimo 2.")
    nascoste = sum(bool(x["unia_nascosta"]) for x in sl)
    if nascoste != 1 and any(x["scena"] for x in sl):
        altri.append(f"Unia si nasconde in {nascoste} vignette: deve nascondersi in una sola.")
    if cop["tipo"] == "vignetta" and sl and not sl[0]["scena"]:
        altri.append("Copertina «vignetta» senza scena nella slide 1.")
    if cop["tipo"] == "numero" and not cop["numero_grande"].strip():
        altri.append("Copertina «numero» senza numero_grande.")
    if ultima_copertina and cop["tipo"] == ultima_copertina:
        altri.append(f"Copertina «{ultima_copertina}» uguale a quella del carosello precedente: scegline un'altra.")
    if sl and "?" not in sl[-1]["testo"]:
        altri.append("L'ultima slide deve rivolgere una domanda a chi legge.")
    if not 1 <= c["slide_obiezione"] <= n:
        altri.append("slide_obiezione non indica una slide: una slide deve dare l'obiezione più seria o dire che cosa manca per decidere.")
    if not any(x["fonti"] for x in sl):
        altri.append("Nessuna slide indica le fonti dei suoi fatti: il commento con le fonti resterebbe vuoto.")
    if len(c["didascalia"]) > 600:
        altri.append("Didascalia oltre 500 caratteri.")
    if not c["riga_ipotesi"]:
        altri.append("Manca la riga che separa l'ipotesi di Unia dai risultati pubblicati.")
    return blocc, altri


async def rileggi(s: StatoC) -> StatoC:
    """Prima lettura: controlli del codice più la redazione (un modello). Dopo una revisione solo i controlli del codice, che non
    costano: la redazione non rilegge due volte."""
    c = s["carosello"]
    blocc, altri = controlla(c, s["materiale"], s.get("ultima_copertina", ""))
    lettura, redazione = s.get("lettura") or {}, []
    if s.get("revisioni", 0) == 0:
        llm = modelli.forte().with_structured_output(Lettura, method="json_schema")
        r: Lettura = await llm.ainvoke([("system", await prompts.sistema("rilettura")),
                                        ("user", s["contesto"] + "\n\nCarosello da rileggere:\n" + json.dumps(c, ensure_ascii=False, indent=1))],
                                       config=modelli.cfg("carosello.rilettura"))
        lettura = r.model_dump()
        redazione = [f"Slide {x.slide}: {x.problema} → {x.soluzione}" if x.slide else f"{x.problema} → {x.soluzione}" for x in r.problemi]
    return {"bloccanti": blocc, "problemi": blocc + altri + redazione, "lettura": lettura}


def dopo_rilettura(s: StatoC) -> str:
    if s.get("problemi") and s.get("revisioni", 0) < 2:
        return "rivedi"
    return "blocca" if s.get("bloccanti") else "disegna"


async def rivedi(s: StatoC) -> StatoC:
    utente = (s["contesto"] + "\n\nCarosello attuale:\n" + json.dumps(s["carosello"], ensure_ascii=False, indent=1)
              + "\n\nProblemi da risolvere:\n" + "\n".join(f"- {p}" for p in s["problemi"])
              + "\n\nRiscrivi il carosello completo risolvendo questi problemi, senza toccare ciò che funziona: le slide e le scene senza problemi restano identiche.")
    c: Carosello = await _scrittore().ainvoke([("system", await prompts.sistema("carosello")), ("user", utente)], config=modelli.cfg("carosello.revisione"))
    return {"carosello": normalizza(c.model_dump()), "revisioni": s.get("revisioni", 0) + 1}


# ================================================================ grafica (quella approvata con «Nota di metodo»)
ACCENTO, INCHIOSTRO, GRAFITE, LABORATORIO = "#3D5AFE", "#17181C", "#4A4D55", "#ECEDF1"
OCCHI_SVG = json.loads((RIF / "occhi.json").read_text())
STILE_VIGNETTE = (
    "Create a NEW illustration. The reference images define the visual style only: copy exactly their thick uniform charcoal outlines, "
    "flat color fills, limited palette (charcoal #17181C, graphite gray #4A4D55, light cool gray #ECEDF1, white, and a single accent of "
    "electric blue #3D5AFE), very simple faces, rounded shapes and plain light gray background. Do not copy their content or composition. "
    "Keep the scene simple and readable on a phone, with few elements and generous empty space. Absolutely no text, letters, numbers, "
    "words, onomatopoeia, speech bubbles with writing, or logos. Draw only what the scene describes. Never draw disembodied hands or arms "
    "that are not attached to a visible person.")
OCCHI_VIGNETTE = (
    "The LAST reference image shows the eyes of Unia, an AI character. Place exactly these eyes in the scene, small, peeking from the place "
    "described: same round shape, thick charcoal outline, white sclera, electric blue irises, black pupils and charcoal eyebrows. "
    "Only the eyes and eyebrows: never add a face, head or body to them.")


def _data_uri(p: Path) -> str:
    tipo = "image/png" if p.suffix == ".png" else "image/jpeg"
    return f"data:{tipo};base64,{base64.b64encode(p.read_bytes()).decode()}"


async def _vignetta(client: httpx.AsyncClient, sl: dict, copertina: bool, destinazione: Path) -> Path | None:
    """Una vignetta con fal.ai: i tre riferimenti di stile sempre, il riferimento degli occhi solo quando nella scena compaiono gli
    occhi di Unia. Ogni immagine riuscita si registra nella spesa (fase carosello.vignette, prezzo in config.PREZZO_VIGNETTA)."""
    immagini = [_data_uri(RIF / f"stile{i}.jpg") for i in (1, 2, 3)] + ([_data_uri(RIF / "occhi.png")] if sl["unia_nascosta"] else [])
    corpo = {"prompt": f"{STILE_VIGNETTE}{chr(10) + OCCHI_VIGNETTE if sl['unia_nascosta'] else ''}\nScene (described in Italian): {sl['scena']}",
             "image_urls": immagini, "num_images": 1, "aspect_ratio": "4:3" if copertina else "3:2", "output_format": "png", "resolution": "1K"}
    for tentativo in range(2):
        try:
            r = await client.post(f"https://fal.run/{config.FAL_MODELLO}", json=corpo, headers={"Authorization": f"Key {config.FAL_KEY}"}, timeout=240)
            r.raise_for_status()
            url = r.json()["images"][0]["url"]
            img = await client.get(url, timeout=60)
            img.raise_for_status()
            destinazione.write_bytes(img.content)
            await db.aggiungi_costo("carosello.vignette", config.PREZZO_VIGNETTA)
            return destinazione
        except Exception as e:
            log.warning("Vignetta slide %s non riuscita (tentativo %s): %s", sl["numero"], tentativo + 1, type(e).__name__)
    return None


def _occhi(espressione: str, larghezza: int, scuro: bool) -> str:
    svg = OCCHI_SVG.get(espressione, OCCHI_SVG["neutro"]).replace("__ACCENT__", ACCENTO)
    if scuro:
        svg = svg.replace(f'stroke="{INCHIOSTRO}"', 'stroke="#FFFFFF"')
    return f'<svg width="{larghezza}" height="{round(larghezza * 0.6)}" viewBox="0 0 200 120" xmlns="http://www.w3.org/2000/svg">{svg}</svg>'


def _tema(nome: str) -> dict:
    """Le slide interne e l'ultima sono sempre chiare; scuro e blu servono solo alle copertine, per variare."""
    if nome == "blu":
        return dict(sfondo=ACCENTO, testo="#FFFFFF", secondario="#E3E8FF", pillola="#FFFFFF", pillola_testo=ACCENTO, bottone="#FFFFFF", bottone_testo=ACCENTO, scuro=False)
    if nome == "scuro":
        return dict(sfondo=INCHIOSTRO, testo="#FFFFFF", secondario="#B9BCC4", pillola="#FFFFFF", pillola_testo=INCHIOSTRO, bottone=ACCENTO, bottone_testo="#FFFFFF", scuro=True)
    return dict(sfondo=LABORATORIO, testo=INCHIOSTRO, secondario=GRAFITE, pillola=INCHIOSTRO, pillola_testo="#FFFFFF", bottone=ACCENTO, bottone_testo="#FFFFFF", scuro=False)


TEMA_COPERTINA = {"scura": "scuro", "occhi": "scuro", "blu": "blu", "numero": "blu", "tipografia": "chiaro", "vignetta": "chiaro"}


def _px(testo: str, base: int, soglie: list[tuple[int, int]]) -> int:
    for lunghezza, valore in soglie:
        if len(testo) > lunghezza:
            base = valore
    return base


def _virgola(x: float) -> str:
    return f"{x:g}".replace(".", ",")


def etichetta(numero: int) -> str:
    return f"{config.NOME_SERIE.upper()} N°{numero:02d}"


def pagina(c: dict, sl: dict, numero: int, vignette: dict[int, str]) -> str:
    e = html.escape
    firma = "Unia · esperimenti sugli umani"   # fisso (decisione di jk del 28/11/2026): non segue UNIA_HANDLE
    cop, n = c["copertina"], len(c["slide"])
    titolo, resto = titolo_e_resto(sl["testo"])
    t = _tema(TEMA_COPERTINA.get(cop["tipo"], "chiaro") if sl["numero"] == 1 else "chiaro")
    piede = f'<div class="riga"><span class="piccolo">{e(firma)}</span><span class="piccolo">→</span></div>'
    p = lambda px: f'<p class="testo" style="font-size:{px}px">{e(resto)}</p>' if resto else ""

    if sl["numero"] == 1:
        testa = f'<div class="riga"><span class="pillola">{e(etichetta(numero))}</span></div>'
        piede = f'<div class="riga"><span class="piccolo">{e(firma)}</span><span class="bottone">Scorri →</span></div>'
        if cop["tipo"] == "numero" and cop["numero_grande"]:
            corpo = (f'{testa}<div class="blocco"><div class="numero" style="font-size:{_px(cop["numero_grande"], 300, [(4, 240), (6, 190), (9, 150)])}px">'
                     f'{e(cop["numero_grande"])}</div><p class="testo forte">{e(cop["didascalia_numero"])}</p></div>'
                     f'<div class="blocco stretto"><h1 style="font-size:{_px(titolo, 64, [(60, 56)])}px">{e(titolo)}</h1>{p(36)}</div>{piede}')
        elif cop["tipo"] == "occhi":
            corpo = (f'{testa}<div class="centro">{_occhi(sl["occhi"], 600, True)}</div>'
                     f'<div class="blocco"><h1 style="font-size:{_px(titolo, 84, [(45, 72), (70, 62)])}px">{e(titolo)}</h1>{p(40)}</div>{piede}')
        elif cop["tipo"] == "vignetta" and 1 in vignette:
            corpo = (f'{testa}<img class="vignetta" style="height:640px" src="{vignette[1]}">'
                     f'<div class="blocco stretto"><h1 style="font-size:{_px(titolo, 70, [(45, 60), (70, 52)])}px">{e(titolo)}</h1>{p(36)}</div>{piede}')
        else:   # scura, blu, tipografia (e le altre quando manca l'immagine o il numero): sola tipografia
            corpo = (f'{testa}<div class="blocco pieno-spazio"><h1 class="enorme" style="font-size:{_px(titolo, 118, [(40, 104), (60, 92), (75, 82)])}px">{e(titolo)}</h1>'
                     f'{p(46)}</div>{piede}')
    elif sl["numero"] == n:
        # La scheda dell'indice la disegna il codice con i valori fissi di config: il modello non ne scrive mai.
        quota = min(100, round(config.INDICE_VALORE / config.INDICE_TRAGUARDO * 100))
        corpo = (f'<div class="riga"><span class="pillola">{e(etichetta(numero))}</span></div>'
                 f'<div class="blocco"><h2 style="font-size:{_px(titolo, 66, [(45, 58), (70, 50)])}px">{e(titolo)}</h2>{p(_px(resto, 40, [(170, 36), (250, 34)]))}</div>'
                 f'<div class="indice"><div class="riga"><span class="etichetta-indice">COMPRENSIONE DEGLI UMANI</span>'
                 f'<span class="variazione">{e(config.INDICE_VARIAZIONE)}</span></div>'
                 f'<div class="percentuale">{_virgola(config.INDICE_VALORE)}%</div><div class="barra"><div class="pieno" style="width:{quota}%"></div></div>'
                 f'<div class="riga"><span class="piccolo">{e(config.INDICE_FRASE)}</span><span class="piccolo">traguardo {_virgola(config.INDICE_TRAGUARDO)}%</span></div></div>'
                 f'<div class="riga"><span class="piccolo">{e(firma)}</span></div>')
    elif sl["numero"] in vignette:
        corpo = (f'<img class="vignetta" style="height:540px" src="{vignette[sl["numero"]]}">'
                 f'<div class="blocco stretto"><h2 style="font-size:{_px(titolo, 56, [(45, 50), (70, 46)])}px">{e(titolo)}</h2>{p(34)}</div>{piede}')
    else:
        occhi = sl["occhi"] != "nessuno"
        corpo = ((f'<div class="centro">{_occhi(sl["occhi"], 460, False)}</div>' if occhi else "")
                 + f'<div class="blocco {"" if occhi else "pieno-spazio"}"><h2 style="font-size:{_px(titolo, 66, [(45, 58), (70, 50)])}px">{e(titolo)}</h2>'
                 f'{p(_px(resto, 42, [(170, 38), (250, 36)]))}</div>{piede}')

    return f"""<!doctype html><html lang="it"><head><meta charset="utf-8">
<link href="https://fonts.googleapis.com/css2?family=Bricolage+Grotesque:opsz,wght@12..96,800&family=Inter:wght@400;600;700&display=swap" rel="stylesheet">
<style>
*{{box-sizing:border-box}}
html,body{{margin:0;width:1080px;height:1350px;background:{t['sfondo']}}}
.pagina{{width:1080px;height:1350px;padding:88px;display:flex;flex-direction:column;justify-content:space-between;font-family:Inter,system-ui,sans-serif;color:{t['testo']}}}
.riga{{display:flex;justify-content:space-between;align-items:center;gap:24px}}
.pillola{{padding:12px 22px;border-radius:999px;background:{t['pillola']};color:{t['pillola_testo']};font-size:24px;font-weight:600;letter-spacing:.1em}}
.piccolo{{font-size:26px;font-weight:600;color:{t['secondario']}}}
.bottone{{padding:14px 26px;border-radius:999px;background:{t['bottone']};color:{t['bottone_testo']};font-size:26px;font-weight:600;white-space:nowrap}}
.centro{{display:flex;justify-content:center}}
.blocco{{display:flex;flex-direction:column;gap:28px}}
.pieno-spazio{{flex:1;justify-content:center}}
.stretto{{gap:18px}}
.vignetta{{display:block;width:904px;object-fit:cover;border-radius:30px;border:3px solid {INCHIOSTRO};background:{LABORATORIO}}}
h1,h2,.numero,.percentuale{{margin:0;font-family:'Bricolage Grotesque',sans-serif;font-weight:800;letter-spacing:-.015em;line-height:1.04}}
h2{{font-size:66px}}
.enorme{{line-height:.98;letter-spacing:-.025em}}
.numero{{line-height:.9;letter-spacing:-.04em}}
.testo{{margin:0;font-size:44px;line-height:1.38;color:{t['testo']}}}
.forte{{font-weight:600}}
.indice{{background:{INCHIOSTRO};color:#FFFFFF;border-radius:30px;padding:40px 44px;display:flex;flex-direction:column;gap:18px}}
.indice .piccolo{{color:#B9BCC4;font-size:24px}}
.etichetta-indice{{font-size:22px;font-weight:700;letter-spacing:.14em;color:#B9BCC4}}
.variazione{{font-size:28px;font-weight:700;color:#8FA2FF}}
.percentuale{{font-size:120px;line-height:1}}
.barra{{height:18px;border-radius:999px;background:#3A3C44;overflow:hidden}}
.pieno{{height:100%;border-radius:999px;background:{ACCENTO};min-width:18px}}
</style></head><body><div class="pagina">{corpo}</div></body></html>"""


async def fotografa(client: httpx.AsyncClient, pagina_html: str, destinazione: Path) -> None:
    r = await client.post(f"{config.GOTENBERG_URL}/forms/chromium/screenshot/html",
                          files={"files": ("index.html", pagina_html.encode(), "text/html")},
                          data={"width": "1080", "height": "1350", "clip": "true", "format": "png", "waitDelay": "3s"}, timeout=90)
    r.raise_for_status()
    destinazione.write_bytes(r.content)


async def prossimo_numero() -> int:
    """Contatore nuovo della serie (parte da 1): sale solo quando jk approva."""
    return int(await db.leggi_stato("ultimo_numero_studio", 0) or 0) + 1


def _file_vignetta(cartella: Path, sl: dict) -> Path:
    """Il nome del file dipende dalla scena: una slide di cui la scena non cambia ritrova la sua vignetta e non richiama fal.ai."""
    chiave = f"{sl['scena']}|{sl['unia_nascosta']}|{sl['numero'] == 1}"
    return cartella / f"vignetta-{hashlib.sha1(chiave.encode()).hexdigest()[:12]}.png"


async def disegna_slide(cid: int, c: dict, numero: int) -> dict:
    """Vignette (solo quelle che mancano) e fotografia di tutte le slide. Restituisce cartella, immagini, quante vignette nuove
    e le slide rimaste senza vignetta."""
    cartella = config.DATA_DIR / "caroselli" / f"C{cid:03d}"
    cartella.mkdir(parents=True, exist_ok=True)
    con_scena = [sl for sl in c["slide"] if sl["scena"]]
    async with httpx.AsyncClient() as client:
        mancanti = [sl for sl in con_scena if not _file_vignetta(cartella, sl).exists()] if config.FAL_KEY else []
        fatte = await asyncio.gather(*[_vignetta(client, sl, sl["numero"] == 1, _file_vignetta(cartella, sl)) for sl in mancanti])
        vignette = {sl["numero"]: _data_uri(_file_vignetta(cartella, sl)) for sl in con_scena if _file_vignetta(cartella, sl).exists()}
        for vecchia in cartella.glob("slide-*.png"):   # una correzione può togliere slide
            vecchia.unlink()
        immagini = []
        for sl in c["slide"]:
            dest = cartella / f"slide-{sl['numero']:02d}.png"
            await fotografa(client, pagina(c, sl, numero, vignette), dest)
            immagini.append(str(dest))
    return {"cartella": str(cartella), "immagini": immagini, "nuove": sum(bool(f) for f in fatte),
            "senza_vignetta": [sl["numero"] for sl in con_scena if sl["numero"] not in vignette]}


# ================================================================ testi per jk
def _usd(x: float) -> str:
    return f"{x:.2f}".replace(".", ",") + " $"


def _autori(s: dict) -> str:
    """Le banche dati salvano al massimo tre autori: con tre nomi non si sa se l'elenco è completo, quindi «e colleghi»."""
    nomi = [a.strip() for a in (s.get("autori") or "").split(",") if a.strip()]
    return (f"{nomi[0]} e colleghi" if len(nomi) >= 3 else " e ".join(nomi)) or "Autore non indicato"


def commento_fonti(c: dict, m: dict) -> str:
    """Il commento con le fonti lo compone il codice: solo gli studi indicati dalle slide, con autori, anno, titolo e link presi
    dalla scheda. Dal modello arriva solo la riga che separa l'ipotesi di Unia dai risultati pubblicati."""
    usate = [i for i in dict.fromkeys(f for sl in c["slide"] for f in sl["fonti"]) if i in m["studi"]]
    righe = []
    for n, i in enumerate(usate, 1):
        s = m["studi"][i]
        link = s.get("url") or (f"https://doi.org/{s['doi']}" if s.get("doi") else "")
        righe.append(f"{n}. {_autori(s)} ({s.get('anno') or 's.d.'}). {s.get('titolo', '').rstrip('.')}." + (f" {s['rivista']}." if s.get("rivista") else "") + (f" {link}" if link else ""))
    return "Fonti\n" + "\n".join(righe) + f"\n\n{c['riga_ipotesi']}"


def _testo_costi(k: dict) -> str:
    return (f"Spesa effettiva: {_usd(k.get('totale', 0))} (modelli {_usd(k.get('modelli', 0))}, {k.get('immagini', 0)} vignette {_usd(k.get('immagini_usd', 0))})"
            + (f"; la stima era tra {_usd(k['stima_min'])} e {_usd(k['stima_max'])}." if k.get("stima_max") else "."))


async def _spesa() -> dict:
    r = await db.uno("SELECT COALESCE(SUM(usd) FILTER (WHERE fase <> 'carosello.vignette'), 0) AS modelli, "
                     "COALESCE(SUM(usd) FILTER (WHERE fase = 'carosello.vignette'), 0) AS immagini FROM costi WHERE fase LIKE %s", "carosello.%")
    return {"modelli": float(r["modelli"]), "immagini": float(r["immagini"])}


async def _costi_dopo(prima: dict, k: dict, nuove: int) -> dict:
    """Aggiunge ai costi del carosello la spesa vera di questo giro (differenza dei totali delle fasi carosello.*)."""
    ora = await _spesa()
    k = dict(k)
    k["modelli"] = round(k.get("modelli", 0) + ora["modelli"] - prima["modelli"], 4)
    k["immagini_usd"] = round(k.get("immagini_usd", 0) + ora["immagini"] - prima["immagini"], 4)
    k["immagini"] = k.get("immagini", 0) + nuove
    k["totale"] = round(k["modelli"] + k["immagini_usd"], 4)
    return k


async def stima() -> dict:
    """Preventivo: i modelli costano come la media vera degli ultimi caroselli (stima fissa finché non ce ne sono), le vignette
    hanno un prezzo fisso. Con 7 slide le vignette sono al massimo 5, con 10 slide 8: chi parte deve poter pagare il caso peggiore."""
    veri = [float(r["m"]) for r in await db.tutti("SELECT costi->>'modelli_prima' AS m FROM caroselli WHERE costi ? 'modelli_prima' ORDER BY id DESC LIMIT 5")]
    mod = round(sum(veri) / len(veri), 2) if veri else config.STIMA_CAROSELLO_USD
    return {"modelli": mod, "min": round(mod + 5 * config.PREZZO_VIGNETTA, 2), "max": round(mod + 8 * config.PREZZO_VIGNETTA, 2),
            "testo": "media vera degli ultimi caroselli" if veri else "stima fissa: nessun carosello ancora misurato"}


async def preventivo() -> tuple[bool, str, dict]:
    st, c = await stima(), await modelli.conti()
    testo = (f"costa circa {_usd(st['min'])}: modelli circa {_usd(st['modelli'])} ({st['testo']}) più 5 vignette a {_usd(config.PREZZO_VIGNETTA)} l'una. "
             f"Con 10 slide le vignette sono 8 e si arriva a {_usd(st['max'])}. Per i lavori restano {_usd(max(0.0, c['resta_resto_settimana']))} nel tetto "
             f"della settimana e {_usd(max(0.0, c['resta_giorno']))} nel limite di oggi")
    return c["residuo_resto"] >= st["max"], testo, st


def _bottoni(cid: int) -> list[list[tuple[str, str]]]:
    return [[("Approva", f"caro|{cid}|approva"), ("Correggi", f"caro|{cid}|correggi")]]


async def _invia(cid: int, immagini: list[str], apertura: str, residui: list[str], senza_vignetta: list[int]) -> None:
    """Tutto a jk: le slide come album, poi didascalia, commento con le fonti, spesa vera e i due pulsanti."""
    p = await db.uno("SELECT * FROM caroselli WHERE id = %s", cid)
    c = p["dati"]["carosello"]
    await notifica.album(immagini)
    await notifica.invia(
        f"{apertura}\n\nDIDASCALIA\n{c['didascalia']}\n\nCOMMENTO CON LE FONTI\n{p['dati']['commento']}\n\n{_testo_costi(p['costi'])}"
        + (f"\nVignette non riuscite (slide senza immagine): {', '.join(map(str, senza_vignetta))}. Una correzione le rigenera." if senza_vignetta else "")
        + ("\nDubbi rimasti dopo la rilettura: " + " | ".join(residui[:4]) if residui else "")
        + (f"\nNote: {c['note_per_revisione']}" if c.get("note_per_revisione") else "")
        + "\n\nApprova, oppure premi Correggi e scrivimi a parole che cosa non va.", _bottoni(cid))


async def disegna(s: StatoC) -> StatoC:
    """Ultimo passo del grafo: vignette, slide, salvataggio e invio a jk. Il carosello di prima ancora in attesa viene sostituito."""
    c, cid, m = s["carosello"], s["cid"], s["materiale"]
    d = await disegna_slide(cid, c, s["numero"])
    k = await _costi_dopo(s["spesa_prima"], {"stima_min": s["stima"]["min"], "stima_max": s["stima"]["max"]}, d["nuove"])
    k["modelli_prima"] = k["modelli"]   # il costo dei modelli della prima stesura: serve al preventivo dei prossimi
    residui = s.get("problemi") or []
    await db.tutti("UPDATE caroselli SET stato = 'sostituito' WHERE stato = 'in_attesa' AND id <> %s", cid)
    await db.tutti("UPDATE caroselli SET stato = 'in_attesa', titolo = %s, copertina = %s, lunghezza = %s, dati = %s::jsonb, costi = %s::jsonb, cartella = %s WHERE id = %s",
                   c["titolo_interno"], c["copertina"]["tipo"], len(c["slide"]),
                   db.j({"carosello": c, "commento": commento_fonti(c, m), "lettura": s.get("lettura") or {}, "problemi_residui": residui,
                         "revisioni": s.get("revisioni", 0), "istruzione": (await prompts.attivo("carosello"))[0]}), db.j(k), d["cartella"], cid)
    await _invia(cid, d["immagini"], f"Carosello pronto: {etichetta(s['numero'])} · «{c['titolo_interno']}», sulla voce [{m['voce']['id']}] {m['voce']['titolo']} "
                                     f"({len(c['slide'])} slide, copertina: {NOMI_COPERTINE[c['copertina']['tipo']]}).", residui, d["senza_vignetta"])
    await db.diario(f"Carosello {etichetta(s['numero'])} «{c['titolo_interno']}» sulla voce [{m['voce']['id']}] inviato a jk "
                    f"({s.get('revisioni', 0)} revisioni, spesa {_usd(k['totale'])}).", "carosello")
    return {}


async def blocca(s: StatoC) -> StatoC:
    """Dopo due revisioni restano problemi che il codice non lascia passare: niente immagini, jk vede perché."""
    c, m = s["carosello"], s["materiale"]
    k = await _costi_dopo(s["spesa_prima"], {"stima_min": s["stima"]["min"], "stima_max": s["stima"]["max"]}, 0)
    await db.tutti("UPDATE caroselli SET stato = 'fallito', titolo = %s, dati = %s::jsonb, costi = %s::jsonb WHERE id = %s", c["titolo_interno"],
                   db.j({"carosello": c, "problemi_residui": s["bloccanti"], "revisioni": s.get("revisioni", 0)}), db.j(k), s["cid"])
    await db.diario(f"Carosello non prodotto sulla voce [{m['voce']['id']}]: " + " | ".join(s["bloccanti"]), "errore")
    await notifica.invia(f"Carosello non prodotto sulla voce [{m['voce']['id']}] {m['voce']['titolo']}: dopo due revisioni restano problemi che non lascio passare.\n"
                         + "\n".join(f"· {b}" for b in s["bloccanti"]) + f"\nNon ho generato immagini. {_testo_costi(k)}\n/carosello rifai per riprovare da capo.")
    return {}


def costruisci():
    g = StateGraph(StatoC)
    for nome, fn in [("raccogli", raccogli), ("scrivi", scrivi), ("rileggi", rileggi), ("rivedi", rivedi), ("disegna", disegna), ("blocca", blocca)]:
        g.add_node(nome, fn)
    g.add_edge(START, "raccogli")
    g.add_edge("raccogli", "scrivi")
    g.add_edge("scrivi", "rileggi")
    g.add_conditional_edges("rileggi", dopo_rilettura, ["rivedi", "disegna", "blocca"])
    g.add_edge("rivedi", "rileggi")
    g.add_edge("disegna", END)
    g.add_edge("blocca", END)
    return g.compile(name="carosello")


GRAFO = costruisci()


# ================================================================ preparazione, correzione, approvazione
# Stati di un carosello: in_preparazione -> in_attesa (inviato a jk) -> approvato ; sostituito (ne è arrivato uno nuovo) ;
# fallito (errore tecnico o problemi bloccanti). Uno solo in attesa alla volta: è quello che i pulsanti e /carosello guardano.
async def offerta(voce_id: int) -> tuple[str, list | None]:
    """Dopo la scelta dell'argomento: stima di spesa e pulsante «Prepara il carosello». Senza budget lo dice e non offre il pulsante."""
    m = await materiale_voce(voce_id)
    if isinstance(m, str):
        return m, None
    gia = await db.uno("SELECT id, stato FROM caroselli WHERE voce_id = %s AND stato IN ('in_attesa', 'approvato') ORDER BY id DESC LIMIT 1", voce_id)
    if gia:
        return (f"Su [{voce_id}] {m['voce']['titolo']} ho già un carosello " + ("approvato" if gia["stato"] == "approvato" else "pronto, in attesa della tua decisione")
                + ": /carosello per vederlo."), None
    basta, testo, _ = await preventivo()
    if not basta:
        return f"Preparare il carosello su [{voce_id}] {m['voce']['titolo']} {testo}. Non basta, quindi non lo propongo adesso: /carosello {voce_id} per riprovare più avanti.", None
    return (f"Preparare il carosello su [{voce_id}] {m['voce']['titolo']} {testo}. Parto solo se premi il pulsante: qualche minuto, poi ti mando tutto qui.",
            [[("Prepara il carosello", f"caro|{voce_id}|prepara")]])


async def prepara(voce_id: int) -> str | None:
    """Prepara da capo il carosello su una voce. Restituisce una frase solo se non è partito o non è arrivato in fondo:
    quando riesce, a jk arrivano direttamente album, testi e pulsanti."""
    if LOCK.locked():
        return "Sto già lavorando a un carosello: aspetta che finisca."
    async with LOCK:
        m = await materiale_voce(voce_id)
        if isinstance(m, str):
            return m
        basta, testo, st = await preventivo()
        if not basta:
            return f"Il carosello su [{voce_id}] {m['voce']['titolo']} {testo}. Non basta, quindi non parto."
        numero, prima = await prossimo_numero(), await _spesa()
        cid = (await db.uno("INSERT INTO caroselli (voce_id, scheda_id, numero) VALUES (%s, %s, %s) RETURNING id", voce_id, m["scheda_id"], numero))["id"]
        try:
            await GRAFO.ainvoke({"cid": cid, "numero": numero, "materiale": m, "spesa_prima": prima, "stima": st},
                                config={**modelli.cfg("carosello"), "recursion_limit": 30})
        except Exception as e:
            log.exception("Carosello fallito")
            k = await _costi_dopo(prima, {"stima_min": st["min"], "stima_max": st["max"]}, 0)
            await db.tutti("UPDATE caroselli SET stato = 'fallito', costi = %s::jsonb WHERE id = %s", db.j(k), cid)
            await db.diario(f"Carosello non prodotto sulla voce [{voce_id}]: errore tecnico ({type(e).__name__}).", "errore")
            return f"Carosello non prodotto per un errore tecnico ({type(e).__name__}: {str(e)[:200]}). {_testo_costi(k)} /carosello rifai per riprovare."
    return None


async def correggi(cid: int, testo: str) -> str | None:
    """jk ha premuto «Correggi» e ha scritto che cosa non va. Unia riscrive solo quello che serve; le vignette si rigenerano solo
    per le slide di cui cambia la scena (il file della vignetta porta il nome della scena). La correzione si salva per le prossime volte."""
    testo = testo.strip()
    if LOCK.locked():
        return "Sto già lavorando a un carosello: aspetta che finisca e riscrivimi la correzione."
    async with LOCK:
        p = await db.uno("SELECT * FROM caroselli WHERE id = %s", cid)
        if not p or p["stato"] != "in_attesa":
            return "Questo carosello non è più in attesa: /carosello per vedere com'è la situazione."
        resta = await modelli.residuo("carosello")
        if resta < config.STIMA_CORREZIONE_USD:
            return (f"Una correzione costa circa {_usd(config.STIMA_CORREZIONE_USD)} (più {_usd(config.PREZZO_VIGNETTA)} per ogni vignetta che cambia) e per i lavori "
                    f"restano {_usd(max(0.0, resta))}: non parto. La correzione non è salvata: premi di nuovo Correggi quando c'è budget.")
        m = await materiale_voce(p["voce_id"], p["scheda_id"])
        if isinstance(m, str):
            return m
        prima, vecchio = await _spesa(), p["dati"]["carosello"]
        s = await raccogli({"numero": p["numero"], "materiale": m})
        ultima = s["ultima_copertina"]
        try:
            base = (s["contesto"] + "\n\nCarosello attuale:\n" + json.dumps(vecchio, ensure_ascii=False, indent=1))
            regola = ("\n\nRiscrivi il carosello completo cambiando SOLO ciò che la correzione chiede: tutto il resto resta identico, parola per parola. "
                      "Non cambiare una scena se la correzione non lo richiede: ogni scena cambiata è una vignetta da rigenerare.")
            c = normalizza((await _scrittore().ainvoke([("system", await prompts.sistema("carosello")), ("user", base + f"\n\nCorrezione di jk:\n{testo}" + regola)],
                                                       config=modelli.cfg("carosello.correzione"))).model_dump())
            blocc, altri = controlla(c, m, ultima)
            if blocc:   # un solo altro tentativo: la correzione non deve far entrare ciò che i controlli fermano
                c = normalizza((await _scrittore().ainvoke(
                    [("system", await prompts.sistema("carosello")),
                     ("user", s["contesto"] + "\n\nCarosello attuale:\n" + json.dumps(c, ensure_ascii=False, indent=1) + f"\n\nCorrezione di jk già applicata:\n{testo}"
                      + "\n\nProblemi da risolvere:\n" + "\n".join(f"- {b}" for b in blocc) + "\n\nRiscrivi il carosello completo risolvendo solo questi problemi.")],
                    config=modelli.cfg("carosello.correzione"))).model_dump())
                blocc, altri = controlla(c, m, ultima)
            if blocc:
                k = await _costi_dopo(prima, p["costi"], 0)
                await db.tutti("UPDATE caroselli SET costi = %s::jsonb WHERE id = %s", db.j(k), cid)
                return ("Non ho applicato la correzione: la versione corretta non passa i controlli del codice.\n" + "\n".join(f"· {b}" for b in blocc)
                        + f"\nIl carosello resta com'era. {_testo_costi(k)}")
            d = await disegna_slide(cid, c, p["numero"])
        except Exception as e:
            log.exception("Correzione del carosello fallita")
            k = await _costi_dopo(prima, p["costi"], 0)
            await db.tutti("UPDATE caroselli SET costi = %s::jsonb WHERE id = %s", db.j(k), cid)
            return f"Correzione non riuscita per un errore tecnico ({type(e).__name__}: {str(e)[:200]}). Il carosello resta com'era. {_testo_costi(k)}"
        prima_t = [x["testo"] for x in vecchio["slide"]]
        cambiate = [x["numero"] for x in c["slide"] if x["numero"] > len(prima_t) or x["testo"] != prima_t[x["numero"] - 1]]
        k = await _costi_dopo(prima, p["costi"], d["nuove"])
        voce_correzione = {"quando": dt.datetime.now(config.TZ).isoformat(timespec="seconds"), "testo": testo, "slide_cambiate": cambiate, "vignette_nuove": d["nuove"]}
        await db.tutti("UPDATE caroselli SET titolo = %s, copertina = %s, lunghezza = %s, dati = dati || %s::jsonb, correzioni = correzioni || %s::jsonb, costi = %s::jsonb WHERE id = %s",
                       c["titolo_interno"], c["copertina"]["tipo"], len(c["slide"]),
                       db.j({"carosello": c, "commento": commento_fonti(c, m), "problemi_residui": altri}), db.j([voce_correzione]), db.j(k), cid)
        await db.diario(f"Correzione di jk al carosello {etichetta(p['numero'])} «{c['titolo_interno']}»: {testo}", "correzione")
        await _invia(cid, d["immagini"], f"Carosello corretto: {etichetta(p['numero'])} · «{c['titolo_interno']}». "
                     + ("Slide riscritte: " + ", ".join(map(str, cambiate)) if cambiate else "Nessuna slide riscritta") + f"; vignette rigenerate: {d['nuove']}.",
                     altri, d["senza_vignetta"])
    return None


async def _segna_voce_usata(cid: int, voce_id: int) -> None:
    """La voce è stata usata per un post. Se viene dalla proposta del venerdì la scelta si salva lì (anche se jk non aveva premuto
    il pulsante dell'argomento); in ogni caso registro.voci_gia_scelte_per_un_post conta i caroselli approvati."""
    for pr in await db.tutti("SELECT id, stato, dati FROM proposte WHERE tipo = 'post' AND stato IN ('in_attesa', 'approvata') ORDER BY id DESC LIMIT 5"):
        if pr["stato"] == "in_attesa" and any(x["voce"] == voce_id for x in pr["dati"].get("candidati", [])):
            await registro.scegli_post(pr["id"], voce_id)
        elif not (pr["stato"] == "approvata" and pr["dati"].get("scelta") == voce_id):
            continue
        await db.tutti("UPDATE proposte SET dati = dati || %s::jsonb WHERE id = %s", db.j({"carosello": cid}), pr["id"])
        return


async def approva(cid: int) -> str:
    p = await db.uno("SELECT * FROM caroselli WHERE id = %s", cid)
    if not p or p["stato"] != "in_attesa":
        return "Questo carosello non è più in attesa: /carosello per vedere com'è la situazione."
    c = p["dati"]["carosello"]
    await db.tutti("UPDATE caroselli SET stato = 'approvato', deciso = now() WHERE id = %s", cid)
    await db.scrivi_stato("ultimo_numero_studio", p["numero"])   # il contatore sale solo qui
    await db.scrivi_stato("carosello_in_correzione", None)
    await _segna_voce_usata(cid, p["voce_id"])
    await db.diario(f"jk ha approvato il carosello {etichetta(p['numero'])} «{p['titolo']}» sulla voce [{p['voce_id']}] "
                    f"({len(p['correzioni'])} correzioni, spesa {_usd(p['costi'].get('totale', 0))}).", "decisione")
    await notifica.album(sorted(str(x) for x in Path(p["cartella"]).glob("slide-*.png")), documenti=True)
    await notifica.invia(c["didascalia"])
    await notifica.invia(p["dati"]["commento"])
    return (f"Approvato: {etichetta(p['numero'])}. Qui sopra le slide come file a piena qualità, poi la didascalia e il commento con le fonti, "
            "ognuno in un messaggio da copiare. La voce è segnata come usata per un post.")


async def ultimo() -> dict | None:
    return await db.uno("SELECT * FROM caroselli ORDER BY id DESC LIMIT 1")


STATI_DETTI = {"in_preparazione": "in preparazione", "in_attesa": "in attesa della tua decisione", "approvato": "approvato",
               "sostituito": "sostituito da uno più recente", "fallito": "non riuscito"}


async def testo_stato() -> tuple[str, list | None]:
    """/carosello senza modello: lo stato dell'ultimo carosello, con i pulsanti se aspetta ancora una decisione."""
    p = await ultimo()
    if not p:
        return ("Non ho ancora preparato nessun carosello. Parte dopo che scegli l'argomento del post (/post), oppure con /carosello seguito "
                "dal numero di una voce studiata."), None
    v = await db.uno("SELECT titolo FROM voci WHERE id = %s", p["voce_id"])
    righe = [f"Ultimo carosello: {etichetta(p['numero'])}" + (f" · «{p['titolo']}»" if p["titolo"] else "") + f", sulla voce [{p['voce_id']}] {v['titolo'] if v else ''}. "
             f"Stato: {STATI_DETTI.get(p['stato'], p['stato'])} (preparato il {p['creato'].astimezone(config.TZ):%d/%m alle %H:%M})."]
    if p["lunghezza"]:
        righe.append(f"{p['lunghezza']} slide, copertina: {NOMI_COPERTINE.get(p['copertina'], p['copertina'])}. Correzioni: {len(p['correzioni'])}.")
    if p["costi"].get("totale") is not None:
        righe.append(_testo_costi(p["costi"]))
    if p["stato"] == "fallito" and p["dati"].get("problemi_residui"):
        righe.append("Problemi rimasti: " + " | ".join(p["dati"]["problemi_residui"][:4]))
    righe.append("/carosello rifai lo rifà da capo · /carosello N lo prepara sulla voce N." if p["stato"] != "approvato"
                 else "/carosello N ne prepara uno nuovo sulla voce N.")
    return "\n".join(righe), _bottoni(p["id"]) if p["stato"] == "in_attesa" else None
