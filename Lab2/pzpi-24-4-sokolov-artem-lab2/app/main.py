from fastapi import FastAPI
from sqlalchemy import text

from app import catalog, runs

app = FastAPI(
    title="Моделювання стійкості мережі цивільних сповіщувачів",
    description="Навчальний REST API. Робота з PostgreSQL і прогін для двох вузлів.",
    version="0.2.0",
)
app.include_router(catalog.router, prefix="/api/v1")
app.include_router(runs.router, prefix="/api/v1")


@app.get("/health", tags=["Перевірка"])
def health(db: catalog.Db) -> dict[str, str]:
    db.execute(text("SELECT 1"))
    return {"status": "ok", "database": "postgresql"}
