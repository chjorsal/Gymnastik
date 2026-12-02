# Stævneplanlægger

Lokal hjemmeside-version af `lav_opvarmning_final.py`.

## Kør

```bash
pip install -r requirements.txt
python app.py
```

Åbn derefter http://localhost:8877 i browseren.

## Brug

1. Opret dine opvarmningshaller og opvisningshaller på startsiden (eller
   under **Haller**). Den første opvarmningshal bliver prioritetshal. En ny
   plan starter med opvisningshallen **Hal 1**; navn og starttid rettes
   direkte i listen.
2. Træk hver Excel-fil (kolonnerne `Tid`, `Varighed`, `Holdnavn`/`Forening`,
   `Antal deltagere`, evt. `Holdtype` og `Alder`) ind på den opvisningshal,
   den hører til — på startsiden, i oversigten eller på hal-fanerne under
   Program. Flere filer på én gang lægges alle i den samme hal. Knappen
   **Indlæs Excel** lægger filen i den hal, der er åben under Program (ellers
   den første; findes der ingen, oprettes Hal 1). En tom hal får starttiden
   fra filens første `Tid`, medmindre du selv har skrevet en.
   Overskrifterne findes, selvom der står en titel over dem, og stavemåden er
   fri (`HOLDNAVN`, `Hold navn`, `Holdnavn:`, `Klub`, `Klokkeslæt` …). Er
   programmet på et senere ark, findes det også. Tomme rækker og en `I alt`-
   række springes over, og et hul i `Tid`-kolonnen (fx frokost uden en række)
   bliver til en pause, så tiderne passer med filen. En fil uden hold afvises
   med en besked.
3. **Opvisningstiden beregnes automatisk**: for hver opvisningshal lægges
   varighederne sammen i rækkefølge, startende fra hallens startklokkeslæt
   (fx start kl. 9:00, første punkt tager 30 min → næste punkt er kl. 9:30).
   Træk i ⠿ for at ændre rækkefølgen på et hold/punkt — alle tider efter det
   genberegnes automatisk.
4. Brug **Tilføj** under Program til at indsætte Pause, Dørene åbner,
   Faneindmarch, Faneudmarch og Tak for i dag — programpunkter der optager tid
   i planen, men aldrig skal varme op.
5. Ret holdnavn, varighed og opvarmningstid direkte i listen — resten af
   Excel-informationen (forening, antal, holdtype, alder) bruges stadig i
   baggrunden til opvarmningsberegningen, men vises ikke i listen.
6. Klik **Hent Excel-plan**, skriv et filnavn (der foreslås et, og det sidst
   brugte huskes) og klik **Hent** for at downloade den beregnede
   opvarmningsplan som Excel-dokument (ét ark pr. opvisningshal, Output,
   OpvarmningPlan, ét ark pr. opvarmningshal m.m.).

**Fortryd** (knappen øverst eller Ctrl+Z uden for et tekstfelt) tager den
sidste ændring tilbage, op til 50 skridt. Historikken ligger kun i
hukommelsen, så efter en genstart eller genindlæsning kan man ikke fortryde
længere. **Hjælp** øverst viser spørgsmål til den side, man står på, og et
link til `vejledning.html`.

Data gemmes løbende i `state.json` i denne mappe, så du ikke mister noget ved
at genstarte serveren.

## Kodestruktur

```
app.py              webserver (FastAPI) — tynd skal om planner.actions
planner/
  actions.py        alle handlinger på en plan (upload, ret, flyt, haller, eksport)
  browser.py        JSON-bro til browserudgaven (Pyodide)
engine/             beregningsmotoren — bruges af både hjemmesiden og scriptet
  config.py         faste standardværdier og nøgleordslister
  rules.py          holdtype, alder, opvarmnings-/gangtid og prioritet
  values.py         robuste konverteringer (NaN, klokkeslæt, id'er)
  importer.py       Excel -> rækker -> DataFrame med opvisningstider
  placement.py      placeringsalgoritmen for opvarmning
  serialize.py      plan -> JSON til frontenden
  export.py         plan -> Excel-fil
  saved.py          den gemte plan i Excel-filens skjulte ark
static/             frontend (HTML, CSS, JS); api.js vælger server eller browser
build_site.py       bygger browserudgaven til ../site
testkit.py          fælles hjælpere til testene (check, Excel-filer, server)
```

## To udgaver

- **Server** (`python app.py`): planen gemmes i `state.json`.
- **Browser** (GitHub Pages): Python-motoren kører i browseren med Pyodide,
  og planen gemmes i brugerens egen browser (`localStorage`). Ingen data
  sendes til en server. Byg lokalt med `python build_site.py` og åbn
  `../site/index.html` via en webserver, fx
  `python -m http.server --directory ../site`.

Gem og åbn: **Hent planen** giver én Excel-fil. Ud over de synlige ark har den
et skjult ark (`Stævneplanlægger`, veryHidden) med hele planen som JSON og et
fingeraftryk af de synlige ark. **Åbn plan** (eller Indlæs Excel-fil) genkender
arket og åbner planen igen; er de synlige ark rettet i Excel, får brugeren
besked om, at rettelserne ikke kommer med. Begge udgaver kan det.

Udgivelse: hvert push til `main` tester, bygger og udgiver siden via
`.github/workflows/pages.yml` på https://chjorsal.github.io/Gymnastik/.
Engangsopsætning på GitHub: Settings → Pages → Source: **GitHub Actions**.

## Test

```
python test_engine.py        motoren
python test_actions.py       handlinger og browser-bro (uden server)
python test_api.py           røgtest af serveren (starter sin egen)
python test_build_site.py    browserudgavens build (kræver internet første gang)
python test_e2e.py server    browsertest mod serveren   (kræver playwright + Edge)
python test_e2e.py browser   browsertest mod browserudgaven
python test_chaos.py [N] [S] kaos-test: N tilfældige brugere x S skridt prøver at ødelægge planen
python test_monkey.py [N] [S] robot-bruger klikker, skriver og trækker tilfældigt på siden (playwright + Edge)
```

Kommandolinje-versionen (`../lav_opvarmning_final.py fil1.xlsx ...`) bruger
den samme `engine`. Kør én dag ad gangen.
