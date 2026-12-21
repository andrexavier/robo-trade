import asyncio
import time
from collections.abc import Awaitable

from robo.core.logging import log_warning
from robo.core.settings import settings


async def with_query_timeout[T](awaitable: Awaitable[T]) -> T:
    """Cancela a query após QUERY_TIMEOUT segundos e avisa as lentas."""
    started = time.perf_counter()
    result = await asyncio.wait_for(awaitable, timeout=settings.QUERY_TIMEOUT)
    elapsed = time.perf_counter() - started
    if elapsed > settings.SLOW_QUERY_THRESHOLD:
        log_warning(f"Slow query: {elapsed:.2f}s")
    return result
