"""Read Self mode by default. Mutations require the database name and observed epoch."""

import argparse
import asyncio

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.infrastructure.database import async_session_factory
from app.modules.astrotype_v2.self_cutover import state, transition


async def execute(args: argparse.Namespace) -> None:
    async with async_session_factory.begin() as db:
        await db.execute(text("SET LOCAL lock_timeout = '10s'"))
        name = await db.scalar(text("SELECT current_database()"))
        if args.to:
            if args.confirm_database != name or args.expected_epoch is None:
                raise ValueError("database or epoch not confirmed")
            await transition(db, expected_epoch=args.expected_epoch, target=args.to)
    async with async_session_factory() as db:
        mode, epoch = await state(db)
        if args.to and (mode, epoch) != (args.to, args.expected_epoch + 1):
            raise ValueError("unexpected readback")
        print(name, mode, epoch)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--to", choices=("draining", "v3_only", "paused"))
    parser.add_argument("--expected-epoch", type=int)
    parser.add_argument("--confirm-database")
    args = parser.parse_args()
    try:
        asyncio.run(execute(args))
    except (ValueError, SQLAlchemyError, OSError):
        parser.error("Self mode not confirmed; inspect status before any further action")


if __name__ == "__main__":
    main()
