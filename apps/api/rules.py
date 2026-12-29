"""API for browsing editions and answering questions about synthetic race rules."""

import os
from datetime import date, datetime
from html import escape
from threading import Lock
from zoneinfo import ZoneInfo

from fastapi import APIRouter, HTTPException
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field

from packages.rag import rules

router = APIRouter(prefix="/api/v1/rules")
inference_slot = Lock()


class Question(BaseModel):
    race: str
    question: str = Field(min_length=1, max_length=400)
    as_of: date | None = None


def today():
    return datetime.now(ZoneInfo("Europe/Moscow")).date()


@router.get("")
def catalog():
    return {"races": rules.catalog(), "today": today()}


@router.post("/answer")
def answer(body: Question):
    if body.race not in rules.corpus():
        raise HTTPException(404, "Старт не найден")
    if not body.question.strip():
        raise HTTPException(422, "Введите вопрос")
    enabled = os.environ.get("RUNPILOT_RAG_LOCAL") == "1"
    slot = enabled and inference_slot.acquire(blocking=False)
    try:
        result = rules.answer(body.race, body.as_of or today(), body.question, use_model=slot)
        if enabled and not slot and result["citations"]:
            result["fallback"] = True
            result["diagnostics"]["fallback_reason"] = "model_busy"
        return result
    finally:
        if slot:
            inference_slot.release()


@router.get("/{race}/{revision}", response_class=HTMLResponse)
def original(race: str, revision: str):
    try:
        sections = rules.clauses(race, revision)
    except KeyError:
        raise HTTPException(404, "Редакция не найдена") from None
    title = escape(rules.corpus()[race]["title"])
    paragraphs = "".join(
        f'<section id="{escape(clause.id)}"><h2>{escape(rules.TOPICS[clause.topic][0])}</h2>'
        f'<p>{escape(clause.text)}</p></section>' for clause in sections
    )
    return HTMLResponse(
        '<!doctype html><html lang="ru"><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        f'<title>{title} · Регламент</title>'
        '<style>body{max-width:44rem;margin:2rem auto;padding:0 1rem;font:1rem/1.6 system-ui;'
        'background:#101715;color:#fafcf6}a{color:#c0fa68}section{padding:.5rem 1rem;'
        'margin:.75rem 0;background:#1b2521;border-radius:12px}'
        'section:target{outline:2px solid #c0fa68}h2{font-size:1.05rem}</style>'
        f'<main><a href="/#rules">RunPilot</a><h1>{title}</h1>'
        f'<p>Демонстрационный регламент · редакция от {escape(revision)}</p>{paragraphs}</main></html>'
    )
