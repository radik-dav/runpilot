# RunPilot

RunPilot is a local sports analytics assistant for runners and cyclists. It compares training weeks, explains changes using links to activities, and imports Garmin history through a read-only MCP connector. The demo uses synthetic data and runs without accounts or keys.

[Open the public demo](https://radik-dav.github.io/runpilot/) · [Public demo video](docs/images/demo-public.mp4) · [Local Gemma demo](docs/images/demo-local-model.mp4) · [Screenshots and Russian README](README.md) · [GitHub Actions](https://github.com/radik-dav/runpilot/actions)

## Run the demo

Install Python 3.13, uv, and Node.js 24.

```sh
uv sync --frozen
(cd apps/web && npm ci && npm run build)
uv run uvicorn apps.api.main:app --port 8765
```

Open [the local app](http://127.0.0.1:8765). The running example compares 36 km against 31 km. Open its explanation, then try the race rules panel and follow a citation to the source. Ask about parking to see the response when evidence is missing.

## Document search

The optional document CLI indexes Markdown and text PDFs in a separate PostgreSQL database with pgvector. It supports BM25, vector search and reciprocal rank fusion. Local Gemma reranks the evidence and returns cited excerpts. Poppler is needed for PDFs. Garmin data stays in the activity path.

[Document setup and limits](docs/document-rag.md) · [Evaluation dataset](evals/document_corpus/README.md)

Python, FastAPI, PostgreSQL, SvelteKit, Garmin MCP, Ollama and GitHub Actions.
