from typing import Any

import httpx

from app.config import Settings


class AuthenticationError(ValueError):
    pass


class AuthenticationUnavailable(RuntimeError):
    pass


def user_matches_identifier(user: dict[str, Any], identifier: str) -> bool:
    normalized = identifier.strip().lower()
    email = str(user.get("email") or "").strip().lower()
    metadata = user.get("user_metadata") or {}
    username = str(metadata.get("username") or "").strip().lower()
    email_username = email.split("@", 1)[0] if "@" in email else ""

    return normalized in {
        value
        for value in (username, email_username)
        if value
    }


async def _resolve_username_email(
    *,
    identifier: str,
    settings: Settings,
) -> str:
    if not settings.supabase_url or not settings.supabase_secret_key:
        raise AuthenticationUnavailable("Supabase server credentials are missing")

    url = f"{settings.supabase_url.rstrip('/')}/auth/v1/admin/users"
    headers = {
        "apikey": settings.supabase_secret_key,
    }

    async with httpx.AsyncClient(timeout=10.0) as client:
        response = await client.get(
            url,
            params={"page": 1, "per_page": 1000},
            headers=headers,
        )

    if response.status_code != 200:
        raise AuthenticationUnavailable("Unable to query Supabase Auth users")

    payload = response.json()
    users = payload.get("users", []) if isinstance(payload, dict) else []

    matches = [
        user
        for user in users
        if isinstance(user, dict) and user_matches_identifier(user, identifier)
    ]

    if len(matches) != 1:
        raise AuthenticationError("Invalid login credentials")

    email = str(matches[0].get("email") or "").strip()
    if not email:
        raise AuthenticationError("Invalid login credentials")

    return email


async def login_with_identifier(
    *,
    identifier: str,
    password: str,
    settings: Settings,
) -> dict[str, Any]:
    email = await _resolve_username_email(
        identifier=identifier,
        settings=settings,
    )

    token_url = (
        f"{settings.supabase_url.rstrip('/')}/auth/v1/token"
        "?grant_type=password"
    )

    async with httpx.AsyncClient(timeout=10.0) as client:
        response = await client.post(
            token_url,
            headers={
                "apikey": settings.supabase_secret_key,
                "Content-Type": "application/json",
            },
            json={
                "email": email,
                "password": password,
            },
        )

    if response.status_code != 200:
        raise AuthenticationError("Invalid login credentials")

    payload = response.json()
    access_token = payload.get("access_token")
    refresh_token = payload.get("refresh_token")
    expires_in = payload.get("expires_in")

    if not access_token or not refresh_token or expires_in is None:
        raise AuthenticationUnavailable("Supabase returned an incomplete session")

    return {
        "access_token": access_token,
        "refresh_token": refresh_token,
        "expires_in": int(expires_in),
        "token_type": str(payload.get("token_type") or "bearer"),
    }
