"""Audio devices, live capture control and the live event stream."""
from __future__ import annotations

import asyncio
import hmac
import logging
from typing import Literal

from fastapi import APIRouter, Depends, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, Field, model_validator
from starlette.concurrency import run_in_threadpool

from app.capture.devices import CaptureError
from app.core.errors import fail
from app.services.capture import CaptureService, encode_event

logger = logging.getLogger("trivim.capture")
LOOPBACK = {"127.0.0.1", "::1", "testclient"}


class StartRequest(BaseModel):
    mode: Literal["microphone", "system", "combined"]
    microphone: str | None = Field(None, max_length=300)
    output_device: str | None = Field(None, max_length=300)
    provider: str | None = None
    language: str | None = Field(None, pattern=r"^[a-z]{2,3}(-[a-z]{2})?$")
    diarize: bool = False
    upload_confirmed: bool = False

    @model_validator(mode="after")
    def live_text_needs_agreement(self) -> StartRequest:
        if self.provider and not self.upload_confirmed:
            raise ValueError("sending audio to a provider must be confirmed")
        return self


class MicrophoneTestRequest(BaseModel):
    microphone: str | None = Field(None, max_length=300)


async def list_devices(service: CaptureService) -> list[dict]:
    def read() -> list[dict]:
        system = service.audio_system()
        try:
            return [{"id": d.id, "source": d.source, "is_default": d.is_default} for d in system.devices()]
        finally:
            system.close()

    try:
        return await run_in_threadpool(read)
    except Exception:
        logger.exception("audio devices could not be listed")
        return []


def create_router(service: CaptureService, auth: Depends) -> APIRouter:
    router = APIRouter(prefix="/api/v1", dependencies=[auth])

    def refused(error: CaptureError):
        return fail(409, error.code, error.message)

    @router.get("/devices")
    async def devices():
        return await list_devices(service)

    @router.get("/capture")
    async def current_capture():
        return service.describe() if service.current else None

    @router.post("/capture/start", status_code=201)
    async def start(payload: StartRequest):
        providers = service.providers
        if payload.provider and (payload.provider not in providers or not providers[payload.provider].capabilities.streaming_transcription):
            raise fail(422, "PROVIDER_NO_LIVE", "This provider cannot be used for live text.")
        if payload.diarize and not (payload.provider and providers[payload.provider].capabilities.live_diarization):
            raise fail(422, "PROVIDER_NO_SPEAKERS", "This provider cannot label speakers in live text.")
        try:
            return await service.start(payload.mode, {"microphone": payload.microphone, "system": payload.output_device}, payload.provider, payload.language, payload.diarize)
        except CaptureError as error:
            raise refused(error) from None

    @router.post("/microphone-test", status_code=201)
    async def start_microphone_test(payload: MicrophoneTestRequest):
        try:
            return await service.start_microphone_test(payload.microphone)
        except CaptureError as error:
            raise refused(error) from None

    @router.get("/microphone-test")
    async def microphone_test():
        try:
            return service.microphone_test()
        except CaptureError as error:
            raise refused(error) from None

    @router.delete("/microphone-test")
    async def stop_microphone_test():
        try:
            return await service.stop_microphone_test()
        except CaptureError as error:
            raise refused(error) from None

    @router.post("/capture/{recording_id}/stop")
    async def stop(recording_id: str):
        try:
            await service.stop(recording_id)
        except CaptureError as error:
            raise refused(error) from None
        return {"recording_id": recording_id}

    @router.post("/capture/{recording_id}/pause")
    async def pause(recording_id: str):
        try:
            return service.set_paused(recording_id, True)
        except CaptureError as error:
            raise refused(error) from None

    @router.post("/capture/{recording_id}/resume")
    async def resume(recording_id: str):
        try:
            return service.set_paused(recording_id, False)
        except CaptureError as error:
            raise refused(error) from None

    return router


def create_events_router(service: CaptureService, session_token: str, allowed_origins: list[str]) -> APIRouter:
    """A browser cannot set headers on a WebSocket, so the token is its first message."""
    router = APIRouter()

    @router.websocket("/api/v1/capture/{recording_id}/events")
    async def events(socket: WebSocket, recording_id: str):
        if (socket.client and socket.client.host not in LOOPBACK) or socket.headers.get("origin") not in allowed_origins:
            await socket.close(1008)
            return
        await socket.accept()
        try:
            token = await asyncio.wait_for(socket.receive_text(), 5)
        except (TimeoutError, WebSocketDisconnect, KeyError):
            token = ""
        if not hmac.compare_digest(token.encode(), session_token.encode()):
            await _close(socket)
            return
        try:
            capture, listener = service.listen(recording_id)
        except CaptureError:
            await _close(socket, 1000)
            return
        gone = asyncio.create_task(_until_gone(socket))
        try:
            while True:
                waiting = asyncio.create_task(listener.get())
                await asyncio.wait([waiting, gone], return_when=asyncio.FIRST_COMPLETED)
                if not waiting.done():
                    waiting.cancel()
                    return
                event = waiting.result()
                await socket.send_text(encode_event(event))
                if event["type"] == "capture.stopped":
                    await _close(socket, 1000)
                    return
        except (WebSocketDisconnect, RuntimeError):
            return
        finally:
            capture.listeners.discard(listener)
            gone.cancel()

    return router


async def _until_gone(socket: WebSocket) -> None:
    try:
        while True:
            await socket.receive_text()
    except (WebSocketDisconnect, RuntimeError, KeyError):
        return


async def _close(socket: WebSocket, code: int = 1008) -> None:
    try:
        await socket.close(code)
    except RuntimeError:
        pass  # Already gone.
