"""
Stævneplanlægger — lokal webserver.

Tynd HTTP-skal om planner.actions: læser request, kalder handlingen, gemmer
state.json og returnerer den nye visning. Browserudgaven (GitHub Pages)
bruger de samme handlinger via planner/browser.py.

Kør med:  python app.py
Åbn så:   http://localhost:8877
"""

import asyncio
import copy
import json
import os
import time
from pathlib import Path
from typing import List, Optional
from urllib.parse import quote

import uvicorn
from fastapi import FastAPI, File, Form, Request, UploadFile
from fastapi.responses import JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from planner import actions

BASE_DIR = Path(__file__).parent
# STATE_FILE kan peges et andet sted hen (fx i test), så testene aldrig
# rører den rigtige state.json.
STATE_FILE = Path(os.environ.get("STATE_FILE", BASE_DIR / "state.json"))


def load_state() -> dict:
    if STATE_FILE.exists():
        try:
            with open(STATE_FILE, "r", encoding="utf-8") as f:
                return actions.migrate(json.load(f))
        except Exception as e:
            # Overskriv ALDRIG en fil vi ikke kunne læse — flyt den til side.
            broken = STATE_FILE.with_name(f"{STATE_FILE.stem}.broken-{time.strftime('%Y%m%d-%H%M%S')}.json")
            os.replace(STATE_FILE, broken)
            print(f"ADVARSEL: kunne ikke læse {STATE_FILE.name} ({e}). Flyttet til {broken.name}.")
    return actions.start_plan()


STATE = load_state()


def save_state():
    # Skriv til en midlertidig fil og byt den ind atomisk.
    tmp = STATE_FILE.with_suffix(".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(STATE, f, ensure_ascii=False, indent=2)
    os.replace(tmp, STATE_FILE)


# Fortryd: planen, som den så ud før hver ændring (nyeste sidst). Kun i
# hukommelsen — efter en genstart af serveren kan man ikke fortryde længere.
HISTORY: List[dict] = []
MAX_HISTORY = 50


def view() -> dict:
    """Det frontenden viser, plus om der er noget at fortryde."""
    return {**actions.payload(STATE), "canUndo": bool(HISTORY)}


def run_action(fn, *args, **kwargs):
    """Kører en handling på STATE. Ved succes gemmes og den nye visning
    returneres; ved ActionError returneres fejlen uden at gemme."""
    before = copy.deepcopy(STATE)
    try:
        opened = fn(STATE, *args, **kwargs)
    except actions.ActionError as e:
        return JSONResponse({"error": e.message}, status_code=e.status)
    if STATE != before:
        HISTORY.append(before)
        del HISTORY[:-MAX_HISTORY]
    save_state()
    result = view()
    if isinstance(opened, dict):   # en gemt plan blev åbnet (upload)
        result["opened"] = opened
    return result


app = FastAPI(title="Stævneplanlægger")

# Synkrone endpoints kører parallelt i en threadpool og muterer alle den samme
# STATE — kør API-kald ét ad gangen.
_api_lock = asyncio.Lock()


LOCAL_HOSTS = {"localhost", "127.0.0.1", "[::1]"}
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


def _hostname(value: str) -> str:
    """'127.0.0.1:8877' -> '127.0.0.1', '[::1]:8877' -> '[::1]'."""
    value = value.strip().lower()
    if value.startswith("["):
        return value.split("]", 1)[0] + "]"
    return value.split(":", 1)[0]


def _foreign_request(request: Request) -> bool:
    """True if a request must be refused: another website open in the
    browser (Origin/Sec-Fetch-Site) or DNS rebinding (Host) tries to use the
    local server."""
    if _hostname(request.headers.get("host", "")) not in LOCAL_HOSTS:
        return True
    if request.method in SAFE_METHODS:
        return False
    if request.headers.get("sec-fetch-site", "") == "cross-site":
        return True
    origin = request.headers.get("origin")
    if origin is None:
        return False
    if origin == "null":
        return True
    scheme, _, rest = origin.partition("://")
    return scheme not in ("http", "https") or _hostname(rest) not in LOCAL_HOSTS


@app.middleware("http")
async def serialize_api_calls(request: Request, call_next):
    if not request.url.path.startswith("/api/"):
        return await call_next(request)
    if _foreign_request(request):
        return JSONResponse({"error": "Afvist: forespørgslen kom ikke fra Stævneplanlægger selv."},
                            status_code=403)
    async with _api_lock:
        return await call_next(request)


class RowPatch(BaseModel):
    field: str
    value: Optional[object] = None


class SpecialRowCreate(BaseModel):
    hal: str
    type: str


class TeamCreate(BaseModel):
    hal: str
    name: str


class Solution(BaseModel):
    changes: List[dict]


class RowsMove(BaseModel):
    ids: List[str]
    hal: str


class RowsDelete(BaseModel):
    ids: List[str]


class PlaceWarmup(BaseModel):
    hal: str
    start: str
    snap: bool = False


class ReorderPayload(BaseModel):
    hal: str
    orderedIds: List[str]


class SwapWarmupTimePayload(BaseModel):
    draggedId: str
    targetId: str


class HallName(BaseModel):
    name: str


class HallRename(BaseModel):
    oldName: str
    newName: str


class ShowHallStartTime(BaseModel):
    name: str
    startTime: str


@app.get("/api/state")
def get_state():
    return view()


@app.post("/api/undo")
def undo():
    """Fortryd: sæt planen tilbage til, som den var før den sidste ændring."""
    if not HISTORY:
        return JSONResponse({"error": "Der er ikke mere at fortryde."}, status_code=400)
    STATE.clear()
    STATE.update(HISTORY.pop())
    save_state()
    return view()


@app.post("/api/upload")
async def upload(files: List[UploadFile] = File(...), show_hal: Optional[str] = Form(None),
                 replace: bool = Form(False), saved_only: bool = Form(False)):
    data = [(f.filename, await f.read()) for f in files]
    return run_action(actions.upload, data, show_hal, replace, saved_only)


@app.post("/api/upload-halls")
async def upload_halls(files: List[UploadFile] = File(...), halls: List[str] = Form(...),
                       replace: bool = Form(False)):
    """Filer til flere haller på én gang: halls[i] er hallen for files[i]."""
    if len(files) != len(halls):
        return JSONResponse({"error": "Hver fil skal have en opvisningshal"}, status_code=400)
    groups = {}
    for f, hal in zip(files, halls):
        groups.setdefault(hal, []).append((f.filename, await f.read()))
    return run_action(actions.upload_to_halls, list(groups.items()), replace)


@app.patch("/api/rows/{row_id}")
def patch_row(row_id: str, patch: RowPatch):
    return run_action(actions.patch_row, row_id, patch.field, patch.value)


@app.delete("/api/rows/{row_id}")
def delete_row(row_id: str):
    return run_action(actions.delete_row, row_id)


@app.post("/api/rows/special")
def create_special_row(payload: SpecialRowCreate):
    return run_action(actions.add_special_row, payload.hal, payload.type)


@app.post("/api/rows/move")
def move_rows(payload: RowsMove):
    return run_action(actions.move_rows, payload.ids, payload.hal)


@app.post("/api/rows/delete")
def delete_rows(payload: RowsDelete):
    return run_action(actions.delete_rows, payload.ids)


@app.post("/api/rows/team")
def add_team(payload: TeamCreate):
    return run_action(actions.add_team, payload.hal, payload.name)


@app.post("/api/rows/{row_id}/place")
def place_warmup(row_id: str, payload: PlaceWarmup):
    return run_action(actions.place_warmup, row_id, payload.hal, payload.start, payload.snap)


@app.get("/api/solve")
def solve():
    return actions.solve_warmups(STATE)


@app.post("/api/solution")
def apply_solution(payload: Solution):
    return run_action(actions.apply_solution, payload.changes)


@app.post("/api/rows/reorder")
def reorder_rows(payload: ReorderPayload):
    return run_action(actions.reorder_rows, payload.hal, payload.orderedIds)


@app.post("/api/rows/swap-warmup-time")
def swap_warmup_time(payload: SwapWarmupTimePayload):
    return run_action(actions.swap_warmup_time, payload.draggedId, payload.targetId)


@app.post("/api/reset")
def reset_rows():
    return run_action(actions.reset_rows)


@app.post("/api/halls/warmup")
def create_warmup_hall(payload: HallName):
    return run_action(actions.create_warmup_hall, payload.name)


@app.patch("/api/halls/warmup")
def rename_warmup_hall(payload: HallRename):
    return run_action(actions.rename_warmup_hall, payload.oldName, payload.newName)


@app.delete("/api/halls/warmup")
def delete_warmup_hall(payload: HallName):
    return run_action(actions.delete_warmup_hall, payload.name)


@app.post("/api/halls/warmup/priority")
def set_priority_hall(payload: HallName):
    return run_action(actions.set_priority_hall, payload.name)


@app.post("/api/halls/show")
def create_show_hall(payload: HallName):
    return run_action(actions.create_show_hall, payload.name)


@app.patch("/api/halls/show")
def rename_show_hall(payload: HallRename):
    return run_action(actions.rename_show_hall, payload.oldName, payload.newName)


@app.post("/api/halls/show/starttime")
def set_show_hall_start_time(payload: ShowHallStartTime):
    return run_action(actions.set_show_hall_start_time, payload.name, payload.startTime)


@app.delete("/api/halls/show")
def delete_show_hall(payload: HallName):
    return run_action(actions.delete_show_hall, payload.name)


@app.get("/api/export.xlsx")
def export_xlsx(name: Optional[str] = None):
    filename = actions.export_filename(name)
    # HTTP-headere må kun indeholde latin-1: æøå sendes i filename*, og
    # filename er en ASCII-reserve til ældre browsere.
    ascii_name = filename.encode("ascii", "replace").decode("ascii").replace("?", "_")
    return Response(
        actions.export_xlsx(STATE),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(filename)}"},
    )


app.mount("/", StaticFiles(directory=str(BASE_DIR / "static"), html=True), name="static")


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "8877"))
    print(f"Stævneplanlægger kører på http://localhost:{port}")
    uvicorn.run(app, host="127.0.0.1", port=port)
