"""Hub de conexões WebSocket: dispositivos (autenticados por token) e painéis (token de admin)."""
from __future__ import annotations

import asyncio
import contextlib
from typing import Callable

from starlette.websockets import WebSocket


class Connection:
    def __init__(self, ws: WebSocket, now: float):
        self.ws = ws
        self.lock = asyncio.Lock()
        self.last_seen = now

    async def send(self, message: dict) -> bool:
        try:
            async with self.lock:
                await self.ws.send_json(message)
            return True
        except Exception:  # conexão já caiu
            return False


class Hub:
    def __init__(self, clock: Callable[[], float]):
        self._clock = clock
        self._devices: dict[str, Connection] = {}
        self._panels: dict[int, Connection] = {}

    # --- dispositivos
    async def attach_device(self, device_id: str, ws: WebSocket) -> None:
        old = self._devices.get(device_id)
        self._devices[device_id] = Connection(ws, self._clock())
        if old is not None:  # uma única conexão por dispositivo: a mais nova vence
            with contextlib.suppress(Exception):
                await old.ws.close(code=4000)

    def detach_device(self, device_id: str, ws: WebSocket) -> bool:
        conn = self._devices.get(device_id)
        if conn is not None and conn.ws is ws:
            del self._devices[device_id]
            return True
        return False

    def touch(self, device_id: str, ws: WebSocket) -> None:
        conn = self._devices.get(device_id)
        if conn is not None and conn.ws is ws:
            conn.last_seen = self._clock()

    def is_online(self, device_id: str, timeout: float) -> bool:
        conn = self._devices.get(device_id)
        return conn is not None and (self._clock() - conn.last_seen) < timeout

    def last_seen(self, device_id: str) -> float | None:
        conn = self._devices.get(device_id)
        return conn.last_seen if conn else None

    async def send_device(self, device_id: str, message: dict) -> bool:
        conn = self._devices.get(device_id)
        return await conn.send(message) if conn else False

    async def broadcast_devices(self, message: dict) -> None:
        for conn in list(self._devices.values()):
            await conn.send(message)

    # --- painéis
    def add_panel(self, ws: WebSocket) -> None:
        self._panels[id(ws)] = Connection(ws, self._clock())

    def remove_panel(self, ws: WebSocket) -> None:
        self._panels.pop(id(ws), None)

    async def broadcast_panels(self, message: dict) -> None:
        for key, conn in list(self._panels.items()):
            if not await conn.send(message):
                self._panels.pop(key, None)
