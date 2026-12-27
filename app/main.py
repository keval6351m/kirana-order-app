import os
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.seed import seed_from_csv


@asynccontextmanager
async def lifespan(_app: FastAPI):
    seed_from_csv()
    yield


app = FastAPI(title="Kirana Order App", lifespan=lifespan)


@app.get("/health")
def health() -> dict:
    return {
        "status": "ok",
        "llm_configured": bool(os.getenv("LLM_API_KEY", "").strip()),
    }
