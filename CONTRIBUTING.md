# Så bidrar du

## Här vill vi ha hjälp

Tänk ett rum med ett enda uttag mitt på golvet. Det här ska programmet kunna hjälpa till med:

| Område | Finns i dag | Behövs |
|---|---|---|
| Placering | *Rikta uttag mot vägg*, och *Lösa trådar* säger när ett uttag står mitt i rummet | Förslag på en bättre plats |
| Rumstyper | Rita och namnge rum (tangent U); *Lösa trådar* räknar mot de krav som har ett antal (lägg in dem i `mina_regler/`) | Var uttagen kan sitta, krav på placering och höjd, fler rumstyper och att läsa rummen ur underlaget |
| Kablar och rör | Ritas in för hand, *Lösa trådar* visar det som inte är anslutet | Förslag på dragning från uttag till central |
| Grupper och central | Knappar för gruppindelning, enlinjeschema | Enklare väg från första uttaget till en central |
| ID | Varje objekt får ett, till exempel XD102-01, i objektlistan | |
| Mängder | Material- och objektlista, och för bostäder färdigdragen slang eller FQ i meter samt dosor | Rördimension för många ledare, kopplingsklämmor, annat än bostäder |
| Produktkort | Symbol, ID och höjd per objekt; checklistor per rumstyp | Allt som hör till en sak på ett ställe: val av produkt efter egenskaper (till exempel takdosa efter röranslutningar, skivor och montage), mått, standarder och märkning, beställarens krav |

## Så här gör du

**Hittat ett fel eller saknar något?** Skapa en post under **Issues**. Skriv vad du gjorde, vad du väntade
dig och vad som hände. Bifoga aldrig riktiga kundritningar eller personuppgifter.

**Egna krav, höjder eller symboler** behöver ingen ändring i koden: lägg dem i `mina_regler/` och `mitt_trad/`
(se [AGENTS.md](AGENTS.md)). De skrivs inte över vid uppdatering.

**Vill du ändra i koden?** Ändringar i `elplan/` förs av upphovspersonen in i källan före nästa export.

1. Gör en egen kopia (**Fork**).
2. Ändra, och kör `python tests/test_start.py`, `elplan/test_*.py` och `python tests/scenarier.py` (webbläsartesterna behöver Chrome eller Edge och `pip install websocket-client`).
3. Skicka ett förslag (**Pull request**) och beskriv vad det löser.

Ditt bidrag lämnas under samma licens som projektet (AGPL-3.0).

**Data och källor.** Lägg bara in sådant du har rätt att sprida. Värden ur betalstandarder, tillverkares
filer och andras anvisningar tas inte emot utan tillstånd. Varje krav eller regel ska ha en källa.

Kod och texter skrivs på svenska.

## Byggt för AI-hjälp

De flesta användare räknar vi med tar hjälp av en AI. Varje ny funktion ska därför gå att använda utan att klicka (kommando
eller API), och beskrivas i [AGENTS.md](AGENTS.md).
