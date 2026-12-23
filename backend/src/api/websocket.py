"""WebSocket connection manager for real-time market data streaming."""

import asyncio
import json
from typing import Dict, List

from fastapi import WebSocket
from ..utils.logger import get_logger

logger = get_logger("websocket")


class ConnectionManager:
    """Manages active WebSocket connections and broadcasts market updates."""

    def __init__(self) -> None:
        self.active_connections: List[WebSocket] = []
        self._sending: Dict[WebSocket, asyncio.Task] = {}

    async def connect(self, websocket: WebSocket) -> None:
        await websocket.accept()
        self.active_connections.append(websocket)
        logger.info(f"Client connected. Total: {len(self.active_connections)}")

    def disconnect(self, websocket: WebSocket) -> None:
        self._sending.pop(websocket, None)
        if websocket in self.active_connections:
            self.active_connections.remove(websocket)
            logger.info(f"Client disconnected. Total: {len(self.active_connections)}")

    async def broadcast(self, data: dict) -> None:
        """Send data to every client that is keeping up.

        A client still receiving an earlier update skips this one, so a viewer on a poor
        connection sees fewer frames instead of pausing the shared simulation for everyone.
        """
        if not self.active_connections:
            return
        text = json.dumps(data, separators=(",", ":"), ensure_ascii=False)
        for connection in tuple(self.active_connections):
            sending = self._sending.get(connection)
            if sending is None or sending.done():
                self._sending[connection] = asyncio.create_task(self._send(connection, text))

    async def _send(self, websocket: WebSocket, text: str) -> None:
        try:
            await websocket.send_text(text)
        except Exception:  # the client is gone
            self.disconnect(websocket)

    @property
    def client_count(self) -> int:
        return len(self.active_connections)
