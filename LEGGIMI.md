# Unia · assistente di ricerca (LangGraph)

## Come funziona
1. **Chat.** Parli con Unia su Telegram di qualsiasi argomento. Ha una base di conoscenza e una posizione su ogni voce studiata.
2. **Contraddittorio.** Unia può contraddirti su un fatto solo con una fonte appena recuperata, una voce della base o un ragionamento controllabile. Se risponde senza aver consultato fonti e contraddice o cita dati, il codice aggiunge una nota e mette l'affermazione in coda di verifica.
3. **Riflessione (23:30).** Rilegge la giornata: propone lezioni, aggiorna il peso dei temi di cui avete parlato, sceglie le tue affermazioni da mettere alla prova.
4. **Studio (03:00).** Scrive le schede in coda e verifica le affermazioni sugli studi.
5. **Resoconto (09:30).** Un solo messaggio con ciò che è successo di notte.

## Una scheda con posizione
voce → domanda e query → fonti scelte per pertinenza → scheda → verifica di ogni affermazione sugli abstract → posizione di Unia.
Lo decide il codice, non il modello. La posizione è:
- **solida** se gli argomenti poggiano su almeno 3 fonti indipendenti con peso 4 (meta-analisi 3, revisione 2, studio 1, istituto 1) e almeno un'affermazione è sostenuta da due gruppi di ricerca diversi;
- **indiretta** se gli studi trovati non parlano direttamente della voce;
- **fragile** negli altri casi.

Ogni tesi ha anche un **riassunto** di una riga, capibile al primo ascolto, scritto nella stessa risposta della tesi. Un controllo
automatico (prima il codice: una riga, al massimo 30 parole, le cautele della tesi conservate; poi un verificatore) controlla che non
dica nulla che la tesi non dice e che non sia più sicuro di lei. Se non passa viene riscritto una volta (2 tentativi in tutto, dal 17/11/2026); poi resta vuoto e vale la tesi.
Per le voci studiate prima del 17/11/2026: `docker exec unia python -c "import asyncio, db, studio; asyncio.run(db.apri()); print(asyncio.run(studio.compila_riassunti()))"` (costa qualche centesimo a voce).

## Temi e crescita
- Ogni sera i temi della chat ricevono un segnale da 1 a 3. Il peso si somma e cala del 10% per ogni giorno senza parlarne. Oltre 5 il tema diventa una voce da studiare.
- Ogni scheda può mettere in coda fino a 2 argomenti nuovi a cui porta (crescita autonoma). Dal 26/11/2026 entrano in coda **senza area**:
  la sceglie il modello quando li studia, guardando il titolo. L'istruzione `query` (versione 2) dice che l'argomento è il titolo della voce;
  la riga «Da dove nasce la voce» è solo la provenienza. Prima ereditavano l'area della voce madre e la ricerca restava nel suo campo
  (la voce 57 sugli studi clinici era stata studiata sui test di Bell). `/rifai` funziona anche su una voce con l'area vuota.
- La crescita autonoma (voci nate da temi e collegamenti, verifiche delle affermazioni) spende al massimo **0,50 $ a notte**
  (`UNIA_QUOTA_AUTONOMA_NOTTE_USD`), dentro la parte dei lavori: così il tetto si distribuisce sulla settimana.

## Tarature del processo di studio (dal 22/11/2026)
Fino al 26/11/2026 si chiamavano «esperimenti». Il nome è cambiato in tutto ciò che leggono jk e Unia, perché «esperimento» resta ai
post di Instagram e alle future simulazioni. Nel codice e nei dati restano i nomi di prima, senza migrazioni: modulo `esperimenti.py`,
tabella `esperimenti`, tipo di proposta e tipo del diario `esperimento`, chiave `esperimento` nelle misure delle schede, `dati/esperimenti.json`.
Le righe del diario scritte prima del 26/11 dicono ancora «Esperimento 1»: è la taratura 1.

Unia può cambiare **una** variabile del proprio studio su poche schede e confrontare il risultato con una previsione scritta prima.
Non può farlo da sola: propone una taratura nella riflessione della sera (al massimo una), e parte solo se premi **Approva**.
- **Le variabili** (elenco chiuso in `esperimenti.VARIABILI`, solo verso il più severo): la verifica (da normale a **severa**: la variante
  è una versione non attiva dell'istruzione `verifica`, scritta con jk); la **soglia di pertinenza** (il fattore `fonti.FATTORE_SOGLIA`,
  0,6 della media delle cinque fonti migliori, al massimo 0,8); le **fonti per scheda** (`fonti.MAX_FONTI`, 16, al massimo 20).
  Non si toccano mai: tetto di spesa e quota della notte, `MIN_FONTI_INDIPENDENTI`, `MIN_PESO_PROVE`, la regola di solidità, i modelli.
- **La proposta** contiene variabile, valore di adesso e nuovo, numero di schede (2-5), previsione su almeno tre misure, almeno due
  spiegazioni rivali, spesa in più (la calcola il codice: sovrapprezzo delle schede, riserva per quelle che potrebbero fallire, eventuale
  scheda rifatta). Nessuna proposta se ce n'è già una in attesa o in corso, o se la coda della crescita autonoma è vuota.
- **Lo svolgimento**: vale solo per le schede della crescita autonoma delle 3:00. `/studia`, `/rifai` e la verifica delle tesi restano
  normali. Il valore cambiato viaggia con la singola scheda: finite le schede previste, dopo un riavvio o dopo `/taratura ferma` lo
  studio è di nuovo normale senza fare nulla. Una scheda fallita non conta, ma resta registrata con motivo e costo. Dopo 7 notti senza
  finire la taratura si chiude come «non conclusa». Ogni scheda lo dichiara nel diario, nelle sue misure e in `/voce`.
- **Verifica severa**: il verificatore deve riportare tra virgolette la frase dell'abstract. Il codice controlla che compaia davvero in uno
  degli abstract citati (senza badare a maiuscole e spazi): se no, l'affermazione scende da «supportata» a «parziale» e si conta a parte
  («senza citazione trovata»).
- **Le misure** di ogni scheda (colonna `schede.misure`): fonti trovate, in tema, scelte; affermazioni sostenute, riformulate, scartate;
  fonti indipendenti, peso, convergenza, etichetta, costo. Per le schede di prima del 22/11 fonti trovate e in tema mancano.
- **Il confronto** (alla prima riflessione dopo l'ultima scheda, scritto nel diario con tipo `esperimento`): media delle schede
  della taratura, media delle ultime schede normali in pari numero, e minimo, massimo e media delle ultime 10 normali. Se una misura
  resta dentro quell'intervallo l'esito è «dentro la variazione normale, nessun indizio»; Unia può dire che una spiegazione regge solo
  per le misure che ne escono. Le schede trattano argomenti diversi: è un indizio, non una prova.
- **Scheda rifatta** (solo se la proposta lo chiede): una voce già studiata si rifà a parte con la variabile cambiata. Si paga con i
  lavori come `/rifai`, fuori dalla quota della notte; non sostituisce la scheda della base. Si legge in `/taratura`.
- **Rendere stabile un cambio**: solo dopo la chiusura, con una proposta separata. Se approvi, il valore si salva nel database
  (verifica: versione attiva; soglia e fonti: `stato.parametri_studio`), mai nel file `.env`. Per tornare indietro:
  `/ripristina verifica` oppure `/taratura ripristina`.
- `/taratura` dice a che punto è; `/taratura ferma` la interrompe subito. `/esperimento` funziona ancora come sinonimo.

## Proposta del venerdì per il post (dal 26/11/2026)
Ogni venerdì, **dentro il resoconto delle 9:30** (non un messaggio in più; parte anche dopo una notte vuota), Unia propone 3 argomenti per
il post di Instagram del lunedì. Dopo la tua scelta ti dice quanto costa preparare il carosello e ti offre il pulsante per farlo (vedi sotto).
- **Candidati**: le voci con una scheda scritta negli ultimi 7 giorni, mai scelte per un post. Se le solide sono almeno 3 il modello vede
  solo quelle (lo decide il codice), altrimenti tutte.
- **Per ogni argomento**: numero e titolo della voce, etichetta di solidità (le mette il codice dal database) e una riga sul perché può
  fermare chi scorre (la scrive il modello, istruzione `post_argomenti`). Voci inventate o ripetute vengono scartate dal codice.
- **Spesa**: una sola chiamata a Sonnet, fase `post.proposta`, pagata con i lavori (stima `UNIA_STIMA_POST_USD`, 0,05 $). Se il residuo
  dei lavori non basta, niente chiamata e una riga che lo dice.
- **Scelta**: un pulsante per argomento. Si salva nella tabella `proposte` con tipo `post` (`dati.scelta` = voce, `dati.scelta_il` = data,
  `dati.per_lunedi`, `dati.candidati`), quindi arriva nell'osservatorio in `dati/proposte.json`. Stati: `in_attesa`, `approvata` (scelta
  fatta), `sostituita` (è arrivata una proposta nuova, oppure una seconda scelta per lo stesso lunedì). La tabella `post` è l'archivio
  del sistema precedente e non c'entra.
- Non sono proposte di Unia sul proprio processo: non passano da `proposte.decidi`, la riflessione non le conta tra le rifiutate e nel
  diario hanno il tipo `post` (la scelta di jk è una `decisione`).
- `/post` mostra l'ultima scelta e la proposta aperta con i pulsanti, senza spesa. `/post nuova` rifà la proposta (una chiamata).
- Il codice sta in `registro.py` (`proponi_post`, `scegli_post`, `testo_post`).

## Spesa: tetto settimanale (dal 18/11/2026)
- Un solo tetto: **8 $ ogni 7 giorni**, tutto compreso (`UNIA_TETTO_SETTIMANALE_USD`). Si contano gli ultimi 7 giorni (finestra mobile),
  ma mai prima di `UNIA_INIZIO_TETTO` (19/11/2026): la spesa di prima non blocca nulla.
- Diviso in **2 $ per la chat** (`UNIA_RISERVA_CHAT_SETTIMANA_USD`) e **6 $ per i lavori**: `/studia`, `/rifai`, crescita autonoma,
  verifiche, riflessione. Una parte non può consumare l'altra. `/budget N` aggiunge N $ ai lavori per i 7 giorni successivi.
- **Limite di sicurezza**: chat e lavori insieme al massimo **2 $ al giorno** (`UNIA_LIMITE_GIORNO_USD`), perché una giornata non bruci la settimana.
- **Eccezione per l'elenco iniziale** (fasi `base.*`): finché ci sono voci iniziali in coda è fuori dal tetto settimanale e dal limite
  del giorno, con un limite suo di **3,5 $ al giorno** (`UNIA_TETTO_BASE_GIORNO_USD`); lo studio notturno ne fa 10 per notte (`UNIA_VOCI_PER_NOTTE`).
  Quando la coda iniziale è vuota Unia lo scrive su Telegram, segna la data (`stato.base_completa`) e dal giorno dopo le fasi `base.*`
  contano nei lavori. `/stato`, `/costo`, `/budget` e il resoconto del mattino mostrano a parte la spesa della base finché è fuori tetto.
- Chi paga: voci dell'elenco iniziale → `base.*`; `/studia`, `/rifai` e voci chieste da jk → `richiesta.*`; temi e collegamenti → `autonomo.*`.
- La riflessione delle 23:30 parte solo se quel giorno c'è stata chat o ci sono schede nuove (altrimenti lo scrive nel log); `/rifletti` la forza.
- **Preventivo**: una scheda costa la media reale delle ultime 10 schede riuscite (finché non ce ne sono 3, la stima fissa di 0,50 $).
  `/studia` e `/rifai` partono solo se quello che resta (nella settimana e nel limite del giorno) basta; altrimenti non partono e la voce resta
  in coda, segnata come rimandata. Lo studio notturno prende per prime le voci chieste da jk, anche con la base in pausa. Una voce iniziata arriva sempre in fondo.
- Finita la parte della chat (della settimana o del giorno), Unia risponde senza modello con lo stato dei lavori (lo stesso testo di `/stato`).
- La tabella `costi` registra anche l'ora (colonna `ora`; -1 per le spese di prima del 17/11/2026). `/costo` mostra la spesa di oggi per ora.

## Cache della chat (dal 18/11/2026)
- Ordine fisso della richiesta: strumenti e istruzioni (identità, manuale, compito, orari e regole della spesa) con un punto di cache;
  poi lo storico; poi l'ultimo messaggio di jk con un punto di cache. Il messaggio di jk è fatto di due blocchi: le sue parole e la nota
  del sistema con il contesto del momento (ora, base, spesa, temi, affermazioni, verifiche, diario accorciato). Si salva nello storico
  esattamente così: lo storico non cambia mai e al turno dopo si rilegge tutto dalla cache.
- Contesto di circa 1.500 token. Il diario mostra le ultime 48 ore dal più recente: le schede in una riga per giorno, le altre voci
  accorciate a 200 caratteri, al massimo circa 900 token. In testa, sempre, uno spazio fisso con le schede dell'ultima notte
  di studio e l'ultima riflessione (circa 300 token, tolti dal limite del diario). Se non ci sta tutto escono per primi gli errori tecnici e le proposte già
  gestite, per ultimi le correzioni di jk, le decisioni e gli errori di ragionamento di Unia. Il testo completo: strumento `leggi_diario`.
- Durata 5 minuti: jk scrive di solito a pochi minuti di distanza e ogni lettura la rinnova (misura del 17/11: 10 intervalli su 11 sotto i 5 minuti).
- Prezzi: lettura dalla cache 0,05 volte l'input su Opus 5.5 e Sonnet 5.5, scrittura 1,25 volte (5 minuti) o 2 volte (1 ora).
  Ogni chiamata ai modelli scrive nel log una riga «Costo …» con input normale, cache letta e scritta, output (ragionamento compreso) e dollari.

## Controlli del codice sulla chat (senza modello)
- Ogni DOI o link citato deve venire da uno strumento della conversazione o da una scheda della base: se no, nota in coda e riga nel diario.
- Se Unia scrive di aver annotato nel diario, registrato un dubbio, proposto una lezione o cambiato una posizione senza averlo fatto
  in quel messaggio, il codice aggiunge una nota in coda.

## Caroselli di Instagram (dal 28/11/2026)
Quando scegli l'argomento del post, Unia prepara da sola il carosello e te lo manda su Telegram. La pubblicazione su Instagram resta manuale.
- **Quando parte**: dopo la scelta con il pulsante del venerdì arriva la stima di spesa (modelli più vignette) con il pulsante
  «Prepara il carosello». Parte solo se lo premi e se il budget dei lavori copre il caso peggiore (10 slide). `/carosello` mostra lo stato
  dell'ultimo, `/carosello rifai` lo rifà da capo, `/carosello 50` lo prepara sulla voce 50 (dice la stima e parte, come `/rifai`).
- **Materia prima**: solo la voce scelta. La sua posizione (tesi, argomenti, obiezione più forte, dubbi, cosa farebbe cambiare idea), le
  affermazioni della scheda con esito «supportata» o «parziale» e i riassunti (abstract) degli studi che le reggono. Un'affermazione
  parziale o di livello «interpretazione» arriva al modello segnata come OPINIONE; la tesi di Unia come ipotesi.
- **Passi** (grafo in `caroselli.py`): scrittura (Opus) → rilettura (controlli del codice più una rilettura del modello) → al massimo due
  revisioni → vignette con fal.ai → fotografia delle slide con Gotenberg → invio.
- **Controlli del codice** (`caroselli.controlla`). Bloccano il carosello, senza generare immagini, se restano dopo due revisioni: un numero
  in cifre che non compare nelle affermazioni né nei riassunti; slide che non sono 5, 7 o 10; una slide oltre 300 caratteri; fonti che non
  sono nella scheda; «jk» o l'indice di comprensione nel testo. Chiedono una revisione ma non bloccano: una slide oltre 260 caratteri, prima frase (il titolo) oltre 90
  caratteri, parole che possono rivelare un genere, parole del metodo («solida», «fragile», «3 fonti»), occhi su più di 2 slide, copertina
  uguale alla precedente, ultima slide senza domanda. I numeri scritti a parole («decine di migliaia») il codice non li vede: li guarda la rilettura.
- **Commento con le fonti**: lo compone il codice dagli studi che le slide dichiarano di usare (autori, anno, titolo, link presi dalla scheda).
  Dal modello arriva solo la riga che separa l'ipotesi di Unia dai risultati pubblicati. Le banche dati salvano al massimo tre autori: con tre
  nomi il commento scrive «Primo Autore e colleghi».
- **Grafica**: 1080×1350, piede fisso «Unia · esperimenti sugli umani» (non segue `UNIA_HANDLE`), etichetta «STUDIO N°01» (nome in `UNIA_NOME_SERIE`; il contatore sale solo quando approvi), slide interne chiare con
  una vignetta ciascuna, tranne al massimo 2 con gli occhi; copertina a scelta tra scura, scura con occhi, blu, sola tipografia chiara, vignetta
  grande, numero grande. Ultima slide: una domanda e la scheda dell'indice «Comprensione degli umani» con valori fissi (`UNIA_INDICE_*` in
  `config.py`: 0,7%, +0,0, traguardo 5%). La scheda la disegna il codice: il modello non parla mai dell'indice.
- **Approva / Correggi**: ti arrivano le slide come album, la didascalia, il commento con le fonti, la spesa vera e due pulsanti. Dopo
  «Correggi» il tuo messaggio successivo è la correzione (non va alla chat; `/carosello annulla` per lasciar perdere): Unia riscrive solo ciò
  che serve e rimanda tutto. Una vignetta si rigenera solo se cambia la scena della sua slide. Con «Approva» arrivano le slide come file a
  piena qualità, poi didascalia e commento in due messaggi da copiare, e la voce è segnata come usata per un post.
- **Imparare**: ogni correzione e il testo approvato restano nella tabella `caroselli`. La scrittura successiva riceve gli ultimi 2 caroselli
  approvati e le ultime 8 correzioni («cose già corrette da jk: non ripeterle»). La riflessione serale vede le ultime correzioni e, se una si
  ripete, può proporre una lezione per il manuale con il solito giro di Approva / Rifiuta.
- **Costi**: fasi `carosello.*` (scrittura, rilettura, revisione, correzione, vignette), pagate con i lavori dentro il tetto. Una vignetta
  costa 0,08 $ (listino fal.ai del 28/11/2026, `UNIA_PREZZO_VIGNETTA`); il numero di immagini è salvato con il carosello. Stima sempre prima
  (media vera dei modelli degli ultimi caroselli, 0,60 $ finché non ce ne sono), spesa vera dopo.
- **Istruzioni**: `carosello` (versione 3 sul server: slide più corte) e `rilettura` (versione 2). `/prompt carosello` per leggerla; `/ripristina carosello` torna alla versione precedente.
- **Dove stanno i file**: `dati/caroselli/C001/…` (slide e vignette; non vanno su GitHub). Testi, scene, stato, correzioni e costi sono
  nell'osservatorio in `dati/caroselli.json`.

## Sicurezza del server
Il server ha due controlli automatici (Sentinella e Revisore) che guardano e avvisano senza correggere nulla. Il loro codice e le loro regole non fanno parte di questa copia pubblica.

## Comandi Telegram
/base [pausa|riprendi] · /voce N · /studia argomento · /studia N · /rifai N · /temi · /tema nome · /tesi · /budget [N] ·
/taratura [ferma|ripristina] (sinonimo: /esperimento) · /post [nuova] · /carosello [rifai|N|annulla] · /manuale · /rifletti · /prompt [nome] · /ripristina nome · /nuova · /costo · /stato · /sicurezza

## Cartelle
- `app/` il codice: `bot.py` (Telegram e orari), `conversazione.py` (chat e contraddittorio), `studio.py` (schede e verifica delle tesi),
  `registro.py` (temi, coda, budget, proposta del venerdì per il post), `fonti.py` (banche dati), `esperimenti.py` (tarature del processo di studio), `riflessione.py`, `prompts.py`, `memoria.py`, `db.py`, `config.py`.
  `caroselli.py` (caroselli di Instagram: scrittura, controlli, grafica, approvazione e correzioni). `sicurezza.py` (legge i file di Sentinella e Revisore per `/sicurezza` e per il resoconto).
- `app/risorse/voci_iniziali.json` l'elenco iniziale · `app/risorse/opere.json` le opere di riferimento per area.
- `dati/IDENTITA.md` l'identità di Unia: modificabile in qualsiasi momento.
- `compose.yml` avvia `unia` (il bot), `unia-gotenberg` e `unia-db` (Postgres + pgvector).

## Cambiare l'identità
    nano /opt/unia/dati/IDENTITA.md
    cd /opt/unia && docker compose restart unia

## Comandi utili sul server
    cd /opt/unia
    docker compose logs -f unia        # cosa sta facendo (Ctrl+C per uscire)
    tail -f dati/log/unia.log          # lo stesso, dal file che sopravvive ai riavvii (un file al giorno, tenuti 14 giorni)
    docker compose restart unia        # riavvio
    docker compose up -d --build       # dopo aver aggiornato il codice

Nei log, la riga `Fonti: N trovate, N in tema (soglia X), N scelte` dice come è andata ogni ricerca.

## Archivio del sistema precedente
Le tabelle `intuizioni`, `lenti` e `post` (Atlante) restano nel database ma non vengono più usate. I caroselli nuovi stanno nella tabella `caroselli`.
