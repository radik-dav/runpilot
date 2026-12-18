from pathlib import Path
from typing import Literal

from fastapi import FastAPI
from fastapi.responses import FileResponse

from packages.activities.demo import summary

app = FastAPI(title="RunPilot")


@app.get("/")
def home():
    return FileResponse(Path(__file__).resolve().parents[1] / "web/index.html")


@app.get("/api/week")
def week(sport: Literal["run", "bike"] = "run"):
    return summary(sport)
