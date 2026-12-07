"""Accès PostgreSQL : schéma du service (extraits indexés, cache, journal), à part des tables de Laravel."""

import json
import re

import numpy as np
import psycopg
from pgvector.psycopg import register_vector
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

# En production, le rôle du service n'a pas le droit de créer extensions ni schéma (deploy/role-chatbot.sql le
# fait) : on ne les crée que s'ils manquent, car « IF NOT EXISTS » vérifie le droit avant l'existence.
SCHEMA = """
DO $$ BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_extension WHERE extname = 'vector') THEN CREATE EXTENSION vector; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_extension WHERE extname = 'unaccent') THEN CREATE EXTENSION unaccent; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_namespace WHERE nspname = '{schema}') THEN CREATE SCHEMA {schema}; END IF;
END $$;

DO $$ BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_ts_config c JOIN pg_namespace n ON n.oid = c.cfgnamespace
                   WHERE c.cfgname = 'gv_fr' AND n.nspname = '{schema}') THEN
        CREATE TEXT SEARCH CONFIGURATION {schema}.gv_fr (COPY = french);
        ALTER TEXT SEARCH CONFIGURATION {schema}.gv_fr
            ALTER MAPPING FOR hword, hword_part, word WITH unaccent, french_stem;
    END IF;
END $$;

CREATE TABLE IF NOT EXISTS {schema}.chunks (
    id          bigserial PRIMARY KEY,
    source_id   text NOT NULL,
    source_type text NOT NULL,
    title       text NOT NULL,
    url         text NOT NULL DEFAULT '',
    position    int  NOT NULL,
    content     text NOT NULL,
    embedding   vector({dim}) NOT NULL,
    tsv         tsvector NOT NULL,
    indexed_at  timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS chunks_source ON {schema}.chunks (source_id);
CREATE INDEX IF NOT EXISTS chunks_tsv ON {schema}.chunks USING gin (tsv);
CREATE INDEX IF NOT EXISTS chunks_hnsw ON {schema}.chunks USING hnsw (embedding vector_cosine_ops);

CREATE TABLE IF NOT EXISTS {schema}.meta (key text PRIMARY KEY, value text NOT NULL);

CREATE TABLE IF NOT EXISTS {schema}.qa_cache (
    question   text PRIMARY KEY,
    answer     text NOT NULL,
    sources    jsonb NOT NULL,
    hits       int NOT NULL DEFAULT 0,
    created_at timestamptz NOT NULL DEFAULT now()
);

-- Journal d'audit : seule la question filtrée (sans données personnelles) est conservée.
CREATE TABLE IF NOT EXISTS {schema}.exchanges (
    id         bigserial PRIMARY KEY,
    created_at timestamptz NOT NULL DEFAULT now(),
    canal      text NOT NULL DEFAULT 'web',
    question   text NOT NULL,
    answer     text,
    sources    jsonb NOT NULL DEFAULT '[]',
    top_score  real,
    refused    text,
    cached     boolean NOT NULL DEFAULT false,
    provider   text,
    redactions int NOT NULL DEFAULT 0,
    latency_ms int,
    feedback   smallint
);
CREATE INDEX IF NOT EXISTS exchanges_created ON {schema}.exchanges (created_at);

-- Consommation du modèle de langage (jetons) : aucune donnée de contenu.
CREATE TABLE IF NOT EXISTS {schema}.usage (
    id         bigserial PRIMARY KEY,
    created_at timestamptz NOT NULL DEFAULT now(),
    nature     text NOT NULL,
    provider   text NOT NULL,
    tokens_in  int NOT NULL,
    tokens_out int NOT NULL
);
CREATE INDEX IF NOT EXISTS usage_created ON {schema}.usage (created_at);
"""


def or_query(q: str) -> str:
    """Requête plein texte tolérante : les mots significatifs reliés par OU (le classement fait le reste)."""
    words = [w for w in re.findall(r"\w+", q.lower()) if len(w) >= 3]
    return " | ".join(dict.fromkeys(words))


class Database:
    def __init__(self, dsn: str, dim: int, schema: str = "chatbot"):
        if not re.fullmatch(r"[a-z_][a-z0-9_]*", schema):
            raise ValueError(f"nom de schéma invalide : {schema}")
        self.dsn, self.dim, self.schema = dsn, dim, schema
        self.pool: ConnectionPool | None = None

    def open(self) -> None:
        # Le schéma doit exister avant que register_vector ne cherche le type `vector`.
        with psycopg.connect(self.dsn, autocommit=True) as c:
            c.execute(SCHEMA.replace("{schema}", self.schema).replace("{dim}", str(self.dim)))
        self.pool = ConnectionPool(
            self.dsn, min_size=1, max_size=8, open=True,
            kwargs={"row_factory": dict_row, "options": f"-c search_path={self.schema},public"},
            configure=register_vector,
        )

    def close(self) -> None:
        self.pool.close()

    # --- Index ---------------------------------------------------------------

    def replace_source(self, src: dict, chunks: list[str], vectors: list[list[float]]) -> None:
        with self.pool.connection() as c, c.transaction():
            c.execute("DELETE FROM chunks WHERE source_id = %s", (src["source_id"],))
            for i, (text, vec) in enumerate(zip(chunks, vectors)):
                c.execute(
                    """INSERT INTO chunks (source_id, source_type, title, url, position, content, embedding, tsv)
                       VALUES (%s, %s, %s, %s, %s, %s, %s, to_tsvector('gv_fr', %s))""",
                    (src["source_id"], src["source_type"], src["title"], src.get("url") or "", i, text,
                     np.array(vec, dtype=np.float32), f"{src['title']}\n{text}"),
                )
            # Un contenu a changé : les réponses en cache peuvent être périmées.
            c.execute("DELETE FROM qa_cache")

    def delete_source(self, source_id: str) -> int:
        with self.pool.connection() as c, c.transaction():
            n = c.execute("DELETE FROM chunks WHERE source_id = %s", (source_id,)).rowcount
            if n:
                c.execute("DELETE FROM qa_cache")
        return n

    def source_ids(self, source_type: str | None = None) -> set[str]:
        with self.pool.connection() as c:
            rows = c.execute(
                "SELECT DISTINCT source_id FROM chunks WHERE %(t)s::text IS NULL OR source_type = %(t)s",
                {"t": source_type},
            ).fetchall()
        return {r["source_id"] for r in rows}

    def get_meta(self, key: str) -> str | None:
        with self.pool.connection() as c:
            row = c.execute("SELECT value FROM meta WHERE key = %s", (key,)).fetchone()
        return row["value"] if row else None

    def set_meta(self, key: str, value: str) -> None:
        with self.pool.connection() as c:
            c.execute(
                "INSERT INTO meta VALUES (%s, %s) ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value",
                (key, value),
            )

    def wipe_index(self) -> None:
        with self.pool.connection() as c:
            c.execute("TRUNCATE chunks, qa_cache")

    # --- Recherche hybride ---------------------------------------------------

    def hybrid_search(self, question: str, vector: list[float], k: int, pool: int = 30) -> list[dict]:
        """Similarité cosinus (HNSW) et plein texte, fusionnés par RRF (k=60).

        `similarity` reste la similarité cosinus brute, utilisée pour le seuil de refus.
        """
        tsq = or_query(question)
        with self.pool.connection() as c:
            return c.execute(
                """
                WITH v AS (
                    SELECT id, 1 - (embedding <=> %(e)s) AS similarity,
                           row_number() OVER (ORDER BY embedding <=> %(e)s) AS r
                    FROM chunks ORDER BY embedding <=> %(e)s LIMIT %(pool)s
                ), q AS (
                    SELECT to_tsquery('gv_fr', %(tsq)s) AS q WHERE %(tsq)s <> ''
                ), t AS (
                    SELECT c.id, row_number() OVER (ORDER BY ts_rank_cd(c.tsv, q.q) DESC) AS r
                    FROM chunks c, q WHERE c.tsv @@ q.q
                    ORDER BY ts_rank_cd(c.tsv, q.q) DESC LIMIT %(pool)s
                )
                SELECT c.id, c.source_id, c.source_type, c.title, c.url, c.content,
                       COALESCE(v.similarity, 1 - (c.embedding <=> %(e)s)) AS similarity,
                       COALESCE(1.0 / (60 + v.r), 0) + COALESCE(1.0 / (60 + t.r), 0) AS rrf,
                       v.r AS vector_rank, t.r AS text_rank
                FROM v FULL JOIN t USING (id) JOIN chunks c ON c.id = COALESCE(v.id, t.id)
                ORDER BY rrf DESC LIMIT %(k)s
                """,
                {"e": np.array(vector, dtype=np.float32), "tsq": tsq, "pool": pool, "k": k},
            ).fetchall()

    # --- Cache ---------------------------------------------------------------

    def cache_get(self, key: str) -> dict | None:
        with self.pool.connection() as c:
            return c.execute(
                # 24 h au plus : une réponse datée (« le scrutin aura lieu… ») ne doit pas survivre à l'événement.
                "UPDATE qa_cache SET hits = hits + 1 WHERE question = %s AND created_at > now() - interval '1 day' "
                "RETURNING answer, sources", (key,),
            ).fetchone()

    def cache_put(self, key: str, answer: str, sources: list[dict]) -> None:
        with self.pool.connection() as c:
            c.execute(
                """INSERT INTO qa_cache (question, answer, sources) VALUES (%s, %s, %s)
                   ON CONFLICT (question) DO UPDATE SET answer = EXCLUDED.answer, sources = EXCLUDED.sources,
                                                      created_at = now()""",
                (key, answer, json.dumps(sources)),
            )

    # --- Journal -------------------------------------------------------------

    def log(self, **row) -> int:
        row.setdefault("sources", [])
        row["sources"] = json.dumps(row["sources"])
        cols = ", ".join(row)
        vals = ", ".join(f"%({k})s" for k in row)
        with self.pool.connection() as c:
            return c.execute(f"INSERT INTO exchanges ({cols}) VALUES ({vals}) RETURNING id", row).fetchone()["id"]

    def feedback(self, exchange_id: int, value: int) -> bool:
        with self.pool.connection() as c:
            return c.execute("UPDATE exchanges SET feedback = %s WHERE id = %s", (value, exchange_id)).rowcount == 1

    def personnalites(self) -> list[str]:
        """Noms des candidats indexés : personnalités publiques, à ne pas masquer comme des données personnelles."""
        with self.pool.connection() as c:
            return [r["title"] for r in c.execute("SELECT DISTINCT title FROM chunks WHERE source_type = 'candidat'")]

    def count_today(self) -> int:
        """Appels au modèle depuis minuit (les réponses servies par le cache ne comptent pas)."""
        with self.pool.connection() as c:
            return c.execute(
                "SELECT count(*) AS n FROM exchanges WHERE created_at >= date_trunc('day', now()) AND NOT cached"
                " AND refused IS NULL"
            ).fetchone()["n"]

    def purge(self, days: int) -> int:
        with self.pool.connection() as c:
            return c.execute(
                "DELETE FROM exchanges WHERE created_at < now() - make_interval(days => %s)", (days,)
            ).rowcount

    def usage_log(self, nature: str, provider: str, tokens_in: int, tokens_out: int) -> None:
        with self.pool.connection() as c:
            c.execute("INSERT INTO usage (nature, provider, tokens_in, tokens_out) VALUES (%s, %s, %s, %s)",
                      (nature, provider, tokens_in, tokens_out))

    def stats(self) -> dict:
        with self.pool.connection() as c:
            idx = c.execute(
                "SELECT count(*) AS chunks, count(DISTINCT source_id) AS sources, max(indexed_at) AS last_indexed"
                " FROM chunks"
            ).fetchone()
            par_type = c.execute(
                "SELECT source_type, count(DISTINCT source_id) AS sources, count(*) AS chunks FROM chunks"
                " GROUP BY source_type ORDER BY source_type"
            ).fetchall()
            ex = c.execute(
                """SELECT count(*) AS total,
                          count(*) FILTER (WHERE created_at >= date_trunc('day', now())) AS today,
                          count(*) FILTER (WHERE cached) AS cached,
                          count(*) FILTER (WHERE refused IS NOT NULL) AS refused,
                          count(*) FILTER (WHERE feedback = 1) AS thumbs_up,
                          count(*) FILTER (WHERE feedback = -1) AS thumbs_down
                   FROM exchanges"""
            ).fetchone()
        return {"index": idx, "par_type": par_type, "exchanges": ex}
