# Produktkataloger och ljusfiler

Katalogfilerna (`*_katalog.json`) i `elplan/` är tomma. Materialregistret (`serier.json`, `produktexempel.json`) innehåller
exempel på artikelnummer med källa; kontrollera dem innan du beställer.

## Dina egna kataloger

Programmet hämtar ingenting hos någon leverantör. Du laddar ner filerna i webbläsaren och läser in dem på sidan
**Mina kataloger** (`/bibliotek`). Första gången frågar programmet efter land och yrkesområde, och du kan svara nej.

| Filtyp | Vad som händer |
|---|---|
| `.ldt`, `.ies` (även i zip) | ljusberäkningen kan använda filen: ange `bibliotek/<leverantör>/<fil>` i fältet `ldt` |
| `.csv` | du kopplar kolumnerna, och produkterna går att söka bland materialen |
| `.pdf`, `.xlsx`, `.xml`, `.ifc`, `.dwg`, `.dxf` | sparas med datum, läses inte |

Filerna ligger i `mina_kataloger/`, som inte skrivs över vid en uppdatering och aldrig kommer med till GitHub. Läs
leverantörens villkor innan du sparar filer.

| Tillverkare | Adress |
|---|---|
| Hager | https://www.hager.com/se |
| ELKO | https://www.elko.se |
| Plejd | https://www.plejd.com |
| Fagerhult | https://www.fagerhult.com |
| Glamox | https://www.glamox.com |
| Signify | https://www.signify.com |

## Säkringar och selektivitet

Selektivitetstabellerna är tillverkarnas. Hämta dem hos dem och lägg värdena i `elplan/selektivitet_katalog.json`.
Kontrollera att utgåvan och brytartypen stämmer med det du projekterar.

| Tillverkare | Var du börjar |
|---|---|
| Hager | https://hager.com/se/support/hjalpmedel/hager-protection-coordination |
| Schneider Electric | https://www.se.com/se/sv/faqs/FAQ000196158 (personskyddsbrytare; sök även på «Selectivity, Cascading and Coordination Guide») |
| ABB | https://new.abb.com/low-voltage/sv/support/genvagar-for-konsult-och-konstruktor/hjalpmedel |
| GARO | https://www.garo.se (ingen selektivitetstabell hittad; fråga GARO) |

## Rumsinnehåll (`elplan/rumsinnehall.json`)

Filen är tom. En post säger vad en rumstyp brukar innehålla, och `--innehall` jämför rummen med den. `verksamhet` ska
vara samma som i projektets `elplan_projekt.json`, annars används posten inte. Påhittat exempel:

```json
{"typer": [{"namn": "Städrum", "klasskod": ["ST"], "verksamhet": "skola", "underlag": 1,
            "innehall": [{"typ": "uttag_dubbel", "antal": 1, "h": 1100, "var": "vid dörren"}]}]}
```
