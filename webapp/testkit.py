"""Fælles hjælpere til testene (test_*.py)."""

import os
import socket
import subprocess
import sys
import time
import urllib.request
from io import BytesIO
from pathlib import Path

import pandas as pd

HERE = Path(__file__).parent
# Windows-konsollen kan ikke altid vise fx ✕ — erstat tegnet i stedet for at stoppe testen.
sys.stdout.reconfigure(errors="replace")
PASS, FAIL = [], []
VERBOSE = False   # True: skriv også de tjek, der består (bruges af browsertesten)


def check(name, condition, detail=""):
    if condition:
        PASS.append(name)
    else:
        FAIL.append((name, detail))
    if VERBOSE or not condition:
        print(("OK   " if condition else "FEJL ") + name + (f"  ({detail})" if detail and not condition else ""))


def summary() -> bool:
    """Skriver resultatet og returnerer True, hvis alt bestod."""
    print(f"\n{len(PASS)} passed, {len(FAIL)} failed")
    return not FAIL


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def wait_for(url, timeout=60):
    """Venter, til url svarer (fx en server, der lige er startet)."""
    end = time.time() + timeout
    while time.time() < end:
        try:
            urllib.request.urlopen(url)
            return
        except Exception:
            time.sleep(0.25)
    raise RuntimeError(f"{url} svarede ikke")


def start_server(tmp):
    """Starter app.py på en ledig port med state.json i mappen tmp — rører
    aldrig den rigtige state.json. Returnerer (proces, adresse med / til sidst)."""
    port = free_port()
    env = dict(os.environ, STATE_FILE=str(Path(tmp) / "state.json"), PORT=str(port))
    proc = subprocess.Popen([sys.executable, "app.py"], cwd=HERE, env=env,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    url = f"http://127.0.0.1:{port}/"
    wait_for(url + "api/state")
    return proc, url


def excel_bytes(teams, start="09:00") -> bytes:
    """En lille Excel-fil i hukommelsen. teams: holdnavne eller
    (holdnavn, varighed); varighed er 10 min, hvis den ikke er givet. Første
    række får Tid = start."""
    teams = [t if isinstance(t, tuple) else (t, 10) for t in teams]
    df = pd.DataFrame({
        "Tid": [start] + [""] * (len(teams) - 1),
        "Varighed": [v for _, v in teams],
        "Holdnavn": [n for n, _ in teams],
        "Antal deltagere": [20] * len(teams),
        "Alder": ["voksen"] * len(teams),
    })
    buf = BytesIO()
    df.to_excel(buf, index=False)
    return buf.getvalue()


def programme_bytes(title, items, start="08:30", gap_before=None):
    """En programfil, som foreningerne sender den: en titel i første række,
    overskrifterne i anden, Tid som tekst og tomme celler som "". items:
    (forening, holdnavn, varighed, kommentar). gap_before: {indeks: minutter}
    giver et hul i tiderne før det punkt (fx frokost uden en række)."""
    from openpyxl import Workbook
    wb = Workbook()
    ws = wb.active
    ws.title = "Tidsplan"
    ws.append([title])
    ws.append(["Tid", "Varighed", "Forening", "Holdnavn", "Kommentar"])
    h, m = map(int, start.split(":"))
    t = h * 60 + m
    for i, (forening, holdnavn, varighed, kommentar) in enumerate(items):
        t += (gap_before or {}).get(i, 0)
        ws.append([f"{t // 60 % 24:02d}:{t % 60:02d}", varighed, forening or "", holdnavn or "", kommentar or ""])
        t += varighed
    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()


def programme_items(prefix, teams):
    """Et typisk program: dørene åbner, faneindmarch, hold, pause, hold, tak
    for i dag. Holdene hedder f"{prefix} hold {n}"."""
    half = teams // 2
    team = lambda n: (f"{prefix} forening {n}", f"{prefix} hold {n}", 8, "FØR 13" if n == 1 else "")
    return ([("Dørene åbner", "", 30, ""), ("", "Faneindmarch og velkommen", 15, "")]
            + [team(n) for n in range(1, half + 1)] + [("Pause", "", 15, "")]
            + [team(n) for n in range(half + 1, teams + 1)] + [("Tak for i dag", "", 10, "")])
