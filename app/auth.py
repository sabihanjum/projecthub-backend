from datetime import datetime, timedelta, timezone
from uuid import uuid4

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from jose import JWTError, jwt
from pwdlib import PasswordHash
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import settings
from app.database import get_db
from app.models import AuthToken, User

ALGORITHM = "HS256"
password_hash = PasswordHash.recommended()
bearer = HTTPBearer(auto_error=False)


def hash_password(password: str) -> str:
    return password_hash.hash(password)


def verify_password(password: str, hashed: str) -> bool:
    return password_hash.verify(password, hashed)


def issue_token(db: Session, user: User) -> str:
    now = datetime.now(timezone.utc)
    expires = now + timedelta(minutes=settings.access_token_expire_minutes)
    jti = uuid4().hex
    token = jwt.encode({"sub": str(user.id), "jti": jti, "iat": now, "exp": expires}, settings.secret_key, algorithm=ALGORITHM)
    db.add(AuthToken(jti=jti, user_id=user.id, expires_at=expires))
    db.commit()
    return token


def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer),
    db: Session = Depends(get_db),
) -> User:
    if credentials is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Authentication required")
    try:
        payload = jwt.decode(credentials.credentials, settings.secret_key, algorithms=[ALGORITHM])
        token = db.scalar(select(AuthToken).where(AuthToken.jti == payload.get("jti")))
        user = db.get(User, int(payload["sub"]))
    except (JWTError, KeyError, TypeError, ValueError):
        token = None
        user = None
    if token is None or token.revoked or user is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid or revoked token")
    return user


def revoke_token(db: Session, encoded_token: str) -> None:
    payload = jwt.decode(encoded_token, settings.secret_key, algorithms=[ALGORITHM])
    token = db.scalar(select(AuthToken).where(AuthToken.jti == payload["jti"]))
    if token is not None:
        token.revoked = True
        db.commit()
