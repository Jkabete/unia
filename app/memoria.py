"""Memoria semantica di Unia: store di LangGraph su Postgres + pgvector, con embeddings multilingue locali.
Spazi: "voci" (la base di conoscenza), "temi" (di cosa si parla in chat), "schede" (gli studi)."""
import asyncio
import os

from langchain_core.embeddings import Embeddings

MODELLO_EMBEDDING = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
DIMENSIONI = 384


class EmbeddingLocali(Embeddings):
    """Embeddings calcolati sul server (gratuiti, nessuna chiave): fastembed + modello multilingue."""

    def __init__(self) -> None:
        from fastembed import TextEmbedding
        self._m = TextEmbedding(MODELLO_EMBEDDING, cache_dir=os.environ.get("FASTEMBED_CACHE", "/app/modelli"))

    def embed_documents(self, testi: list[str]) -> list[list[float]]:
        return [v.tolist() for v in self._m.embed(list(testi))]

    def embed_query(self, testo: str) -> list[float]:
        return self.embed_documents([testo])[0]

    async def aembed_documents(self, testi: list[str]) -> list[list[float]]:
        return await asyncio.to_thread(self.embed_documents, testi)

    async def aembed_query(self, testo: str) -> list[float]:
        return await asyncio.to_thread(self.embed_query, testo)


def config_indice(emb: Embeddings) -> dict:
    return {"dims": DIMENSIONI, "embed": emb, "fields": ["testo"]}


STORE = None  # AsyncPostgresStore, impostato all'avvio
EMB: EmbeddingLocali | None = None  # impostato all'avvio: serve anche a misurare la pertinenza delle fonti


async def salva_scheda(scheda_id: int, ramo: str, domanda: str, sintesi: str) -> None:
    await STORE.aput(("schede", ramo), str(scheda_id), {"testo": f"{domanda}\n{sintesi}", "ramo": ramo, "id": scheda_id})


async def salva_voce(vid: int, area: str, titolo: str, tesi: str) -> None:
    await STORE.aput(("voci",), str(vid), {"testo": f"{titolo}: {tesi}" if tesi else titolo, "area": area, "id": vid, "titolo": titolo})


async def salva_tema(tid: int, nome: str, descrizione: str) -> None:
    await STORE.aput(("temi",), str(tid), {"testo": f"{nome}: {descrizione}" if descrizione else nome, "id": tid, "nome": nome})


async def simili(spazio: str, testo: str, n: int = 5) -> list[dict]:
    """Elementi più vicini per significato in uno spazio ("voci", "temi", "schede")."""
    res = await STORE.asearch((spazio,), query=testo, limit=n)
    return [{**r.value, "somiglianza": round(r.score or 0, 2)} for r in res]


async def salva_intuizione(iid: int, ramo: str, nome: str, descrizione: str, stato: str) -> None:
    await STORE.aput(("intuizioni",), str(iid), {"testo": f"{nome}: {descrizione}", "ramo": ramo, "id": iid, "stato": stato})


async def simili_intuizioni(testo: str, n: int = 6) -> list[dict]:
    res = await STORE.asearch(("intuizioni",), query=testo, limit=n)
    return [{**r.value, "somiglianza": round(r.score or 0, 2)} for r in res]


async def simili_schede(testo: str, n: int = 4, ramo: str | None = None) -> list[dict]:
    ns = ("schede", ramo) if ramo else ("schede",)
    res = await STORE.asearch(ns, query=testo, limit=n)
    return [{**r.value, "somiglianza": round(r.score or 0, 2)} for r in res]
