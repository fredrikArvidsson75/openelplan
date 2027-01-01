# Luckor

❗ = får inte spridas vidare förrän det är löst.

## Klart (✅)

- ✅ Licens för koden: AGPL-3.0, förenlig med PyMuPDF (AGPL).
- ✅ Upphovsperson angiven.
- ✅ Kund- och personnamn på spärrlistan bortrensade, och skriptet stoppar vid träff.
- ✅ Standarder: programmet hänvisar till dem. Formuleringar ur checklistorna som var avskrivna ur en standard är
  bytta mot en hänvisning (spärr vid export: sju ord i följd). Spärren gäller regler och checklistor; koden är
  genomsökt för hand en gång. Kontrollpunkterna ur SS 437 är tömda, användaren fyller i dem själv. En formel ur SS 437 01 02 avsnitt 8.2 finns kvar i belastningsberäkningen.
- ✅ Kabelberäkningen: formlerna följer med, tabellvärdena inte.
- ✅ Regler och checklistor: upphovspersonens egna punkter och punkter med hänvisning till standard.
- ✅ Produktkataloger: tomma, med hänvisning till tillverkarna i `KATALOGER.md`.
- ✅ Ljusfiler: bara en påhittad exempelfil.
- ✅ Egenkontrollens lista (egen sammanställning, standarderna anges med titel).
- ✅ Namnrutan: egen.
- ✅ Symbolerna: egna teckningar med etablerade ritningar och enlinje.se som förebild.
- ✅ three.js (3D-visaren): MIT-licens, hämtas från nätet vid körning.
- ✅ IFC-export av det placerade.
- ✅ Namnet OpenElplan (upphovspersonens beslut: ingen varumärkessökning).

## Röda utropstecken

Inga just nu. Nya hinder hamnar i tabellen.

<!-- tabell:start -->
| | Del | Varför | Vad som krävs | Vem |
|---|---|---|---|---|
<!-- tabell:slut -->

## Vilande

- TB i Word och Word-mallar: knappen är dold.
- Mallen för ny uppdragsmapp.
- Armaturtyper: filen är tom.
- Rumsrecept och rumsinnehåll: filerna är tomma, fylls ur egna projekt.
- Produkter: bara höjder med egen regel är ifyllda i `produkter.json`.
- Nytt underlag med annan origo än det förra jämförs inte: programmet vägrar när för mycket skiljer.
- Vid ett nytt underlag avgörs vilken vägg ett uttag sitter på av närmaste linje. Vid fönster kan det bli fel linje, så titta på bilden efter `--underlag-tillampa`.

## Beslutat 2026-12-24

- **Namn:** OpenElplan (valt 2026-12-24).
- **Upphovsperson:** Fredrik Arvidsson.
- **Inget bidragsavtal.** En eventuell stängd version görs som en separat version. Andras bidrag kan bara ingå i den
  om de säger ja.
- **Huvudexemplar:** tills det finns en första användare utvecklas koden i upphovspersonens eget förråd och
  exporteras hit. En ändringsbegäran mot `elplan/` förs därför in i upphovspersonens förråd före nästa export.
  Egna regler och symboler hör hemma i `mina_regler/` och `mitt_trad/`, som inte skrivs över.

## Tekniskt som återstår

- `elplan.py` är en enda stor fil.
- Ljusberäkningen är byggd för en hall med en avskärmad box (`lackbox` i koden) och måste göras allmän.
- Vissa texter förutsätter att en medhjälpare (en AI-assistent) läser projektfilerna.
- PyMuPDF är låst till 1.x. 2.x drar med sig tilläggspaket vars licenser inte är genomgångna.
- PyMuPDF varnar för att namnet `fitz` ska fasas ut.
- Testerna är `elplan/test_*.py`, `tests/test_*.py` och webbläsarscenarierna i `tests/scenarier.py`. Alla delar har inte ett prov.
- Provat för hand på Windows med Python 3.14. På Linux går bara det automatiska starttestet igenom. Mac är inte provat.
- Den automatiska kontrollen (GitHub Actions) körs vid varje ändring, på Windows och Linux med Python 3.12 och 3.14.
