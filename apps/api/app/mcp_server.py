"""Stdio Model Context Protocol (MCP) server entrypoint for Claude Code / Cursor.

Usage:
  cd apps/api && .venv/bin/python -m app.mcp_server --user-email demo@example.com
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import uuid

from sqlalchemy import select

from app.core.config import get_settings
from app.db.session import async_session_factory, close_db
from app.models import User
from app.services.mcp_protocol import handle_mcp_jsonrpc


async def _resolve_user_id(user_email: str | None, user_id_raw: str | None) -> uuid.UUID:
    if user_id_raw:
        return uuid.UUID(user_id_raw)
    if not user_email:
        raise SystemExit("Either --user-email or --user-id is required for stdio MCP mode.")
    async with async_session_factory() as session:
        user = (
            await session.execute(select(User).where(User.email == user_email.strip().lower()))
        ).scalar_one_or_none()
        if user is None:
            raise SystemExit(f"User not found: {user_email}")
        return user.id


async def run_stdio_server(user_id: uuid.UUID) -> None:
    settings = get_settings()
    try:
        for raw_line in sys.stdin:
            line = raw_line.strip()
            if not line:
                continue
            try:
                payload = json.loads(line)
            except json.JSONDecodeError:
                err = {
                    "jsonrpc": "2.0",
                    "id": None,
                    "error": {"code": -32700, "message": "Parse error"},
                }
                sys.stdout.write(json.dumps(err, ensure_ascii=False) + "\n")
                sys.stdout.flush()
                continue

            response = await handle_mcp_jsonrpc(payload, user_id=user_id, settings=settings)
            if response is not None:
                sys.stdout.write(json.dumps(response, ensure_ascii=False) + "\n")
                sys.stdout.flush()
    finally:
        await close_db()


def main() -> int:
    parser = argparse.ArgumentParser(description="Run AI Workspace MCP Server over stdio.")
    parser.add_argument("--user-email", type=str, default=None)
    parser.add_argument("--user-id", type=str, default=None)
    args = parser.parse_args()

    async def _boot() -> None:
        uid = await _resolve_user_id(args.user_email, args.user_id)
        await run_stdio_server(uid)

    asyncio.run(_boot())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
