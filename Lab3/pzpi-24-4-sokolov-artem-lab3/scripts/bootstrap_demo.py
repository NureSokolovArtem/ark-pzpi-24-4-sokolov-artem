from os import environ

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db import engine
from app.models import User
from app.security import hash_password

DEMO_USERS = (
    ("admin", "admin@lab3.example", "LAB3_ADMIN_PASSWORD", "Адміністратор стенда"),
    ("operator", "operator@lab3.example", "LAB3_OPERATOR_PASSWORD", "Оператор стенда"),
    ("observer", "observer@lab3.example", "LAB3_OBSERVER_PASSWORD", "Спостерігач стенда"),
)


def bootstrap_demo():
    database = engine()
    if database.url.host not in {"localhost", "127.0.0.1", "::1"}:
        raise SystemExit("Демонстраційні записи підтримуються лише в локальній базі.")
    accounts = []
    for role, email, env_key, name in DEMO_USERS:
        password = environ.get(env_key)
        if password is None or not 10 <= len(password) <= 128 or not all(" " <= c <= "~" for c in password):
            raise SystemExit(f"Укажіть локальний пароль {env_key} (10-128 символів ASCII).")
        accounts.append((role, email, password, name))

    with Session(database) as db, db.begin():
        db.execute(select(func.pg_advisory_xact_lock(305027)))
        for role, email, password, name in accounts:
            existing = db.scalar(select(User).where(User.email == email))
            if existing is None:
                db.add(User(role=role, email=email, name=name, password_hash=hash_password(password)))
            elif existing.role != role or existing.password_hash is None:
                raise SystemExit(f"Перевірте роль і стан облікового запису {email}.")


if __name__ == "__main__":
    bootstrap_demo()
