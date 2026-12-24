"""Redis rate limiter middleware: requests per minute, per account or address."""

from __future__ import annotations

import logging
import time

from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.types import ASGIApp

from selva_redis_pool import get_redis_pool

from ..auth import bearer_token_from_request, signed_in_account
from ..config import get_settings

logger = logging.getLogger(__name__)


class RateLimitMiddleware(BaseHTTPMiddleware):
    """Allows ``requests_per_minute`` to each signed-in account.

    Browsers reach the API through the office-ui server, so many people share
    one address. A request whose token verifies counts for its account alone;
    every other request counts for the client address: no token, a token that
    does not verify, the worker's shared secret, guest and demo accounts.

    Uses Redis INCR + EXPIRE with one counter per clock minute.
    Falls back to allowing all requests if Redis is unavailable.
    """

    def __init__(self, app: ASGIApp, redis_url: str, requests_per_minute: int = 60) -> None:
        super().__init__(app)
        self.redis_url = redis_url
        self.requests_per_minute = requests_per_minute

    @staticmethod
    def _caller(request: Request) -> str:
        """Whose counter a request adds to."""
        token = bearer_token_from_request(request)
        account = signed_in_account(token, get_settings()) if token else None
        if account:
            return f"account:{account}"
        return request.client.host if request.client else "unknown"

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        # Exempt health endpoints from rate limiting (K8s probes)
        if request.url.path.startswith("/api/v1/health"):
            return await call_next(request)

        window = int(time.time()) // 60
        key = f"selva:ratelimit:{self._caller(request)}:{window}"

        try:
            pool = get_redis_pool(url=self.redis_url)
            client = await pool.client()
            try:
                pipe = client.pipeline()
                await pipe.incr(key)
                await pipe.expire(key, 120)  # 2x window so key outlives its minute
                results = await pipe.execute()
                current_count: int = results[0]

                if current_count > self.requests_per_minute:
                    retry_after = 60 - int(time.time() % 60)
                    return JSONResponse(
                        status_code=429,
                        content={"detail": "Rate limit exceeded"},
                        headers={"Retry-After": str(retry_after)},
                    )
            except Exception:
                logger.debug("Redis pipeline failed for rate limiting; allowing request")
        except Exception:
            logger.debug("Redis unavailable for rate limiting; allowing request")

        return await call_next(request)
