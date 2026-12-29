"""Local document ingestion and retrieval, isolated from the activity database."""

import math
import os
import re
import subprocess
from dataclasses import dataclass
from itertools import islice
from pathlib import Path

from snowballstemmer import stemmer
from psycopg.errors import UndefinedTable
from psycopg.rows import dict_row

from packages.storage.connection import connect

from . import ollama
from .rules import lexical_scores, tokens

MAX_BYTES = 8 * 1024 * 1024
MAX_CHUNKS = 200
CHUNK_SIZE = 900
SEARCH_LIMIT = 12
FILLER_WORDS = frozenset(
    "а в во где до есть и из как какая какие какой когда ли мне можно на "
    "нужно о от по при с со у через что это я".split()
)

SCHEMA = """
CREATE TABLE IF NOT EXISTS runpilot_documents (
    collection text NOT NULL,
    document text NOT NULL,
    part integer NOT NULL,
    page integer,
    body text NOT NULL,
    embedding vector(768) NOT NULL,
    PRIMARY KEY (collection, document, part)
)
"""


@dataclass(frozen=True)
class Fragment:
    document: str
    part: int
    page: int | None
    body: str

    @property
    def ref(self):
        return f"{self.document}#{self.part}"


def split_text(text):
    """Pack paragraphs without crossing pages. Bound even single long paragraphs."""
    block = ""
    paragraphs = re.split(r"\n\s*\n", text.strip())
    for paragraph in paragraphs:
        remaining = " ".join(paragraph.split())
        while len(remaining) > CHUNK_SIZE:
            if block:
                yield block
                block = ""
            split = remaining.rfind(" ", 0, CHUNK_SIZE + 1)
            split = split if split > 0 else CHUNK_SIZE
            yield remaining[:split]
            remaining = remaining[split:].lstrip()
        if not remaining:
            continue
        if block and len(block) + len(remaining) + 2 > CHUNK_SIZE:
            yield block
            block = ""
        block = f"{block}\n\n{remaining}" if block else remaining
    if block:
        yield block


def read_document(path):
    if not path.is_file() or path.stat().st_size > MAX_BYTES:
        raise ValueError("Ожидается локальный файл до 8 МиБ")
    suffix = path.suffix.lower()
    if suffix == ".pdf":
        result = subprocess.run(
            ["pdftotext", "-layout", str(path.resolve()), "-"],
            capture_output=True, timeout=15, check=True,
        )
        if len(result.stdout) > MAX_BYTES:
            raise ValueError("Слишком большой объём текста PDF")
        pages = enumerate(result.stdout.decode("utf-8").split("\f"), 1)
    elif suffix == ".md":
        pages = [(None, path.read_text(encoding="utf-8"))]
    else:
        raise ValueError("Поддерживаются только .pdf и .md")
    extracted = ((page, chunk) for page, text in pages for chunk in split_text(text))
    parts = list(islice(extracted, MAX_CHUNKS + 1))
    if not parts or len(parts) > MAX_CHUNKS:
        raise ValueError("Документ пуст или превышает 200 фрагментов. Для сканов требуется OCR.")
    return [Fragment(path.name, i, page, body) for i, (page, body) in enumerate(parts, 1)]


def vector_text(vector):
    if len(vector) != 768 or not all(math.isfinite(x) for x in vector):
        raise ValueError("Ожидается 768-мерный вектор Nomic")
    return "[" + ",".join(map(str, vector)) + "]"


class DocumentIndex:
    def __init__(self, url):
        self.url = url

    @classmethod
    def from_env(cls):
        url = os.environ.get("RUNPILOT_DOCUMENT_DB_URL")
        if not url:
            raise ValueError("Укажите RUNPILOT_DOCUMENT_DB_URL")
        return cls(url)

    def store(self, collection, fragments):
        rows = []
        for start in range(0, len(fragments), 16):
            batch = fragments[start:start + 16]
            vectors = ollama.embed("search_document", [f"{f.document}\n{f.body}" for f in batch])
            rows.extend(
                (collection, f.document, f.part, f.page, f.body, vector_text(vector))
                for f, vector in zip(batch, vectors, strict=True)
            )
        # Replace one document atomically. Failed indexing leaves its old version intact.
        with connect(self.url, connect_timeout=4) as conn:
            conn.execute("SELECT pg_advisory_xact_lock(9817401)")
            conn.execute("CREATE EXTENSION IF NOT EXISTS vector")
            conn.execute(SCHEMA)
            conn.execute("DELETE FROM runpilot_documents WHERE collection = %s AND document = %s",
                         (collection, fragments[0].document))
            with conn.cursor() as cur:
                cur.executemany("INSERT INTO runpilot_documents VALUES (%s,%s,%s,%s,%s,%s::vector)", rows)

    def read(self, collection, document, part):
        try:
            with connect(self.url, connect_timeout=4, row_factory=dict_row) as conn:
                row = conn.execute(
                    "SELECT document, part, page, body FROM runpilot_documents "
                    "WHERE collection = %s AND document = %s AND part = %s", (collection, document, part),
                ).fetchone()
            return Fragment(**row) if row else None
        except UndefinedTable:
            return None

    def search(self, collection, question, strategy):
        with connect(self.url, connect_timeout=4, row_factory=dict_row) as conn:
            # One snapshot for lexical and vector rankings during concurrent replacements.
            conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            if conn.execute("SELECT to_regclass('runpilot_documents') AS table_name").fetchone()["table_name"] is None:
                return []
            if not conn.execute(
                "SELECT 1 FROM runpilot_documents WHERE collection = %s LIMIT 1", (collection,),
            ).fetchone():
                return []
            if strategy == "bm25":
                rows = conn.execute(
                    "SELECT document, part, page, body FROM runpilot_documents "
                    "WHERE collection = %s ORDER BY document, part", (collection,),
                ).fetchall()
            else:
                query_vector = vector_text(ollama.embed("search_query", [question])[0])
                limit = SEARCH_LIMIT if strategy == "vector" else None
                rows = conn.execute(
                    "SELECT document, part, page, body FROM runpilot_documents "
                    "WHERE collection = %s ORDER BY embedding <=> %s::vector, document, part LIMIT %s",
                    (collection, query_vector, limit),
                ).fetchall()
        fragments = [Fragment(**row) for row in rows]
        return rank_fragments(fragments, question, strategy)


def rank_fragments(fragments, question, strategy):
    """Vector and hybrid search receive fragments ordered by cosine distance."""
    if not fragments:
        return []
    if strategy == "vector":
        return fragments[:SEARCH_LIMIT]
    canonical_order = sorted(range(len(fragments)),
                             key=lambda i: (fragments[i].document, fragments[i].part))
    documents = [fragments[i].body for i in canonical_order]
    russian = stemmer("russian")

    def normalized(text):
        return russian.stemWords([word for word in tokens(text) if word not in FILLER_WORDS])

    scores = lexical_scores(question, documents, normalized)
    positions = sorted(range(len(scores)), key=lambda i: -scores[i])
    text_order = [canonical_order[i] for i in positions if scores[i] > 0]
    if strategy == "bm25":
        return [fragments[i] for i in text_order[:SEARCH_LIMIT]]
    text_positions = {idx: pos for pos, idx in enumerate(text_order, 1)}

    def fused(index):
        text_rank = text_positions.get(index)
        return 1 / (24 + index + 1) + (1 / (24 + text_rank) if text_rank else 0)

    ordering = sorted(range(len(fragments)), key=lambda i: -fused(i))
    return [fragments[i] for i in ordering[:SEARCH_LIMIT]]
