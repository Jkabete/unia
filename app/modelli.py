"""Modelli Claude (via LangChain), tracciamento dei costi e Langfuse."""
import datetime as dt
import logging
from typing import Any

from langchain_anthropic import ChatAnthropic
from langchain_core.callbacks import AsyncCallbackHandler
from langchain_core.outputs import LLMResult

import config
import db

log = logging.getLogger("unia")


def forte(effort: str = "medium", max_tokens: int = 16000) -> ChatAnthropic:
    """Opus: conversazione, posizioni, riflessione."""
    return ChatAnthropic(model=config.MODELLO_FORTE, max_tokens=max_tokens, reasoning_effort=effort, max_retries=3)


def ricerca(effort: str = "low", max_tokens: int = 12000) -> ChatAnthropic:
    """Sonnet: domande di ricerca, schede, verifica."""
    return ChatAnthropic(model=config.MODELLO_RICERCA, max_tokens=max_tokens, reasoning_effort=effort, max_retries=3)


def costo_chiamata(uso: dict, modello: str) -> dict:
    """Costo di una chiamata dai dati di consumo di langchain. Il loro input_tokens è il TOTALE (input normale + letture + scritture
    in cache): prima del 18/11 lo si pagava tutto a prezzo pieno, e con la cache il conto sarebbe stato sbagliato.
    Il ragionamento è già dentro output_tokens (output_token_details.reasoning ne è solo il dettaglio)."""
    chiave = next((k for k in config.PREZZI if k in (modello or "")), "opus")
    p_in, p_out = config.PREZZI[chiave]
    d = uso.get("input_token_details") or {}
    letti = d.get("cache_read") or 0
    s5, s1 = d.get("ephemeral_5m_input_tokens") or 0, d.get("ephemeral_1h_input_tokens") or 0
    s5 += d.get("cache_creation") or 0          # se la durata non è indicata, vale quella predefinita di 5 minuti
    normale = max(0, (uso.get("input_tokens") or 0) - letti - s5 - s1)
    uscita = uso.get("output_tokens") or 0
    usd = (normale * p_in + letti * p_in * config.LETTURA_CACHE[chiave] + s5 * p_in * config.SCRITTURA_CACHE["5m"]
           + s1 * p_in * config.SCRITTURA_CACHE["1h"] + uscita * p_out) / 1e6
    return {"normale": normale, "letti": letti, "scritti_5m": s5, "scritti_1h": s1, "uscita": uscita,
            "ragionamento": (uso.get("output_token_details") or {}).get("reasoning") or 0, "usd": usd}


class TracciaCosti(AsyncCallbackHandler):
    """Somma il costo di ogni chiamata al modello e lo registra per fase. Scrive anche una riga di log per chiamata, con i token
    divisi come nella console di Anthropic, per poter confrontare i conti."""

    def __init__(self, fase: str):
        self.fase = fase

    async def on_llm_end(self, response: LLMResult, **kwargs: Any) -> None:
        totale = 0.0
        for gruppo in response.generations:
            for g in gruppo:
                msg = getattr(g, "message", None)
                meta = getattr(msg, "response_metadata", None) or {}
                modello = meta.get("model") or meta.get("model_name", "")
                c = costo_chiamata(getattr(msg, "usage_metadata", None) or {}, modello)
                ricerche = (meta.get("usage", {}) or {}).get("server_tool_use", {}) or {}
                c["usd"] += (ricerche.get("web_search_requests", 0) or 0) * 0.01
                totale += c["usd"]
                log.info("Costo %s (%s, %s): input %d, cache letta %d, cache scritta 5m %d / 1h %d, output %d (ragionamento %d), "
                         "ricerche web %d = %.4f $", self.fase, modello, meta.get("id", "?"), c["normale"], c["letti"], c["scritti_5m"],
                         c["scritti_1h"], c["uscita"], c["ragionamento"], ricerche.get("web_search_requests", 0) or 0, c["usd"])
        if totale:
            try:
                await db.aggiungi_costo(self.fase, totale)
            except Exception:
                log.exception("Costo non registrato")


def callbacks(fase: str) -> list:
    cb: list = [TracciaCosti(fase)]
    if config.LANGFUSE_ATTIVO:
        try:
            from langfuse.langchain import CallbackHandler
            cb.append(CallbackHandler())
        except Exception:
            log.exception("Langfuse non disponibile")
    return cb


def cfg(fase: str, **extra: Any) -> dict:
    """Configurazione da passare a ogni invoke: costi, Langfuse e nome della fase."""
    return {"callbacks": callbacks(fase), "run_name": fase, "tags": ["unia", fase], "metadata": {"fase": fase, **extra}}


# ---------------------------------------------------------------- tetto di spesa (settimanale, dal 18/11/2026)
async def base_completa() -> dt.date | None:
    """Giorno in cui l'elenco iniziale è finito (scritto da bot.controlla_base_completa). Prima di allora la base ha il suo limite."""
    v = await db.leggi_stato("base_completa")
    return dt.date.fromisoformat(v) if v else None


def gruppo(fase: str, completa: dt.date | None) -> str:
    """Chi paga una fase: "chat", "base" (solo finché la base non è completa) o "resto"."""
    if fase.startswith("conversazione"):
        return "chat"
    return "base" if fase.startswith("base") and completa is None else "resto"


async def conti() -> dict:
    """Tutti i numeri del tetto in un colpo solo: spese della settimana e di oggi, tetti e residui per gruppo."""
    oggi = dt.datetime.now(config.TZ).date()
    dal = max(oggi - dt.timedelta(days=6), config.INIZIO_TETTO)   # finestra mobile, ma mai prima della data di inizio
    completa = await base_completa()
    sett = await db.spesa_per_gruppo(dal, completa) if dal <= oggi else {"chat": 0.0, "base": 0.0, "resto": 0.0}
    g = await db.spesa_per_gruppo(oggi, completa)
    # /budget N: dollari in più per il resto, validi 7 giorni da quando jk li aggiunge
    extra = sum(x["usd"] for x in (await db.leggi_stato("budget_extra", []) or []) if dt.date.fromisoformat(x["giorno"]) > oggi - dt.timedelta(days=7))
    tetto_resto = config.RESTO_SETTIMANA_USD + extra
    giorno = config.LIMITE_GIORNO_USD - (g["chat"] + g["resto"])   # la base non conta nel limite del giorno
    resto = min(tetto_resto - sett["resto"], giorno)
    return {"oggi": oggi, "dal": dal, "base_completa": completa, "extra": extra, "tetto_resto": tetto_resto,
            "chat": sett["chat"], "resto": sett["resto"], "base": sett["base"],
            "oggi_fuori_base": g["chat"] + g["resto"], "oggi_base": g["base"], "resta_giorno": giorno,
            "resta_chat_settimana": config.RISERVA_CHAT_SETTIMANA_USD - sett["chat"], "resta_resto_settimana": tetto_resto - sett["resto"],
            "residuo_chat": min(config.RISERVA_CHAT_SETTIMANA_USD - sett["chat"], giorno), "residuo_resto": resto,
            "residuo_base": config.TETTO_BASE_GIORNO_USD - g["base"] if completa is None else resto}


async def residuo(fase: str = "") -> float:
    """Quanto può ancora spendere chi lavora con questa fase ("" = lavori fuori dalla base, come la riflessione)."""
    c = await conti()
    return c["residuo_" + gruppo(fase, c["base_completa"])]


async def entro_il_tetto(fase: str = "") -> bool:
    """Tetto dei lavori della fase. La chat ha il suo controllo: entro_riserva_chat."""
    return await residuo(fase) > 0


async def entro_riserva_chat() -> bool:
    return await residuo("conversazione") > 0
