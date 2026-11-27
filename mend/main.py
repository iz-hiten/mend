import os
import secrets
from collections import OrderedDict
from pathlib import Path

from fastapi import FastAPI, Request, Response
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import source
from .engine import ENGINE, Engine

WEB = Path(__file__).resolve().parent.parent / "web"
SHARED = os.environ.get("MEND_SHARED") == "1"      # one shared engine (e.g. backed by Postgres)
SESSIONS: "OrderedDict[str, Engine]" = OrderedDict()
MAX_SESSIONS = 200

app = FastAPI(title="Mend", docs_url=None, redoc_url=None)


@app.middleware("http")
async def visitor_source(request: Request, call_next):
    """/source shows the visitor their own version of the API."""
    eng = SESSIONS.get(request.cookies.get("mend_sid", "")) if not SHARED else ENGINE
    if request.url.path.startswith("/source") and eng:
        token = source.CURRENT.set(eng.src)
        try:
            return await call_next(request)
        finally:
            source.CURRENT.reset(token)
    return await call_next(request)


app.mount("/source", source.app)
app.mount("/static", StaticFiles(directory=WEB), name="static")


def engine(request: Request, response: Response) -> Engine:
    if SHARED:
        return ENGINE
    sid = request.cookies.get("mend_sid")
    if not sid or sid not in SESSIONS:
        sid = secrets.token_urlsafe(16)
        SESSIONS[sid] = Engine(db=":memory:")
        response.set_cookie("mend_sid", sid, httponly=True, samesite="lax", max_age=86400)
        while len(SESSIONS) > MAX_SESSIONS:
            SESSIONS.popitem(last=False)
    SESSIONS.move_to_end(sid)
    return SESSIONS[sid]


class Version(BaseModel):
    version: str


class Auto(BaseModel):
    auto: bool


@app.get("/")
def index():
    return FileResponse(WEB / "index.html")


@app.get("/api/state")
def state(request: Request, response: Response):
    return engine(request, response).state()


@app.post("/api/source")
def set_source(v: Version, request: Request, response: Response):
    return engine(request, response).set_source(v.version)


@app.post("/api/sync")
async def sync(request: Request, response: Response):
    return await engine(request, response).sync()


@app.post("/api/approve")
async def approve(request: Request, response: Response):
    return await engine(request, response).approve()


@app.post("/api/reject")
async def reject(request: Request, response: Response):
    return await engine(request, response).reject()


@app.post("/api/auto")
def set_auto(a: Auto, request: Request, response: Response):
    eng = engine(request, response)
    eng.auto = a.auto
    return eng.state()


@app.post("/api/reset")
def reset(request: Request, response: Response):
    eng = engine(request, response)
    eng.reset()
    return eng.state()


@app.get("/healthz")
def healthz():
    return {"ok": True}
