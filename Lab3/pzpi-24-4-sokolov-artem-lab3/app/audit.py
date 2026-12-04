from sqlalchemy.orm import Session

from app.models import AuditEntry, User


def record_action(db: Session, actor: User, action: str, target_type: str,
                  target_id: int, **details: object) -> None:
    db.add(AuditEntry(actor_id=actor.id, actor_role=actor.role, action=action,
                      target_type=target_type, target_id=target_id, details=details))
