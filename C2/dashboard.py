import asyncio
import os
import secrets
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from rewards import Rewards
from session import Session, valid_action


def secret(name):
    value = os.environ.get(name)
    if not value:
        raise RuntimeError(f"Před spuštěním nastav {name}.")
    return value.encode()


PASSWORD = secret("DASHBOARD_PASSWORD")
CLIENT_TOKEN = secret("CLIENT_TOKEN")
if secrets.compare_digest(PASSWORD, CLIENT_TOKEN):
    raise RuntimeError("Pro dashboard a klienta nastav různá hesla.")
STATIC = Path(__file__).resolve().parent / "static"
app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
app.mount("/static", StaticFiles(directory=STATIC), name="static")
session = Session()
rewards = Rewards(os.environ.get("REWARD_TOKENS", "{}"), STATIC.parent / "odmeny.sqlite3", (PASSWORD, CLIENT_TOKEN))
basic = HTTPBasic()


def operator(credentials: HTTPBasicCredentials = Depends(basic)):
    if credentials.username != "spravce" or not secrets.compare_digest(credentials.password.encode(), PASSWORD):
        raise HTTPException(401, "Chybné přihlášení.", headers={"WWW-Authenticate": "Basic"})


@app.get("/", dependencies=[Depends(operator)])
async def dashboard():
    return FileResponse(STATIC / "index.html", headers={"Cache-Control": "no-store", "X-Frame-Options": "DENY"})


@app.get("/api/events", dependencies=[Depends(operator)])
async def events():
    return StreamingResponse(session.events(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})


class RewardRequest(BaseModel):
    player: str
    text: str


@app.get("/api/rewards", dependencies=[Depends(operator)])
async def reward_players():
    return rewards.players()


@app.post("/api/rewards", status_code=201, dependencies=[Depends(operator)])
async def award(body: RewardRequest, request: Request):
    if request.headers.get("x-dashboard") != "1":
        raise HTTPException(403, "Požadavek musí přijít z dashboardu.")
    return await rewards.assign(body.player, body.text)


@app.websocket("/ws/rewards")
async def game_rewards(ws: WebSocket):
    await rewards.connect(ws)


class RunRequest(BaseModel):
    action: str


@app.post("/api/run", status_code=202, dependencies=[Depends(operator)])
async def run(body: RunRequest, request: Request):
    if request.headers.get("x-dashboard") != "1":
        raise HTTPException(403, "Požadavek musí přijít z dashboardu.")
    try:
        await session.start(body.action)
    except ValueError as error:
        raise HTTPException(400, str(error)) from error
    except RuntimeError as error:
        raise HTTPException(409, str(error)) from error
    return {"accepted": True}


@app.websocket("/ws/client")
async def client(ws: WebSocket):
    if "origin" in ws.headers:
        await ws.close()
        return
    await ws.accept()
    try:
        hello = await asyncio.wait_for(ws.receive_json(), 5)
        token = hello.get("token") if isinstance(hello, dict) else None
        if not isinstance(token, str) or not secrets.compare_digest(token.encode(), CLIENT_TOKEN):
            await ws.close(1008, "Chybné ověření klienta.")
            return
        actions = hello.get("actions")
        if not isinstance(actions, list) or not actions or not all(map(valid_action, actions)):
            raise ValueError("Neplatný seznam akcí.")
        file_actions = hello.get("file_actions", [])
        if not isinstance(file_actions, list):
            raise ValueError("Neplatný seznam souborových akcí.")
        if not session.attach(ws, actions, ls_paths=hello.get("ls_paths") is True, file_actions=file_actions):
            await ws.close(1008, "Jiný klient už je připojený.")
            return
        while session.client is ws:
            message = await ws.receive_json()
            if session.client is ws:
                session.receive(message)
    except WebSocketDisconnect:
        pass
    except (ValueError, KeyError, TypeError, asyncio.TimeoutError):
        await ws.close(1008, "Neplatná zpráva klienta.")
    finally:
        session.detach(ws)
