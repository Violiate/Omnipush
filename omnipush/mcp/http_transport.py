from __future__ import annotations

import asyncio
import json
import logging
import urllib.parse
import uuid
from typing import Any, AsyncIterator, Dict, List, Optional, Set, Tuple

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Query, Request, Response, status
from fastapi.responses import JSONResponse, StreamingResponse

try:
    from loguru import logger
except ImportError:  # pragma: no cover
    logger = logging.getLogger("omnipush.mcp.http_transport")

from omnipush.mcp.guard_proxy import MCPGuardManager
from omnipush.mcp.protocol import JSONRPC_PARSE_ERROR, OmniPushMCPServer
from omnipush.server.auth import verify_api_auth


class MCPSSEHub:
    """
    Manages active MCP HTTP+SSE client sessions (`GET /mcp/sse` + `POST /mcp/messages`),
    per-session outbound JSON-RPC message queues, and background tool execution tasks.
    """

    def __init__(self) -> None:
        self._sessions: Dict[str, asyncio.Queue[Optional[Any]]] = {}
        self._tasks: Set[asyncio.Task[Any]] = set()

    @property
    def active_sessions(self) -> int:
        return len(self._sessions)

    def list_session_ids(self) -> List[str]:
        return list(self._sessions.keys())

    def create_session(
        self,
        session_id: Optional[str] = None,
        maxsize: int = 256,
    ) -> Tuple[str, asyncio.Queue[Optional[Any]]]:
        sid = (session_id or "").strip() or uuid.uuid4().hex
        q: asyncio.Queue[Optional[Any]] = asyncio.Queue(maxsize=maxsize)
        self._sessions[sid] = q
        return sid, q

    def get_queue(self, session_id: str) -> Optional[asyncio.Queue[Optional[Any]]]:
        return self._sessions.get(session_id)

    def push_to_session(self, session_id: str, message: Any) -> bool:
        q = self._sessions.get(session_id)
        if q is None:
            return False
        if q.full():
            try:
                q.get_nowait()
            except asyncio.QueueEmpty:
                pass
        try:
            q.put_nowait(message)
            return True
        except asyncio.QueueFull:  # pragma: no cover
            return False

    def close_session(self, session_id: str) -> None:
        q = self._sessions.pop(session_id, None)
        if q is not None:
            try:
                q.put_nowait(None)
            except asyncio.QueueFull:
                pass

    def remove_session(self, session_id: str, queue: asyncio.Queue[Optional[Any]]) -> None:
        if self._sessions.get(session_id) is queue:
            self._sessions.pop(session_id, None)

    def spawn_task(self, coro: Any) -> asyncio.Task[Any]:
        task = asyncio.create_task(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task

    def shutdown(self) -> None:
        for task in list(self._tasks):
            task.cancel()
        self._tasks.clear()

        for sid, q in list(self._sessions.items()):
            while not q.empty():
                try:
                    q.get_nowait()
                except asyncio.QueueEmpty:
                    break
            try:
                q.put_nowait(None)
            except asyncio.QueueFull:
                pass
        self._sessions.clear()


def mount_mcp_routes(
    app: FastAPI,
    mcp_server: Optional[OmniPushMCPServer] = None,
) -> MCPSSEHub:
    """
    Mount MCP dual HTTP transports onto the OmniPush FastAPI gateway:
    1) Streamable HTTP (`POST /mcp`)
    2) HTTP + SSE (`GET /mcp/sse` + `POST /mcp/messages`)
    """
    resolved_mcp = mcp_server or getattr(app.state, "mcp_server", None)
    if resolved_mcp is None:
        resolved_mcp = OmniPushMCPServer(
            storage=app.state.storage,
            engine=app.state.engine,
            approval_manager=getattr(app.state, "approval_manager", None),
            agent_orchestrator=getattr(app.state, "agent_orchestrator", None),
            standalone_stdio=False,
        )
    app.state.mcp_server = resolved_mcp

    sse_hub = MCPSSEHub()
    app.state.mcp_sse_hub = sse_hub

    if getattr(app.state, "mcp_guard_manager", None) is None:
        app.state.mcp_guard_manager = MCPGuardManager(
            storage=app.state.storage,
            approval_manager=resolved_mcp.approval_manager,
        )

    router = APIRouter(dependencies=[Depends(verify_api_auth)], tags=["mcp"])

    @router.post("/mcp")
    async def mcp_streamable_http(request: Request) -> Response:
        srv: OmniPushMCPServer = request.app.state.mcp_server
        try:
            payload = await request.json()
        except Exception as exc:
            return JSONResponse(
                status_code=status.HTTP_400_BAD_REQUEST,
                content={
                    "jsonrpc": "2.0",
                    "id": None,
                    "error": {
                        "code": JSONRPC_PARSE_ERROR,
                        "message": f"Parse error: {exc}",
                    },
                },
            )

        context = {"base_url": str(request.base_url).rstrip("/")}
        result_payload = await srv.handle_raw_payload(payload, context=context)
        if result_payload is None:
            return Response(status_code=status.HTTP_202_ACCEPTED)

        return JSONResponse(
            status_code=status.HTTP_200_OK,
            content=result_payload,
        )

    @router.get("/mcp/sse")
    async def mcp_sse_connect(
        request: Request,
        session_id: Optional[str] = Query(default=None),
        heartbeat_seconds: float = Query(default=15.0, gt=0.0, le=300.0),
        max_messages: Optional[int] = Query(default=None, ge=1),
    ) -> StreamingResponse:
        hub: MCPSSEHub = request.app.state.mcp_sse_hub
        sid, queue = hub.create_session(session_id=session_id)

        endpoint_uri = f"/mcp/messages?session_id={urllib.parse.quote(sid)}"
        api_key_param = request.query_params.get("api_key", "").strip()
        if api_key_param:
            endpoint_uri += f"&api_key={urllib.parse.quote(api_key_param)}"

        async def sse_generator() -> AsyncIterator[str]:
            delivered = 0
            try:
                yield f"event: endpoint\ndata: {endpoint_uri}\n\n"
                while True:
                    try:
                        item = await asyncio.wait_for(
                            queue.get(), timeout=heartbeat_seconds
                        )
                    except asyncio.TimeoutError:
                        yield ": keepalive\n\n"
                        continue

                    if item is None:
                        break

                    data_str = json.dumps(item, ensure_ascii=False)
                    yield f"event: message\ndata: {data_str}\n\n"
                    delivered += 1
                    if max_messages is not None and delivered >= max_messages:
                        break
            finally:
                hub.remove_session(sid, queue)

        return StreamingResponse(
            sse_generator(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
                "Mcp-Session-Id": sid,
            },
        )

    @router.post("/mcp/messages")
    async def mcp_sse_post_message(
        request: Request,
        session_id: str = Query(...),
    ) -> Response:
        hub: MCPSSEHub = request.app.state.mcp_sse_hub
        srv: OmniPushMCPServer = request.app.state.mcp_server

        if hub.get_queue(session_id) is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"MCP SSE session '{session_id}' not found or already closed.",
            )

        try:
            payload = await request.json()
        except Exception as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Invalid JSON-RPC payload: {exc}",
            ) from exc

        req_base = str(request.base_url).rstrip("/")

        async def _execute_and_enqueue() -> None:
            resp = await srv.handle_raw_payload(
                payload, context={"base_url": req_base}
            )
            if resp is not None:
                hub.push_to_session(session_id, resp)

        hub.spawn_task(_execute_and_enqueue())
        return JSONResponse(
            status_code=status.HTTP_202_ACCEPTED,
            content={"status": "accepted", "session_id": session_id},
        )

    @router.post("/mcp/proxy/{upstream_id}")
    async def mcp_guard_proxy_http(
        upstream_id: str,
        request: Request,
    ) -> Response:
        guard_mgr: Optional[MCPGuardManager] = getattr(
            request.app.state, "mcp_guard_manager", None
        )
        if guard_mgr is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="MCP Guard Manager is not configured.",
            )

        upstream = guard_mgr.get_upstream(upstream_id)
        if upstream is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"MCP guard upstream '{upstream_id}' not found.",
            )
        if not upstream.enabled:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"MCP guard upstream '{upstream_id}' is disabled.",
            )

        try:
            payload = await request.json()
        except Exception as exc:
            return JSONResponse(
                status_code=status.HTTP_400_BAD_REQUEST,
                content={
                    "jsonrpc": "2.0",
                    "id": None,
                    "error": {
                        "code": JSONRPC_PARSE_ERROR,
                        "message": f"Parse error: {exc}",
                    },
                },
            )

        proxy = guard_mgr.get_proxy(upstream_id)
        if proxy is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"MCP guard upstream '{upstream_id}' not found.",
            )

        req_base = str(request.base_url).rstrip("/")
        result_payload = await proxy.handle_jsonrpc(payload, base_url=req_base)
        if result_payload is None:
            return Response(status_code=status.HTTP_202_ACCEPTED)

        return JSONResponse(
            status_code=status.HTTP_200_OK,
            content=result_payload,
        )

    app.include_router(router)
    return sse_hub
