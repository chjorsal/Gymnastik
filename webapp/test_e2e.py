"""
Browsertest med Playwright og Microsoft Edge.

  python test_e2e.py server    tester python app.py (egen server, midlertidig state)
  python test_e2e.py browser   tester den byggede browserudgave (Task 6)

Kræver: pip install playwright   (bruger den installerede Edge; ingen download)
"""
import json
import os
import subprocess
import sys
import tempfile
from io import BytesIO
from pathlib import Path

import pandas as pd
from playwright.sync_api import sync_playwright

import testkit
from testkit import check, excel_bytes, free_port, start_server, summary, wait_for

HERE = Path(__file__).parent
testkit.VERBOSE = True


def common_flow(page, url, xlsx, dialogs, errors):
    """Hele forløbet fra tom plan til eksport — ens for begge udgaver."""
    page.goto(url)
    page.wait_for_selector("#onboarding:not(.hidden)", timeout=120_000)
    check("tom plan viser Velkommen uden menu", page.inner_text("#page-title") == "Velkommen! Lad os lave en opvisningsplan"
          and page.is_hidden("#topnav"))
    check("Hent Excel-plan er skjult uden hold", page.is_hidden("#btn-export"))

    for i, name in enumerate(["Varm 1", "Varm 2"], start=1):
        page.fill("#onb-warmup-form input", name)
        page.press("#onb-warmup-form input", "Enter")
        page.wait_for_function(f"document.querySelectorAll('#onb-warmup-list li').length === {i}")
    check("første opvarmningshal er prioritetshal fra start",
          page.evaluate("() => STATE.priorityHall") == "Varm 1"
          and "Efterskolernes hal" in page.locator("#onb-warmup-list li").first.inner_text())
    page.locator("#onb-warmup-list li").nth(1).locator(".star").click()
    page.wait_for_function("() => STATE.priorityHall === 'Varm 2'")
    # siden tegnes lige efter STATE er ændret — vent på teksten, ikke kun på STATE
    page.wait_for_function("() => (document.querySelectorAll('#onb-warmup-list li')[1] || {}).innerText?.includes('Efterskolernes hal')",
                           timeout=5000)
    check("stjernen gør en anden hal til prioritetshal", "Efterskolernes hal" in page.locator("#onb-warmup-list li").nth(1).inner_text())
    page.locator("#onb-warmup-list li").first.locator(".star").click()
    page.wait_for_function("() => STATE.priorityHall === 'Varm 1'")
    first = page.locator("#onb-show-list li").first
    check("ny plan starter med opvisningshallen Hal 1, og trin 2 er det næste",
          page.locator("#onb-show-list li").count() == 1 and first.locator(".hall-name-input").input_value() == "Hal 1"
          and "current" in page.get_attribute("#step-show", "class"))
    old_time = first.locator(".hall-time-input").element_handle()
    first.locator(".hall-name-input").fill("Sal A")
    first.locator(".hall-name-input").press("Tab")
    page.wait_for_function("() => STATE.showHalls[0].name === 'Sal A'")
    # vent til listen er tegnet forfra (det gamle felt er væk)
    page.wait_for_function("(old) => !old.isConnected", arg=old_time)
    check("Tab efter omdøbning flytter fokus til starttiden",
          page.evaluate("() => document.activeElement.classList.contains('hall-time-input')"))
    page.keyboard.press("Control+A")
    page.keyboard.type("9.15")
    page.keyboard.press("Tab")
    page.wait_for_function("() => STATE.showHalls[0].startTime === '09:15'")
    page.fill("#onb-show-form input >> nth=0", "Sal B")
    page.fill("#onb-show-form input >> nth=1", "10:00")
    page.click("#onb-show-form button")
    page.wait_for_function("document.querySelectorAll('#onb-show-list li').length === 2")
    values = [page.locator("#onb-show-list .hall-name-input").nth(i).input_value() for i in range(2)]
    times = [page.locator("#onb-show-list .hall-time-input").nth(i).input_value() for i in range(2)]
    check("navn og starttid rettes direkte i listen", (values, times) == (["Sal A", "Sal B"], ["09:15", "10:00"]),
          (values, times))
    check("hver opvisningshal har sit eget felt til Excel-filen", page.locator("#onb-show-list .hall-drop").count() == 2)

    n = len(dialogs)
    second = page.locator("#onb-show-list .hall-name-input").nth(1)
    second.fill("Sal A")
    second.press("Tab")
    page.wait_for_timeout(400)
    check("to haller kan ikke hedde det samme",
          len(dialogs) > n and "findes allerede" in dialogs[-1]
          and page.evaluate("() => STATE.showHalls.map(h => h.name)") == ["Sal A", "Sal B"]
          and page.locator("#onb-show-list .hall-name-input").nth(1).input_value() == "Sal B", dialogs[-1:])
    second = page.locator("#onb-show-list .hall-name-input").nth(1)
    second.fill("   ")
    second.press("Tab")
    page.wait_for_timeout(200)
    check("et tomt navn fortrydes", page.locator("#onb-show-list .hall-name-input").nth(1).input_value() == "Sal B"
          and page.evaluate("() => STATE.showHalls[1].name") == "Sal B")

    page.set_input_files("#file-input", str(xlsx))
    page.wait_for_selector("#overview-data:not(.hidden)")
    check("Excel lægges i den første hal",
          page.locator(".hall-row-name").all_inner_texts() == ["Sal A", "Sal B"])
    check("tidslinjen har blokke", page.locator(".tl-block").count() >= 6)

    page.locator(".hall-row").first.click()
    team_row = page.locator("#table-body tr:not(.row-special)").first
    team_row.locator("select").select_option("Sal B")
    page.wait_for_timeout(500)
    moved = page.evaluate("() => STATE.rows.find(r => r.hold === 'Hold 1')")
    check("flyttet hold får ny tid og opvarmning",
          moved["opvisningHal"] == "Sal B" and moved["opvisningTid"] == "10:00" and moved["status"] == "OK", moved)

    page.fill("#hal-start-time", "abc")
    page.locator("#hal-start-time").blur()
    page.wait_for_timeout(500)
    check("ugyldig starttid giver dansk besked", any("gyldigt klokkeslæt" in d for d in dialogs), dialogs)

    with page.expect_file_chooser() as fc:
        page.click("#btn-upload")
    garbage = Path(xlsx).with_name("skrald.xlsx")
    garbage.write_bytes(b"ikke excel")
    count_before = page.evaluate("() => STATE.rows.length")
    fc.value.set_files(str(garbage))
    page.wait_for_timeout(1000)
    check("ugyldig Excel giver besked og ændrer intet",
          any("skrald.xlsx" in d for d in dialogs) and page.evaluate("() => STATE.rows.length") == count_before)

    # tilføj et hold i hånden (tilmelding på bagkant)
    page.click(".rail-link[data-view=program]")
    add_from_menu(page, "#btn-add-team")
    page.wait_for_function("() => STATE.rows.some(r => r.hold === 'Sent hold')")
    sent = page.evaluate("() => STATE.rows.find(r => r.hold === 'Sent hold')")
    # (om der er plads til opvarmningen afhænger af hallerne; det testes i test_actions)
    check("Hold-knappen tilføjer et 15/15-hold, der skal varme op",
          sent["varighed"] == 15 and sent["opvarmningMinOverride"] == 15 and sent["needsWarmup"], sent)
    check("navnet på et tilføjet hold kan rettes", page.locator("#table-body input.team-name").count() == 1)

    import datetime
    today = datetime.date.today().strftime("%d-%m-%Y")
    page.click("#btn-export")
    page.wait_for_selector("#export-dialog.show")
    page.wait_for_function("() => document.activeElement.id === 'export-name'")
    check("Hent Excel-plan åbner en boks med et forslag til filnavn",
          page.input_value("#export-name") == f"Opvarmningsplan Sal A og Sal B {today}", page.input_value("#export-name"))
    page.click("#export-dialog >> text=Annullér")
    page.wait_for_selector("#export-dialog", state="hidden")
    check("Annullér lukker boksen uden at hente noget", True)

    page.click("#btn-export")
    page.wait_for_selector("#export-dialog.show")
    page.fill("#export-name", "Lørdag: Arena/Hal2.xlsx")
    with page.expect_download() as dl:
        page.press("#export-name", "Enter")
    check("filen hentes med brugerens navn, gjort sikkert",
          dl.value.suggested_filename == "Lørdag Arena Hal2.xlsx", dl.value.suggested_filename)
    page.wait_for_selector("#export-dialog", state="hidden")
    page.click("#btn-export")
    page.wait_for_selector("#export-dialog.show")
    check("det sidst brugte navn huskes", page.input_value("#export-name") == "Lørdag: Arena/Hal2",
          page.input_value("#export-name"))
    page.fill("#export-name", "   ")
    with page.expect_download() as dl:
        page.click("#export-dialog button[type=submit]")
    check("et tomt navn giver forslaget som filnavn",
          dl.value.suggested_filename == f"Opvarmningsplan Sal A og Sal B {today}.xlsx", dl.value.suggested_filename)
    page.wait_for_selector("#export-dialog", state="hidden")
    data = Path(dl.value.path()).read_bytes()
    sheets = list(pd.read_excel(BytesIO(data), sheet_name=None))
    check("eksport har ét ark pr. opvisningshal først", sheets[:2] == ["Opvisning Sal A", "Opvisning Sal B"], sheets)
    exported = pd.read_excel(BytesIO(data), sheet_name=None)
    check("tilføjet hold er med i Excel", "Sent hold" in set(exported["Opvisning Sal A"]["Hold"]))

    count = page.evaluate("() => STATE.rows.length")
    page.locator("#table-body tr", has=page.locator("input.team-name")).locator(".row-delete").click()
    page.wait_for_function(f"() => STATE.rows.length === {count - 1}")
    check("hold kan slettes igen", page.evaluate("() => !STATE.rows.some(r => r.hold === 'Sent hold')"))


def browser_only(browser, context, page, url, dialogs):
    """Det der kun gælder browserudgaven: lagring, faner og fejl ved indlæsning."""
    rows = page.evaluate("() => STATE.rows.length")
    stored = page.evaluate("() => JSON.parse(localStorage.getItem('opvarmning_plan_v1')).raw_rows.length")
    check("planen gemmes i localStorage", stored == rows, (stored, rows))

    page.reload()
    page.wait_for_selector("#overview-data:not(.hidden)", timeout=120_000)
    check("planen er der efter genindlæsning", page.evaluate("() => STATE.rows.length") == rows)

    other = context.new_page()
    other.goto(url)
    other.wait_for_selector("#overview-data:not(.hidden)", timeout=120_000)
    page.click(".rail-link[data-view=program]")
    add_from_menu(page, ".add-special[data-type=pause]")
    other.wait_for_function(f"() => STATE.rows.length === {rows + 1}", timeout=10_000)
    check("ændring i én fane vises i den anden", other.evaluate("() => STATE.rows.length") == rows + 1)
    other.close()
    page.wait_for_function(f"() => STATE.rows.length === {rows + 1}")  # egen gemning færdig

    page.evaluate("() => localStorage.setItem('opvarmning_plan_v1', '{ødelagt')")
    page.reload()
    page.wait_for_selector("#onboarding:not(.hidden)", timeout=120_000)
    broken = page.evaluate("() => Object.keys(localStorage).filter(k => k.startsWith('opvarmning_plan_broken_'))")
    check("ulæselig plan giver tom plan og gemmes til side", len(broken) == 1, broken)

    blocked = browser.new_context()
    blocked.add_init_script("Storage.prototype.setItem = function () { throw new Error('QuotaExceededError'); };")
    bpage = blocked.new_page()
    bdialogs = []
    bpage.on("dialog", lambda d: (bdialogs.append(d.message), d.accept()))
    bpage.goto(url)
    bpage.wait_for_selector("#onboarding:not(.hidden)", timeout=120_000)
    bpage.fill("#onb-warmup-form input", "Varm 1")
    bpage.press("#onb-warmup-form input", "Enter")
    bpage.wait_for_function("() => document.querySelectorAll('#onb-warmup-list li').length === 1")
    bpage.fill("#onb-warmup-form input", "Varm 2")
    bpage.press("#onb-warmup-form input", "Enter")
    bpage.wait_for_function("() => document.querySelectorAll('#onb-warmup-list li').length === 2")
    check("uden localStorage virker appen og siger det én gang",
          len([d for d in bdialogs if "Hent planen" in d]) == 1, bdialogs)
    blocked.close()

    offline = browser.new_context()
    offline.route("**/pyodide.asm.wasm", lambda r: r.abort())
    opage = offline.new_page()
    opage.goto(url)
    opage.wait_for_selector("#boot-text:has-text('Kunne ikke indlæse planlæggeren')", timeout=60_000)
    check("Pyodide der ikke kan hentes giver dansk fejl", True)
    offline.close()

    # ---------- data-sektionen ----------
    page.goto(url)
    page.wait_for_selector("#boot.hidden", state="attached", timeout=120_000)
    page.click("#btn-halls")
    page.wait_for_selector("#halls-panel.show")
    data_text = page.inner_text("#data-section")
    check("Om data-teksten vises",
          "Planen gemmes kun i denne browser. Den sendes ikke til nogen." in data_text
          and "Skriv ikke personnavne i Excel-filen." in data_text, data_text)
    page.fill("#warmup-hall-form input", "Varm X")
    page.press("#warmup-hall-form input", "Enter")
    page.wait_for_function("() => STATE.warmupHalls.includes('Varm X')")

    with page.expect_download() as dl:
        page.evaluate("() => Api.exportPlan('Gemt plan')")
    check("Hent planen giver én Excel-fil", dl.value.suggested_filename == "Gemt plan.xlsx", dl.value.suggested_filename)
    saved = Path(tempfile.mkdtemp()) / "Gemt plan.xlsx"
    dl.value.save_as(saved)
    old_json = saved.with_name("gammel.json")
    old_json.write_text(page.evaluate("() => localStorage.getItem('opvarmning_plan_v1')"), encoding="utf-8")

    bad = saved.with_name("forkert.json")
    bad.write_text('{"raw_rows": "nej"}', encoding="utf-8")
    before = page.evaluate("() => JSON.stringify(STATE.warmupHalls)")
    page.set_input_files("#open-file-input", str(bad))
    page.wait_for_timeout(500)
    check("Åbn plan med en ugyldig gammel .json giver besked og ændrer intet",
          any("ikke en gyldig plan" in d for d in dialogs) and page.evaluate("() => JSON.stringify(STATE.warmupHalls)") == before)

    page.click("#btn-clear-data")   # bekræftelsen accepteres af dialog-handleren
    page.wait_for_selector("#onboarding:not(.hidden)", timeout=120_000)
    left = page.evaluate("() => Object.keys(localStorage).filter(k => k.startsWith('opvarmning_'))")
    check("Slet alle data fjerner alt og viser 'Kom i gang' med Hal 1",
          left == [] and page.evaluate("() => STATE.warmupHalls.length") == 0
          and page.evaluate("() => STATE.showHalls.map(h => h.name)") == ["Hal 1"], left)

    page.click("#btn-open-welcome")
    page.wait_for_selector("#open-dialog.show")
    page.set_input_files("#open-file-input", str(saved))
    page.wait_for_function("() => STATE.warmupHalls.includes('Varm X')", timeout=10_000)
    check("velkomstsiden åbner en gemt plan fra Excel-filen", page.is_visible("#open-notice")
          and "Gemt plan.xlsx" in page.inner_text("#open-notice"), page.inner_text("#open-notice"))

    page.evaluate("() => Api.clearAllData()")
    page.reload()
    page.wait_for_selector("#onboarding:not(.hidden)", timeout=120_000)
    page.set_input_files("#open-file-input", str(old_json))
    page.wait_for_function("() => STATE.warmupHalls.includes('Varm X')", timeout=10_000)
    check("en gammel .json-plan kan stadig åbnes", True)


def saved_plan_tests(page, tmp, dialogs):
    """Hent planen giver én Excel-fil, som Åbn plan åbner igen (begge udgaver)."""
    page.click("#brand-home")
    rows = page.evaluate("() => STATE.rows.length")
    page.click("#btn-export")
    page.wait_for_selector("#export-dialog.show")
    check("Hent-dialogen forklarer, at filen også er den gemte plan",
          "Åbn plan" in page.inner_text("#export-dialog") and page.is_visible("#export-dialog details.dialog-more"))
    page.fill("#export-name", "Gemt i test")
    with page.expect_download() as dl:
        page.press("#export-name", "Enter")
    saved = Path(tmp) / "gemt-i-test.xlsx"
    dl.value.save_as(saved)
    api(page, "POST", "/api/rows/special", {"hal": page.evaluate("() => STATE.showHalls[0].name"), "type": "pause"})
    refresh(page)
    page.wait_for_function(f"() => STATE.rows.length === {rows + 1}")

    n = len(dialogs)
    page.click("#btn-open")
    page.wait_for_selector("#open-dialog.show")
    check("Åbn plan-dialogen forklarer, hvordan det virker",
          "skjult kopi" in page.inner_text("#open-dialog") and page.locator("#open-dialog details").count() >= 3)
    page.set_input_files("#open-file-input", str(saved))
    page.wait_for_function(f"() => STATE.rows.length === {rows}", timeout=10_000)
    check("Åbn plan spørger, før den nuværende plan erstattes",
          any("erstatte" in d for d in dialogs[n:]), dialogs[n:])
    notice = page.inner_text("#open-notice")
    check("en besked siger, at planen er åbnet, og at Fortryd kan hente den gamle",
          page.is_visible("#open-notice") and "gemt-i-test.xlsx" in notice
          and "Fortryd" in notice, notice)
    check("efter åbning vises overblikket", page.inner_text("#page-title").startswith("Planen er"))
    page.click("#btn-undo")
    page.wait_for_function(f"() => STATE.rows.length === {rows + 1}")
    check("Fortryd efter Åbn plan giver den gamle plan tilbage", True)

    import openpyxl
    wb = openpyxl.load_workbook(saved)
    wb[wb.sheetnames[0]]["A2"] = "Rettet i Excel"
    edited = Path(tmp) / "rettet.xlsx"
    wb.save(edited)
    page.click("#btn-open")
    page.wait_for_selector("#open-dialog.show")
    page.set_input_files("#open-file-input", str(edited))
    page.wait_for_function(f"() => STATE.rows.length === {rows}", timeout=10_000)
    page.wait_for_selector("#open-notice.warn")
    check("en fil rettet i Excel giver en gul advarsel",
          "rettet i Excel" in page.inner_text("#open-notice"), page.inner_text("#open-notice"))
    page.click("#open-notice .open-notice-close")
    check("beskeden kan lukkes", page.is_hidden("#open-notice"))

    teams = Path(tmp) / "holdliste.xlsx"
    teams.write_bytes(excel_bytes(["Ikke en plan"]))
    n = len(dialogs)
    page.click("#btn-open")
    page.wait_for_selector("#open-dialog.show")
    page.set_input_files("#open-file-input", str(teams))
    page.wait_for_timeout(800)
    check("Åbn plan med en holdliste siger, at Indlæs Excel-fil skal bruges, og ændrer intet",
          any("Indlæs Excel-fil" in d for d in dialogs[n:])
          and page.evaluate("() => STATE.rows.every(r => r.hold !== 'Ikke en plan')"), dialogs[n:])

    page.click("#btn-help")
    page.wait_for_selector("#help-panel.show")
    check("hjælpen forklarer, hvordan man åbner en plan igen",
          "Hvordan åbner jeg en plan igen?" in page.inner_text("#help-panel"))
    page.click("#help-panel .btn-close")
    page.wait_for_selector("#help-panel.show", state="detached")


def refresh(page):
    page.evaluate("async () => { STATE = await apiGet('/api/state'); render(); }")


def api(page, method, url, body=None):
    page.evaluate("([m, u, b]) => Api.request(m, u, b)", [method, url, body])


def new_features(page, tmp, dialogs):
    """Punkt 3-7: logo, piletaster, opvarmning i Program, forslag og træk-og-slip."""
    # 7: logoet går til Oversigt
    page.click(".rail-link[data-view=program]")
    page.click("#brand-home")
    check("logoet går til Overblik", page.inner_text("#page-title").startswith("Planen er"))

    # 5: Program viser, hvor og hvornår holdet varmer op
    page.click(".rail-link[data-view=program]")
    cells = page.locator("#table-body tr:not(.row-special) td.warmup-col").all_inner_texts()
    import re as _re
    check("Program viser opvarmningshal og tid for hvert hold",
          cells and all(_re.match(r"^.+ \d\d:\d\d–\d\d:\d\d$", c) or c == "Mangler plads" for c in cells), cells)
    add_from_menu(page, ".add-special[data-type=pause]")
    page.wait_for_selector("#table-body tr.row-special")
    special = page.locator("#table-body tr.row-special td.warmup-col").first.inner_text()
    check("specialpunkter viser — i stedet for opvarmning", special == "—", special)

    # 4: opvarmningsfeltet viser tiden, og pil op tæller fra den
    warm = page.locator("#table-body tr:not(.row-special) td.narrow-col input[type=number]").nth(1)
    check("opvarmningsfeltet viser 15 og er ikke tomt", warm.input_value() == "15", warm.input_value())
    team_id = page.locator("#table-body tr:not(.row-special)").nth(1).get_attribute("data-id")
    sel = f"#table-body tr[data-id='{team_id}'] td.narrow-col input[type=number] >> nth=1"
    page.locator(sel).focus()
    page.keyboard.press("ArrowUp")
    page.keyboard.press("ArrowUp")
    check("pil op tæller fra 15 (giver 17, ikke 2)", page.locator(sel).input_value() == "17", page.locator(sel).input_value())
    page.keyboard.press("Tab")
    page.wait_for_function(f"() => STATE.rows.find(r => r.id === '{team_id}').opvarmningMinOverride === 17")
    check("værdien gemmes, når feltet forlades", True)
    page.locator(sel).focus()
    for _ in range(2):
        page.keyboard.press("ArrowDown")
    page.keyboard.press("Tab")
    page.wait_for_function(f"() => STATE.rows.find(r => r.id === '{team_id}').opvarmningMinOverride === 15")
    check("pil ned tæller ned igen", True)

    # 6 + 3: scenarie med én opvarmningshal og et hold hvert 12. minut
    api(page, "POST", "/api/reset")
    api(page, "DELETE", "/api/halls/warmup", {"name": "Varm 2"})
    api(page, "POST", "/api/halls/show/starttime", {"name": "Sal A", "startTime": "09:00"})
    refresh(page)
    path = Path(tmp) / "tolv.xlsx"
    path.write_bytes(excel_bytes([(c, 12) for c in "ABCDEF"]))
    page.set_input_files("#file-input", str(path))
    page.wait_for_function("() => STATE.rows.length === 6")
    page.click(".rail-link[data-view=oversigt]")
    unplaced = page.evaluate("() => STATE.rows.filter(r => r.status !== 'OK').map(r => r.hold)")
    check("scenarie: B, D og F mangler plads", unplaced == ["B", "D", "F"], unplaced)

    check("den røde linje har én knap: Find løsning",
          "Find løsning" in page.inner_text("#problem-banner .banner-action")
          and page.locator("text=Brug forslag").count() == 0 and page.locator("text=Løs det").count() == 0)
    f_id = page.evaluate("() => STATE.rows.find(r => r.hold === 'F').id")
    api(page, "PATCH", f"/api/rows/{f_id}", {"field": "opvarmningMin", "value": 12})
    refresh(page)
    f = page.evaluate("() => STATE.rows.find(r => r.hold === 'F')")
    check("F får plads med 12 min opvarmning", (f["status"], f["opvarmningStart"]) == ("OK", "09:43"), f)

    # 3: træk D ind i et hul på tidslinjen
    tl = page.evaluate("() => { const d = document.getElementById('timeline').dataset;"
                       " return {from: +d.from, span: +d.span, w: +d.trackW}; }")
    x_at = lambda hhmm: (int(hhmm[:2]) * 60 + int(hhmm[3:]) - tl["from"]) / tl["span"] * tl["w"] + 2
    red = page.locator(".tl-lane-problem .tl-block").nth(1)   # D (B er nr. 0)
    lane = page.locator(".tl-lane", has=page.locator(".tl-lane-name", has_text="Varm 1")).locator(".tl-track")
    before = len(dialogs)
    red.drag_to(lane, source_position={"x": 2, "y": 5}, target_position={"x": x_at("08:30"), "y": 20})
    page.wait_for_timeout(800)
    d = page.evaluate("() => STATE.rows.find(r => r.hold === 'D')")
    check("træk til en optaget tid afvises med besked, D uændret",
          len(dialogs) > before and "ikke plads" in dialogs[-1] and d["status"] != "OK", dialogs[-1:])
    red = page.locator(".tl-lane-problem .tl-block").nth(1)
    red.drag_to(lane, source_position={"x": 2, "y": 5}, target_position={"x": x_at("08:05"), "y": 20})
    page.wait_for_timeout(800)
    check("træk til mere end 45 min før opvisningen afvises med besked",
          "45 min" in dialogs[-1] and page.evaluate("() => STATE.rows.find(r => r.hold === 'D').status") != "OK", dialogs[-1:])

    # Varm 1 er fuld. En ekstra hal Varm 2, og alle hold låses til Varm 1, så
    # B og D stadig står uden plads — så kan de trækkes over i Varm 2.
    api(page, "POST", "/api/halls/warmup", {"name": "Varm 2"})
    for team in "ABCDEF":
        tid = page.evaluate(f"() => STATE.rows.find(r => r.hold === '{team}').id")
        api(page, "PATCH", f"/api/rows/{tid}", {"field": "opvarmningHal", "value": "Varm 1"})
    refresh(page)
    tl = page.evaluate("() => { const d = document.getElementById('timeline').dataset;"
                       " return {from: +d.from, span: +d.span, w: +d.trackW}; }")
    lane2 = page.locator(".tl-lane", has=page.locator(".tl-lane-name", has_text="Varm 2")).locator(".tl-track")
    page.locator(".tl-lane-problem .tl-block").nth(1).drag_to(lane2, source_position={"x": 2, "y": 5}, target_position={"x": x_at("09:10"), "y": 20})
    page.wait_for_function("() => STATE.rows.find(r => r.hold === 'D').status === 'OK'")
    d = page.evaluate("() => STATE.rows.find(r => r.hold === 'D')")
    check("træk D til en ledig tid giver opvarmning der (Varm 2 09:10)",
          (d["opvarmningHalBeregnet"], d["opvarmningStart"]) == ("Varm 2", "09:10"), d)
    tl = page.evaluate("() => { const d = document.getElementById('timeline').dataset;"
                       " return {from: +d.from, span: +d.span, w: +d.trackW}; }")
    page.locator(".tl-lane-problem .tl-block").first.drag_to(lane2, source_position={"x": 2, "y": 5}, target_position={"x": x_at("08:50"), "y": 20})
    page.wait_for_function("() => STATE.rows.find(r => r.hold === 'B').status === 'OK'")
    check("ingen hold uden plads -> ingen rød linje og ingen rød række",
          page.is_hidden("#problem-banner") and page.locator(".tl-lane-problem").count() == 0)

    # Griber man midt i en blok, er det blokkens forkant, der lander på tiden.
    tl = page.evaluate("() => { const d = document.getElementById('timeline').dataset;"
                       " return {from: +d.from, span: +d.span, w: +d.trackW}; }")
    block = page.locator(".tl-lane", has=page.locator(".tl-lane-name", has_text="Varm 2")).locator(
        ".tl-block[aria-label^='D, ']")
    box = block.bounding_box()
    block.drag_to(lane2, source_position={"x": box["width"] / 2, "y": 5},
                  target_position={"x": x_at("09:05") + box["width"] / 2, "y": 20})
    page.wait_for_timeout(800)
    d = page.evaluate("() => STATE.rows.find(r => r.hold === 'D')")
    check("blok grebet i midten: forkanten lander ved 09:05",
          d["status"] == "OK" and abs(d["opvarmningStartMin"] - (9 * 60 + 5)) <= 2, d["opvarmningStart"])


def add_from_menu(page, item):
    """Åbner "+ Tilføj"-menuen under Program og vælger et punkt i den."""
    page.click("#btn-add-menu")
    page.click(item)


def solve_hall_tests(page, tmp):
    """Find løsning flytter frie hold til en anden hal og giver tip om låste hold."""
    api(page, "POST", "/api/reset")
    for hal in ("Varm 1", "Varm 2"):
        api(page, "POST", "/api/halls/warmup", {"name": hal})
    for sal, start in (("Sal A", "10:00"), ("Sal B", "10:10"), ("Sal C", "10:15")):
        api(page, "POST", "/api/halls/show", {"name": sal})
        api(page, "POST", "/api/halls/show/starttime", {"name": sal, "startTime": start})
    refresh(page)
    for sal, team in (("Sal A", "A"), ("Sal B", "L"), ("Sal C", "P")):
        path = Path(tmp) / f"{team}.xlsx"
        path.write_bytes(excel_bytes([team]))
        page.evaluate("(h) => { uploadTarget = h; fileHandler = null; }", sal)
        page.set_input_files("#file-input", str(path))
        page.wait_for_function(f"() => STATE.rows.some(r => r.hold === '{team}')")
    rid = lambda team: page.evaluate(f"() => STATE.rows.find(r => r.hold === '{team}').id")
    # P får fast tid først (mens der er plads), og bliver så længere
    api(page, "POST", f"/api/rows/{rid('P')}/place", {"hal": "Varm 2", "start": "09:30"})
    for team, minutes in (("A", 15), ("L", 30), ("P", 40)):
        api(page, "PATCH", f"/api/rows/{rid(team)}", {"field": "opvarmningMin", "value": minutes})
    refresh(page)
    page.click(".rail-link[data-view=oversigt]")
    page.click("#problem-banner")
    page.wait_for_selector("#solve-result .solve-actions", timeout=120_000)
    text = page.inner_text("#solve-result")
    check("Find løsning foreslår en anden hal i stedet for kortere opvarmning",
          "L (går på 10:10 i Sal B): varmer op i Varm 1" in text and "→" not in text, text)
    page.click("#solve-result >> text=Brug løsningen")
    page.wait_for_function("() => STATE.rows.every(r => r.status === 'OK')")
    check("Brug løsningen lægger holdet i den foreslåede hal",
          page.evaluate("() => STATE.rows.find(r => r.hold === 'L').opvarmningHalOverride") == "Varm 1")

    # Låst hold uden plads: tip og knap, men ingen automatisk flytning
    api(page, "PATCH", f"/api/rows/{rid('L')}", {"field": "opvarmningHal", "value": "Varm 2"})
    refresh(page)
    page.click("#problem-banner")
    page.wait_for_selector("#solve-result .solve-actions", timeout=120_000)
    text = page.inner_text("#solve-result")
    check("et låst hold flyttes ikke, men der står hvor der er plads",
          "L er låst til Varm 2. Der er plads i Varm 1" in text and "Brug løsningen" not in text, text)
    page.click("#solve-result >> text=Flyt til Varm 1")
    page.wait_for_function("() => STATE.rows.find(r => r.hold === 'L').status === 'OK'")
    check("knappen i tippet flytter holdet", page.evaluate(
        "() => STATE.rows.find(r => r.hold === 'L').opvarmningHalOverride") == "Varm 1")
    # ryd op: de næste tests opretter selv Sal B og Sal C uden fast starttid
    for sal in ("Sal B", "Sal C"):
        api(page, "DELETE", "/api/halls/show", {"name": sal})
    api(page, "DELETE", "/api/halls/warmup", {"name": "Varm 2"})
    refresh(page)


def program_move_tests(page, tmp):
    """For tæt i programmet: Find løsning foreslår et nyt tidspunkt."""
    api(page, "POST", "/api/reset")
    for hal in ("Varm 1", "Varm 2"):
        api(page, "POST", "/api/halls/warmup", {"name": hal})
    for sal, start in (("Sal A", "14:00"), ("Sal B", "13:30")):
        api(page, "POST", "/api/halls/show", {"name": sal})
        api(page, "POST", "/api/halls/show/starttime", {"name": sal, "startTime": start})
    refresh(page)
    for sal, teams, name in (("Sal A", ["A Efterskole"], "a"), ("Sal B", [("X1", 20), ("X2", 20), ("B Efterskole", 20), ("X3", 20), ("X4", 20)], "b")):
        path = Path(tmp) / f"pm_{name}.xlsx"
        path.write_bytes(excel_bytes(teams))
        page.evaluate("(h) => { uploadTarget = h; fileHandler = null; }", sal)
        page.set_input_files("#file-input", str(path))
        page.wait_for_function(f"() => STATE.rows.some(r => r.opvisningHal === '{sal}')")
    for r in page.evaluate("() => STATE.rows.map(r => [r.id, r.hold])"):
        api(page, "PATCH", f"/api/rows/{r[0]}", {"field": "opvarmningHal", "value": "Varm 1" if "Efterskole" in r[1] else "Varm 2"})
    refresh(page)
    page.click(".rail-link[data-view=oversigt]")
    page.click("#problem-banner")
    page.wait_for_selector("#solve-result .solve-actions", timeout=120_000)
    text = page.inner_text("#solve-result")
    check("Find løsning siger, at holdene ligger for tæt, og foreslår et nyt tidspunkt",
          "B Efterskole går på for tæt på A Efterskole til, at begge kan varme op i Varm 1" in text
          and "fra 14:10 til 14:30 (efter X3)" in text, text)
    page.click("#solve-result >> text=Flyt i programmet")
    page.wait_for_function("() => STATE.rows.find(r => r.hold === 'B Efterskole').status === 'OK'")
    b = page.evaluate("() => STATE.rows.find(r => r.hold === 'B Efterskole')")
    check("Flyt i programmet flytter holdet og giver det plads", (b["opvisningTid"], b["status"]) == ("14:30", "OK"), b)
    for sal in ("Sal B",):
        api(page, "DELETE", "/api/halls/show", {"name": sal})
    api(page, "DELETE", "/api/halls/warmup", {"name": "Varm 2"})
    api(page, "POST", "/api/halls/show/starttime", {"name": "Sal A", "startTime": "09:00"})
    refresh(page)


def earlier_tests(page, tmp, dialogs):
    """Find løsning rykker et andet holds opvarmning tidligere (Brejninggaard)."""
    api(page, "POST", "/api/reset")
    for sal, start in (("Sal A", "11:06"), ("Sal B", "11:30")):
        api(page, "POST", "/api/halls/show", {"name": sal})
        api(page, "POST", "/api/halls/show/starttime", {"name": sal, "startTime": start})
    refresh(page)
    for sal, team in (("Sal A", "Brejninggaard Efterskole"), ("Sal B", "Vesterbølle Efterskole")):
        path = Path(tmp) / f"tidl_{sal[-1]}.xlsx"
        path.write_bytes(excel_bytes([team]))
        page.evaluate("(h) => { uploadTarget = h; fileHandler = null; }", sal)
        page.set_input_files("#file-input", str(path))
        page.wait_for_function(f"() => STATE.rows.some(r => r.opvisningHal === '{sal}')")
    bid = page.evaluate("() => STATE.rows.find(r => r.hold.startsWith('Brejning')).id")
    api(page, "PATCH", f"/api/rows/{bid}", {"field": "opvarmningMin", "value": 25})
    refresh(page)
    page.click(".rail-link[data-view=oversigt]")
    page.click("#problem-banner")
    page.wait_for_selector("#solve-result .solve-actions", timeout=120_000)
    text = page.inner_text("#solve-result")
    check("Find løsning foreslår at rykke et andet holds opvarmning tidligere",
          "Brejninggaard Efterskole (går på 11:06 i Sal A): varmer op 10:30–10:55 i stedet for 10:36–11:01" in text, text)
    page.click("#solve-result >> text=Brug løsningen")
    page.wait_for_function("() => STATE.rows.every(r => r.status === 'OK')")
    check("Brug løsningen giver begge efterskoler plads", True)

    # selv rette starttiden på Opvarmning-siden
    page.click(".rail-link[data-view=opvarmning]")
    field = page.locator(f"input[data-focus-key='warmup-start:{bid}']")
    field.fill("10:28")
    field.press("Enter")
    page.wait_for_function(f"() => STATE.rows.find(r => r.id === '{bid}').opvarmningStart === '10:28'")
    check("starttiden kan rettes direkte i feltet", page.evaluate(
        f"() => STATE.rows.find(r => r.id === '{bid}').opvarmningSlut") == "10:53")
    page.locator(f"input[data-focus-key='warmup-start:{bid}']").press("ArrowUp")
    page.wait_for_function(f"() => STATE.rows.find(r => r.id === '{bid}').opvarmningStart === '10:29'")
    check("pil op flytter starttiden 1 minut", True)
    n = len(dialogs)
    field = page.locator(f"input[data-focus-key='warmup-start:{bid}']")
    field.fill("10:00")
    field.press("Enter")
    page.wait_for_timeout(500)
    check("en starttid mere end 45 min før afvises med besked, intet ændres",
          len(dialogs) > n and "45 min" in dialogs[-1]
          and page.evaluate(f"() => STATE.rows.find(r => r.id === '{bid}').opvarmningStart") == "10:29", dialogs[-1:])
    for sal in ("Sal B",):
        api(page, "DELETE", "/api/halls/show", {"name": sal})
    api(page, "POST", "/api/halls/show/starttime", {"name": "Sal A", "startTime": "09:00"})
    refresh(page)


def comment_tests(page, tmp):
    """💬 ved hold med en kommentar i Excel; klik åbner kommentaren."""
    api(page, "POST", "/api/reset")
    refresh(page)
    df = pd.DataFrame({"Tid": ["09:00", ""], "Varighed": [10, 10], "Holdnavn": ["Med ønske", "Uden"],
                       "Kommentar": ["<b>Gerne</b> inden kl. 14\nGengangere", None]})
    path = Path(tmp) / "kommentar.xlsx"
    df.to_excel(path, index=False)
    page.evaluate("() => { uploadTarget = STATE.showHalls[0].name; fileHandler = null; }")
    page.set_input_files("#file-input", str(path))
    page.wait_for_function("() => STATE.rows.some(r => r.hold === 'Med ønske')")
    page.click(".rail-link[data-view=program]")
    page.locator("#hal-tabs .tab").first.click()
    rows = page.locator("#table-body tr")
    check("kun hold med en kommentar får 💬", page.locator("#table-body .comment-btn").count() == 1)
    page.locator("#table-body .comment-btn").click()
    page.wait_for_selector("#comment-dialog.show")
    check("klik på 💬 viser hele kommentaren som tekst (ingen HTML)",
          page.inner_text("#comment-title") == "Med ønske"
          and page.inner_text("#comment-text") == "<b>Gerne</b> inden kl. 14\nGengangere"
          and page.locator("#comment-text b").count() == 0, page.inner_text("#comment-text"))
    page.keyboard.press("Escape")
    page.wait_for_selector("#comment-dialog", state="hidden")
    check("Esc lukker vinduet", True)


def new_look_tests(page, tmp):
    """Det nye udseende: Fortryd, tidslinjen viser hvor et hold kan flyttes hen, og hjælpen."""
    api(page, "POST", "/api/reset")
    refresh(page)
    if not page.evaluate("() => STATE.warmupHalls.length"):
        api(page, "POST", "/api/halls/warmup", {"name": "Sal 1"})
        refresh(page)
    path = Path(tmp) / "nyt.xlsx"
    path.write_bytes(excel_bytes([("Hold 1", 10), ("Hold 2", 10), ("Hold 3", 10)]))
    page.evaluate("() => { uploadTarget = STATE.showHalls[0].name; fileHandler = null; }")
    page.set_input_files("#file-input", str(path))
    page.wait_for_function("() => STATE.rows.filter(r => r.needsWarmup).length === 3")

    # Tak for i dag fra Tilføj-menuen: ingen opvarmning
    page.click(".rail-link[data-view=program]")
    page.locator("#hal-tabs .tab").first.click()
    page.click("#btn-add-menu")
    page.click(".add-special[data-type=tak_for_i_dag]")
    page.wait_for_function("() => STATE.rows.some(r => r.hold === 'Tak for i dag')")
    tak = page.evaluate("() => STATE.rows.find(r => r.hold === 'Tak for i dag')")
    check("Tak for i dag kommer i programmet uden opvarmning", not tak["needsWarmup"] and not tak["opvarmningStart"], tak)

    # Fortryd med Ctrl+Z (ikke i et felt) og med knappen
    check("Fortryd kan trykkes efter en ændring", page.is_enabled("#btn-undo"))
    page.click("#hal-start-time")
    page.keyboard.press("Control+z")
    page.wait_for_timeout(300)
    check("Ctrl+Z i et tekstfelt fortryder ikke planen",
          page.evaluate("() => STATE.rows.some(r => r.hold === 'Tak for i dag')"))
    page.locator("#page-title").click()
    page.keyboard.press("Control+z")
    page.wait_for_function("() => !STATE.rows.some(r => r.hold === 'Tak for i dag')")
    check("Ctrl+Z fortryder det sidste", True)
    n = page.evaluate("() => STATE.rows.length")
    page.click("#btn-undo")
    page.wait_for_function(f"() => STATE.rows.length < {n}")
    check("Fortryd-knappen fortryder én ting mere (indlæsningen)", page.evaluate("() => STATE.rows.length") == 0)
    while page.is_enabled("#btn-undo"):
        page.click("#btn-undo")
        page.wait_for_timeout(150)
    check("når der ikke er mere at fortryde, kan knappen ikke trykkes", page.is_disabled("#btn-undo"))

    # Tidslinjen: klik et hold og se, hvor det kan flyttes hen
    page.evaluate("() => { uploadTarget = STATE.showHalls[0].name; fileHandler = null; }")
    page.set_input_files("#file-input", str(path))
    page.wait_for_function("() => STATE.rows.filter(r => r.status === 'OK').length === 3")
    page.click("#brand-home")
    page.wait_for_selector("#timeline .tl-block")
    page.locator("#timeline .tl-block").first.click()
    page.wait_for_selector("#tl-selection:not(.hidden)")
    check("et valgt hold viser tidsrummet og de grønne felter",
          page.locator("#timeline .tl-block.selected").count() == 1 and page.locator("#timeline .tl-window").count() >= 1
          and page.locator("#tl-selection .tl-sel-options li").count() == page.evaluate("() => STATE.warmupHalls.length"))
    zones = page.locator("#timeline .tl-zone")
    if zones.count():
        before = page.evaluate("() => STATE.rows.map(r => r.opvarmningStart).join()")
        zones.last.click()
        page.wait_for_function("(b) => STATE.rows.map(r => r.opvarmningStart).join() !== b", arg=before)
        check("klik på et grønt felt flytter opvarmningen", True)
    else:
        check("ingen grønne felter, når der ikke er plads", True)

    # Træk et hold uden at klikke først: mulighederne vises under trækket
    page.evaluate("() => { if (tlSelected) selectInTimeline(tlSelected); }")
    page.wait_for_selector("#tl-selection.hidden", state="attached")
    blk = page.locator("#timeline .tl-block").first.bounding_box()
    page.mouse.move(blk["x"] + 4, blk["y"] + blk["height"] / 2)
    page.mouse.down()
    page.mouse.move(blk["x"] + 30, blk["y"] + blk["height"] / 2, steps=6)
    page.wait_for_selector("#timeline .tl-ghost")
    check("mens et hold trækkes, vises tidsrummet og hvornår det lander",
          page.locator("#timeline .tl-window").count() == page.evaluate("() => STATE.warmupHalls.length")
          and page.locator("#timeline .tl-mark").count() == 2
          and ("–" in page.inner_text("#timeline .tl-ghost") or "plads" in page.inner_text("#timeline .tl-ghost")),
          page.inner_text("#timeline .tl-ghost"))
    zones = page.locator("#timeline .tl-zone")
    if zones.count():
        z = zones.first.bounding_box()
        page.mouse.move(z["x"] + 4, z["y"] + z["height"] / 2, steps=8)
        page.wait_for_timeout(200)
        check("over et grønt felt er skyggen grøn og viser klokkeslættet",
              "bad" not in (page.get_attribute("#timeline .tl-ghost", "class") or "")
              and ":" in page.inner_text("#timeline .tl-ghost"), page.inner_text("#timeline .tl-ghost"))
    page.mouse.up()
    page.wait_for_timeout(600)
    check("efter slip er skyggen væk", page.locator("#timeline .tl-ghost").count() == 0
          and not page.evaluate("() => document.getElementById('timeline').classList.contains('is-dragging')"))

    # Hjælpen passer til siden
    page.click("#btn-help")
    page.wait_for_selector("#help-panel.show")
    check("hjælpen siger, hvor man er, og viser kun den sides spørgsmål",
          page.inner_text("#help-where") == "Du er på: Overblik"
          and page.is_visible("#help-panel [data-help=oversigt]") and page.is_hidden("#help-panel [data-help=program]"))
    page.keyboard.press("Escape")
    page.wait_for_selector("#help-panel", state="hidden")
    page.click(".rail-link[data-view=program]")   # de næste tests starter fra Program


def drop_files(page, selector, files):
    """Slipper filer fra 'computeren' på elementet. files: [(navn, bytes)]."""
    import base64
    page.evaluate("""([sel, files]) => {
      const dt = new DataTransfer();
      for (const [name, b64] of files) {
        dt.items.add(new File([Uint8Array.from(atob(b64), (c) => c.charCodeAt(0))], name));
      }
      const el = document.querySelector(sel);
      for (const type of ["dragenter", "dragover", "drop"]) {
        el.dispatchEvent(new DragEvent(type, { bubbles: true, cancelable: true, dataTransfer: dt }));
      }
    }""", [selector, [(name, base64.b64encode(data).decode()) for name, data in files]])


def drop_tests(page, tmp, dialogs):
    """Træk Excel-filer ind på den hal, de hører til."""
    api(page, "POST", "/api/reset")
    for hal in ("Sal B", "Sal C"):
        api(page, "POST", "/api/halls/show", {"name": hal})
    refresh(page)
    page.click(".rail-link[data-view=oversigt]")
    page.wait_for_selector("#onboarding:not(.hidden)")
    rows_in = lambda hal: page.evaluate(f"() => STATE.rows.filter(r => r.opvisningHal === '{hal}')"
                                        ".sort((a, b) => a.order - b.order).map(r => r.hold)")

    check("Lav opvarmningsplan kan ikke trykkes, før der ligger en fil klar", page.is_disabled("#btn-make-plan"))
    drop_files(page, "#onb-show-list li:nth-child(2) .hall-drop",
               [("fredag.xlsx", excel_bytes(["B1", "B2"], "13:00")), ("lørdag.xlsx", excel_bytes(["B3"]))])
    page.wait_for_timeout(300)
    check("filer sluppet på en hal lægges klar og indlæses ikke endnu",
          page.evaluate("() => STATE.rows.length") == 0 and page.is_visible("#onboarding")
          and page.locator("#onb-show-list li:nth-child(2) .staged-file").all_inner_texts() == ["fredag.xlsx", "lørdag.xlsx"])
    drop_files(page, "#onb-show-list li:nth-child(1) .hall-drop", [("a.xlsx", excel_bytes(["A0"]))])
    page.wait_for_timeout(200)
    check("man kan nå at lægge en fil i den anden hal også",
          page.locator("#onb-show-list li:nth-child(1) .staged-file").count() == 1 and not page.is_disabled("#btn-make-plan"))
    page.locator("#onb-show-list li:nth-child(1) .staged-file button").click()
    check("✕ fjerner en fil, der ligger klar", page.locator("#onb-show-list li:nth-child(1) .staged-file").count() == 0)

    page.click("#btn-make-plan")
    page.wait_for_function("() => STATE.rows.length === 3")
    check("Lav opvarmningsplan indlæser filerne i deres hal, i rækkefølge", rows_in("Sal B") == ["B1", "B2", "B3"]
          and rows_in("Sal A") == [], rows_in("Sal B"))
    check("en tom hal får starttiden fra filens første Tid",
          page.evaluate("() => STATE.showHalls.find(h => h.name === 'Sal B').startTime") == "13:00")

    page.wait_for_selector("#overview-data:not(.hidden)")
    drop_files(page, "#show-hall-summary li:nth-child(3) .hall-row", [("c.xlsx", excel_bytes(["C1"]))])
    page.wait_for_function("() => STATE.rows.length === 4")
    check("en fil sluppet på en hal i oversigten lander i den hal", rows_in("Sal C") == ["C1"])

    page.click(".rail-link[data-view=program]")
    drop_files(page, "#hal-tabs .tab:nth-child(1)", [("a.xlsx", excel_bytes(["A1"]))])
    page.wait_for_function("() => STATE.rows.length === 5")
    check("en fil sluppet på en fane under Program lander i den hal, og fanen åbnes",
          rows_in("Sal A") == ["A1"] and page.evaluate("() => activeHal") == "Sal A")

    n = len(dialogs)
    drop_files(page, "#hal-tabs .tab:nth-child(2)", [("noter.pdf", b"%PDF")])
    page.wait_for_timeout(300)
    check("andre filer end .xlsx afvises med besked",
          len(dialogs) > n and "Kun Excel-filer" in dialogs[-1] and page.evaluate("() => STATE.rows.length") == 5)

    url = page.url
    drop_files(page, "main", [("x.xlsx", excel_bytes(["X"]))])
    page.wait_for_timeout(300)
    check("en fil sluppet uden for en hal gør ingenting", page.url == url and page.evaluate("() => STATE.rows.length") == 5)

    page.locator("#hal-tabs .tab", has_text="Sal C").click()
    late = Path(tmp) / "sen.xlsx"
    late.write_bytes(excel_bytes(["C2"]))
    with page.expect_file_chooser() as fc:
        page.click("#btn-upload")
    fc.value.set_files(str(late))
    page.wait_for_function("() => STATE.rows.length === 6")
    check("Indlæs Excel under Program lægger filen i den åbne hal", rows_in("Sal C") == ["C1", "C2"])

    # en ugyldig fil på Kom i gang: intet indlæses
    api(page, "POST", "/api/reset")
    refresh(page)
    page.click(".rail-link[data-view=oversigt]")
    page.wait_for_selector("#onboarding:not(.hidden)")
    drop_files(page, "#onb-show-list li:nth-child(1) .hall-drop", [("god.xlsx", excel_bytes(["G1"]))])
    drop_files(page, "#onb-show-list li:nth-child(2) .hall-drop", [("skrald.xlsx", b"ikke excel")])
    n = len(dialogs)
    page.click("#btn-make-plan")
    page.wait_for_timeout(600)
    check("én ugyldig fil giver besked, og ingen af filerne indlæses",
          len(dialogs) > n and "skrald.xlsx" in dialogs[-1] and page.evaluate("() => STATE.rows.length") == 0
          and page.locator("#onb-show-list .staged-file").count() == 2, dialogs[-1:])

    for hal in ("Sal A", "Sal B", "Sal C"):
        api(page, "DELETE", "/api/halls/show", {"name": hal})
    refresh(page)
    with page.expect_file_chooser() as fc:
        page.click("#btn-upload")
    fc.value.set_files(str(late))
    page.wait_for_function("() => STATE.rows.length === 1")
    check("uden haller opretter Indlæs Excel hallen Hal 1",
          page.evaluate("() => STATE.showHalls.map(h => h.name)") == ["Hal 1"] and rows_in("Hal 1") == ["C2"])


def ux_tests(page):
    """Det nye udseende: faner med antal og "fast tid · slip"."""
    page.click(".rail-link[data-view=program]")
    count = page.locator("#hal-tabs .tab", has_text="Sal A").locator(".tab-count").inner_text()
    check("fanen viser antal hold i hallen", count == "6", count)
    page.click(".rail-link[data-view=opvarmning]")
    page.locator("#warmup-hal-tabs .tab", has_text="Varm 2").click()
    pinned = lambda: page.evaluate("() => STATE.rows.filter(r => r.opvarmningStartOverride).length")
    n = pinned()
    note = page.locator("#warmup-table-body .pin-note").first
    check("et hold med fast tid viser 'fast tid · slip'", n > 0 and "fast tid" in note.inner_text(), (n, note.inner_text()))
    note.locator(".pin-release").click()
    page.wait_for_function(f"() => STATE.rows.filter(r => r.opvarmningStartOverride).length === {n - 1}")
    check("slip gør holdets tid automatisk igen", True)
    check("problemrækker har ingen lyserød Bootstrap-flade",
          page.locator("tr.table-danger").count() == 0)
    api(page, "DELETE", "/api/halls/warmup", {"name": "Varm 2"})
    refresh(page)


def bulk_tests(page, dialogs):
    """Vælg flere hold og flyt eller slet dem på én gang."""
    page.click(".rail-link[data-view=program]")
    page.locator("#hal-tabs .tab", has_text="Sal A").click()
    check("bjælken er skjult, når intet er valgt", page.is_hidden("#bulk-bar"))
    boxes = page.locator("#table-body td.select-col input")
    names = lambda hal: page.evaluate(f"() => STATE.rows.filter(r => r.opvisningHal === '{hal}')"
                                      ".sort((a, b) => a.order - b.order).map(r => r.hold)")
    check("scenarie: Sal A har A-F", names("Sal A") == list("ABCDEF"), names("Sal A"))

    boxes.nth(1).click()
    boxes.nth(3).click(modifiers=["Shift"])
    check("Shift-klik vælger B til D", page.inner_text("#bulk-count") == "3 valgt", page.inner_text("#bulk-count"))
    opts = page.locator("#bulk-target option").all_inner_texts()
    check("man kan vælge mellem de andre opvisningshaller", opts == ["Sal B"], opts)

    page.set_viewport_size({"width": 1440, "height": 420})
    page.evaluate("() => window.scrollTo(0, document.body.scrollHeight)")
    page.wait_for_timeout(200)
    top = page.evaluate("() => document.getElementById('bulk-bar').getBoundingClientRect().top")
    check("bjælken følger med, når man scroller ned", 0 <= top <= 40, top)
    page.set_viewport_size({"width": 1440, "height": 900})

    page.click("#bulk-move")
    page.wait_for_function("() => STATE.rows.filter(r => r.opvisningHal === 'Sal B').length === 3")
    check("de valgte flyttes i samme rækkefølge", names("Sal B") == ["B", "C", "D"], names("Sal B"))
    check("resten bliver i hallen", names("Sal A") == ["A", "E", "F"], names("Sal A"))
    check("markeringen nulstilles efter flytning", page.is_hidden("#bulk-bar"))

    page.click("#select-all")
    check("Vælg alle vælger hele hallen", page.inner_text("#bulk-count") == "3 valgt")
    page.click("#bulk-clear")
    check("Fjern markering fjerner alle valg", page.is_hidden("#bulk-bar") and not page.is_checked("#select-all"))

    boxes.nth(0).click()
    boxes.nth(2).click()
    n = len(dialogs)
    page.click("#bulk-delete")
    page.wait_for_function("() => STATE.rows.filter(r => r.opvisningHal === 'Sal A').length === 1")
    check("Slet valgte beder om bekræftelse og sletter", len(dialogs) > n and "Slet 2 valgte" in dialogs[-1]
          and names("Sal A") == ["E"], (dialogs[-1:], names("Sal A")))

    api(page, "DELETE", "/api/halls/show", {"name": "Sal B"})
    refresh(page)
    page.locator("#table-body td.select-col input").first.click()
    check("med kun én opvisningshal kan der ikke flyttes", page.is_disabled("#bulk-move")
          and page.locator("#bulk-target option").all_inner_texts() == ["Ingen anden hal"])


def solve_tests(page, tmp):
    """Find løsning: forkort holdet og holdene omkring det, vis først, brug bagefter."""
    api(page, "POST", "/api/reset")
    refresh(page)
    path = Path(tmp) / "tolv2.xlsx"
    path.write_bytes(excel_bytes([(c, 12) for c in "ABCDEF"]))
    page.set_input_files("#file-input", str(path))
    page.wait_for_function("() => STATE.rows.length === 6")
    page.click(".rail-link[data-view=oversigt]")
    missing = lambda: page.evaluate("() => STATE.rows.filter(r => r.status !== 'OK').map(r => r.hold)")
    before = missing()
    check("scenarie til Find løsning: B, D og F mangler plads", before == ["B", "D", "F"], before)

    page.click(".rail-link[data-view=opvarmning]")
    check("Opvarmning viser antallet af hold uden plads øverst",
          page.inner_text("#unplaced-title").strip() == "3 hold mangler plads til opvarmning", page.inner_text("#unplaced-title"))
    page.click("#btn-solve-warmup")
    page.wait_for_selector("#solve-result .solve-actions", timeout=120_000)
    check("Find løsning på Opvarmning viser løsningen på oversigten",
          page.evaluate("() => currentView") == "oversigt" and missing() == before)
    page.click("#solve-result >> text=Annullér")

    page.click("#problem-banner")
    page.wait_for_selector("#solve-result .solve-actions", timeout=120_000)
    text = page.inner_text("#solve-result")
    check("Find løsning viser hvilke hold der får plads og hvad der forkortes", "får plads" in text and "→" in text, text)
    mins = [int(m) for m in __import__("re").findall(r"→ (\d+) min", text)]
    check("løsningen går aldrig under 10 min", mins and min(mins) >= 10, mins)
    page.click("#solve-result >> text=Annullér")
    check("Annullér skjuler løsningen og ændrer intet", page.is_hidden("#solve-result") and missing() == before)

    page.click("#problem-banner")
    page.wait_for_selector("#solve-result .solve-actions", timeout=120_000)
    api(page, "POST", "/api/rows/special", {"hal": "Sal A", "type": "pause"})
    refresh(page)
    check("et gammelt resultat forsvinder, når planen ændres", page.is_hidden("#solve-result"))
    api(page, "DELETE", "/api/rows/" + page.evaluate("() => STATE.rows.find(r => r.type === 'pause').id"))
    refresh(page)

    page.click("#problem-banner")
    page.wait_for_selector("#solve-result .solve-actions", timeout=120_000)
    page.click("#solve-result >> text=Brug løsningen")
    page.wait_for_function(f"() => STATE.rows.filter(r => r.status !== 'OK').length < {len(before)}")
    after = missing()
    check("Brug løsningen giver flere hold plads", len(after) < len(before), after)
    check("ingen hold har fået under 10 min",
          page.evaluate("() => STATE.rows.every(r => r.opvarmningMinOverride === null || r.opvarmningMinOverride >= 10)"))


# ---------- Rigtige programfiler ----------

ARENA_GAP = {7: 20}   # frokost: 20 min hul i tiderne før punkt 7 (uden en række for sig)


def _file_times(items, start, gap_before=None):
    """{holdnavn: 'HH:MM'} som i filen, inkl. hullerne."""
    h, m = map(int, start.split(":"))
    t, out = h * 60 + m, {}
    for i, (_, holdnavn, varighed, _) in enumerate(items):
        t += (gap_before or {}).get(i, 0)
        out[holdnavn] = f"{t // 60 % 24:02d}:{t % 60:02d}"
        t += varighed
    return out


def _fresh_page(browser, url, mode):
    """En ny browser (tom localStorage) på Kom i gang. I serverudgaven
    nulstilles serverens plan først."""
    context = browser.new_context(viewport={"width": 1440, "height": 900}, accept_downloads=True)
    page = context.new_page()
    dialogs, errors = [], []
    page.on("dialog", lambda d: (dialogs.append(d.message), d.accept()))
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(url)
    page.wait_for_function("() => typeof STATE !== 'undefined' && STATE && STATE.showHalls", timeout=120_000)
    if mode == "server":
        api(page, "POST", "/api/reset")
        refresh(page)
    page.wait_for_selector("#onboarding:not(.hidden)", timeout=120_000)
    return context, page, dialogs, errors


def _setup_halls(page, names):
    page.fill("#onb-warmup-form input", "Gymnastiksal")
    page.press("#onb-warmup-form input", "Enter")
    page.wait_for_function("() => STATE.warmupHalls.includes('Gymnastiksal')")
    first = page.locator("#onb-show-list .hall-name-input").first
    first.fill(names[0])
    first.press("Enter")
    page.wait_for_function(f"() => STATE.showHalls[0].name === {names[0]!r}")
    for n, name in enumerate(names[1:], 2):
        page.fill("#onb-show-form input >> nth=0", name)
        page.click("#onb-show-form button")
        page.wait_for_function(f"document.querySelectorAll('#onb-show-list li').length === {n}")


def _choose(page, index, path):
    """'vælg fil' under hal nr. index (0 = første), som en bruger gør det."""
    with page.expect_file_chooser() as chooser:
        page.locator("#onb-show-list .hall-drop").nth(index).click()
    chooser.value.set_files(str(path))


def _make_plan(page):
    page.click("#btn-make-plan")
    page.wait_for_selector("#overview-data:not(.hidden)", timeout=60_000)


def real_file_tests(browser, url, tmp, mode):
    """Programfiler som foreningerne sender dem (titel over overskrifterne,
    Tid som tekst, tomme celler, pauser og et hul i tiderne), gennem Kom i
    gang præcis som en bruger: navngiv hallerne, 'vælg fil', Lav
    opvarmningsplan. Plus en fil uden hold og en gemt plan sendt videre."""
    arena_items = testkit.programme_items("Arena", 12)
    hal2_items = testkit.programme_items("Hal 2", 10)
    arena = Path(tmp) / "LØRDAG - program - ARENA.xlsx"
    hal2 = Path(tmp) / "LØRDAG - program - HAL 2.xlsx"
    arena.write_bytes(testkit.programme_bytes("LØRDAG ARENA", arena_items, "08:30", ARENA_GAP))
    hal2.write_bytes(testkit.programme_bytes("LØRDAG HAL 2", hal2_items, "09:00"))
    empty = Path(tmp) / "uden hold.xlsx"
    empty.write_bytes(testkit.programme_bytes("SØNDAG", [("Dørene åbner", "", 30, ""), ("Pause", "", 15, "")]))

    context, page, dialogs, errors = _fresh_page(browser, url, mode)
    _setup_halls(page, ["Arena", "Hal 2"])

    _choose(page, 0, empty)
    page.click("#btn-make-plan")
    page.wait_for_function("() => document.querySelector('#btn-make-plan') && !document.querySelector('#btn-make-plan').disabled")
    page.wait_for_timeout(300)
    check("en fil uden hold giver beskeden 'Fandt ingen hold' og bliver på Kom i gang",
          any("Fandt ingen hold i 'uden hold.xlsx'" in d for d in dialogs) and page.is_visible("#onboarding")
          and page.evaluate("() => STATE.rows.length") == 0, dialogs[-1:])
    check("filen uden hold ligger stadig klar, så den kan fjernes",
          page.locator(".staged-file").all_inner_texts() == ["uden hold.xlsx"])
    page.locator(".staged-file button").click()

    _choose(page, 0, arena)
    _choose(page, 1, hal2)
    check("begge rigtige filer ligger klar under hver sin hal",
          [page.locator("#onb-show-list li").nth(i).locator(".staged-file").count() for i in range(2)] == [1, 1])
    _make_plan(page)
    teams = page.evaluate("() => STATE.rows.filter(r => r.needsWarmup).map(r => [r.hold, r.opvisningHal, r.opvisningTid])")
    check("rigtige programfiler med titelrække giver en plan med alle holdene (12 + 10)",
          len(teams) == 22 and sum(h == "Arena" for _, h, _ in teams) == 12, len(teams))
    check("hallerne får starttiden fra filerne (08:30 og 09:00)",
          page.evaluate("() => STATE.showHalls.map(h => h.startTime)") == ["08:30", "09:00"],
          page.evaluate("() => STATE.showHalls"))
    want = {**_file_times(arena_items, "08:30", ARENA_GAP), **_file_times(hal2_items, "09:00")}
    wrong = [(n, t, want.get(n)) for n, _, t in teams if want.get(n) != t]
    check("hvert hold går på det klokkeslæt, der står i filen (også efter hullet ved frokost)", not wrong, wrong[:5])
    names = page.evaluate("() => STATE.rows.map(r => r.hold)")
    check("programpunkterne er med og ingen tomme rækker", "Dørene åbner" in names and "Pause" in names
          and "" not in names, names[:6])
    check("ingen JavaScript-fejl med de rigtige filer", not errors, errors)

    # Planen sendes til en anden: Hent planen -> Åbn plan i en tom browser.
    before = page.evaluate("() => STATE.rows.map(r => [r.hold, r.opvisningHal, r.opvisningTid, r.opvarmningStart || null])")
    page.click("#btn-export")
    page.wait_for_selector("#export-dialog.show")
    page.fill("#export-name", "Lørdag til Mette")
    with page.expect_download() as dl:
        page.press("#export-name", "Enter")
    sent = Path(tmp) / "Lørdag til Mette.xlsx"
    dl.value.save_as(sent)
    context.close()

    context, page, dialogs, errors = _fresh_page(browser, url, mode)
    page.click("#btn-open-welcome")
    page.wait_for_selector("#open-dialog.show")
    page.set_input_files("#open-file-input", str(sent))
    page.wait_for_selector("#overview-data:not(.hidden)", timeout=60_000)
    after = page.evaluate("() => STATE.rows.map(r => [r.hold, r.opvisningHal, r.opvisningTid, r.opvarmningStart || null])")
    check("en plan fra rigtige filer, sendt videre, åbner med samme hold, tider og opvarmning",
          after == before, [a for a in after if a not in before][:3])
    check("ingen JavaScript-fejl, da planen blev åbnet", not errors, errors)
    context.close()

    if mode == "browser":
        broken_state_test(browser, url, arena, hal2, arena_items)
    own_files_test(browser, url, mode)


def broken_state_test(browser, url, arena, hal2, arena_items):
    """En browser, der stadig har planen fra før titel-rettelsen: hallerne
    fyldt med rækker uden navn. Man skal kunne komme videre uden Slet alle data."""
    from planner import actions
    from engine import new_row
    plan = actions.new_plan()
    plan["warmup_halls"] = ["Gymnastiksal"]
    plan["show_halls"] = [{"name": "Arena", "startTime": "09:00"}, {"name": "Hal 2", "startTime": "09:00"}]
    plan["raw_rows"] = ([new_row("", "andet", "Arena", 10, i) for i in range(39)]
                        + [new_row("", "andet", "Hal 2", 10, i) for i in range(34)])
    context = browser.new_context(viewport={"width": 1440, "height": 900})
    page = context.new_page()
    page.on("dialog", lambda d: d.accept())
    page.add_init_script(f"localStorage.setItem('opvarmning_plan_v1', {json.dumps(json.dumps(plan))})")
    page.goto(url)
    page.wait_for_selector("#onboarding:not(.hidden)", timeout=120_000)
    check("en gammel plan med kun tomme rækker viser Kom i gang", page.evaluate("() => STATE.rows.length") == 73)
    _choose(page, 0, arena)
    _choose(page, 1, hal2)
    _make_plan(page)
    rows = page.evaluate("() => STATE.rows.map(r => [r.hold, r.opvisningHal, r.opvisningTid])")
    first = next(t for n, h, t in rows if n == "Arena hold 1")
    check("de gamle tomme rækker ryddes, og tiderne passer med filen",
          all(n for n, _, _ in rows) and first == _file_times(arena_items, "08:30", ARENA_GAP)["Arena hold 1"],
          (len(rows), first))
    context.close()


def own_files_test(browser, url, mode):
    """Kør også med egne, rigtige programfiler, hvis REAL_FILES_DIR peger på en
    mappe med dem (de ligger ikke i git). Én fil pr. opvisningshal."""
    folder = os.environ.get("REAL_FILES_DIR")
    if not folder:
        return
    files = sorted(Path(folder).glob("*.xlsx"))
    context, page, dialogs, errors = _fresh_page(browser, url, mode)
    _setup_halls(page, [f"Hal {i}" for i in range(1, len(files) + 1)])
    for i, f in enumerate(files):
        _choose(page, i, f)
    _make_plan(page)
    n = page.evaluate("() => STATE.rows.filter(r => r.needsWarmup).length")
    check(f"egne filer fra {folder} giver en plan ({n} hold)", n > 0 and not errors, (n, dialogs, errors))
    context.close()


def run(mode):
    tmp = tempfile.mkdtemp()
    xlsx = Path(tmp) / "program.xlsx"
    xlsx.write_bytes(excel_bytes([f"Hold {i}" for i in range(1, 7)]))
    procs = []
    try:
        if mode == "server":
            proc, url = start_server(tmp)
            procs.append(proc)
        else:
            import build_site
            root = Path(tmp) / "www"
            build_site.build(root / "Gymnastik")      # samme understi som GitHub Pages
            port = free_port()
            procs.append(subprocess.Popen(
                [sys.executable, "-m", "http.server", str(port), "--bind", "127.0.0.1", "--directory", str(root)],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
            url = f"http://127.0.0.1:{port}/Gymnastik/"
            wait_for(url)

        with sync_playwright() as p:
            browser = p.chromium.launch(channel=os.environ.get("BROWSER_CHANNEL", "msedge"))
            context = browser.new_context(viewport={"width": 1440, "height": 900}, accept_downloads=True)
            page = context.new_page()
            dialogs, errors = [], []
            page.on("dialog", lambda d: (dialogs.append(d.message),
                                         d.accept("Sent hold") if d.type == "prompt" else d.accept()))
            page.on("pageerror", lambda e: errors.append(str(e)))
            common_flow(page, url, xlsx, dialogs, errors)
            new_features(page, tmp, dialogs)
            ux_tests(page)
            bulk_tests(page, dialogs)
            solve_tests(page, tmp)
            solve_hall_tests(page, tmp)
            program_move_tests(page, tmp)
            earlier_tests(page, tmp, dialogs)
            comment_tests(page, tmp)
            new_look_tests(page, tmp)
            drop_tests(page, tmp, dialogs)
            saved_plan_tests(page, tmp, dialogs)
            if mode == "server":
                check("data-sektionen er skjult i serverudgaven", page.is_hidden("#data-section"))
            check("ingen JavaScript-fejl", not errors, errors)
            if mode == "browser":
                browser_only(browser, context, page, url, dialogs)
            real_file_tests(browser, url, tmp, mode)
            browser.close()
    finally:
        for proc in procs:
            proc.terminate()
            proc.wait(timeout=10)

    return summary()


if __name__ == "__main__":
    sys.exit(0 if run(sys.argv[1] if len(sys.argv) > 1 else "server") else 1)
