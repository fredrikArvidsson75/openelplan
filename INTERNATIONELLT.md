# Svenskt eller internationellt?

Genomgång 2026-12-24. Beteckningarna är inte ändrade i programmet ännu.

## Kort

- **BIP-koderna är svenska.** De förvaltas av BIM Alliance.
- **Den internationella standarden för beteckningar är IEC 81346.** Klassifikationssystemen CoClass (svenskt) och
  Uniclass (brittiskt) är en annan sak: de är nationella system.
- **Förslag:** behåll BIP för svenska uppdrag, men bygg inte programmet på BIP. Varje sak får en neutral typ inuti,
  och BIP, IEC 81346, ETIM och GTIN blir fält som kan visas eller exporteras.

## ID på en sak

| Vad | I dag | Internationellt |
|---|---|---|
| Beteckning på ritning och lista | `XD101-01` (BIP-kod + löpnummer) | IEC 81346: tecken för vad man menar (`=` funktion, `+` plats, `-` produkt), sedan klassbokstäver och nummer, till exempel `-QA1` |
| Typ av produkt | BIP-kod | ETIM: en klass per produkttyp, med egenskaper. Nationella organisationer i drygt 20 länder |
| Den enskilda artikeln | E-nummer (svenskt), i katalogfiler | GTIN (streckkodsnumret, GS1) |
| Objektet i en BIM-modell | IFC `GlobalId` | Samma, men den ska vara **oförändrad** mellan exporter |

## BIP mot IEC 81346

Första bokstaven liknar ofta, men systemen är inte utbytbara:

| Sak | BIP | IEC 81346-2:2019, första bokstav |
|---|---|---|
| Armatur | EA | E, avger ljus eller värme |
| Strömställare | QA | Q, styr tillträde eller flöde |
| Uttag | XD | X, kopplar ihop (gränssnitt) |
| Givare, termostat | GN, GT | **B** för att känna av. G betyder att alstra |

En ny utgåva av IEC 81346-2 är under arbete, så bokstäverna kan ändras.

## IFC-exporten

Rättat 2026-12-24:

- Varje objekt har samma `GlobalId` vid varje export (räknat ur projektnummer, annars namn, och objektets ID).
- BIP-koden följer med som klassifikation (`IfcRelAssociatesClassification`).

Kvar:

- Egenskaperna ligger i en egen uppsättning, `OpenElplan`, med svenska namn (bredvid uppsättningarna `BIP` och `Koder`).
- Alla placerade saker blir `IfcFlowTerminal`, även brytare och dosor.

## Övrigt som är svenskt

| Område | Svenskt i dag | Internationell motsvarighet |
|---|---|---|
| Installationsregler | SS 436 40 00 | IEC 60364 (den svenska bygger på den) |
| Placering och antal uttag | SS 437 01 02 | Nationella vägledningar, byts per land |
| Ritningsnummer E-61, E-63 | BSAB | Varierar per land |
| Lagernamn | `E-UTTAG`, `E-KRAFT` | ISO 13567 (inte genomfört hos oss) |
| Namnruta | egen | ISO 7200 (inte kontrollerad i dag) |
| Symboler | egna | IEC 60617 (inte jämförda symbol för symbol) |
| Språk | svenska | texterna måste gå att byta |

## Källor

- BIP: [SBUF, BIP](https://vpp.sbuf.se/Public/Documents/InfoSheets/PublishedInfoSheet/592a07ea-3595-451f-8a56-4e1411b85723/15-27%20BIP%20Building%20Information%20Properties.pdf)
- IEC 81346-2:2019: [förhandsvisning](https://cdn.standards.iteh.ai/samples/21908/1b996d119d0945b2b28359332ffa9b3f/IEC-81346-2-2019.pdf),
  [IEC webstore](https://webstore.iec.ch/en/publication/29181)
- Tecknen `=`, `+`, `-`: [FaseCAD](https://fasecad.com/iec-81346-reference-designation) (sekundärkälla)
- ETIM: [etim-international.com](https://etim-international.com/about-us/)
- GTIN i BIM: [buildingSMART och GS1](https://buildingsmart.org/wp-content/uploads/2021/11/DigitizingConstruction_Whitepaper_GS1_bSI_2021_c_FINAL.pdf)
- IFC och klassifikation: [buildingSMART](https://technical.buildingsmart.org/services/bsdd/referencing-bsdd-in-ids-and-ifc/)
