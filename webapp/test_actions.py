"""
Tests af planner.actions (og planner.browser) — uden server.

Kør: python test_actions.py
"""
import copy
import json
import sys
from io import BytesIO

import pandas as pd

from planner import actions
from planner.actions import ActionError

from testkit import SECRETS, check, efterskole_bytes, excel_bytes, summary


def raises(fn, status=None):
    """Kører fn og returnerer ActionError, hvis den kastes (ellers None)."""
    try:
        fn()
    except ActionError as e:
        if status is None or e.status == status:
            return e
        return None
    return None


def plan_with_halls():
    plan = actions.new_plan()
    actions.create_warmup_hall(plan, "Varm 1")
    actions.create_warmup_hall(plan, "Varm 2")
    actions.create_show_hall(plan, "Sal A")
    actions.create_show_hall(plan, "Sal B")
    return plan


def run():
    # ---------- ny plan og haller ----------
    plan = actions.new_plan()
    check("new_plan is empty", plan == {"warmup_halls": [], "priority_hall": None, "show_halls": [], "raw_rows": []})
    check("new_plan returns a fresh copy", actions.new_plan() is not actions.new_plan())

    actions.create_warmup_hall(plan, "  Varm 1 ")
    actions.create_warmup_hall(plan, "Varm 2")
    actions.create_warmup_hall(plan, "Varm 2")
    actions.create_warmup_hall(plan, "   ")
    check("warm-up halls trimmed, no duplicates or blanks", plan["warmup_halls"] == ["Varm 1", "Varm 2"], plan["warmup_halls"])
    check("first warm-up hall becomes priority", plan["priority_hall"] == "Varm 1")

    actions.set_priority_hall(plan, "Varm 2")
    check("set_priority_hall", plan["priority_hall"] == "Varm 2")
    actions.rename_warmup_hall(plan, "Varm 2", "Varm B")
    check("rename warm-up hall renames priority", plan["priority_hall"] == "Varm B")
    actions.delete_warmup_hall(plan, "Varm B")
    check("delete priority hall moves priority to first remaining", plan["priority_hall"] == "Varm 1")

    actions.create_show_hall(plan, "Sal A")
    actions.create_show_hall(plan, "Sal A")
    check("show hall created once with 09:00", plan["show_halls"] == [{"name": "Sal A", "startTime": "09:00"}])
    actions.set_show_hall_start_time(plan, "Sal A", "9.30")
    check("start time '9.30' -> 09:30", plan["show_halls"][0]["startTime"] == "09:30")
    before = copy.deepcopy(plan)
    err = raises(lambda: actions.set_show_hall_start_time(plan, "Sal A", "abc"), 400)
    check("invalid start time -> ActionError 400 with Danish message",
          err is not None and "gyldigt klokkeslæt" in err.message, err and err.message)
    check("invalid start time leaves plan unchanged", plan == before)

    check("normalize_hhmm variants",
          [actions.normalize_hhmm(v) for v in ["9:30", "09:30", "9.30", "930", "0930", "9", "24:00", "x", ""]]
          == ["09:30", "09:30", "09:30", "09:30", "09:30", "09:00", None, None, None])

    # ---------- upload ----------
    plan = plan_with_halls()
    actions.upload(plan, [("dag.xlsx", excel_bytes([("Hold 1", 10), ("Hold 2", 15)]))], show_hal="Sal A")
    rows = plan["raw_rows"]
    check("upload adds all teams to the chosen hall",
          [(r["Hold"], r["OpvisningHal"], r["Order"]) for r in rows] == [("Hold 1", "Sal A", 0), ("Hold 2", "Sal A", 1)],
          [(r["Hold"], r["OpvisningHal"], r["Order"]) for r in rows])
    check("upload into user-chosen hall keeps its start time", plan["show_halls"][0]["startTime"] == "09:00")

    before = copy.deepcopy(plan)
    err = raises(lambda: actions.upload(plan, [("ok.xlsx", excel_bytes([("X", 5)])), ("skrald.xlsx", b"ikke excel")]), 400)
    check("invalid file -> ActionError naming the file", err is not None and "skrald.xlsx" in err.message, err and err.message)
    check("invalid file in a batch leaves plan unchanged", plan == before)

    plan2 = actions.new_plan()
    actions.upload(plan2, [("202609554902_Lørdag_Arena_færdig.xlsx", excel_bytes([("A", 10)]))])
    check("upload without any hall creates 'Hal 1' (not a name from the file)",
          plan2["show_halls"] == [{"name": "Hal 1", "startTime": "09:00"}], plan2["show_halls"])
    plan3 = plan_with_halls()
    actions.upload(plan3, [("Hal2.xlsx", excel_bytes([("A", 10)]))])
    check("upload without a chosen hall uses the first show hall",
          plan3["raw_rows"][0]["OpvisningHal"] == "Sal A" and len(plan3["show_halls"]) == 2)

    # ---------- standardhallen Hal 1 og træk af filer ind på en hal ----------
    sp = actions.start_plan()
    check("start_plan has one show hall 'Hal 1' at 09:00 and nothing else",
          sp == {"warmup_halls": [], "priority_hall": None,
                 "show_halls": [{"name": "Hal 1", "startTime": "09:00"}], "raw_rows": []}, sp)
    check("start_plan returns a fresh copy", actions.start_plan()["show_halls"] is not sp["show_halls"])
    check("new_plan stays empty (used for migration and tests)", actions.new_plan()["show_halls"] == [])

    actions.upload(sp, [("Arena.xlsx", excel_bytes([("A", 10)], start="10:30"))], show_hal="Hal 1")
    check("file dropped on the empty default hall lands there, not in a hall named after the file",
          [h["name"] for h in sp["show_halls"]] == ["Hal 1"] and sp["raw_rows"][0]["OpvisningHal"] == "Hal 1")
    check("empty hall without a typed start time takes the file's first Tid",
          sp["show_halls"][0]["startTime"] == "10:30", sp["show_halls"])
    actions.upload(sp, [("Mere.xlsx", excel_bytes([("B", 10)], start="13:00"))], show_hal="Hal 1")
    check("a second file in a hall with teams keeps the hall's start time and goes last",
          sp["show_halls"][0]["startTime"] == "10:30" and [r["Order"] for r in sp["raw_rows"]] == [0, 1])

    sp = actions.start_plan()
    actions.set_show_hall_start_time(sp, "Hal 1", "8.15")
    actions.upload(sp, [("x.xlsx", excel_bytes([("A", 10)], start="10:30"))], show_hal="Hal 1")
    check("a start time the user typed is never overwritten by the file",
          sp["show_halls"][0]["startTime"] == "08:15", sp["show_halls"])

    sp = actions.start_plan()
    actions.create_show_hall(sp, "Hal 2")
    actions.upload(sp, [("a.xlsx", excel_bytes([("A1", 10), ("A2", 10)])),
                        ("b.xlsx", excel_bytes([("B1", 10)]))], show_hal="Hal 2")
    check("several files dropped on one hall all go into that hall, in file order",
          [(r["Hold"], r["OpvisningHal"], r["Order"]) for r in sp["raw_rows"]]
          == [("A1", "Hal 2", 0), ("A2", "Hal 2", 1), ("B1", "Hal 2", 2)], sp["raw_rows"])
    check("Hal 1 stays empty when files go to Hal 2", not [r for r in sp["raw_rows"] if r["OpvisningHal"] == "Hal 1"])

    empty = actions.new_plan()
    actions.upload(empty, [("Arena_færdig.xlsx", excel_bytes([("A", 10)], start="11:00"))], show_hal="Hal 1")
    check("upload button with no halls creates 'Hal 1' with the file's start time",
          empty["show_halls"] == [{"name": "Hal 1", "startTime": "11:00"}], empty["show_halls"])

    # ---------- Lav opvarmningsplan: filer til flere haller på én gang ----------
    mp = actions.start_plan()
    actions.create_show_hall(mp, "Hal 2")
    actions.upload_to_halls(mp, [
        ("Hal 1", [("arena.xlsx", excel_bytes(["A1", "A2"], start="08:30"))]),
        ("Hal 2", [("hal2a.xlsx", excel_bytes(["B1"], start="10:00")), ("hal2b.xlsx", excel_bytes(["B2"]))]),
    ])
    check("upload_to_halls puts each file in its own hall, in order",
          [(r["Hold"], r["OpvisningHal"], r["Order"]) for r in mp["raw_rows"]]
          == [("A1", "Hal 1", 0), ("A2", "Hal 1", 1), ("B1", "Hal 2", 0), ("B2", "Hal 2", 1)], mp["raw_rows"])
    check("upload_to_halls gives each empty hall its own file's start time",
          [h["startTime"] for h in mp["show_halls"]] == ["08:30", "10:00"], mp["show_halls"])

    mp = actions.start_plan()
    actions.create_show_hall(mp, "Hal 2")
    before = copy.deepcopy(mp)
    err = raises(lambda: actions.upload_to_halls(mp, [
        ("Hal 1", [("god.xlsx", excel_bytes(["A1"]))]),
        ("Hal 2", [("skrald.xlsx", b"ikke excel")]),
    ]), 400)
    check("one bad file -> nothing is loaded in any hall",
          err is not None and "skrald.xlsx" in err.message and mp == before, err and err.message)
    check("upload_to_halls with no files -> 400",
          raises(lambda: actions.upload_to_halls(mp, [("Hal 1", [])]), 400) is not None and mp == before)
    check("upload_to_halls with a blank hall -> 400",
          raises(lambda: actions.upload_to_halls(mp, [("  ", [("a.xlsx", excel_bytes(["A"]))])]), 400) is not None
          and mp == before)
    actions.upload_to_halls(mp, [("Ny hal", [("n.xlsx", excel_bytes(["N"]))])])
    check("upload_to_halls creates a hall that does not exist yet",
          [h["name"] for h in mp["show_halls"]] == ["Hal 1", "Hal 2", "Ny hal"])

    # ---------- et hold låst til en hal går forud for hold, der kan flytte ----------
    # Som "Larving": A kan varme op hvor som helst og går på lidt før L. L er
    # låst til V1 (holdet kan ikke være i V2). Før tog A pladsen i V1, så L
    # stod uden plads, selv om A lige så godt kunne være i V2.
    lk = actions.new_plan()
    for hal in ("V1", "V2"):
        actions.create_warmup_hall(lk, hal)
    for sal, team, start in (("S1", "A", "10:00"), ("S2", "L", "10:10")):
        actions.create_show_hall(lk, sal)
        actions.set_show_hall_start_time(lk, sal, start)
        actions.upload(lk, [("d.xlsx", excel_bytes([team]))], show_hal=sal)
    ids = {r["Hold"]: r["id"] for r in lk["raw_rows"]}
    for team in ("A", "L"):
        actions.patch_row(lk, ids[team], "opvarmningMin", 30)
    actions.patch_row(lk, ids["L"], "opvarmningHal", "V1")
    views = {r["hold"]: r for r in actions.payload(lk)["rows"]}
    check("a team locked to a hall gets room there; the free team moves to the other hall",
          (views["L"]["status"], views["L"]["opvarmningHalBeregnet"]) == ("OK", "V1")
          and (views["A"]["status"], views["A"]["opvarmningHalBeregnet"]) == ("OK", "V2"),
          {k: (v["status"], v["opvarmningHalBeregnet"], v["opvarmningStart"]) for k, v in views.items()})
    actions.patch_row(lk, ids["L"], "opvarmningHal", "")
    views = {r["hold"]: r for r in actions.payload(lk)["rows"]}
    check("without the lock both teams still get room", all(v["status"] == "OK" for v in views.values()))

    # ---------- opvarmningen starter højst 45 min før holdet går på ----------
    # Efterskolen E (går på 09:30) placeres først og tager V1 08:55–09:25. X
    # går på 09:20 med 30 min opvarmning; uden grænsen ville X få 08:25–08:55,
    # dvs. starte 55 min før.
    st = actions.new_plan()
    actions.create_warmup_hall(st, "V1")
    for sal, team, start in (("S1", "Testby Efterskole", "09:30"), ("S2", "X", "09:20")):
        actions.create_show_hall(st, sal)
        actions.set_show_hall_start_time(st, sal, start)
        actions.upload(st, [("d.xlsx", excel_bytes([team]))], show_hal=sal)
    for r in st["raw_rows"]:
        r["OpvarmningMinOverride"] = 30
    rows = {r["hold"]: r for r in actions.payload(st)["rows"]}
    check("no warm-up starts more than 45 min before the team is on the floor",
          rows["X"]["status"] != "OK" or rows["X"]["opvisningMin"] - rows["X"]["opvarmningStartMin"] <= 45,
          (rows["X"]["status"], rows["X"]["opvarmningStart"]))
    check("the efterskole keeps its slot", rows["Testby Efterskole"]["status"] == "OK")
    actions.create_warmup_hall(st, "V2")
    a = next(r for r in st["raw_rows"] if r["Hold"] == "X")       # X går på 09:20
    err = raises(lambda: actions.place_warmup(st, a["id"], "V2", "08:30"), 400)
    check("a fixed time more than 45 min before the show is refused", err is not None and "45 min" in err.message,
          err and err.message)
    check("warm-up minutes above 40 are refused (45 min minus 5 min walk)",
          raises(lambda: actions.patch_row(st, a["id"], "opvarmningMin", 41), 400) is not None
          and a["OpvarmningMinOverride"] == 30)
    actions.patch_row(st, a["id"], "opvarmningMin", 40)
    check("40 min warm-up is allowed", a["OpvarmningMinOverride"] == 40)

    # ---------- låste hold: de mindst fleksible får plads først ----------
    # Efterskolen E (30 min, går på 10:10) og hold H (15 min, går på 10:00) er
    # begge låst til V1. H går på først, men kan varme op tidligere; E kan
    # kun flytte sig 10 min. Før tog H pladsen, så E stod uden plads.
    lf = actions.new_plan()
    for hal in ("V1", "V2"):
        actions.create_warmup_hall(lf, hal)
    for sal, team, start in (("S1", "H", "10:00"), ("S2", "Testby Efterskole", "10:10")):
        actions.create_show_hall(lf, sal)
        actions.set_show_hall_start_time(lf, sal, start)
        actions.upload(lf, [("d.xlsx", excel_bytes([team]))], show_hal=sal)
    for r in lf["raw_rows"]:
        actions.patch_row(lf, r["id"], "opvarmningHal", "V1")
    views = {r["hold"]: r for r in actions.payload(lf)["rows"]}
    check("a locked efterskole gets its slot before a more flexible locked team",
          views["Testby Efterskole"]["status"] == "OK" and views["H"]["status"] == "OK",
          {k: (v["status"], v["opvarmningStart"]) for k, v in views.items()})

    # ---------- efterskoler kun i hallen med stjernen ----------
    # To efterskoler 10 min fra hinanden. Der er plads i V2, men efterskolerne
    # må kun være i V1 (stjernen) — så den ene står uden plads i stedet.
    ek = actions.new_plan()
    for hal in ("V2", "V1"):
        actions.create_warmup_hall(ek, hal)
    actions.set_priority_hall(ek, "V1")
    for sal, team, start in (("S1", "A Efterskole", "10:00"), ("S2", "B Efterskole", "10:10")):
        actions.create_show_hall(ek, sal)
        actions.set_show_hall_start_time(ek, sal, start)
        actions.upload(ek, [("d.xlsx", excel_bytes([team]))], show_hal=sal)
    views = {r["hold"]: r for r in actions.payload(ek)["rows"]}
    check("efterskoler never warm up outside the starred hall, even when it is free",
          all(v["opvarmningHalBeregnet"] in ("V1", "") for v in views.values())
          and [v["status"] for v in views.values()].count("OK") == 1,
          {k: (v["status"], v["opvarmningHalBeregnet"]) for k, v in views.items()})
    sol = actions.solve_warmups(ek)
    check("solve does not move an efterskole to another hall", sol["moves"] == [] and sol["hints"] == [], sol)
    actions.set_priority_hall(ek, "V2")
    views = {r["hold"]: r for r in actions.payload(ek)["rows"]}
    check("moving the star moves the efterskoler", all(v["opvarmningHalBeregnet"] in ("V2", "") for v in views.values()))

    # en gammel lås til en anden hal (fx fra den tidligere Find løsning) gælder
    # ikke for efterskoler — de kommer tilbage i efterskolernes hal
    old = actions.new_plan()
    for hal in ("Hal 3 A", "Hal 4"):
        actions.create_warmup_hall(old, hal)
    actions.set_priority_hall(old, "Hal 4")
    actions.create_show_hall(old, "Hal 2")
    actions.upload(old, [("d.xlsx", excel_bytes(["Vesterbølle efterskole", "Almindeligt hold"]))], show_hal="Hal 2")
    old["raw_rows"][0]["OpvarmningHalOverride"] = "Hal 3 A"      # som en gemt plan fra før
    view = {r["hold"]: r for r in actions.payload(old)["rows"]}["Vesterbølle efterskole"]
    check("an old lock of an efterskole to another hall is ignored", view["opvarmningHalBeregnet"] == "Hal 4", view)
    eid = old["raw_rows"][0]["id"]
    err = raises(lambda: actions.patch_row(old, eid, "opvarmningHal", "Hal 3 A"), 400)
    check("locking an efterskole to a hall without the star is refused",
          err is not None and "efterskolernes hal (Hal 4)" in err.message, err and err.message)
    check("an efterskole cannot be dragged to another hall either",
          raises(lambda: actions.place_warmup(old, eid, "Hal 3 A", "09:00"), 400) is not None)
    other = old["raw_rows"][1]["id"]
    actions.patch_row(old, other, "opvarmningHal", "Hal 3 A")
    check("ordinary teams can still be locked to any hall", old["raw_rows"][1]["OpvarmningHalOverride"] == "Hal 3 A")
    check("'Tak for i dag', 'Afslutning' and 'Præmieoverrækkelse' need no warm-up",
          [actions.engine.classify_type(x) for x in ("Tak for i dag", "Afslutning", "Præmieoverrækkelse")] == ["andet"] * 3)

    # ---------- ryk et andet holds opvarmning tidligere ----------
    # Som Brejninggaard (25 min, går på 11:06) og Vesterbølle (30 min, går på
    # 11:30), begge i efterskolernes hal. Brejninggaard lægges så sent som
    # muligt (10:36–11:01), så Vesterbølle ikke kan nå 10:45–10:55. Rykkes
    # Brejninggaard til 10:30–10:55, er der plads til begge.
    en = actions.new_plan()
    actions.create_warmup_hall(en, "Hal 4")
    actions.create_warmup_hall(en, "Hal 3 A")
    for sal, team, start in (("Arena", "Brejninggaard Efterskole", "11:06"), ("Hal 2", "Vesterbølle Efterskole", "11:30")):
        actions.create_show_hall(en, sal)
        actions.set_show_hall_start_time(en, sal, start)
        actions.upload(en, [("d.xlsx", excel_bytes([team]))], show_hal=sal)
    ids = {r["Hold"]: r["id"] for r in en["raw_rows"]}
    actions.patch_row(en, ids["Brejninggaard Efterskole"], "opvarmningMin", 25)
    views = {r["hold"]: r for r in actions.payload(en)["rows"]}
    check("scenario: Vesterbølle has no room behind Brejninggaard",
          views["Vesterbølle Efterskole"]["status"] != "OK" and views["Brejninggaard Efterskole"]["opvarmningStart"] == "10:36")
    sol = actions.solve_warmups(en)
    check("solve moves Brejninggaard's warm-up earlier instead of shortening anyone",
          sol["placed"] == ["Vesterbølle Efterskole"] and sol["changes"] == [] and sol["moves"] == []
          and [(e["hold"], e["fromStart"], e["toStart"], e["toEnd"]) for e in sol["earlier"]]
          == [("Brejninggaard Efterskole", "10:36", "10:30", "10:55")], sol)
    actions.apply_solution(en, [{"id": e["id"], "hal": e["hal"], "start": e["start"]} for e in sol["earlier"]])
    views = {r["hold"]: r for r in actions.payload(en)["rows"]}
    check("applying it gives both efterskoler room in Hal 4, within the rules",
          all(v["status"] == "OK" and v["opvarmningHalBeregnet"] == "Hal 4" for v in views.values())
          and views["Vesterbølle Efterskole"]["opvarmningStart"] == "10:55", views)
    check("apply_solution rejects a bad start time",
          raises(lambda: actions.apply_solution(en, [{"id": ids["Brejninggaard Efterskole"], "start": "kl. 25"}]), 400) is not None)

    # ---------- pak holdene i hallen bagfra (to hold skal rykkes) ----------
    def chain_case(before_team, lock_before):
        p = actions.new_plan()
        actions.create_warmup_hall(p, "Hal 4")
        actions.create_warmup_hall(p, "Hal 3 A")
        for sal, team, start in (("S1", before_team, "10:40"), ("Arena", "Brejninggaard Efterskole", "11:06"),
                                 ("Hal 2", "Vesterbølle Efterskole", "11:30")):
            actions.create_show_hall(p, sal)
            actions.set_show_hall_start_time(p, sal, start)
            actions.upload(p, [("d.xlsx", excel_bytes([team]))], show_hal=sal)
        if lock_before:
            actions.patch_row(p, p["raw_rows"][0]["id"], "opvarmningHal", "Hal 4")
        return p
    for before_team, lock, label in (("Almindeligt hold", True, "a team locked to the hall"),
                                     ("Testby Efterskole", False, "another efterskole")):
        cp = chain_case(before_team, lock)
        before_views = {r["id"]: r for r in actions.payload(cp)["rows"]}
        missing = [r["hold"] for r in before_views.values() if r["status"] != "OK"]
        sol = actions.solve_warmups(cp)
        actions.apply_solution(cp, [{"id": e["id"], "hal": e["hal"], "start": e["start"]} for e in sol["earlier"]]
                               + [{"id": c["id"], "minutes": c["to"]} for c in sol["changes"]])
        rows = actions.payload(cp)["rows"]
        check(f"repack: with {label} just before, all three get room in Hal 4 without shorter warm-ups",
              missing and sol["remaining"] == [] and sol["changes"] == []
              and all(r["status"] == "OK" and r["opvarmningHalBeregnet"] == "Hal 4" for r in rows),
              (missing, sol, [(r["hold"], r["status"], r["opvarmningStart"]) for r in rows]))
        check(f"repack keeps the rules ({label}): start ≤ 45 min before, end ≥ 5 min before",
              all(r["opvisningMin"] - r["opvarmningStartMin"] <= 45 and r["opvisningMin"] - r["opvarmningSlutMin"] >= 5
                  for r in rows))
        check(f"repack marks a team 'changed' only when its time or hall changes ({label})",
              all(e["changed"] == ((e["fromStart"], before_views[e["id"]]["opvarmningHalBeregnet"]) != (e["toStart"], e["hal"]))
                  for e in sol["earlier"]), sol["earlier"])
    # en tid, brugeren selv har sat, rykkes aldrig
    cp = chain_case("Testby Efterskole", False)
    actions.patch_row(cp, cp["raw_rows"][0]["id"], "opvarmningStart", "10:05")
    sol = actions.solve_warmups(cp)
    check("repack never moves a time the user set", all(e["hold"] != "Testby Efterskole" for e in sol["earlier"]), sol["earlier"])

    # ---------- for tæt i programmet: forslag om at flytte holdet ----------
    # To efterskoler låst til V1, begge med 30 min: A går på 14:00, B 14:10 —
    # for tæt til at begge kan varme op i V1. B kan flyttes i Sal 2 til 14:30.
    pm = actions.new_plan()
    for hal in ("V1", "V2"):
        actions.create_warmup_hall(pm, hal)
    actions.create_show_hall(pm, "Sal 1")
    actions.set_show_hall_start_time(pm, "Sal 1", "14:00")
    actions.upload(pm, [("a.xlsx", excel_bytes(["A Efterskole"]))], show_hal="Sal 1")
    actions.create_show_hall(pm, "Sal 2")
    actions.set_show_hall_start_time(pm, "Sal 2", "13:30")
    actions.upload(pm, [("b.xlsx", excel_bytes([("X1", 20), ("X2", 20), ("B Efterskole", 20), ("X3", 20), ("X4", 20)]))],
                   show_hal="Sal 2")
    for r in pm["raw_rows"]:
        actions.patch_row(pm, r["id"], "opvarmningHal", "V1" if "Efterskole" in r["Hold"] else "V2")
    views = {r["hold"]: r for r in actions.payload(pm)["rows"]}
    check("scenario: B Efterskole has no room (too close to A)", views["B Efterskole"]["status"] != "OK", views["B Efterskole"])
    before = copy.deepcopy(pm)
    sol = actions.solve_warmups(pm)
    moves = sol["programMoves"]
    check("solve suggests moving B in the program, without changing the plan",
          pm == before and [(m["hold"], m["fromTid"], m["toTid"], m["after"], m["crowdedBy"]) for m in moves]
          == [("B Efterskole", "14:10", "14:30", "X3", "A Efterskole")], moves)
    sides = {r["hold"]: r["opvisningMin"] >= 13 * 60 for r in actions.payload(pm)["rows"]}
    actions.reorder_rows(pm, moves[0]["opvisningHal"], moves[0]["orderedIds"])
    after = actions.payload(pm)["rows"]
    check("after the move every team has room", all(r["status"] == "OK" for r in after if r["needsWarmup"]),
          [(r["hold"], r["status"]) for r in after])
    check("no team changes side of 13:00", all((r["opvisningMin"] >= 13 * 60) == sides[r["hold"]] for r in after))

    # ---------- fundet af kaos-testen ----------
    cz = plan_with_halls()
    actions.upload(cz, [("d.xlsx", excel_bytes(["A", "B", "C", "D"]))], show_hal="Sal A")
    a, b, c, d = cz["raw_rows"]
    before = copy.deepcopy(cz)
    check("moving a team to a blank show hall is refused (the team would vanish)",
          raises(lambda: actions.patch_row(cz, a["id"], "opvisningHal", "  "), 400) is not None and cz == before)
    actions.reorder_rows(cz, "Sal A", [d["id"], b["id"], b["id"], "fremmed-id"])
    orders = [(r["Hold"], r["Order"]) for r in sorted(cz["raw_rows"], key=lambda r: r["Order"])]
    check("reorder with a partial list: listed first, the rest keep their order, no shared places",
          orders == [("D", 0), ("B", 1), ("A", 2), ("C", 3)], orders)
    times = [r["opvisningTid"] for r in sorted(actions.payload(cz)["rows"], key=lambda r: r["order"])]
    check("show times follow the new order without gaps or doubles", times == ["09:00", "09:10", "09:20", "09:30"], times)

    # ---------- kommentaren fra Excel ----------
    buf = BytesIO()
    pd.DataFrame({"Tid": ["09:00", ""], "Varighed": [10, 10], "Holdnavn": ["Med ønske", "Uden"],
                  "Kommentar": ["Vil gerne på inden kl. 14.\nGengangere med Hinnerup.", None],
                  "Kontaktperson": ["Hemmelig Person", "X"], "Kontaktperson email": ["hemmelig@example.dk", "y"]}
                 ).to_excel(buf, index=False)
    kp = actions.start_plan()
    actions.upload(kp, [("k.xlsx", buf.getvalue())], show_hal="Hal 1")
    rows = {r["hold"]: r for r in actions.payload(kp)["rows"]}
    check("the Kommentar column is read in and shown per team",
          rows["Med ønske"]["kommentar"] == "Vil gerne på inden kl. 14.\nGengangere med Hinnerup."
          and rows["Uden"]["kommentar"] is None, rows["Med ønske"])
    check("contact person and email are never read in",
          "Hemmelig" not in json.dumps(kp) and "hemmelig@" not in json.dumps(kp))
    sheets = pd.read_excel(BytesIO(actions.export_xlsx(kp)), sheet_name=None)
    check("the comment is a column in the exported plan",
          list(sheets["Opvisning Hal 1"]["Kommentar"].fillna(""))[:2] == ["Vil gerne på inden kl. 14.\nGengangere med Hinnerup.", ""])
    old_plan = actions.migrate(json.loads(json.dumps({**kp, "raw_rows": [{k: v for k, v in r.items() if k != "Kommentar"}
                                                                          for r in kp["raw_rows"]]})))
    check("plans saved before comments existed still work", all(r["kommentar"] is None for r in actions.payload(old_plan)["rows"]))

    # ---------- et hold med en forening er altid et hold ----------
    buf = BytesIO()
    pd.DataFrame({"Tid": ["09:00", "", "", ""], "Varighed": [10, 10, 10, 10],
                  "Forening": ["HI Skanderborg - Højvangens Idrætsforening", "Pause", "Velkomst", ""],
                  "Holdnavn": ["Opvisning & TeamGym", "Pause", "Velkomst", "Tak for i dag"],
                  "Antal deltagere": [29, None, 150, None]}).to_excel(buf, index=False)
    tp = actions.start_plan()
    actions.upload(tp, [("t.xlsx", buf.getvalue())], show_hal="Hal 1")
    types = {r["hold"]: (r["type"], r["needsWarmup"]) for r in actions.payload(tp)["rows"]}
    check("'Opvisning & TeamGym' from a club is a team that warms up; pause/velkomst/tak are not",
          types == {"Opvisning & TeamGym": ("hold", True), "Pause": ("pause", False),
                    "Velkomst": ("andet", False), "Tak for i dag": ("andet", False)}, types)
    team_id = next(r["id"] for r in tp["raw_rows"] if r["Hold"] == "Opvisning & TeamGym")
    check("its name comes from Excel and cannot be edited", raises(lambda: actions.patch_row(tp, team_id, "hold", "X"), 400) is not None)
    check("it stays a team after saving and opening the plan",
          next(r for r in actions.migrate(json.loads(json.dumps(tp)))["raw_rows"] if r["id"] == team_id)["Type"] == "hold")

    # ---------- eksporten må aldrig indeholde formler ----------
    import openpyxl
    fp = actions.start_plan()
    src = openpyxl.Workbook()
    for r, values in enumerate([["Tid", "Varighed", "Holdnavn", "Kommentar"],
                                ["09:00", 10, "=1+1", '=HYPERLINK("http://example.invalid","klik")'],
                                ["", 10, "Ok hold", "+ekstra -minus @at"]], start=1):
        for c, value in enumerate(values, start=1):
            src.active.cell(r, c, value).data_type = "s" if isinstance(value, str) else "n"
    buf = BytesIO()
    src.save(buf)
    actions.upload(fp, [("f.xlsx", buf.getvalue())], show_hal="Hal 1")
    wb = openpyxl.load_workbook(BytesIO(actions.export_xlsx(fp)))
    cells = [c for ws in wb.worksheets for row in ws.iter_rows() for c in row if isinstance(c.value, str)]
    check("names and comments starting with '=' are exported as text, never as formulas",
          not any(c.data_type == "f" for c in cells)
          and any(c.value == '=HYPERLINK("http://example.invalid","klik")' for c in cells)
          and any(c.value == "=1+1" for c in cells),
          [(c.value, c.data_type) for c in cells if str(c.value).startswith(("=", "+"))])

    # ---------- omdøb haller: navne skal være unikke ----------
    rp = plan_with_halls()
    actions.upload(rp, [("d.xlsx", excel_bytes([("A", 10)]))], show_hal="Sal A")
    before = copy.deepcopy(rp)
    err = raises(lambda: actions.rename_show_hall(rp, "Sal A", " Sal B "), 400)
    check("renaming a show hall to an existing name -> 400, nothing merged",
          err is not None and "Sal B" in err.message and rp == before, err and err.message)
    err = raises(lambda: actions.rename_warmup_hall(rp, "Varm 1", "Varm 2"), 400)
    check("renaming a warm-up hall to an existing name -> 400, unchanged",
          err is not None and rp == before, err and err.message)
    actions.rename_show_hall(rp, "Sal A", "Sal A")
    actions.rename_warmup_hall(rp, "Varm 1", "Varm 1")
    check("renaming a hall to its own name is allowed and changes nothing", rp == before)
    actions.rename_show_hall(rp, "Sal A", "Arena")
    check("renaming a show hall moves its teams along",
          [h["name"] for h in rp["show_halls"]] == ["Arena", "Sal B"] and rp["raw_rows"][0]["OpvisningHal"] == "Arena")

    # ---------- filnavn til Excel-eksporten ----------
    cases = {
        "Opvarmningsplan Lørdag": "Opvarmningsplan Lørdag.xlsx",
        "  plan  med   luft  ": "plan med luft.xlsx",
        "Arena/Hal2: lørdag?": "Arena Hal2 lørdag.xlsx",
        'a<b>c"d|e*f\\g': "a b c d e f g.xlsx",
        "tab\tog\nlinje": "tab og linje.xlsx",
        "Plan.XLSX": "Plan.xlsx",
        "Plan.xlsx.xlsx": "Plan.xlsx.xlsx",
        "punktum til sidst...": "punktum til sidst.xlsx",
        "": "opvisning_med_opvarmning.xlsx",
        None: "opvisning_med_opvarmning.xlsx",
        "   ": "opvisning_med_opvarmning.xlsx",
        "///": "opvisning_med_opvarmning.xlsx",
        "CON": "CON_.xlsx",
        "lpt1.plan": "lpt1_.plan.xlsx",
        "console": "console.xlsx",
    }
    got = {k: actions.export_filename(k) for k in cases}
    check("export_filename cleans names (illegal chars, spaces, .xlsx, empty, reserved)", got == cases,
          {k: v for k, v in got.items() if v != cases[k]})
    long_name = actions.export_filename("x" * 300)
    check("export_filename caps the name at 100 characters + .xlsx", long_name == "x" * 100 + ".xlsx", len(long_name))

    # ---------- rækker ----------
    plan = plan_with_halls()
    actions.upload(plan, [("dag.xlsx", excel_bytes([("Hold 1", 10), ("Hold 2", 15)]))], show_hal="Sal A")
    r1, r2 = plan["raw_rows"]

    check("patch unknown field -> 400", raises(lambda: actions.patch_row(plan, r1["id"], "nope", 1), 400) is not None)
    check("patch missing row -> 404", raises(lambda: actions.patch_row(plan, "findes-ikke", "varighed", 1), 404) is not None)
    check("renaming an Excel team is blocked (400)",
          raises(lambda: actions.patch_row(plan, r1["id"], "hold", "Nyt navn"), 400) is not None)
    actions.patch_row(plan, r1["id"], "varighed", -5)
    check("negative duration clamped to 0", r1["Varighed"] == 0)
    actions.patch_row(plan, r1["id"], "opvarmningMin", "abc")
    check("garbage warm-up minutes -> None", r1["OpvarmningMinOverride"] is None)
    actions.patch_row(plan, r1["id"], "opvarmningHal", "Findes ikke")
    check("unknown warm-up hall override -> None", r1["OpvarmningHalOverride"] is None)
    actions.patch_row(plan, r1["id"], "opvisningHal", "Sal B")
    check("moving a team to another show hall puts it last there",
          r1["OpvisningHal"] == "Sal B" and r1["Order"] == 0)

    check("special row with unknown type -> 400",
          raises(lambda: actions.add_special_row(plan, "Sal A", "fest"), 400) is not None)
    check("special row in unknown hall -> 404",
          raises(lambda: actions.add_special_row(plan, "Ingen", "pause"), 404) is not None)
    actions.add_special_row(plan, "Sal A", "pause")
    pause = plan["raw_rows"][-1]
    check("pause added last in hall", pause["Hold"] == "Pause" and pause["Order"] == r2["Order"] + 1)
    actions.patch_row(plan, pause["id"], "hold", "Frokost")
    check("renaming a special row marks it HoldEdited", pause["Hold"] == "Frokost" and pause.get("HoldEdited") is True)

    actions.reorder_rows(plan, "Sal A", [pause["id"], r2["id"]])
    check("reorder sets Order by position", (pause["Order"], r2["Order"]) == (0, 1))

    actions.delete_row(plan, pause["id"])
    check("delete_row removes the row", pause["id"] not in [r["id"] for r in plan["raw_rows"]])

    # ---------- tilføj hold manuelt (tilmelding på bagkant) ----------
    plan_t = plan_with_halls()
    actions.upload(plan_t, [("d.xlsx", excel_bytes([("Hold 1", 10)]))], show_hal="Sal A")
    check("add_team without a name -> 400", raises(lambda: actions.add_team(plan_t, "Sal A", "  "), 400) is not None)
    check("add_team in unknown hall -> 404", raises(lambda: actions.add_team(plan_t, "Ingen", "Nyt"), 404) is not None)
    actions.add_team(plan_t, "Sal A", "  Sent hold ")
    new = plan_t["raw_rows"][-1]
    check("add_team puts a 15/15 team last in the hall",
          (new["Hold"], new["Type"], new["Varighed"], new["OpvarmningMinOverride"], new["Order"])
          == ("Sent hold", "hold", 15, 15, 1), new)
    view = {r["id"]: r for r in actions.payload(plan_t)["rows"]}[new["id"]]
    check("added team gets a warm-up slot", view["status"] == "OK" and view["opvarmningStart"] != "", view)
    check("added team is marked manual in the view", view["manual"] is True)
    actions.patch_row(plan_t, new["id"], "hold", "Omdøbt hold")
    check("an added team can be renamed", new["Hold"] == "Omdøbt hold")
    check("an Excel team still cannot be renamed",
          raises(lambda: actions.patch_row(plan_t, plan_t["raw_rows"][0]["id"], "hold", "X"), 400) is not None)
    actions.patch_row(plan_t, new["id"], "hold", "Opvisning")
    check("a manual team is never reclassified by migrate",
          actions.migrate(json.loads(json.dumps(plan_t)))["raw_rows"][-1]["Type"] == "hold")
    sheets = pd.read_excel(BytesIO(actions.export_xlsx(plan_t)), sheet_name=None)
    check("added team is in the Excel export", "Opvisning" in list(sheets["Opvisning Sal A"]["Hold"]))
    actions.delete_row(plan_t, new["id"])
    sheets = pd.read_excel(BytesIO(actions.export_xlsx(plan_t)), sheet_name=None)
    check("deleted team is gone from the Excel export", list(sheets["Opvisning Sal A"]["Hold"]) == ["Hold 1"])
    res = json.loads(__import__("planner.browser", fromlist=["x"]).call(
        json.dumps(plan_t), "add_team", json.dumps({"hal": "Sal A", "name": "Via bro"})))
    check("browser bridge allows add_team", res["ok"] and res["plan"]["raw_rows"][-1]["Hold"] == "Via bro", res.get("error"))

    # ---------- placér opvarmning i et hul (træk på tidslinjen) ----------
    plan_p = actions.new_plan()
    actions.create_warmup_hall(plan_p, "V1")
    actions.create_show_hall(plan_p, "Sal")
    actions.upload(plan_p, [("d.xlsx", excel_bytes([("A", 30), ("B", 30)]))], show_hal="Sal")
    a, b = plan_p["raw_rows"]
    check("place_warmup unknown team -> 404", raises(lambda: actions.place_warmup(plan_p, "x", "V1", "08:00"), 404) is not None)
    check("place_warmup unknown hall -> 400", raises(lambda: actions.place_warmup(plan_p, a["id"], "Nope", "08:00"), 400) is not None)
    check("place_warmup bad time -> 400", raises(lambda: actions.place_warmup(plan_p, a["id"], "V1", "kl 8"), 400) is not None)
    actions.place_warmup(plan_p, b["id"], "V1", "9.10")
    vb = {r["id"]: r for r in actions.payload(plan_p)["rows"]}[b["id"]]
    check("place_warmup pins hall and start time", (vb["opvarmningHalBeregnet"], vb["opvarmningStart"], vb["status"])
          == ("V1", "09:10", "OK"), vb)
    before = copy.deepcopy(plan_p)
    err = raises(lambda: actions.place_warmup(plan_p, a["id"], "V1", "09:15"), 400)
    check("place_warmup on an occupied slot is refused, plan unchanged",
          err is not None and "ikke plads" in err.message and plan_p == before, err and err.message)
    err = raises(lambda: actions.place_warmup(plan_p, a["id"], "V1", "08:50"), 400)
    check("place_warmup that ends after the show is refused", err is not None and plan_p == before)
    va = {r["id"]: r for r in actions.payload(plan_p)["rows"]}[a["id"]]
    latest = va["opvisningMin"] - 5 - actions._effective_minutes(va)
    late = f"{(latest + 4) // 60:02d}:{(latest + 4) % 60:02d}"
    check("a typed time a few minutes too late is refused", raises(lambda: actions.place_warmup(plan_p, a["id"], "V1", late)))
    actions.place_warmup(plan_p, a["id"], "V1", late, snap=True)
    va = {r["id"]: r for r in actions.payload(plan_p)["rows"]}[a["id"]]
    check("a timeline drop a few minutes off snaps to the nearest free minute",
          (va["status"], va["opvarmningStartMin"]) == ("OK", latest), va)
    plan_p = before

    # ---------- kortere opvarmning giver plads (ned til 10 min) ----------
    plan_s2 = actions.new_plan()
    actions.create_warmup_hall(plan_s2, "V1")
    actions.create_show_hall(plan_s2, "Sal")
    actions.upload(plan_s2, [("d.xlsx", excel_bytes([(c, 12) for c in "ABCDEF"]))], show_hal="Sal")
    # én hal, et hold hvert 12. minut: B, D og F får ikke plads med 15 min
    # (B ville skulle vente mere end 25 min)
    unplaced = [r["hold"] for r in actions.payload(plan_s2)["rows"] if r["status"] != "OK"]
    check("scenario: B, D and F have no room with 15 min", unplaced == ["B", "D", "F"], unplaced)
    f_id = next(r["id"] for r in plan_s2["raw_rows"] if r["Hold"] == "F")
    actions.patch_row(plan_s2, f_id, "opvarmningMin", 12)
    f = {r["hold"]: r for r in actions.payload(plan_s2)["rows"]}["F"]
    check("F fits with 12 min warm-up (09:43)", (f["status"], f["opvarmningStart"]) == ("OK", "09:43"), f)

    # ---------- kanttilfælde ----------
    plan_e = actions.new_plan()
    actions.create_warmup_hall(plan_e, "V1")
    actions.create_show_hall(plan_e, "Sal")
    actions.upload(plan_e, [("d.xlsx", excel_bytes([("A", 30), ("B", 30)]))], show_hal="Sal")
    actions.add_special_row(plan_e, "Sal", "pause")
    pause_id = plan_e["raw_rows"][-1]["id"]
    err = raises(lambda: actions.place_warmup(plan_e, pause_id, "V1", "08:00"), 400)
    check("a pause cannot be given a warm-up", err is not None and "Kun hold" in err.message, err and err.message)
    check("place_warmup rejects 24:00", raises(lambda: actions.place_warmup(plan_e, plan_e["raw_rows"][0]["id"], "V1", "24:00"), 400) is not None)
    a_id = plan_e["raw_rows"][0]["id"]
    actions.place_warmup(plan_e, a_id, "V1", "08:20")
    va = {r["id"]: r for r in actions.payload(plan_e)["rows"]}[a_id]
    check("an already placed team can be moved to a free slot", (va["opvarmningStart"], va["status"]) == ("08:20", "OK"), va)

    plan_n = actions.new_plan()
    actions.create_show_hall(plan_n, "Sal")
    actions.upload(plan_n, [("d.xlsx", excel_bytes([("A", 10)]))], show_hal="Sal")
    sol_n = actions.solve_warmups(plan_n)
    check("no warm-up halls -> solve changes nothing", sol_n["changes"] == [] and sol_n["placed"] == [], sol_n)
    check("place_warmup without warm-up halls is refused",
          raises(lambda: actions.place_warmup(plan_n, plan_n["raw_rows"][0]["id"], "V1", "08:00"), 400) is not None)

    plan_10 = actions.new_plan()
    actions.create_warmup_hall(plan_10, "V1")
    actions.create_show_hall(plan_10, "Sal")
    actions.upload(plan_10, [("d.xlsx", excel_bytes([(c, 12) for c in "ABCDEF"]))], show_hal="Sal")
    for r in plan_10["raw_rows"]:
        if r["Hold"] == "F":
            r["OpvarmningMinOverride"] = 10
    sol_10 = actions.solve_warmups(plan_10)
    check("solve never takes a team below 10 min",
          all(c["to"] >= 10 for c in sol_10["changes"]) and all(c["hold"] != "F" for c in sol_10["changes"]), sol_10)

    weird = '<script>alert("x")</script> Ø-hold & co'
    actions.add_team(plan_e, "Sal", weird)
    check("team names with HTML/special characters are stored as plain text", plan_e["raw_rows"][-1]["Hold"] == weird)
    check("very long team name is accepted and exported",
          actions.add_team(plan_e, "Sal", "X" * 300) is None and pd.read_excel(BytesIO(actions.export_xlsx(plan_e)), sheet_name=None) is not None)

    # ---------- flyt / slet flere hold på én gang ----------
    plan_b = plan_with_halls()
    actions.upload(plan_b, [("d.xlsx", excel_bytes([(f"H{i}", 10) for i in range(1, 7)]))], show_hal="Sal A")
    actions.upload(plan_b, [("e.xlsx", excel_bytes([("B1", 10)]))], show_hal="Sal B")
    ids = {r["Hold"]: r["id"] for r in plan_b["raw_rows"]}
    before = copy.deepcopy(plan_b)
    check("move_rows to unknown hall -> 404",
          raises(lambda: actions.move_rows(plan_b, [ids["H1"]], "Ingen"), 404) is not None and plan_b == before)
    check("move_rows with nothing selected -> 400", raises(lambda: actions.move_rows(plan_b, [], "Sal B"), 400) is not None)
    check("move_rows with only unknown ids -> 404", raises(lambda: actions.move_rows(plan_b, ["x", "y"], "Sal B"), 404) is not None)
    # valgt i "forkert" rækkefølge: rækkefølgen i hallen skal bevares
    actions.move_rows(plan_b, [ids["H5"], ids["H2"], ids["H4"], "ukendt"], "Sal B")
    sal_b = sorted((r for r in plan_b["raw_rows"] if r["OpvisningHal"] == "Sal B"), key=lambda r: r["Order"])
    check("moved teams go last in the target hall in their original order",
          [r["Hold"] for r in sal_b] == ["B1", "H2", "H4", "H5"], [r["Hold"] for r in sal_b])
    check("orders in the target hall are unique", len({r["Order"] for r in sal_b}) == len(sal_b))
    left = [r["Hold"] for r in plan_b["raw_rows"] if r["OpvisningHal"] == "Sal A"]
    check("other teams stay in the source hall", sorted(left) == ["H1", "H3", "H6"], left)
    view = {r["hold"]: r for r in actions.payload(plan_b)["rows"]}
    check("moved teams get new show times from the target hall", view["H2"]["opvisningTid"] == "09:10", view["H2"])
    actions.move_rows(plan_b, [ids["B1"]], "Sal B")
    check("moving a team to the hall it is already in changes nothing",
          next(r for r in plan_b["raw_rows"] if r["Hold"] == "B1")["Order"] == 0)

    check("delete_rows with nothing selected -> 400", raises(lambda: actions.delete_rows(plan_b, []), 400) is not None)
    actions.delete_rows(plan_b, [ids["H1"], ids["H3"], "ukendt"])
    check("delete_rows removes all selected and ignores unknown ids",
          sorted(r["Hold"] for r in plan_b["raw_rows"]) == ["B1", "H2", "H4", "H5", "H6"])
    res = json.loads(__import__("planner.browser", fromlist=["x"]).call(
        json.dumps(plan_b), "move_rows", json.dumps({"row_ids": [ids["H6"]], "hal": "Sal B"})))
    check("browser bridge allows move_rows", res["ok"], res.get("error"))
    res = json.loads(__import__("planner.browser", fromlist=["x"]).call(
        json.dumps(plan_b), "delete_rows", json.dumps({"row_ids": [ids["H6"]]})))
    check("browser bridge allows delete_rows", res["ok"] and len(res["plan"]["raw_rows"]) == 4, res.get("error"))

    # ---------- find løsning: forkort holdet og holdene omkring det ----------
    before = copy.deepcopy(plan_s2)
    missing = [r["hold"] for r in actions.payload(plan_s2)["rows"] if r["status"] != "OK"]
    sol = actions.solve_warmups(plan_s2)
    check("solve does not change the plan", plan_s2 == before)
    check("solve places at least one team without room", len(sol["placed"]) >= 1 and set(sol["placed"]) <= set(missing), sol)
    check("every team without room is either placed or remaining", sorted(sol["placed"] + sol["remaining"]) == sorted(missing))
    check("solve never goes below 10 min", all(c["to"] >= 10 for c in sol["changes"]), sol["changes"])
    check("solve also shortens teams around the one without room",
          any(c["hold"] not in missing for c in sol["changes"]), sol["changes"])
    check("solve changes each team by at most 5 min", all(c["from"] - c["to"] <= 5 for c in sol["changes"]), sol["changes"])
    ok_before = {r["hold"] for r in actions.payload(plan_s2)["rows"] if r["status"] == "OK"}
    applied = copy.deepcopy(plan_s2)
    actions.apply_solution(applied, [{"id": c["id"], "minutes": c["to"]} for c in sol["changes"]]
                           + [{"id": m["id"], "hal": m["toHal"]} for m in sol["moves"]])
    view = {r["hold"]: r for r in actions.payload(applied)["rows"]}
    check("applying the solution places exactly the promised teams",
          {h for h in missing if view[h]["status"] == "OK"} == set(sol["placed"]), (sol["placed"], sol["remaining"]))
    check("applying the solution keeps every team that already had room",
          all(view[h]["status"] == "OK" for h in ok_before))
    check("remaining lists the teams still without room",
          sorted(sol["remaining"]) == sorted(h for h in missing if view[h]["status"] != "OK"))

    plan_eft = actions.new_plan()
    actions.create_warmup_hall(plan_eft, "V1")
    actions.create_show_hall(plan_eft, "Sal")
    actions.upload(plan_eft, [("d.xlsx", excel_bytes([("Testby Efterskole", 12), ("A", 12), ("B", 12), ("C", 12)]))],
                   show_hal="Sal")
    sol_e = actions.solve_warmups(plan_eft)
    check("efterskoler are never shortened by solve", all("Efterskole" not in c["hold"] for c in sol_e["changes"]), sol_e)

    plan_dgi = actions.new_plan()
    actions.create_warmup_hall(plan_dgi, "V1")
    actions.create_show_hall(plan_dgi, "Sal")
    actions.upload(plan_dgi, [("d.xlsx", excel_bytes([("DGI Østjylland Rephold", 12), ("A", 12), ("B", 12), ("C", 12),
                                                         ("DGI MiniMix", 12), ("D", 12)]))], show_hal="Sal")
    sol_d = actions.solve_warmups(plan_dgi)
    check("DGI teams are never shortened by solve", all("DGI" not in c["hold"] for c in sol_d["changes"]), sol_d["changes"])
    check("apply_solution rejects unknown team", raises(lambda: actions.apply_solution(
        plan_eft, [{"id": "x", "minutes": 12}]), 404) is not None)
    check("apply_solution rejects < 1 min", raises(lambda: actions.apply_solution(
        plan_eft, [{"id": plan_eft["raw_rows"][1]["id"], "minutes": 0}]), 400) is not None)
    before = copy.deepcopy(plan_eft)
    check("apply_solution rejects an unknown hall and changes nothing", raises(lambda: actions.apply_solution(
        plan_eft, [{"id": plan_eft["raw_rows"][1]["id"], "minutes": 12},
                   {"id": plan_eft["raw_rows"][2]["id"], "hal": "Findes ikke"}]), 400) is not None and plan_eft == before)
    check("solve with nothing to solve returns empty", actions.solve_warmups(actions.new_plan())
          == {"changes": [], "moves": [], "placed": [], "remaining": [], "hints": [], "programMoves": [], "crowded": [], "earlier": []})

    # ---------- Find løsning prøver også andre haller ----------
    # A går på kl. 10 og tager V1 09:40–09:55. L går på 10:10, men V2 er
    # optaget af P (fast tid 09:30–10:10), så L står uden plads. Får L pladsen
    # i V1 først, kan A bare varme op lidt tidligere — ingen kortere opvarmning.
    mv = actions.new_plan()
    for hal in ("V1", "V2"):
        actions.create_warmup_hall(mv, hal)
    for sal, team, start in (("S1", "A", "10:00"), ("S2", "L", "10:10"), ("S3", "P", "10:15")):
        actions.create_show_hall(mv, sal)
        actions.set_show_hall_start_time(mv, sal, start)
        actions.upload(mv, [("d.xlsx", excel_bytes([team]))], show_hal=sal)
    for r in mv["raw_rows"]:
        r["OpvarmningMinOverride"] = {"A": 15, "L": 30, "P": 40}[r["Hold"]]
        if r["Hold"] == "P":
            r["OpvarmningHalOverride"], r["OpvarmningStartOverride"] = "V2", "09:30"
    missing = [r["hold"] for r in actions.payload(mv)["rows"] if r["status"] != "OK"]
    check("scenario: L has no room", missing == ["L"], missing)
    before = copy.deepcopy(mv)
    sol = actions.solve_warmups(mv)
    check("solve finds room by giving L a hall first, with no shorter warm-ups",
          sol["placed"] == ["L"] and sol["changes"] == [] and [(m["hold"], m["toHal"]) for m in sol["moves"]] == [("L", "V1")],
          sol)
    check("solve with moves does not change the plan", mv == before)
    actions.apply_solution(mv, [{"id": m["id"], "hal": m["toHal"]} for m in sol["moves"]])
    check("applying the move gives every team room", all(r["status"] == "OK" for r in actions.payload(mv)["rows"]))

    # Et hold, brugeren selv har låst til en hal, flyttes aldrig — men der
    # kommer et tip, hvis der er plads i en anden hal.
    hl = actions.new_plan()
    for hal in ("V1", "V2"):
        actions.create_warmup_hall(hl, hal)
    for sal, team, start in (("S1", "A", "10:00"), ("S2", "L", "10:00")):
        actions.create_show_hall(hl, sal)
        actions.set_show_hall_start_time(hl, sal, start)
        actions.upload(hl, [("d.xlsx", excel_bytes([team]))], show_hal=sal)
    ids = {r["Hold"]: r["id"] for r in hl["raw_rows"]}
    actions.place_warmup(hl, ids["A"], "V1", "09:40")          # A fast i V1 09:40–09:55
    actions.patch_row(hl, ids["L"], "opvarmningHal", "V1")      # L låst til V1, hvor der ikke er plads
    for r in hl["raw_rows"]:
        if r["Hold"] == "A":
            r["OpvarmningStartOverride"] = "09:15"              # A optager hele L's vindue
            r["OpvarmningMinOverride"] = 40
    views = {r["hold"]: r for r in actions.payload(hl)["rows"]}
    check("scenario: locked L has no room in V1", views["L"]["status"] != "OK", views["L"])
    sol = actions.solve_warmups(hl)
    check("solve never moves a team the user locked to a hall",
          all(m["hold"] != "L" for m in sol["moves"]) and "L" in sol["remaining"], sol)
    check("solve tells where a locked team would have room",
          [(h["hold"], h["lockedHal"], h["freeHal"]) for h in sol["hints"]] == [("L", "V1", "V2")], sol["hints"])

    # ---------- bytte opvarmningstid ----------
    check("swap with unknown team -> 404",
          raises(lambda: actions.swap_warmup_time(plan, "x", r2["id"]), 404) is not None)
    plan_s = actions.new_plan()
    actions.create_warmup_hall(plan_s, "Varm 1")
    actions.create_show_hall(plan_s, "Sal A")
    actions.upload(plan_s, [("d.xlsx", excel_bytes([("Tidlig", 60), ("Sen", 10)]))], show_hal="Sal A")
    early, late = plan_s["raw_rows"]
    before = copy.deepcopy(plan_s)
    err = raises(lambda: actions.swap_warmup_time(plan_s, late["id"], early["id"]), 400)
    check("swap that makes a team miss its show is refused", err is not None and "ikke tid nok" in err.message,
          err and err.message)
    check("refused swap leaves plan unchanged", plan_s == before)

    # ---------- haller og rækker hænger sammen ----------
    actions.rename_show_hall(plan, "Sal A", "Sal Z")
    check("renaming a show hall moves its rows", all(r["OpvisningHal"] != "Sal A" for r in plan["raw_rows"]))
    actions.create_warmup_hall(plan, "Varm 3")
    actions.patch_row(plan, r2["id"], "opvarmningHal", "Varm 3")
    actions.rename_warmup_hall(plan, "Varm 3", "Varm 3B")
    check("renaming a warm-up hall keeps team locks", r2["OpvarmningHalOverride"] == "Varm 3B")

    halls_before = (list(plan["warmup_halls"]), copy.deepcopy(plan["show_halls"]))
    actions.reset_rows(plan)
    check("reset removes rows, keeps halls",
          plan["raw_rows"] == [] and (plan["warmup_halls"], plan["show_halls"]) == halls_before)

    actions.upload(plan, [("d.xlsx", excel_bytes([("Q", 10)]))], show_hal="Sal Z")
    actions.delete_show_hall(plan, "Sal Z")
    check("deleting a show hall deletes its rows", plan["raw_rows"] == [])

    # ---------- visning og eksport ----------
    plan = plan_with_halls()
    actions.upload(plan, [("d.xlsx", excel_bytes([("Hold 1", 10)]))], show_hal="Sal A")
    p = actions.payload(plan)
    check("payload has the frontend keys", set(p) == {"warmupHalls", "priorityHall", "showHalls", "rows", "schedule", "efterskoler"})
    check("payload row is placed", p["rows"][0]["status"] == "OK", p["rows"][0])
    data = actions.export_xlsx(plan)
    sheets = pd.read_excel(BytesIO(data), sheet_name=None)
    check("export is an xlsx with one sheet per show hall first",
          data[:2] == b"PK" and list(sheets)[:2] == ["Opvisning Sal A", "Opvisning Sal B"], list(sheets))

    # ---------- migrering ----------
    old = {"warmup_halls": ["V"], "show_halls": ["Gammel"], "raw_rows": [
        {"id": "a", "Hold": "Andet", "Type": "hold", "OpvisningHal": "Gammel", "NeedsWarmup": True},
    ]}
    m = actions.migrate(old)
    check("migrate fills missing keys", m["priority_hall"] is None and "raw_rows" in m)
    check("migrate turns string show halls into dicts", m["show_halls"] == [{"name": "Gammel", "startTime": "09:00"}])
    check("migrate fixes the old 'Andet' bug and drops NeedsWarmup",
          m["raw_rows"][0]["Type"] == "andet" and m["raw_rows"][0]["Hold"] == "" and "NeedsWarmup" not in m["raw_rows"][0])
    for bad in [[], "tekst", {"raw_rows": "x"}, {"raw_rows": [1]}, {"raw_rows": [{"Hold": "uden id"}]},
                {"show_halls": [{"uden": "navn"}]}]:
        check(f"migrate rejects {bad!r}", raises(lambda: actions.migrate(bad), 400) is not None)
    check("import_plan rejects invalid JSON", raises(lambda: actions.import_plan("{ikke json"), 400) is not None)
    check("import_plan round-trips a plan", actions.import_plan(json.dumps(plan)) == plan)

    # ---------- efterskolelisten ----------
    plan = plan_with_halls()
    # Sal A starter 12:30: Hold A 12:30, EFTERSKOLE 1 12:40 (før 13),
    # Hold B 12:50, EFTERSKOLE 2 13:10 og EFTERSKOLE 3 13:20 (efter 13).
    actions.upload(plan, [("prog.xlsx", excel_bytes(
        [("Hold A", 10), ("EFTERSKOLE 1", 10), ("Hold B", 20), ("EFTERSKOLE 2", 10), ("EFTERSKOLE 3", 10)],
        start="12:30"))], show_hal="Sal A")
    ids = {r["Hold"]: r["id"] for r in plan["raw_rows"]}
    p1, p2, p3 = ids["EFTERSKOLE 1"], ids["EFTERSKOLE 2"], ids["EFTERSKOLE 3"]
    p = actions.payload(plan)
    check("no list loaded: payload efterskoler is None", p["efterskoler"] is None)
    check("placeholder rows are marked", {r["hold"] for r in p["rows"] if r["placeholder"]} ==
          {"EFTERSKOLE 1", "EFTERSKOLE 2", "EFTERSKOLE 3"})
    e = raises(lambda: actions.import_efterskoler(plan, "prog.xlsx", excel_bytes(["Hold X"])))
    check("a club program is not taken for an efterskole list", e and "efterskoleliste" in e.message, e)
    e = raises(lambda: actions.import_efterskoler(plan, "skrald.xlsx", b"ikke excel"))
    check("a broken file gives a Danish error", e and "skrald.xlsx" in e.message, e)
    e = raises(lambda: actions.assign_efterskole(plan, p1, "Alfa Efterskole"))
    check("assigning without a list is refused", e is not None)

    actions.import_efterskoler(plan, "EFTERSKOLER.xlsx", efterskole_bytes())
    saved = json.dumps(plan, ensure_ascii=False)
    check("no personal data from the list is stored in the plan",
          not any(s in saved for s in SECRETS), [s for s in SECRETS if s in saved])
    e_view = actions.payload(plan)["efterskoler"]
    check("two days found, none chosen yet", e_view["days"] == ["Hammel - lørdag 6. marts 2027",
                                                                "Hammel - søndag 7. marts 2027"]
          and e_view["day"] is None and e_view["schools"] == [], e_view)
    check("an unknown day is refused", raises(lambda: actions.set_efterskole_day(plan, "fredag")) is not None)
    actions.set_efterskole_day(plan, "Hammel - lørdag 6. marts 2027")
    schools = {s["name"]: s for s in actions.payload(plan)["efterskoler"]["schools"]}
    check("only Saturday's schools, the total row is skipped",
          set(schools) == {"Alfa Efterskole", "Beta Efterskole", "Gamma Efterskole"}, schools)
    check("wishes, antal and comment are read",
          (schools["Alfa Efterskole"]["wish"], schools["Beta Efterskole"]["wish"], schools["Gamma Efterskole"]["wish"],
           schools["Alfa Efterskole"]["antal"], schools["Alfa Efterskole"]["comment"])
          == ("før", "efter", None, 40, "Gengangere med Beta"), schools)

    e = raises(lambda: actions.assign_efterskole(plan, p2, "Alfa Efterskole"))
    check("a school wishing before 13 cannot take a place at 13:10",
          e and "før kl. 13" in e.message and "13:10" in e.message, e)
    actions.assign_efterskole(plan, p2, "Alfa Efterskole", override=True)
    v2 = next(r for r in actions.payload(plan)["rows"] if r["id"] == p2)
    check("with override the school takes the place without a warning",
          (v2["hold"], v2["wishOverride"], v2["wishWarning"]) == ("Alfa Efterskole", True, ""), v2)
    actions.unassign_efterskole(plan, p2)
    check("unassign clears the override", actions._find_row(plan, p2).get("WishOverride") is False)
    e = raises(lambda: actions.assign_efterskole(plan, ids["Hold A"], "Gamma Efterskole"))
    check("a real team is not a place for an efterskole", e and "EFTERSKOLE" in e.message, e)
    check("an unknown school is refused", raises(lambda: actions.assign_efterskole(plan, p1, "Ukendt")) is not None)
    check("a school only on Sunday is refused",
          raises(lambda: actions.assign_efterskole(plan, p1, "Delta Efterskole")) is not None)
    check("a missing row gives 404", raises(lambda: actions.assign_efterskole(plan, "nope", "Alfa Efterskole"), 404))

    actions.assign_efterskole(plan, p1, "Alfa Efterskole")
    p = actions.payload(plan)
    row = next(r for r in p["rows"] if r["id"] == p1)
    check("the school takes the place with antal, comment and wish",
          (row["hold"], row["antal"], row["kommentar"], row["wish"], row["holdtype"], row["efterskole"], row["wishWarning"])
          == ("Alfa Efterskole", 40, "Gengangere med Beta", "før", "efterskole", True, ""), row)
    check("the placed school leaves the free list",
          next(s for s in p["efterskoler"]["schools"] if s["name"] == "Alfa Efterskole")["rowId"] == p1)
    e = raises(lambda: actions.assign_efterskole(plan, p3, "Alfa Efterskole"))
    check("a school cannot get two places", e and "allerede" in e.message, e)
    e = raises(lambda: actions.assign_efterskole(plan, p3, "Alfa Efterskole", override=True))
    check("override does not allow two places", e and "allerede" in e.message, e)
    check("negative warm-up minutes are refused",
          raises(lambda: actions.patch_row(plan, ids["Hold A"], "opvarmningMin", -5)) is not None)
    check("a placed school cannot be renamed", raises(lambda: actions.patch_row(plan, p1, "hold", "Andet navn")) is not None)
    actions.add_special_row(plan, "Sal A", "pause")
    actions._find_row(plan, plan["raw_rows"][-1]["id"])["Hold"] = "EFTERSKOLE 9"
    check("a pause named EFTERSKOLE is not a place",
          raises(lambda: actions.assign_efterskole(plan, plan["raw_rows"][-1]["id"], "Gamma Efterskole")) is not None)
    actions.delete_row(plan, plan["raw_rows"][-1]["id"])

    actions.assign_efterskole(plan, p2, "Gamma Efterskole")
    check("a school with no wish fits after 13", actions._find_row(plan, p2)["Hold"] == "Gamma Efterskole")
    actions.assign_efterskole(plan, p2, "Beta Efterskole")
    check("choosing another school on a taken place frees the first",
          actions._find_row(plan, p2)["Hold"] == "Beta Efterskole" and
          next(s for s in actions.payload(plan)["efterskoler"]["schools"] if s["name"] == "Gamma Efterskole")["rowId"] is None)

    again = actions.import_plan(json.dumps(plan))
    check("a saved plan keeps the schools and the list",
          actions._find_row(again, p1)["Hold"] == "Alfa Efterskole" and again["efterskoler"]["day"] == plan["efterskoler"]["day"])
    check("a junk list in a saved plan is dropped", "efterskoler" not in actions.migrate(
        {**copy.deepcopy(plan), "efterskoler": "vrøvl"}))

    actions.set_show_hall_start_time(plan, "Sal A", "10:00")
    warn = {r["hold"]: r["wishWarning"] for r in actions.payload(plan)["rows"]}
    check("a school moved to the wrong side of 13 gets a warning",
          "efter kl. 13" in warn["Beta Efterskole"] and warn["Alfa Efterskole"] == "", warn)
    actions.set_wish_override(plan, p2, True)
    v2 = next(r for r in actions.payload(plan)["rows"] if r["id"] == p2)
    check("overriding the wish removes the warning", v2["wishWarning"] == "" and v2["wishOverride"] is True, v2)
    actions.set_wish_override(plan, p2, False)
    check("the wish can be switched back on",
          next(r for r in actions.payload(plan)["rows"] if r["id"] == p2)["wishWarning"] != "")
    check("override on an empty place gives 404", raises(lambda: actions.set_wish_override(plan, p3, True), 404))
    actions.set_show_hall_start_time(plan, "Sal A", "12:30")

    e = raises(lambda: actions.assign_efterskole(plan, p3, "Gamma Efterskole", override=True))
    check("override is harmless for a school without a wish", e is None and actions._find_row(plan, p3)["WishOverride"] is False)
    check("a school without a wish has nothing to override",
          raises(lambda: actions.set_wish_override(plan, p3, True)) is not None)
    actions.unassign_efterskole(plan, p3)

    actions.unassign_efterskole(plan, p2)
    r2 = actions._find_row(plan, p2)
    check("unassign gives the place its name back", (r2["Hold"], r2["AntalPersoner"], r2.get("Kommentar"), r2.get("Wish"),
                                                     r2.get("Placeholder")) == ("EFTERSKOLE 2", 0, None, None, None), r2)
    check("unassign on an empty place gives 404", raises(lambda: actions.unassign_efterskole(plan, p2), 404))

    actions.import_efterskoler(plan, "EFTERSKOLER.xlsx", efterskole_bytes())
    check("loading the list again keeps the chosen day", plan["efterskoler"]["day"] == "Hammel - lørdag 6. marts 2027")
    actions.remove_efterskole_list(plan)
    check("removing the list keeps the placed schools",
          actions.payload(plan)["efterskoler"] is None and actions._find_row(plan, p1)["Hold"] == "Alfa Efterskole")
    actions.unassign_efterskole(plan, p1)
    check("a placed school can be emptied after the list is gone", actions._find_row(plan, p1)["Hold"] == "EFTERSKOLE 1")

    # Find løsning: et forslag om at flytte en efterskole i programmet holder ønsket
    plan = plan_with_halls()
    actions.upload(plan, [("prog.xlsx", excel_bytes(
        [("EFTERSKOLE 1", 10), ("Hold A", 10), ("Hold B", 10), ("Hold C", 40)], start="12:00"))], show_hal="Sal A")
    actions.import_efterskoler(plan, "E.xlsx", efterskole_bytes())
    actions.set_efterskole_day(plan, "Hammel - lørdag 6. marts 2027")
    order = [r["id"] for r in plan["raw_rows"]]
    actions.assign_efterskole(plan, order[0], "Alfa Efterskole")
    actions.reorder_rows(plan, "Sal A", order[1:] + order[:1])     # Alfa går nu på 13:00
    views = actions._views(plan)
    check("Alfa now has a wish warning", views[order[0]]["opvisningTid"] == "13:00")
    move = actions._program_move(plan, views, views[order[0]])
    check("a program move brings the school back before 13", move and move["toTid"] < "13:00", move)
    actions.set_wish_override(plan, order[0], True)
    move = actions._program_move(plan, views, views[order[0]])
    check("an overridden wish is not used for program moves", move is None or move["toTid"] >= "13:00", move)
    actions.set_wish_override(plan, order[0], False)
    plain = actions._program_move(plan, views, views[order[3]])
    check("a team without a wish is never moved across 13",
          plain is None or plain["toTid"] >= "13:00" or views[order[3]]["opvisningMin"] < 780, plain)

    # ---------- browser-bro (planner.browser) ----------
    import os
    import tempfile

    from planner import browser

    res = json.loads(browser.load(""))
    check("bridge load('') gives the start plan with Hal 1", res["ok"] and res["plan"] == actions.start_plan())
    res = json.loads(browser.load('{"show_halls": ["Gammel"]}'))
    check("bridge load migrates an old plan", res["ok"] and res["plan"]["show_halls"][0]["name"] == "Gammel")
    check("bridge load reports broken JSON", json.loads(browser.load("{ødelagt"))["ok"] is False)
    check("bridge load reports wrong shape", json.loads(browser.load("[1, 2]"))["ok"] is False)

    res = json.loads(browser.call("", "create_warmup_hall", json.dumps({"name": "Varm 1"})))
    check("bridge call runs an action and returns plan + payload",
          res["ok"] and res["plan"]["warmup_halls"] == ["Varm 1"] and res["payload"]["warmupHalls"] == ["Varm 1"])
    plan_json = json.dumps(res["plan"])
    res = json.loads(browser.call(plan_json, "set_show_hall_start_time", json.dumps({"name": "X", "start_time": "abc"})))
    check("bridge call returns ActionError as ok=false with status",
          res == {"ok": False, "error": "'abc' er ikke et gyldigt klokkeslæt — skriv fx 09:30", "status": 400}, res)
    res = json.loads(browser.call(plan_json, "__import__", "{}"))
    check("bridge call refuses unknown action names", res["ok"] is False and res["status"] == 400)
    res = json.loads(browser.call(plan_json, "payload", "{}"))
    check("bridge call 'payload' returns view without changes", res["ok"] and res["plan"] == json.loads(plan_json))

    tmpdir = tempfile.mkdtemp()
    path = os.path.join(tmpdir, "dag.xlsx")
    with open(path, "wb") as f:
        f.write(excel_bytes([("Hold 1", 10)]))
    res = json.loads(browser.call(plan_json, "create_show_hall", json.dumps({"name": "Sal A"})))
    res = json.loads(browser.upload_files(json.dumps(res["plan"]), json.dumps([path]), "Sal A"))
    check("bridge upload_files reads files from paths",
          res["ok"] and [r["Hold"] for r in res["plan"]["raw_rows"]] == ["Hold 1"], res.get("error"))
    second = os.path.join(tmpdir, "hal2.xlsx")
    with open(second, "wb") as f:
        f.write(excel_bytes([("Hold 2", 10)]))
    res_h = json.loads(browser.upload_files_to_halls(json.dumps(actions.start_plan()),
                                                     json.dumps([[path, "Hal 1"], [second, "Hal 2"]])))
    check("bridge upload_files_to_halls loads each file into its hall",
          res_h["ok"] and [(r["Hold"], r["OpvisningHal"]) for r in res_h["plan"]["raw_rows"]]
          == [("Hold 1", "Hal 1"), ("Hold 2", "Hal 2")], res_h.get("error"))
    bad = os.path.join(tmpdir, "skrald.xlsx")
    with open(bad, "wb") as f:
        f.write(b"nej")
    res2 = json.loads(browser.upload_files(json.dumps(res["plan"]), json.dumps([bad]), ""))
    check("bridge upload_files returns a Danish error for a bad file",
          res2["ok"] is False and "skrald.xlsx" in res2["error"])
    res3 = json.loads(browser.upload_files_to_halls(json.dumps(res["plan"]), json.dumps([[path, "Sal A"], [bad, "Sal B"]])))
    check("bridge upload_files_to_halls refuses the whole batch on a bad file",
          res3["ok"] is False and "skrald.xlsx" in res3["error"])

    eft = os.path.join(tmpdir, "EFTERSKOLER.xlsx")
    with open(eft, "wb") as f:
        f.write(efterskole_bytes())
    res4 = json.loads(browser.upload_efterskoler(json.dumps(res["plan"]), eft))
    check("bridge upload_efterskoler loads the list", res4["ok"] and len(res4["plan"]["efterskoler"]["days"]) == 2, res4)
    res5 = json.loads(browser.call(json.dumps(res4["plan"]), "set_efterskole_day",
                                   json.dumps({"day": "Hammel - lørdag 6. marts 2027"})))
    check("bridge set_efterskole_day works", res5["ok"] and res5["payload"]["efterskoler"]["day"], res5.get("error"))
    res6 = json.loads(browser.upload_efterskoler(json.dumps(res["plan"]), bad))
    check("bridge upload_efterskoler refuses a bad file", res6["ok"] is False and res6["error"])

    out = os.path.join(tmpdir, "ud.xlsx")
    exp = json.loads(browser.export_to(json.dumps(res["plan"]), out))
    check("bridge export_to writes an xlsx with the default name",
          exp == {"ok": True, "filename": "opvisning_med_opvarmning.xlsx"} and open(out, "rb").read(2) == b"PK", exp)
    exp = json.loads(browser.export_to(json.dumps(res["plan"]), out, "Lørdag: Arena"))
    check("bridge export_to returns the cleaned user name", exp["filename"] == "Lørdag Arena.xlsx", exp)

    junk_calls = [("apply_solution", {"changes": "vrøvl"}), ("patch_row", {"row_id": {}, "field": [], "value": 1}),
                  ("create_warmup_hall", {"name": ["liste"]}), ("move_rows", {"row_ids": 1.5, "hal": "x"}),
                  ("patch_row", {"ukendt_argument": 1})]
    answers = [json.loads(browser.call(plan_json, n, json.dumps(a))) for n, a in junk_calls]
    check("the bridge answers junk with a Danish error instead of crashing",
          all(r["ok"] is False and r["status"] in (400, 404, 500) and r["error"] for r in answers), answers)
    sol = json.loads(browser.solve(plan_json))
    check("bridge solve returns ok + solution", sol["ok"] and set(sol["solution"]) >= {"changes", "moves", "placed"}, sol)
    check("bridge solve on a broken plan gives an error, not a crash", json.loads(browser.solve("{ødelagt"))["ok"] is False)
    res = json.loads(browser.import_plan("ikke json"))
    check("bridge import_plan rejects bad file", res == {"ok": False, "error": "Filen er ikke en gyldig plan.", "status": 400})
    res = json.loads(browser.import_plan(plan_json))
    check("bridge import_plan accepts a saved plan", res["ok"] and res["plan"]["warmup_halls"] == ["Varm 1"])

    return summary()


if __name__ == "__main__":
    sys.exit(0 if run() else 1)
