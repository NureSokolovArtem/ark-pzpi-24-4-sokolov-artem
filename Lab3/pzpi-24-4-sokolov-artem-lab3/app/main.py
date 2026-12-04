from fastapi import FastAPI
from fastapi.openapi.docs import get_swagger_ui_html
from fastapi.responses import HTMLResponse
from sqlalchemy import text

from app import catalog, runs
from app.security import Db

app = FastAPI(
    title="Моделювання стійкості мережі цивільних сповіщувачів",
    description="Лабораторна робота № 3. Бізнес-логіка прогонів та адміністрування.",
    version="0.3.0",
    docs_url=None,
    swagger_ui_parameters={"showExtensions": False, "defaultModelsExpandDepth": -1},
)
app.include_router(catalog.router, prefix="/api/v1")
app.include_router(runs.router, prefix="/api/v1")


@app.get("/docs", include_in_schema=False)
def swagger_docs():
    docs = get_swagger_ui_html(
        openapi_url=app.openapi_url,
        title=app.title,
        swagger_ui_parameters=app.swagger_ui_parameters,
    )
    css = b'<style>.swagger-ui .curl-command{display:none}</style>'
    return HTMLResponse(docs.body.replace(b"</head>", css + b"</head>", 1))


@app.get("/health", tags=["Перевірка"])
def health(db: Db) -> dict[str, str]:
    db.execute(text("SELECT 1"))
    return {"status": "ok", "database": "postgresql", "lab": "3"}
