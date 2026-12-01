# Unia

**An LLM research assistant that has to show its sources before it is allowed an opinion.**

Unia studies a topic on academic databases, writes a research note, checks every claim in that note against the abstracts it retrieved, and only then takes a position. How solid that position is gets decided by rules in the code, not by the model. It runs on a single server and is used through Telegram.

Built with Python, LangGraph, LangChain, Claude, PostgreSQL with pgvector, and Docker.

> This is a cleaned public copy of a system in daily use since November 2026. The data it produces, the daily logs and the server's security monitoring are kept private. User-facing text, code comments and the detailed manual ([LEGGIMI.md](LEGGIMI.md)) are in Italian.

## What it does

1. **Chat.** You talk to Unia on Telegram about any subject. It has a knowledge base and a position on every topic it has studied.
2. **Push back, with evidence.** Unia may contradict you on a fact only with a source it has just retrieved, an entry in its knowledge base, or reasoning that can be checked. If it cites something no tool returned, the code flags the message.
3. **Study at night.** Queued topics are researched and written up while you sleep, within a spending cap.
4. **Report in the morning.** One message summarising what happened overnight.

## How a research note is built

Each note is produced by a LangGraph state graph ([`app/studio.py`](app/studio.py)). Every step can fail on its own, and a failure is recorded with its reason and cost instead of being lost.

```mermaid
flowchart LR
    A[Prepare question<br>and queries] --> B[Search sources]
    B --> C[Write note]
    C --> D[Verify claims]
    D --> E[Take a position]
    E --> F[Save]
    A -. error .-> X[Record failure]
    B -. error .-> X
    C -. error .-> X
    D -. error .-> X
```

| Step | What happens | Where |
| --- | --- | --- |
| Search | Queries run in parallel against OpenAlex, Europe PMC, CORE and arXiv, with rate limiting and retries | [`app/fonti.py`](app/fonti.py) |
| Select | Question and abstracts are embedded with a local multilingual model (384 dimensions). Sources are kept if their similarity exceeds 60% of the mean of the five best, up to 16 per note | [`app/fonti.py`](app/fonti.py), [`app/memoria.py`](app/memoria.py) |
| Write | The model writes the note using only the retrieved sources, as structured output | [`app/studio.py`](app/studio.py) |
| Verify | A second model call checks each claim against the abstracts: supported, partial or unsupported. In strict mode it must quote the sentence, and the code checks that the quote exists | [`app/studio.py`](app/studio.py) |
| Position | The label is computed, not generated: *solid* needs at least 3 independent sources, an evidence weight of at least 4, and one claim backed by two different research groups | [`app/studio.py`](app/studio.py) |

A second graph ([`app/caroselli.py`](app/caroselli.py)) turns a studied topic into a slide carousel through a write, review and revise loop, capped at two revisions, with code checks that block the output if a figure on a slide does not appear in the sources.

## Decided by code, not by the model

- **Evidence strength.** Source weights (meta-analysis 3, review 2, study 1, institute 1) and the solidity rule are fixed in code.
- **Citations.** Every DOI or link in a chat reply must come from a tool call in that conversation or from the knowledge base.
- **Spending.** A weekly cap split between chat and background work, a daily limit, and a cost estimate before each study based on the real average of the last ten notes. If the remaining budget is not enough, the job does not start.
- **Changes to its own process.** Unia can propose changing one variable of its study process on a few notes, with a prediction written beforehand. Nothing runs without human approval, and variables can only move towards stricter values.
- **Prompts.** Every instruction given to the model is versioned in the database and can be rolled back.

## In production

As of 1 December 2026: 79 topics in the knowledge base, 65 of them studied, 92 research notes written, 46 positions labelled solid, 17 fragile and 2 indirect.

## Repository layout

| Path | Contents |
| --- | --- |
| `app/bot.py` | Telegram interface and scheduled jobs |
| `app/conversazione.py` | Chat agent, its tools, and the checks on what it cites |
| `app/studio.py` | The research-note graph and claim verification |
| `app/fonti.py` | Academic database search and relevance selection |
| `app/memoria.py` | Local embeddings and semantic memory on pgvector |
| `app/registro.py`, `app/modelli.py` | Work queue, cost tracking, spending caps |
| `app/esperimenti.py` | Controlled changes to the study process |
| `app/riflessione.py` | Evening review of the day |
| `app/caroselli.py` | Carousel graph, checks and rendering |
| `app/prompts.py` | Versioned model instructions |
| `prove/prova.py` | Test suite: real Postgres, simulated models, no API cost. Its server-security section needs the private monitoring modules and will not run from this copy |
| `compose.yml` | Three containers: the bot, Postgres with pgvector, Gotenberg |

## Running it

Requires Docker, an Anthropic API key and a Telegram bot token.

```bash
cp .env.example .env      # fill in the required keys
docker compose up -d --build
docker compose logs -f unia
```

Send `/start` to the bot: it replies with your chat id, to be set as `TELEGRAM_CHAT_ID` in `.env`. The bot answers only that chat.

## Limits and next steps

- **No retrieval evaluation yet.** There is no labelled set of questions with expected sources, so retrieval quality is not measured. This is the next piece of work.
- **No reranking.** Sources are ranked by embedding similarity alone.
- **Parallelism lives inside nodes.** Database searches run concurrently within one step; the graphs themselves are sequential.
- **Abstracts only.** Claims are verified against abstracts, not full texts.

## Author

Francesco Jacopo Abete · [LinkedIn](https://www.linkedin.com/in/francesco-jacopo-abete-0310ba292) · [GitHub](https://github.com/Jkabete)

Developed with AI-assisted development tools.
