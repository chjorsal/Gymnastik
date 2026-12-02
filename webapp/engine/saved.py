"""
Den gemte plan inde i Excel-filen.

"Hent planen" giver én Excel-fil. Ud over de synlige ark får den et skjult
ark med hele planen som tekst, så filen kan åbnes igen i Stævneplanlægger —
også af en anden, man har sendt den til. Der er ingen separat plan-fil.

Det skjulte ark gemmer også et fingeraftryk af de synlige ark. Har nogen
rettet i dem i Excel, kan programmet sige det: de rettelser kommer ikke med,
for planen hentes fra det skjulte ark.
"""

import hashlib
import json
from io import BytesIO
from typing import Optional, Tuple

from openpyxl import load_workbook

SHEET = "Stævneplanlægger"
MARKER = "Stævneplanlægger: gemt plan, version 1. Ret ikke i dette ark."
CHUNK = 30000   # Excel tillader højst 32.767 tegn i en celle


def _norm(value) -> str:
    """Samme tekst for samme værdi, også efter Excel har gemt filen igen
    (fx bliver 6.0 til 6)."""
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


def fingerprint(wb) -> str:
    """Fingeraftryk af alle synlige ark: deres navne og ikke-tomme celler."""
    cells = []
    for ws in wb.worksheets:
        if ws.title == SHEET or ws.sheet_state != "visible":
            continue
        for row in ws.iter_rows():
            for c in row:
                text = _norm(c.value)
                if text != "":
                    cells.append([ws.title, c.coordinate, text])
    return hashlib.sha256(json.dumps(cells, ensure_ascii=False).encode("utf-8")).hexdigest()


def embed(wb, plan_text: str) -> None:
    """Lægger planen i et skjult ark. Kaldes, når de synlige ark er færdige."""
    ws = wb.create_sheet(SHEET)
    ws["A1"] = MARKER
    ws["A2"] = fingerprint(wb)
    for i in range(0, max(len(plan_text), 1), CHUNK):
        ws.cell(row=3 + i // CHUNK, column=1, value=plan_text[i:i + CHUNK])
    for row in ws.iter_rows():
        for c in row:
            c.data_type = "s"   # aldrig en formel, heller ikke hvis teksten starter med "="
    ws.sheet_state = "veryHidden"   # kan ikke vises fra Excels menu ved et uheld


def read(content: bytes) -> Optional[Tuple[str, bool]]:
    """(planens tekst, rettet i Excel?) hvis filen er en gemt plan, ellers None."""
    try:
        wb = load_workbook(BytesIO(content), data_only=True)
    except Exception:
        return None
    if SHEET not in wb.sheetnames:
        return None
    ws = wb[SHEET]
    if ws["A1"].value != MARKER:
        return None
    saved_print = ws["A2"].value
    parts = []
    for r in range(3, ws.max_row + 1):
        v = ws.cell(row=r, column=1).value
        if v is None:
            break
        parts.append(str(v))
    return "".join(parts), saved_print != fingerprint(wb)
