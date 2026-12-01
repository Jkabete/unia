"""Ponte verso Telegram, impostato dal bot all'avvio (evita import circolari)."""
from typing import Awaitable, Callable

import db

INVIA: Callable[..., Awaitable[int | None]] | None = None   # invia(testo, bottoni=None) -> message_id
ALBUM: Callable[..., Awaitable[None]] | None = None          # album(percorsi, documenti=False)


async def invia(testo: str, bottoni: list[list[tuple[str, str]]] | None = None, chiave_risposta: str | None = None) -> int | None:
    """chiave_risposta: se jk risponde a questo messaggio, la risposta viene collegata a quella chiave (es. "post:12")."""
    if not INVIA:
        return None
    mid = await INVIA(testo, bottoni)
    if chiave_risposta and mid:
        mappa = await db.leggi_stato("risposte", {})
        mappa[str(mid)] = chiave_risposta
        await db.scrivi_stato("risposte", dict(list(mappa.items())[-200:]))
    return mid


async def album(percorsi: list[str], documenti: bool = False) -> None:
    if ALBUM and percorsi:
        await ALBUM(percorsi, documenti)
