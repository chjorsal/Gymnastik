"""Excel-filer og nye programpunkter -> rå rækker -> DataFrame til planlægning."""

import re
from datetime import datetime, timedelta
from io import BytesIO
from typing import List, Optional, Tuple

import pandas as pd

from .config import DEFAULT_VARIGHED, TYPE_LABELS
from .rules import classify_type, is_team_by_forening, read_holdtype
from .values import clean_str, new_id, none_if_missing, parse_clock, to_clock


_DAY_NAMES = {"mandag", "tirsdag", "onsdag", "torsdag", "fredag", "lørdag", "søndag"}
_JUNK_WORDS = {"færdig", "endelig", "final", "program", "programmet", "tidsplan"}


def clean_hal_name(raw: str) -> str:
    """Rydder et filnavn som '202609554901_Fredag_Arena_færdig' op til bare
    'Arena' — fjerner lange numeriske booking-id'er, ugedage og ord som
    'færdig'. Falder tilbage til det oprindelige navn hvis der intet er
    tilbage bagefter (fx hvis hele navnet er sådan et ord)."""
    raw = (raw or "").strip()
    if not raw:
        return raw
    parts = re.split(r'[_\-]+', raw)
    kept = []
    for part in parts:
        part = part.strip()
        if not part:
            continue
        low = part.lower()
        if part.isdigit() and len(part) >= 6:
            continue
        if low in _DAY_NAMES or low in _JUNK_WORDS:
            continue
        kept.append(part)
    cleaned = " ".join(kept).strip()
    return cleaned or raw


class MissingColumns(ValueError):
    """Filen er en Excel-fil, men ikke et program: der er ingen kolonne med
    holdenes navne. Beskeden kan vises til brugeren, som den er."""


# Overskrifter, som de kan stå i foreningernes filer, -> navnet her i koden.
# Nøglen er overskriften med små bogstaver og uden mellemrum, punktum og kolon,
# så "HOLDNAVN", "Hold navn" og "Holdnavn:" alle bliver til "holdnavn".
_COLUMN_ALIASES = {
    "tid": "Tid", "klokkeslæt": "Tid", "kl": "Tid", "starttid": "Tid", "start": "Tid",
    "varighed": "Varighed", "minutter": "Varighed", "min": "Varighed", "varighedmin": "Varighed",
    "forening": "Forening", "klub": "Forening",
    "holdnavn": "Holdnavn", "hold": "Holdnavn",
    "kommentar": "Kommentar", "kommentarer": "Kommentar", "bemærkning": "Kommentar", "bemærkninger": "Kommentar",
    "antaldeltagere": "Antal deltagere", "deltagere": "Antal deltagere", "antal": "Antal deltagere",
    "holdtype": "Holdtype", "type": "Holdtype",
    "alder": "Alder",
}
_HEADER_SEARCH_ROWS = 15
# En række nederst med summen af programmet er ikke et programpunkt.
_TOTAL_WORDS = {"i alt", "ialt", "total", "sum", "samlet", "samlet tid"}
# Et hul mellem to punkter i filens Tid-kolonne bliver til en pause, så
# tiderne passer med filen. Større spring end dette er nok en tastefejl.
_MAX_GAP_MIN = 6 * 60


def _column_key(value) -> str:
    return re.sub(r"[\s.:]+", "", clean_str(value).lower())


def _canonical(value) -> Optional[str]:
    return _COLUMN_ALIASES.get(_column_key(value))


def _find_header(grid: pd.DataFrame) -> Optional[int]:
    """Rækken med kolonneoverskrifterne. Mange programmer har en titel øverst
    (fx 'LØRDAG ARENA'), så overskrifterne står først længere nede. Det er den
    første række med mindst to kendte overskrifter, hvoraf én er Holdnavn
    eller Forening (eller arkets første række, hvis den har en af dem). None,
    hvis arket ikke har sådan en række."""
    top = list(grid.head(_HEADER_SEARCH_ROWS).iterrows())
    found = [(int(i), {_canonical(v) for v in row} - {None}) for i, row in top]
    for i, names in found:
        if len(names) >= 2 and names & {"Holdnavn", "Forening"}:
            return i
    if found and found[0][1] & {"Holdnavn", "Forening"}:
        return found[0][0]
    return None


def _program_sheet(filename: str, content: bytes) -> pd.DataFrame:
    """Arket med programmet, med overskrifterne omdøbt til navnene her i koden.
    Det første ark med en række overskrifter bruges, så en forside eller et
    ark med noter foran programmet er i orden."""
    sheets = pd.read_excel(BytesIO(content), sheet_name=None, header=None)
    for grid in sheets.values():
        at = _find_header(grid)
        if at is None:
            continue
        # Står både fx "Hold" og "Holdnavn", vinder det præcise navn; ellers
        # den første. Ukendte og overskydende kolonner får et navn, der ikke
        # bruges.
        headers = list(grid.iloc[at])
        columns = [f"_kolonne{i}" for i in range(len(headers))]
        taken = set()
        for exact in (True, False):
            for i, value in enumerate(headers):
                name = _canonical(value)
                if name and name not in taken and (_column_key(value) == name.lower().replace(" ", "")) == exact:
                    columns[i] = name
                    taken.add(name)
        df = grid.iloc[at + 1:].reset_index(drop=True)
        df.columns = columns
        return df
    raise MissingColumns(
        f"Fandt ingen kolonne 'Holdnavn' eller 'Forening' i '{filename}'. Filen skal have en række "
        "med overskrifter som Tid, Varighed, Forening og Holdnavn.")


def _minutes(value) -> Optional[int]:
    """Varighed i hele minutter: 8, 7.5 eller '8 min'. None, hvis der ingen er."""
    number = pd.to_numeric(value, errors="coerce")
    if pd.isna(number):
        found = re.search(r"\d+(?:[.,]\d+)?", clean_str(value))
        if not found:
            return None
        number = float(found.group().replace(",", "."))
    return max(0, int(round(float(number))))


def _is_empty(r) -> bool:
    return not any(clean_str(r.get(c)) for c in ("Holdnavn", "Forening", "Kommentar", "Varighed", "Tid"))


def load_excel_bytes(filename: str, content: bytes, show_hal: str, start_order: int) -> Tuple[List[dict], Optional[str]]:
    """Læser en uploadet Excel-fil og returnerer (rå rækker, forslag til
    hallens startklokkeslæt ud fra første rækkes 'Tid'-kolonne, hvis den
    findes)."""
    df = _program_sheet(filename, content)

    rows = []
    suggested_start = None
    order = start_order
    expected = None   # hvornår næste punkt starter efter filens Tid og Varighed
    for _, r in df.iterrows():
        if _is_empty(r):
            continue   # en tom række er ikke et punkt (og må ikke flytte tiderne)
        holdnavn = clean_str(r.get("Holdnavn"))
        forening = clean_str(r.get("Forening"))
        hold = holdnavn if holdnavn else forening
        hm = to_clock(r.get("Tid"))
        if hold.lower() in _TOTAL_WORDS and not hm:
            continue

        antal = pd.to_numeric(r.get("Antal deltagere"), errors="coerce")
        antal = 0 if pd.isna(antal) else int(antal)

        varighed = _minutes(r.get("Varighed"))
        if varighed is None:
            varighed = DEFAULT_VARIGHED["hold"]

        holdtype_raw = none_if_missing(r.get("Holdtype"))
        alder_raw = none_if_missing(r.get("Alder"))

        row_type = classify_type(hold)
        if row_type != "hold" and is_team_by_forening(holdnavn, forening):
            row_type = "hold"
        if row_type in TYPE_LABELS and not hold:
            # Kun de kendte, navngivne typer (pause/fane osv.) får en
            # synlig standard-label. "andet" er den tvetydige gruppe (tom
            # eller ugenkendt tekst) og skal forblive tomt — ellers vil en
            # senere genklassificering ud fra label-teksten "Andet" fejlagtigt
            # tolke den som et rigtigt holdnavn og gøre den til et "hold".
            hold = TYPE_LABELS[row_type]

        if hm:
            at = hm[0] * 60 + hm[1]
            if suggested_start is None:
                suggested_start = f"{hm[0]:02d}:{hm[1]:02d}"
            elif expected is not None:
                gap = (at - expected) % (24 * 60)
                if 0 < gap <= _MAX_GAP_MIN:
                    # Filen har et hul her (fx frokost uden en række for sig).
                    rows.append(new_row(TYPE_LABELS["pause"], "pause", show_hal, gap, order,
                                        Kommentar="Hul i programmet i Excel-filen"))
                    order += 1
            expected = at + varighed
        elif expected is not None:
            expected += varighed

        rows.append(new_row(
            hold, row_type, show_hal, varighed, order,
            AntalPersoner=antal,
            HoldtypeRaw=None if holdtype_raw is None else str(holdtype_raw),
            AlderRaw=None if alder_raw is None else str(alder_raw),
            # holdets ønsker og bemærkninger (kontaktperson og e-mail læses ikke ind)
            Kommentar=clean_str(r.get("Kommentar")) or None,
            Forening=forening or None,
        ))
        order += 1
    return rows, suggested_start


def new_row(hold: str, row_type: str, show_hal: str, varighed: int, order: int, **extra) -> dict:
    """Et programpunkt i planen (rå række). extra overskriver standardfelterne,
    fx AntalPersoner, OpvarmningMinOverride eller Manual."""
    row = {
        "id": new_id(),
        "Hold": hold,
        "Type": row_type,
        "AntalPersoner": 0,
        "HoldtypeRaw": None,
        "AlderRaw": None,
        "OpvisningHal": show_hal,
        "Varighed": varighed,
        "OpvarmningMinOverride": None,
        "OpvarmningHalOverride": None,
        "OpvarmningStartOverride": None,
        "Order": order,
    }
    row.update(extra)
    return row


def new_special_row(show_hal: str, row_type: str, order: int, varighed: Optional[int] = None) -> dict:
    if varighed is None:
        varighed = DEFAULT_VARIGHED.get(row_type, 10)
    return new_row(TYPE_LABELS.get(row_type, "Andet"), row_type, show_hal, varighed, order)


def build_dataframe(raw_rows: List[dict], show_halls: List[dict]) -> pd.DataFrame:
    columns = [
        "id", "Hold", "Type", "AntalPersoner", "Holdtype",
        "OpvisningHal", "Varighed", "OpvisningStart", "OpvarmningMinOverride",
        "OpvarmningHalOverride", "OpvarmningStartOverride", "Order", "Manual", "Kommentar", "_ignored",
    ]
    if not raw_rows:
        return pd.DataFrame(columns=columns)

    df = pd.DataFrame(raw_rows)
    if "OpvarmningHalOverride" not in df.columns:
        df["OpvarmningHalOverride"] = None
    if "OpvarmningStartOverride" not in df.columns:
        df["OpvarmningStartOverride"] = None
    if "Kommentar" not in df.columns:   # planer fra før kommentarerne kom med
        df["Kommentar"] = None
    # Manual: hold tilføjet i hånden (ikke fra Excel) — navnet kan rettes
    df["Manual"] = df["Manual"].eq(True) if "Manual" in df.columns else False

    df["Holdtype"] = df["HoldtypeRaw"].apply(read_holdtype)

    eft_mask = (
        (df["Holdtype"] == "ukendt") & (df["Type"] == "hold") &
        df["Hold"].fillna("").str.contains("efterskole|akademiet", case=False, na=False)
    )
    df.loc[eft_mask, "Holdtype"] = "efterskole"

    dgi_mask = (
        (df["Holdtype"] == "ukendt") & (df["Type"] == "hold") &
        df["Hold"].fillna("").str.contains("DGI", na=False)
    )
    df.loc[dgi_mask, "Holdtype"] = "dgi"

    df["Varighed"] = pd.to_numeric(df["Varighed"], errors="coerce").fillna(10).astype(int).clip(lower=0)
    df["Order"] = pd.to_numeric(df["Order"], errors="coerce").fillna(0).astype(int)

    # Opvisningstid beregnes ved at kaskadere varigheder pr. opvisningshal,
    # startende fra hallens startklokkeslæt, i den rækkefølge (Order)
    # brugeren har sat.
    start_map = {h["name"]: parse_clock(h.get("startTime"), (9, 0)) for h in show_halls}
    df["OpvisningStart"] = pd.NaT
    df["OpvisningStart"] = df["OpvisningStart"].astype(object)
    for hal_name, group in df.groupby("OpvisningHal", sort=False):
        t = start_map.get(hal_name, datetime(2000, 1, 1, 9, 0))
        for idx in group.sort_values("Order", kind="stable").index:
            df.at[idx, "OpvisningStart"] = t
            t = t + timedelta(minutes=int(df.at[idx, "Varighed"]))

    # Kun hold der kommer fra Excel-import kan have opvarmning. Pause,
    # faneindmarch, faneudmarch og dørene åbner oprettes manuelt af
    # brugeren og har aldrig opvarmning — ingen undtagelser.
    df["_ignored"] = df["Type"] != "hold"

    return df[columns]
