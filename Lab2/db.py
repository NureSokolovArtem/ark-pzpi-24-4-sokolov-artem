from collections.abc import Iterator
from functools import lru_cache
from os import environ

from dotenv import load_dotenv
from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session


def database_url() -> str:
    load_dotenv(environ.get("LAB2_ENV_FILE", ".env"))
    url = environ.get("DATABASE_URL")
    if not url:
        raise RuntimeError("Set DATABASE_URL in .env or in the current environment.")
    return url


@lru_cache(maxsize=1)
def engine() -> Engine:
    return create_engine(
        database_url(), pool_pre_ping=True, connect_args={"options": "-c timezone=UTC"}
    )


def get_session() -> Iterator[Session]:
    with Session(engine(), expire_on_commit=False) as session:
        yield session
