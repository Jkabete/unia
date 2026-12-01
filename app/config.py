"""Configurazione di Unia: variabili d'ambiente, modelli, aree della conoscenza."""
import datetime as dt
import json
import os
from pathlib import Path
from zoneinfo import ZoneInfo

TZ = ZoneInfo("Europe/Rome")
RISORSE = Path(__file__).parent / "risorse"


def env(nome: str, predefinito: str = "") -> str:
    return os.environ.get(nome, predefinito).strip()


# Accessi
TELEGRAM_TOKEN = env("TELEGRAM_BOT_TOKEN")
CHAT_ID = int(env("TELEGRAM_CHAT_ID", "0") or 0)
DATABASE_URL = env("DATABASE_URL", "postgresql://unia:unia@unia-db:5432/unia")
OPENALEX_API_KEY = env("OPENALEX_API_KEY")
CORE_API_KEY = env("CORE_API_KEY")  # facoltativa, gratuita su core.ac.uk
S2_API_KEY = env("SEMANTIC_SCHOLAR_API_KEY")  # facoltativa: senza chiave Semantic Scholar viene saltato
# Istituti di ricerca e statistica consultati con la ricerca web (solo questi domini). Vuoto = disattivato.
ISTITUTI = [d.strip() for d in env("UNIA_ISTITUTI", "istat.it,ec.europa.eu,oecd.org,pewresearch.org,who.int,ourworldindata.org,"
            "eurofound.europa.eu,worldvaluessurvey.org,news.gallup.com,censis.it,ilo.org,unesco.org,apa.org,iss.it").split(",") if d.strip()]
LANGFUSE_ATTIVO = bool(env("LANGFUSE_PUBLIC_KEY") and env("LANGFUSE_SECRET_KEY"))

# Regola delle prove, applicata dal codice: una posizione è "solida" solo se le fonti che la reggono la rispettano.
MIN_FONTI_INDIPENDENTI = int(env("UNIA_MIN_FONTI_INDIPENDENTI", "3"))  # gruppi di ricerca diversi
MIN_PESO_PROVE = int(env("UNIA_MIN_PESO_PROVE", "4"))  # meta-analisi 3, revisione 2, studio 1, istituto 1
SOGLIA_PERTINENZA = float(env("UNIA_SOGLIA_PERTINENZA", "0.15"))  # somiglianza minima tra domanda e fonte (da 0 a 1)

# Modelli: Opus per conversazione, posizioni e riflessione; Sonnet per ricerca e verifica.
MODELLO_FORTE = env("UNIA_MODELLO_FORTE", "claude-opus-5-5")
MODELLO_RICERCA = env("UNIA_MODELLO_RICERCA", "claude-sonnet-5-5")
PREZZI = {  # $ per milione di token (input, output)
    "opus": (4.0, 20.0),
    "sonnet": (2.0, 10.0),
    "haiku": (1.0, 5.0),
}
# Cache del prompt: la lettura costa una frazione del prezzo di input (0,05 su Opus 5.5 e Sonnet 5.5: 0,20 e 0,10 $ per milione),
# la scrittura 1,25 volte per la durata di 5 minuti e 2 volte per quella di 1 ora.
LETTURA_CACHE = {"opus": 0.05, "sonnet": 0.05, "haiku": 0.1}
SCRITTURA_CACHE = {"5m": 1.25, "1h": 2.0}

# Spesa
# Tetto SETTIMANALE unico (decisione di jk del 18/11/2026): 8 $ ogni 7 giorni, tutto compreso. Prima era giornaliero, con un budget
# separato per la crescita autonoma: due conti che jk non riusciva a seguire. La finestra è mobile (gli ultimi 7 giorni) ma non
# va prima di INIZIO_TETTO, così la spesa di prima del cambio non blocca nulla.
INIZIO_TETTO = dt.date.fromisoformat(env("UNIA_INIZIO_TETTO", "2026-11-19"))
TETTO_SETTIMANALE_USD = float(env("UNIA_TETTO_SETTIMANALE_USD", "8"))
RISERVA_CHAT_SETTIMANA_USD = float(env("UNIA_RISERVA_CHAT_SETTIMANA_USD", "2"))   # la chat (fasi "conversazione…") spende solo questa
RESTO_SETTIMANA_USD = max(0.0, TETTO_SETTIMANALE_USD - RISERVA_CHAT_SETTIMANA_USD)  # tutto il resto: crescita autonoma, /studia, riflessione
# Limite di sicurezza al giorno per chat e lavori fuori dalla base insieme: una giornata intensa non brucia la settimana.
LIMITE_GIORNO_USD = float(env("UNIA_LIMITE_GIORNO_USD", "2"))
# Eccezione per l'elenco iniziale (fasi "base."): finché ci sono voci iniziali in coda resta fuori dal tetto settimanale e dal
# limite del giorno, con un limite suo. Quando la base è completa le sue fasi contano nel resto come tutto il resto.
TETTO_BASE_GIORNO_USD = float(env("UNIA_TETTO_BASE_GIORNO_USD", "3.5"))
# La crescita autonoma (voci da temi e collegamenti, verifiche delle tesi) spende al massimo questo per notte, così il resto
# si distribuisce sulla settimana invece di finire nelle prime notti (0,5 $ x 7 = 3,5 $: restano circa 2,5 $ per /studia e riflessione).
QUOTA_AUTONOMA_NOTTE_USD = float(env("UNIA_QUOTA_AUTONOMA_NOTTE_USD", "0.5"))
STIMA_VOCE_USD = float(env("UNIA_STIMA_VOCE_USD", "0.5"))                   # stima di riserva, usata finché non ci sono abbastanza voci misurate
VOCI_PER_STIMA = 10                                                         # il preventivo usa la media del costo reale delle ultime 10 schede
STIMA_TESI_USD = float(env("UNIA_STIMA_TESI_USD", "0.1"))
STIMA_POST_USD = float(env("UNIA_STIMA_POST_USD", "0.05"))             # una chiamata a Sonnet che il venerdì propone 3 argomenti per il post del lunedì
STIMA_ARGOMENTI_USD = float(env("UNIA_STIMA_ARGOMENTI_USD", "0.05"))   # una chiamata a Sonnet che propone 2 argomenti nuovi a coda autonoma vuota

# Orari (ora italiana)
ORA_STUDIO = env("UNIA_ORA_STUDIO", "03:00")
ORA_BUONGIORNO = env("UNIA_ORA_BUONGIORNO", "09:30")
ORA_RIFLESSIONE = env("UNIA_ORA_RIFLESSIONE", "23:30")

# Base di conoscenza e temi
VOCI_PER_NOTTE = int(env("UNIA_VOCI_PER_NOTTE", "10"))        # schede dell'elenco iniziale studiate ogni notte
TESI_PER_NOTTE = int(env("UNIA_TESI_PER_NOTTE", "2"))         # tesi di jk (o dubbi di Unia) verificate ogni notte
SOGLIA_TEMA = float(env("UNIA_SOGLIA_TEMA", "5"))             # peso oltre il quale un tema della chat diventa una voce da studiare
DECADIMENTO_TEMA = float(env("UNIA_DECADIMENTO_TEMA", "0.9"))  # ogni giorno senza parlarne il peso si moltiplica per questo
COLLEGAMENTI_PER_VOCE = int(env("UNIA_COLLEGAMENTI_PER_VOCE", "2"))  # voci nuove che una scheda può mettere in coda
CODA_AUTONOMA_MAX = int(env("UNIA_CODA_AUTONOMA_MAX", "30"))

# Aree della conoscenza di Unia. Le prime due vengono dal progetto originale, le altre dall'elenco di jk del 16/11/2026.
AREE = ["psicologia", "sociologia", "storia della scienza", "meccanica quantistica", "calcolo, computer e IA",
        "evoluzione e vita artificiale", "etica della scienza", "filosofia della mente e della realtà"]
AREE_CON_ISTITUTI = {"psicologia", "sociologia"}  # solo qui servono i rapporti di ISTAT, Eurostat, Pew…
OPERE: dict[str, list[str]] = json.loads((RISORSE / "opere.json").read_text()) if (RISORSE / "opere.json").exists() else {}

# Caroselli di Instagram (ripresi il 28/11/2026: li prepara Unia sulla voce scelta da jk; vedi caroselli.py)
HANDLE = env("UNIA_HANDLE", "Unia")
NOME_SERIE = env("UNIA_NOME_SERIE", "Studio")                  # etichetta «STUDIO N°01»: jk potrebbe cambiarla
FAL_KEY = env("FAL_KEY")
FAL_MODELLO = env("UNIA_FAL_MODELLO", "fal-ai/nano-banana-2/edit")
PREZZO_VIGNETTA = float(env("UNIA_PREZZO_VIGNETTA", "0.08"))   # $ per immagine a 1K, dal listino di fal.ai letto il 28/11/2026
GOTENBERG_URL = env("GOTENBERG_URL", "http://unia-gotenberg:3000")
STIMA_CAROSELLO_USD = float(env("UNIA_STIMA_CAROSELLO_USD", "0.6"))     # solo i modelli (scrittura, rilettura, fino a 2 revisioni); poi vale la media vera
STIMA_CORREZIONE_USD = float(env("UNIA_STIMA_CORREZIONE_USD", "0.25"))  # una riscrittura dopo «Correggi», senza vignette
# La scheda dell'indice sull'ultima slide: valori fissi, disegnati dal codice. Come si muove l'indice è una decisione aperta di jk:
# per ora non si muove, e il modello non ne scrive mai.
INDICE_VALORE = float(env("UNIA_INDICE_VALORE", "0.7"))
INDICE_VARIAZIONE = env("UNIA_INDICE_VARIAZIONE", "+0,0")
INDICE_FRASE = env("UNIA_INDICE_FRASE", "Ferma da un po'. Sale solo quando partecipate.")
INDICE_TRAGUARDO = float(env("UNIA_INDICE_TRAGUARDO", "5"))

# File modificabili da jk senza ricostruire l'immagine
DATA_DIR = Path(env("UNIA_DATA", "/data"))
IDENTITA = DATA_DIR / "IDENTITA.md"


def prepara_file() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    if not IDENTITA.exists():
        IDENTITA.write_text((RISORSE / "IDENTITA.md").read_text())
