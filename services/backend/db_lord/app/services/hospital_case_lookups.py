"""Limits how many different hospital case numbers a user can look up; stores only HMAC digests."""

from datetime import UTC, datetime

from sqlalchemy import delete, func, select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.postgres.orm import HospitalCaseLookup
from app.services.control_authority import authority_transaction

LIMIT = 10
WINDOW = 3600


def current_time() -> int:
    return int(datetime.now(UTC).timestamp())


class HospitalCaseLookups:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def admit(self, user_hash: str, case_hash: str) -> dict:
        lookup = HospitalCaseLookup
        async with authority_transaction(self.db):
            if self.db.get_bind().dialect.name == "postgresql":
                # Without this lock, parallel requests could each count 9 and all be admitted.
                await self.db.execute(
                    select(func.pg_advisory_xact_lock(func.hashtextextended("hospital_case_lookups:" + user_hash, 0)))
                )
            now = current_time()
            fresh = lookup.looked_up_at > now - WINDOW
            await self.db.execute(delete(lookup).where(lookup.user_hash == user_hash, ~fresh))

            # Others' expired rows go too, so this never becomes a history of who looked up whom.
            expired = select(lookup.user_hash, lookup.case_hash).where(~fresh).limit(100)
            await self.db.execute(
                delete(lookup).where(
                    tuple_(lookup.user_hash, lookup.case_hash).in_(expired.with_for_update(skip_locked=True))
                )
            )

            if await self.db.get(lookup, (user_hash, case_hash)):
                return {"allowed": True, "retry_after": 0}
            count, oldest = (
                await self.db.execute(
                    select(func.count(), func.min(lookup.looked_up_at)).where(lookup.user_hash == user_hash)
                )
            ).one()
            if count >= LIMIT:
                return {"allowed": False, "retry_after": max(1, oldest + WINDOW - now)}
            self.db.add(lookup(user_hash=user_hash, case_hash=case_hash, looked_up_at=now))
            return {"allowed": True, "retry_after": 0}
