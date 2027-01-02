# RunPilot

![RunPilot — race catalog, rules retrieval, and MCP](docs/images/runpilot-cover-catalog.webp)

[Open the public demo](https://radik-dav.github.io/runpilot/) · [Watch local RAG (48 seconds)](https://radik-dav.github.io/runpilot/demo/document-rag.mp4) · [Русский](README.md) · [CI](https://github.com/radik-dav/runpilot/actions/workflows/ci.yml)

RunPilot is a local assistant for runners and cyclists. It compares training weeks, explains changes with links to activities, and answers questions about uploaded race documents.

The private RunPilot Catalog pilot lets users find races in Moscow and the Moscow Region, compare distances, and check race rules through the website or MCP.

- Compare running or cycling weeks with a daily breakdown and traceable explanations.
- Import Garmin history through a read-only MCP connector that reports incomplete coverage.
- Upload a text PDF or Markdown file, ask a question, and open the quoted source with its PDF page number. RunPilot reports when the collection has no supporting evidence.

Hybrid retrieval reached **73.75% Recall@3** on 160 answerable questions across 40 synthetic excerpts. On the checked sample, local Gemma and Nomic selected the exact source set in **9/10** answerable cases and correctly declined **10/10** unsupported questions. [RAG acceptance report](specs/008-rag-postal-evidence/review.md)

**Stack** · Python, FastAPI, PostgreSQL/pgvector, SvelteKit, Garmin MCP, Ollama, BM25, and vector search.

## What to try

The public demo opens without an account. Start with the synthetic training data, then ask a question in the race rules panel, follow a citation, and use the parking example to see a refusal. [Open the race rules demo](https://radik-dav.github.io/runpilot/#rules) · [Public demo video](https://radik-dav.github.io/runpilot/demo/public-walkthrough.mp4)

The local RAG video shows a synthetic PDF going from upload to a highlighted source on page 1. The first question asks where to collect lost property. The next asks whether it can be collected by post, and the assistant declines because the PDF only describes collection at the information desk. [Watch the local RAG video](https://radik-dav.github.io/runpilot/demo/document-rag.mp4)

## Run the demo

Install Python 3.13, uv, and Node.js 24.

```sh
uv sync --frozen
(cd apps/web && npm ci && npm run build)
uv run uvicorn apps.api.main:app --port 8765
```

The local running example compares 36 km against 31 km and links its explanation to individual activities. [Open the local app](http://127.0.0.1:8765)

## Run document RAG locally

Start Ollama and install Poppler for text PDFs. After building the client, start pgvector and launch the app with the document database enabled:

```sh
ollama pull nomic-embed-text
ollama pull gemma4:12b
docker compose -f compose.rag.yaml up -d --wait
RUNPILOT_DOCUMENT_DB_URL=postgresql://runpilot:runpilot@127.0.0.1:5434/runpilot_documents \
  uv run uvicorn apps.api.main:app --port 8765
```

Open “Мои документы” (My documents), choose a collection, and upload a text PDF or Markdown file up to 8 MiB. [Open the local document panel](http://127.0.0.1:8765/#documents) · [Document setup and limits](docs/document-rag.md) · [Evaluation dataset](evals/document_corpus/README.md)
