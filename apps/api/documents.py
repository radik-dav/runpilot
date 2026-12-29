"""Browser access to the loopback document collection."""

import asyncio
import os
import subprocess
from dataclasses import asdict
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Lock

import psycopg
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from packages.rag.document_search import MAX_BYTES, DocumentIndex, read_document
from packages.rag.documents import ask
from packages.storage.errors import StorageError

router = APIRouter(prefix="/api/v1/documents", tags=["local-documents"])
upload_slot = Lock()
answer_slot = Lock()
LOOPBACK = {"localhost", "127.0.0.1", "::1"}


def local_index(request: Request):
    if request.url.hostname not in LOOPBACK or not request.client or request.client.host not in LOOPBACK:
        raise HTTPException(404, "Документы доступны на локальном сервере.")
    origin = request.headers.get("origin")
    if origin and origin != f"{request.url.scheme}://{request.url.netloc}":
        # The dev client forwards the API through Vite. Its own loopback origin is allowed.
        if origin not in {"http://localhost:5173", "http://127.0.0.1:5173"}:
            raise HTTPException(403, "Источник запроса не разрешён.")
    if not os.environ.get("RUNPILOT_DOCUMENT_DB_URL"):
        raise HTTPException(503, "Задайте RUNPILOT_DOCUMENT_DB_URL для локальной коллекции.")
    return DocumentIndex.from_env()


def collection_key(collection: str):
    value = collection.strip()
    if not 1 <= len(value) <= 80 or not value.isprintable():
        raise HTTPException(422, "Имя коллекции должно содержать от 1 до 80 символов.")
    return value


def file_name(filename: str):
    if (not 1 <= len(filename) <= 180 or not filename.isprintable()
            or "/" in filename or "\\" in filename or Path(filename).suffix.lower() not in {".pdf", ".md"}):
        raise HTTPException(422, "Выберите файл PDF или Markdown.")
    return filename


class DocumentReadError(ValueError):
    """The uploaded file could not be decoded or exceeded extraction limits."""


def import_file(index, collection, path):
    try:
        fragments = read_document(path)
    except (ValueError, subprocess.SubprocessError) as error:
        raise DocumentReadError from error
    index.store(collection, fragments)
    return {"document": path.name, "fragments": len(fragments)}


@router.put("/upload")
async def upload(request: Request, collection: str, filename: str):
    index = local_index(request)
    collection = collection_key(collection)
    filename = file_name(filename)
    if request.headers.get("content-type") != "application/octet-stream":
        raise HTTPException(415, "Ожидается двоичная загрузка файла.")
    if not upload_slot.acquire(blocking=False):
        raise HTTPException(409, "Дождитесь завершения текущего импорта.")
    try:
        with TemporaryDirectory(prefix="runpilot-doc-") as directory:
            path = Path(directory) / filename
            total = 0
            with path.open("wb") as file:
                async for chunk in request.stream():
                    total += len(chunk)
                    if total > MAX_BYTES:
                        raise HTTPException(413, "Размер файла превышает 8 МиБ.")
                    file.write(chunk)
            # Finish before deleting the temporary file, including on cancellation.
            worker = asyncio.create_task(asyncio.to_thread(import_file, index, collection, path))
            try:
                return await asyncio.shield(worker)
            except asyncio.CancelledError:
                await worker
                raise
    except DocumentReadError:
        raise HTTPException(422, "Не удалось извлечь текст. Для сканов требуется OCR.") from None
    except FileNotFoundError:
        raise HTTPException(503, "Для извлечения текста из PDF нужен Poppler.") from None
    except (OSError, ValueError, StorageError, psycopg.Error):
        raise HTTPException(503, "Импорт недоступен. Проверьте pgvector и Nomic в Ollama.") from None
    finally:
        upload_slot.release()


class DocumentQuestion(BaseModel):
    collection: str
    question: str = Field(min_length=1, max_length=400)


@router.post("/answer")
def answer(request: Request, body: DocumentQuestion):
    index = local_index(request)
    collection = collection_key(body.collection)
    if not body.question.strip():
        raise HTTPException(422, "Введите вопрос.")
    if not answer_slot.acquire(blocking=False):
        raise HTTPException(409, "Дождитесь ответа на текущий вопрос.")
    try:
        return ask(index, collection, body.question.strip(), "hybrid")
    finally:
        answer_slot.release()


@router.get("/source")
def source(request: Request, collection: str, document: str, part: int):
    index = local_index(request)
    try:
        fragment = index.read(collection_key(collection), file_name(document), part)
    except (OSError, StorageError, psycopg.Error):
        raise HTTPException(503, "Коллекция недоступна.") from None
    if fragment is None:
        raise HTTPException(404, "Фрагмент не найден.")
    return asdict(fragment)
