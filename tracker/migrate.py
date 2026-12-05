"""Applies the migrations and stops.

    python -m tracker.migrate

In the cluster the deploy runs this as a Job before it replaces the pods (deploy/migrate/). A
migration that fails stops the deploy, and the old version keeps running. On a laptop tracker
applies the migrations itself when it starts (MIGRATE_ON_START).
"""

import asyncio
import logging

import asyncpg

from .config import CONNECT_TIMEOUT, database_url, log_level
from .store import migrate

log = logging.getLogger("tracker.migrate")

# While PostgreSQL fails over, it takes no connections for some seconds. A deploy at that
# moment should not fail for it, so the connection is tried again for a minute.
CONNECT_FOR = 60
CONNECT_EVERY = 3


async def connect() -> asyncpg.Connection:
    loop = asyncio.get_running_loop()
    give_up_at = loop.time() + CONNECT_FOR
    while True:
        try:
            # No command timeout, unlike tracker's own connections: a migration may take longer
            # than a write of one report.
            return await asyncpg.connect(database_url(), timeout=CONNECT_TIMEOUT)
        except (OSError, asyncio.TimeoutError, asyncpg.PostgresError) as exc:
            if loop.time() >= give_up_at:
                raise
            log.warning("the database does not answer yet, trying again: %r", exc)
            await asyncio.sleep(CONNECT_EVERY)


async def main() -> None:
    logging.basicConfig(
        level=log_level(),
        format="%(asctime)s %(levelname)s %(message)s",
    )
    conn = await connect()
    try:
        applied = await migrate(conn)
    finally:
        await conn.close()
    if applied:
        log.info("applied %s", ", ".join(applied))
    else:
        log.info("nothing to apply")


if __name__ == "__main__":
    asyncio.run(main())
