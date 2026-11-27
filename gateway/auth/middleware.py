from __future__ import annotations

import logging
import os

from fastapi import HTTPException, Request, status
from jose import JWTError, jwt

from gateway.config.loader import AuthConfig

logger = logging.getLogger(__name__)


class AuthMiddleware:
    """
    Validates incoming MCP requests.

    Supports three modes (configured via gateway.yaml → auth.mode):

    - none      : No authentication. Use only in private/internal networks.
    - api_key   : Static API key(s) checked via Authorization: Bearer <key>
                  or X-Api-Key header. Keys support ${ENV_VAR} expansion.
    - jwt       : Validates a signed JWT Bearer token. Supports HS256/RS256.
    """

    def __init__(self, config: AuthConfig) -> None:
        self.config = config
        self._api_keys: set[str] = {
            os.path.expandvars(k) for k in config.api_keys if k
        }
        if config.mode == "api_key" and not self._api_keys:
            logger.warning(
                "auth.mode is 'api_key' but no api_keys are configured — "
                "all requests will be rejected"
            )

    def validate(self, request: Request) -> dict:
        """
        Validate the request. Returns a claims dict on success.
        Raises HTTPException(401) on failure.
        """
        if self.config.mode == "none":
            return {}

        if self.config.mode == "api_key":
            return self._validate_api_key(request)

        if self.config.mode == "jwt":
            return self._validate_jwt(request)

        return {}

    # ── Private ───────────────────────────────────────────────────────────────

    def _get_bearer_token(self, request: Request) -> str | None:
        auth = request.headers.get("Authorization", "")
        if auth.startswith("Bearer "):
            return auth[7:].strip()
        return None

    def _validate_api_key(self, request: Request) -> dict:
        key = (
            request.headers.get("X-Api-Key")
            or self._get_bearer_token(request)
        )
        if not key or key not in self._api_keys:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid or missing API key",
                headers={"WWW-Authenticate": "Bearer"},
            )
        return {"sub": "api_key"}

    def _validate_jwt(self, request: Request) -> dict:
        token = self._get_bearer_token(request)
        if not token:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Missing Bearer token",
                headers={"WWW-Authenticate": "Bearer"},
            )

        secret = os.path.expandvars(self.config.jwt_secret or "")
        if not secret:
            logger.error("JWT auth enabled but jwt_secret is not configured")
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Gateway misconfiguration: JWT secret not set",
            )

        try:
            claims = jwt.decode(
                token,
                secret,
                algorithms=[self.config.jwt_algorithm],
                audience=self.config.jwt_audience,
                options={"verify_exp": True},
            )
            return claims
        except JWTError as e:
            logger.warning("JWT validation failed: %s", e)
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid or expired token",
                headers={"WWW-Authenticate": "Bearer"},
            ) from e
