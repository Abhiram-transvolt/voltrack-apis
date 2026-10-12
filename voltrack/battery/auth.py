import datetime as dt

import jwt
from django.conf import settings
from django.contrib.auth import get_user_model
from ninja.security import HttpBearer

JWT_ALGORITHM = "HS256"
ACCESS_TOKEN_TTL = dt.timedelta(minutes=30)
REFRESH_TOKEN_TTL = dt.timedelta(days=14)


def _encode(user, token_type, ttl):
    now = dt.datetime.now(dt.timezone.utc)
    payload = {
        "user_id": user.pk,
        "type": token_type,
        "iat": now,
        "exp": now + ttl,
    }
    return jwt.encode(payload, settings.SECRET_KEY, algorithm=JWT_ALGORITHM)


def issue_token_pair(user):
    return {
        "access": _encode(user, "access", ACCESS_TOKEN_TTL),
        "refresh": _encode(user, "refresh", REFRESH_TOKEN_TTL),
        "expires_in": int(ACCESS_TOKEN_TTL.total_seconds()),
    }


def issue_access_token(user):
    return {
        "access": _encode(user, "access", ACCESS_TOKEN_TTL),
        "expires_in": int(ACCESS_TOKEN_TTL.total_seconds()),
    }


def decode_token(token, expected_type):
    try:
        payload = jwt.decode(token, settings.SECRET_KEY, algorithms=[JWT_ALGORITHM])
    except jwt.PyJWTError:
        return None
    if payload.get("type") != expected_type:
        return None
    return payload


def get_user_from_payload(payload):
    User = get_user_model()
    try:
        return User.objects.get(pk=payload["user_id"], is_active=True)
    except User.DoesNotExist:
        return None


class JWTAuth(HttpBearer):
    """Bearer-token auth for the mobile app. Tried before django_auth (session+CSRF)
    on every operation, so browser requests (no Authorization header) fall through
    to session auth unaffected, and mobile requests never touch CSRF at all."""

    def authenticate(self, request, token):
        payload = decode_token(token, "access")
        if not payload:
            return None
        user = get_user_from_payload(payload)
        if not user:
            return None
        request.user = user
        return user


jwt_auth = JWTAuth()
