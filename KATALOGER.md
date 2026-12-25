# Produktkataloger och ljusfiler

OpenElplan sprider inga tillverkaruppgifter. Katalogfilerna i `elplan/` är tomma, och ljusfiler (LDT) hämtar du
själv hos tillverkaren och lägger i `elplan/ljusdata/`. `elplan/ljusdata/exempel/` innehåller en påhittad armatur.

| Tillverkare | Adress |
|---|---|
| Hager | https://www.hager.com/se |
| ELKO | https://www.elko.se |
| Plejd | https://www.plejd.com |
| Fagerhult | https://www.fagerhult.com |
| Glamox | https://www.glamox.com |
| Signify | https://www.signify.com |

## Rumsinnehåll (`elplan/rumsinnehall.json`)

Filen är tom. En post säger vad en rumstyp brukar innehålla, och `--innehall` jämför rummen med den. `verksamhet` ska
vara samma som i projektets `elplan_projekt.json`, annars används posten inte. Påhittat exempel:

```json
{"typer": [{"namn": "Städrum", "klasskod": ["ST"], "verksamhet": "skola", "underlag": 1,
            "innehall": [{"typ": "uttag_dubbel", "antal": 1, "h": 1100, "var": "vid dörren"}]}]}
```
