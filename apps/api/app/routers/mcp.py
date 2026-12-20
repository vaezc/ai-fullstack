from typing import Annotated, Any

from fastapi import APIRouter, Depends, Response
from fastapi.responses import JSONResponse

from app.core.config import get_settings
from app.core.deps import require_authenticated_user
from app.core.observability import record_step
from app.models import User
from app.services.mcp_protocol import handle_mcp_jsonrpc

router = APIRouter(prefix="/mcp", tags=["mcp"])


@router.post("")
async def mcp_http_endpoint(
    payload: dict[str, Any],
    current_user: Annotated[User, Depends(require_authenticated_user)],
):
    """Streamable HTTP JSON-RPC 2.0 endpoint for Model Context Protocol (MCP) clients."""
    method = str(payload.get("method") or "unknown")
    record_step("mcp.request", statement=f"method={method}")
    settings = get_settings()
    result = await handle_mcp_jsonrpc(
        payload,
        user_id=current_user.id,
        settings=settings,
    )
    if result is None:
        return Response(status_code=202)
    return JSONResponse(content=result)
