from hashlib import scrypt, sha256
from hmac import compare_digest
from secrets import token_bytes, token_urlsafe
from typing import Annotated

from fastapi import Depends, HTTPException, Security
from fastapi.security import APIKeyHeader, HTTPBasic, HTTPBasicCredentials
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import get_session
from app.models import Node, User

Db = Annotated[Session, Depends(get_session)]
user_scheme = HTTPBasic(scheme_name="LabUser", auto_error=False)
device_scheme = APIKeyHeader(name="X-Node-Key", scheme_name="LabNode", auto_error=False)


def password_digest(password: str, salt: bytes) -> str:
    return scrypt(password.encode("utf-8"), salt=salt, n=16384, r=8, p=1, dklen=32).hex()


def hash_password(password: str) -> str:
    salt = token_bytes(16)
    return salt.hex() + password_digest(password, salt)


def get_actor(db: Db, credentials: Annotated[HTTPBasicCredentials | None, Security(user_scheme)]) -> User:
    failure = HTTPException(401, "Потрібні дійсні облікові дані користувача.",
                            headers={"WWW-Authenticate": "Basic"})
    if credentials is None or len(credentials.password) > 128 or len(credentials.username) > 254:
        raise failure
    actor = db.scalar(select(User).where(User.email == credentials.username.strip().lower()))
    stored = actor.password_hash if actor and actor.password_hash else "0" * 96
    tested = password_digest(credentials.password, bytes.fromhex(stored[:32]))
    if not compare_digest(tested, stored[32:]) or actor is None or actor.password_hash is None:
        raise failure
    return actor


Actor = Annotated[User, Depends(get_actor)]


def require_roles(*allowed: str):
    def authorize(actor: Actor) -> User:
        if actor.role not in allowed:
            raise HTTPException(403, "Ця операція недоступна для поточної ролі.")
        return actor
    return authorize


Admin = Annotated[User, Depends(require_roles("admin"))]
Operator = Annotated[User, Depends(require_roles("admin", "operator"))]


def digest_key(key: str) -> str:
    return sha256(key.encode("utf-8")).hexdigest()


def issue_device_key(node: Node) -> str:
    key = f"{node.id}.{token_urlsafe(32)}"
    node.key_hash = digest_key(key)
    return key


def get_device(
    node_id: int, db: Db, key: Annotated[str | None, Security(device_scheme)]
) -> Node:
    failure = HTTPException(401, "Потрібен дійсний ключ вузла.")
    if key is None or len(key) > 96:
        raise failure
    encoded_id, separator, _ = key.partition(".")
    if not separator or not encoded_id.isascii() or not encoded_id.isdecimal() or len(encoded_id) > 19:
        raise failure
    device_id = int(encoded_id)
    if device_id > 2**63 - 1:
        raise failure
    device = db.get(Node, device_id)
    if device is None or device.key_hash is None or not compare_digest(device.key_hash, digest_key(key)):
        raise failure
    if device.id != node_id:
        raise HTTPException(403, "Ключ належить іншому вузлу.")
    return device


Device = Annotated[Node, Depends(get_device)]
