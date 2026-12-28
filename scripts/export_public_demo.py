"""Export only synthetic snapshots and rule originals for the standalone demo."""

import argparse
import asyncio
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlencode

from apps.api.main import create_app, utc_now
from packages.rag import rules

AS_OF = datetime(2026, 12, 28, 12, tzinfo=timezone.utc)


async def export(output):
    app = create_app()
    app.dependency_overrides[utc_now] = lambda: AS_OF

    async def request(path, query=None, body=None):
        messages = []

        async def receive():
            return {"type": "http.request", "body": json.dumps(body).encode(), "more_body": False}

        async def send(message):
            messages.append(message)

        await app({
            "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1",
            "method": "POST" if body is not None else "GET",
            "path": path, "raw_path": path.encode(), "root_path": "",
            "scheme": "http", "query_string": urlencode(query or {}).encode(),
            "headers": [(b"content-type", b"application/json")],
            "client": ("build", 1), "server": ("build", 80),
        }, receive, send)
        status = next(m["status"] for m in messages if m["type"] == "http.response.start")
        if status not in (200, 202):
            raise RuntimeError(f"Export failed: {path} returned {status}")
        return b"".join(m.get("body", b"") for m in messages if m["type"] == "http.response.body")

    output.mkdir(parents=True, exist_ok=True)
    async with app.router.lifespan_context(app):
        calendar = json.loads(await request("/api/v1/calendar", {"source": "demo"}))
        weeks, activities, runs, revisions = {}, {}, {}, {}
        # Offer the weeks backed by fixture data, plus the standard profile calendar.
        for sport in ("run", "bike"):
            for week in calendar["weeks"]:
                params = {"source": "demo", "sport": sport, "week": week}
                key = f"{sport}/{week}"
                data = weeks[key] = json.loads(await request("/api/v1/weeks", params))
                for period in data["weeks"].values():
                    for activity in period["activities"]:
                        aid = activity["id"]
                        if aid not in activities:
                            activities[aid] = json.loads(await request(f"/api/v1/activities/{aid}"))
                if not any(period["activities"] for period in data["weeks"].values()):
                    continue
                run_id = json.loads(await request("/api/v1/runs", body=params))["run"]["id"]
                for _ in range(100):
                    result = json.loads(await request(f"/api/v1/runs/{run_id}"))
                    if result["run"]["state"] not in ("queued", "running"):
                        if result["run"]["metrics"]["model_requests"] != 0:
                            raise RuntimeError("Public export must use the template path")
                        runs[key] = result
                        break
                    await asyncio.sleep(.02)
                else:
                    raise RuntimeError("Timed out exporting a template")
        for race in rules.catalog():
            for revision in race["revisions"]:
                key = f"{race['id']}/{revision}"
                revisions[key] = [
                    {"id": c.id, "topic": c.topic, "title": rules.TOPICS[c.topic][0], "quote": c.text}
                    for c in rules.clauses(race["id"], revision)
                ]
                path = output / "rules" / key / "index.html"
                path.parent.mkdir(parents=True, exist_ok=True)
                html = (await request(f"/api/v1/rules/{key}")).decode()
                path.write_text(html.replace('href="/#rules"', 'href="../../../#rules"'), encoding="utf-8")
    (output / "data.json").write_text(json.dumps({
        "calendar": calendar, "weeks": weeks, "activities": activities, "runs": runs,
        "catalog": {"today": AS_OF.date().isoformat(), "races": rules.catalog()},
        "revisions": revisions, "topics": rules.TOPICS, "boundary": rules.BOUNDARY.pattern,
        "unsupported": rules.UNSUPPORTED.pattern,
    }, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    # Discard deployment configuration and credentials even when present in the caller's shell.
    with patch.dict(os.environ, {}, clear=True):
        asyncio.run(export(args.output))
