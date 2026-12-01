"""Ricerca di fonti attendibili su più banche dati, con classificazione della solidità di ogni fonte.

Banche dati accademiche (gratuite):
- OpenAlex: oltre 250 milioni di pubblicazioni di tutte le discipline, scienze sociali comprese
- Semantic Scholar: articoli scientifici con abstract e citazioni
- Europe PMC: tutta PubMed più riviste e preprint di psicologia e scienze della salute (nessuna chiave)
- CORE: la più grande raccolta di articoli ad accesso aperto, forte in sociologia e scienze umane (chiave gratuita, facoltativa)
- arXiv: preprint di fisica, matematica, informatica e biologia quantitativa (nessuna chiave)
- Crossref: verifica che ogni DOI esista davvero

Istituti di ricerca e statistica (ISTAT, Eurostat, OCSE, Pew Research, OMS…): ricerca web limitata a un elenco di domini
fidati; come "testo" della fonte si usano solo i passaggi citati alla lettera dalle pagine trovate.

Solidità (peso): meta-analisi 3 · revisione sistematica o narrativa 2 · studio empirico 1 · rapporto di un istituto 1.

Scelta delle fonti: conta prima di tutto la PERTINENZA rispetto alla domanda (somiglianza semantica tra la domanda e
titolo + abstract, calcolata sul server). Citazioni e tipo di fonte servono solo a ordinare fonti ugualmente pertinenti.
"""
import asyncio
import logging
import math
import re
import xml.etree.ElementTree as ET

import httpx

import config
import memoria

log = logging.getLogger("unia")
AGENTE = {"User-Agent": "Unia-research-bot/1.0"}

# Ogni banca dati ha i suoi limiti di frequenza: le richieste vanno in fila (una alla volta, con una pausa minima)
# e, se il servizio risponde 429 "troppe richieste", è momentaneamente giù (502, 503, 504) o non risponde in tempo,
# si aspetta e si riprova invece di perdere la ricerca.
RITMO = {"openalex": (1, 0.25), "s2": (1, 1.1), "europepmc": (2, 0.2), "core": (1, 1.0), "crossref": (1, 0.12), "arxiv": (1, 5.0)}  # (in parallelo, pausa s)
DA_RIPROVARE = {429: "troppe richieste", 502: "servizio non raggiungibile (502)", 503: "servizio non disponibile (503)", 504: "servizio in ritardo (504)"}
_CODE: dict[str, asyncio.Semaphore] = {}
_ULTIMA: dict[str, float] = {}


async def _chiedi(client: httpx.AsyncClient, banca: str, url: str, tentativi: int = 4, **kw) -> httpx.Response:
    paralleli, pausa = RITMO[banca]
    coda = _CODE.setdefault(banca, asyncio.Semaphore(paralleli))
    for n in range(tentativi):
        async with coda:
            attesa = _ULTIMA.get(banca, 0) + pausa - asyncio.get_running_loop().time()
            if attesa > 0:
                await asyncio.sleep(attesa)
            try:
                r = await client.get(url, **kw)
            except httpx.TimeoutException:
                # Al tentativo finale l'errore passa a chi chiama, come prima: la singola ricerca va persa, le altre no.
                if n == tentativi - 1:
                    raise
                r = None
            finally:
                _ULTIMA[banca] = asyncio.get_running_loop().time()
        if r is not None and (r.status_code not in DA_RIPROVARE or n == tentativi - 1):
            return r
        dopo = r.headers.get("retry-after", "") if r is not None else ""
        await asyncio.sleep(min(float(dopo), 30) if dopo.replace(".", "", 1).isdigit() else 2 * 2 ** n)
        log.info("%s: %s, riprovo (%s/%s)", banca, DA_RIPROVARE[r.status_code] if r is not None else "nessuna risposta in tempo", n + 2, tentativi)
    return r
PESI = {"meta-analisi": 3, "revisione": 2, "studio": 1, "istituto": 1}


def _abstract_openalex(indice: dict | None) -> str:
    if not indice:
        return ""
    posizioni = [(p, parola) for parola, lista in indice.items() for p in lista]
    return " ".join(parola for _, parola in sorted(posizioni))


def _doi_pulito(doi: str | None) -> str:
    return re.sub(r"^https?://(dx\.)?doi\.org/", "", doi or "", flags=re.I).lower()


def _trattini(testo: str) -> str:
    """Porta i trattini tipografici (‐ ‑ – —) al trattino semplice, così "meta‐analysis" viene riconosciuto."""
    return re.sub(r"[\u2010-\u2015\u2212]", "-", testo or "")


def classifica(titolo: str, abstract: str, indizi: list[str] | None = None) -> str:
    """Tipo di fonte, dal più solido: meta-analisi, revisione, studio. Conta solo ciò che la fonte dichiara di essere
    (titolo e tipo di pubblicazione): un abstract che cita una meta-analisi altrui non la rende una meta-analisi."""
    testa = _trattini(f"{titolo} {' '.join(indizi or [])}").lower()
    if re.search(r"meta-?analy|meta-?analis", testa):
        return "meta-analisi"
    if re.search(r"systematic review|scoping review|literature review|\breview\b", testa):
        return "revisione"
    return "studio"


def _primo_autore(autori: str) -> str:
    """Cognome del primo autore (gli autori sono sempre nel formato "Nome Cognome"), per riconoscere i gruppi di ricerca."""
    parole = re.findall(r"[a-zà-ÿ'-]{2,}", (autori or "").split(",")[0].lower())
    return parole[-1] if parole else ""


def _nome_cognome(nome: str) -> str:
    """Porta nel formato "Nome Cognome" anche "Cognome, Nome" (CORE) e "Cognome IN" (Europe PMC)."""
    nome = (nome or "").strip()
    if "," in nome:
        cognome, _, resto = nome.partition(",")
        return f"{resto.strip()} {cognome.strip()}".strip()
    parti = nome.split()
    if len(parti) >= 2 and re.fullmatch(r"[A-Z]{1,3}", parti[-1]):
        return f"{parti[-1]} {' '.join(parti[:-1])}"
    return nome


def _studio(**k) -> dict:
    k.setdefault("tipo", classifica(k.get("titolo", ""), k.get("abstract", ""), k.pop("indizi", None)))
    k["primo_autore"] = k.get("autori", "") if k["tipo"] == "istituto" else _primo_autore(k.get("autori", ""))
    k["abstract"] = (k.get("abstract") or "")[:2500]
    return k


async def cerca_openalex(client: httpx.AsyncClient, query: str, n: int = 8) -> list[dict]:
    params = {"search": query, "per-page": n, "filter": "has_abstract:true,type:article|review|book-chapter|preprint",
              "select": "id,doi,title,publication_year,cited_by_count,abstract_inverted_index,primary_location,authorships,type"}
    if config.OPENALEX_API_KEY:
        params["api_key"] = config.OPENALEX_API_KEY
    r = await _chiedi(client, "openalex", "https://api.openalex.org/works", params=params)
    r.raise_for_status()
    out = []
    for w in r.json().get("results", []):
        fonte = ((w.get("primary_location") or {}).get("source") or {})
        autori = [a.get("author", {}).get("display_name", "") for a in (w.get("authorships") or [])[:3]]
        out.append(_studio(titolo=w.get("title") or "", anno=w.get("publication_year"), autori=", ".join(a for a in autori if a),
                           rivista=fonte.get("display_name") or "", citazioni=w.get("cited_by_count") or 0,
                           doi=_doi_pulito(w.get("doi")), url=w.get("doi") or w.get("id"),
                           abstract=_abstract_openalex(w.get("abstract_inverted_index")), origine="OpenAlex", indizi=[w.get("type") or ""]))
    return out


async def cerca_semantic_scholar(client: httpx.AsyncClient, query: str, n: int = 8) -> list[dict]:
    if not config.S2_API_KEY:  # senza chiave Semantic Scholar rifiuta quasi tutte le richieste: si salta
        return []
    headers = {"x-api-key": config.S2_API_KEY}
    params = {"query": query, "limit": n, "fields": "title,abstract,year,citationCount,externalIds,venue,authors,url,publicationTypes"}
    r = await _chiedi(client, "s2", "https://api.semanticscholar.org/graph/v1/paper/search", params=params, headers=headers)
    if r.status_code == 429:
        return []
    r.raise_for_status()
    out = []
    for p in r.json().get("data", []) or []:
        if not p.get("abstract"):
            continue
        doi = _doi_pulito((p.get("externalIds") or {}).get("DOI"))
        out.append(_studio(titolo=p.get("title") or "", anno=p.get("year"),
                           autori=", ".join(a.get("name", "") for a in (p.get("authors") or [])[:3]), rivista=p.get("venue") or "",
                           citazioni=p.get("citationCount") or 0, doi=doi, url=f"https://doi.org/{doi}" if doi else p.get("url"),
                           abstract=p.get("abstract"), origine="Semantic Scholar", indizi=p.get("publicationTypes") or []))
    return out


async def cerca_europepmc(client: httpx.AsyncClient, query: str, n: int = 8) -> list[dict]:
    params = {"query": f"({query}) AND HAS_ABSTRACT:y", "format": "json", "resultType": "core", "pageSize": n}
    r = await _chiedi(client, "europepmc", "https://www.ebi.ac.uk/europepmc/webservices/rest/search", params=params)
    r.raise_for_status()
    out = []
    for p in (r.json().get("resultList") or {}).get("result", []):
        tipi = ((p.get("pubTypeList") or {}).get("pubType")) or []
        doi = _doi_pulito(p.get("doi"))
        out.append(_studio(titolo=(p.get("title") or "").rstrip("."), anno=int(p["pubYear"]) if str(p.get("pubYear", "")).isdigit() else None,
                           autori=", ".join(_nome_cognome(x) for x in (p.get("authorString") or "").rstrip(".").split(", ")[:3]),
                           rivista=((p.get("journalInfo") or {}).get("journal") or {}).get("title", ""),
                           citazioni=p.get("citedByCount") or 0, doi=doi,
                           url=f"https://doi.org/{doi}" if doi else f"https://europepmc.org/article/{p.get('source')}/{p.get('id')}",
                           abstract=re.sub(r"<[^>]+>", " ", p.get("abstractText") or ""), origine="Europe PMC",
                           indizi=tipi if isinstance(tipi, list) else [str(tipi)]))
    return out


async def cerca_core(client: httpx.AsyncClient, query: str, n: int = 6) -> list[dict]:
    if not config.CORE_API_KEY:
        return []
    r = await _chiedi(client, "core", "https://api.core.ac.uk/v3/search/works", params={"q": f"({query}) AND _exists_:abstract", "limit": n},
                         headers={"Authorization": f"Bearer {config.CORE_API_KEY}"})
    if r.status_code == 429:
        return []
    r.raise_for_status()
    out = []
    for p in r.json().get("results", []) or []:
        doi = _doi_pulito(p.get("doi"))
        out.append(_studio(titolo=p.get("title") or "", anno=p.get("yearPublished"),
                           autori=", ".join(_nome_cognome(a.get("name", "")) for a in (p.get("authors") or [])[:3]), rivista=p.get("publisher") or "",
                           citazioni=p.get("citationCount") or 0, doi=doi,
                           url=f"https://doi.org/{doi}" if doi else (p.get("downloadUrl") or ""), abstract=p.get("abstract") or "",
                           origine="CORE", indizi=[p.get("documentType") or ""]))
    return out


async def cerca_arxiv(client: httpx.AsyncClient, query: str, n: int = 6) -> list[dict]:
    """Preprint di arXiv: utili per fisica, matematica, informatica. Non sono ancora passati dalla revisione tra pari."""
    parole = re.findall(r"[A-Za-z0-9]{3,}", query)[:6]
    if not parole:
        return []
    r = await _chiedi(client, "arxiv", "https://export.arxiv.org/api/query",
                      params={"search_query": " AND ".join(f"all:{p}" for p in parole), "start": 0, "max_results": n, "sortBy": "relevance"},
                      timeout=60)  # arXiv è lento a rispondere: 60 secondi invece dei 30 delle altre banche dati
    if r.status_code == 429:
        return []
    r.raise_for_status()
    ns = {"a": "http://www.w3.org/2005/Atom"}
    pulisci = lambda t: re.sub(r"\s+", " ", t or "").strip()
    out = []
    for e in ET.fromstring(r.text).findall("a:entry", ns):
        url = pulisci(e.findtext("a:id", "", ns))
        anno = pulisci(e.findtext("a:published", "", ns))[:4]
        autori = [pulisci(a.findtext("a:name", "", ns)) for a in e.findall("a:author", ns)][:3]
        out.append(_studio(titolo=pulisci(e.findtext("a:title", "", ns)), anno=int(anno) if anno.isdigit() else None,
                           autori=", ".join(a for a in autori if a), rivista="arXiv (preprint)", citazioni=0, doi="", url=url,
                           abstract=pulisci(e.findtext("a:summary", "", ns)), origine="arXiv", indizi=["preprint"]))
    return out


async def cerca_istituti(domanda: str) -> list[dict]:
    """Rapporti di istituti di ricerca e statistica, solo dai domini fidati. Il testo di ogni fonte è fatto
    esclusivamente dai passaggi che il motore di ricerca cita alla lettera dalla pagina (nessun riassunto inventato)."""
    if not config.ISTITUTI:
        return []
    import modelli  # import locale: evita cicli
    llm = modelli.ricerca(effort="low", max_tokens=4000).bind_tools(
        [{"type": "web_search_20250305", "name": "web_search", "max_uses": 3, "allowed_domains": config.ISTITUTI}])
    risposta = await llm.ainvoke(
        [("user", "Cerca dati e rapporti di istituti di ricerca o di statistica su questo tema e riporta, citandoli, "
                  f"i numeri e le conclusioni più rilevanti. Tema: {domanda}")], config=modelli.cfg("studio.istituti"))
    per_url: dict[str, dict] = {}
    blocchi = risposta.content if isinstance(risposta.content, list) else []
    for b in blocchi:
        for c in (b.get("citations") or []) if isinstance(b, dict) else []:
            url = c.get("url")
            if not url or not c.get("cited_text"):
                continue
            voce = per_url.setdefault(url, {"titolo": c.get("title") or url, "estratti": []})
            if c["cited_text"] not in voce["estratti"]:
                voce["estratti"].append(c["cited_text"])
    ricerche = sum(1 for b in blocchi if isinstance(b, dict) and b.get("type") == "server_tool_use")
    if ricerche:
        import db
        await db.aggiungi_costo("studio.istituti.ricerche", ricerche * 0.01)
    ente = lambda u: re.sub(r"^www\.", "", httpx.URL(u).host or "")
    return [_studio(titolo=v["titolo"], anno=None, autori=ente(u), rivista=ente(u), citazioni=0, doi="", url=u,
                    abstract=" … ".join(v["estratti"]), origine="Istituto", tipo="istituto")
            for u, v in per_url.items() if len(" ".join(v["estratti"])) > 120][:4]


async def verifica_doi(client: httpx.AsyncClient, doi: str) -> bool:
    if not doi:
        return False
    try:
        r = await _chiedi(client, "crossref", f"https://api.crossref.org/works/{doi}", tentativi=3)
        return r.status_code == 200
    except Exception:
        return False


def _chiave(s: dict) -> str:
    return s["doi"] or re.sub(r"\W+", "", s["titolo"].lower())[:80]


def _parole(testo: str) -> set[str]:
    return set(re.findall(r"[a-zà-ÿ]{4,}", (testo or "").lower()))


async def pertinenza(domanda: str, studi: list[dict]) -> list[float]:
    """Quanto ogni fonte parla davvero della domanda, da 0 a 1: somiglianza semantica tra la domanda e titolo + abstract.
    Senza il modello di embedding (prove in locale) ripiega sulle parole in comune."""
    if not studi:
        return []
    testi = [f"{s['titolo']}. {s['abstract'][:700]}" for s in studi]
    if memoria.EMB is not None:
        try:
            vettori = await memoria.EMB.aembed_documents([domanda] + testi)
            q, norma = vettori[0], lambda v: math.sqrt(sum(x * x for x in v)) or 1.0
            return [max(0.0, sum(x * y for x, y in zip(q, v)) / (norma(q) * norma(v))) for v in vettori[1:]]
        except Exception as e:
            log.warning("Pertinenza con embedding non riuscita (%s): uso le parole in comune", e)
    pq = _parole(domanda)
    return [len(pq & _parole(t)) / (len(pq) or 1) for t in testi]


MIN_IN_TEMA = 6            # se la soglia lascia troppo poco, si tengono comunque le più pertinenti
# I due parametri che un esperimento può cambiare (vedi esperimenti.py), con i valori normali. Fino al 22/11/2026 il fattore era un
# numero senza nome dentro cerca_studi: è lui la soglia vera (circa 0,45 nei log), non UNIA_SOGLIA_PERTINENZA (0,15).
FATTORE_SOGLIA = 0.6       # fuori tema = pertinenza sotto questa parte della media delle cinque fonti migliori
MAX_FONTI = 16             # fonti scelte per scheda
LIMITI = {"soglia": (FATTORE_SOGLIA, 0.8), "fonti": (MAX_FONTI, 20)}   # minimo e massimo: si può solo andare verso il più severo
MAX_ISTITUTI = 2           # posti riservati ai rapporti degli istituti (non hanno citazioni: in classifica sparirebbero)


async def cerca_studi(query: list[str], massimo: int = MAX_FONTI, tema: str = "", escludi: set[str] | None = None, primo_id: int = 1,
                      istituti: bool = True, fattore_soglia: float = FATTORE_SOGLIA, misure: dict | None = None) -> list[dict]:
    """Cerca ogni query su tutte le banche dati, unisce senza doppioni e tiene le fonti più PERTINENTI alla domanda.
    A parità di pertinenza passano avanti meta-analisi, revisioni e lavori più citati; restano gruppi di ricerca diversi.
    Se riceve il dizionario `misure`, ci scrive quante fonti ha trovato, quante erano in tema e la soglia usata."""
    escludi = escludi or set()
    async with httpx.AsyncClient(timeout=30, headers=AGENTE, follow_redirects=True) as client:
        compiti = []
        for q in query:
            compiti += [cerca_openalex(client, q), cerca_semantic_scholar(client, q), cerca_europepmc(client, q), cerca_core(client, q),
                        cerca_arxiv(client, q)]
        if tema and istituti:
            compiti.append(cerca_istituti(tema))
        risultati = await asyncio.gather(*compiti, return_exceptions=True)
        visti, studi, rapporti = set(escludi), [], []
        for r in risultati:
            if isinstance(r, Exception):
                # str(e) è vuoto per eccezioni come httpx.ReadTimeout: repr dà tipo e messaggio, exc_info il traceback con la causa
                log.warning("Ricerca fallita: %r", r, exc_info=r)
                continue
            for s in r:
                k = _chiave(s)
                if not k or k in visti:
                    continue
                if s["tipo"] == "istituto":
                    visti.add(k)
                    rapporti.append(s)
                elif len(s["abstract"]) > 200:
                    visti.add(k)
                    studi.append(s)
        domanda = " ".join(x for x in [tema, *query] if x)
        for s, p in zip(studi, await pertinenza(domanda, studi)):
            s["pertinenza"] = round(p, 3)
        migliori = sorted((s["pertinenza"] for s in studi), reverse=True)[:5]
        # fuori tema = molto meno pertinente delle fonti migliori trovate per questa domanda (soglia relativa), o sotto il minimo
        soglia = max(config.SOGLIA_PERTINENZA, fattore_soglia * (sum(migliori) / len(migliori))) if migliori else config.SOGLIA_PERTINENZA
        in_tema = [s for s in studi if s["pertinenza"] >= soglia]
        if len(in_tema) < MIN_IN_TEMA:
            in_tema = sorted(studi, key=lambda s: s["pertinenza"], reverse=True)[:MIN_IN_TEMA]
        punteggio = lambda s: (10 * s["pertinenza"] + (PESI[s["tipo"]] - 1) + 0.4 * math.log10(1 + (s["citazioni"] or 0))
                               + (0.3 if (s["anno"] or 0) >= 2015 else 0))
        in_tema.sort(key=punteggio, reverse=True)
        rapporti = rapporti[:MAX_ISTITUTI]
        scelti, per_autore = [], {}
        for s in in_tema:  # al massimo 2 lavori dello stesso primo autore: servono gruppi di ricerca diversi
            if per_autore.get(s["primo_autore"], 0) >= 2 and s["primo_autore"]:
                continue
            per_autore[s["primo_autore"]] = per_autore.get(s["primo_autore"], 0) + 1
            scelti.append(s)
            if len(scelti) >= massimo - len(rapporti):
                break
        scelti += rapporti
        log.info("Fonti: %s trovate, %s in tema (soglia %.2f), %s scelte di cui %s di istituti", len(studi), len(in_tema), soglia,
                 len(scelti), len(rapporti))
        if misure is not None:
            misure.update(fonti_trovate=len(studi), fonti_in_tema=len(in_tema), soglia=round(soglia, 3))
        doi_ok = await asyncio.gather(*(verifica_doi(client, s["doi"]) for s in scelti))
        for i, (s, ok) in enumerate(zip(scelti, doi_ok), start=primo_id):
            s["id"] = f"S{i}"
            s["doi_verificato"] = ok
        return scelti


def forza(studi: list[dict]) -> dict:
    """Quanto pesano insieme alcune fonti: fonti indipendenti (gruppi di ricerca diversi) e peso complessivo."""
    gruppi: dict[str, int] = {}
    for s in studi:
        g = s.get("primo_autore") or _chiave(s)
        gruppi[g] = max(gruppi.get(g, 0), PESI.get(s.get("tipo", "studio"), 1))
    return {"indipendenti": len(gruppi), "peso": sum(gruppi.values()),
            "meta_analisi": sum(s.get("tipo") == "meta-analisi" for s in studi), "revisioni": sum(s.get("tipo") == "revisione" for s in studi)}


def descrivi(studi: list[dict], con_abstract: bool = True) -> str:
    righe = []
    for s in studi:
        testa = (f"[{s['id']}] ({s.get('tipo', 'studio').upper()}) {s['titolo']} ({s['autori']}, {s['anno'] or 's.d.'}; "
                 f"{s['rivista'] or 'sede non indicata'}; citato {s['citazioni']} volte; {s['origine']})")
        righe.append(testa + (f"\nAbstract: {s['abstract']}" if con_abstract else ""))
    return "\n\n".join(righe)
