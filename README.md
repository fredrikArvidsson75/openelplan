# OpenElplan

Klicka ut uttag, brytare och armaturer på arkitektens plan och få en ritning och förteckningar.

![OpenElplan med det påhittade exempelprojektet: planen till vänster, lösa trådar till höger](bilder/openelplan.png)

*In English: a tool for drawing electrical plans on top of an architect's floor plan and getting drawings and schedules.
It runs locally. The interface and the built-in rules are in Swedish. Early test version.*

Programmet körs på din egen dator och visas i webbläsaren. Programmet skickar inte din ritning någonstans. **Låter du en
AI-assistent läsa mappen går det den läser, även ritningen, till företaget bakom assistenten.** Kontrollera att du får dela
ritningen innan du gör det.

**Status: tidig testversion.** Delar av verktyget saknar data, se [LUCKOR.md](LUCKOR.md).
OpenElplan är ett hjälpmedel. Den som projekterar ansvarar för resultatet.

## Så fungerar det

```mermaid
flowchart LR
  subgraph IN["Du lägger in"]
    PDF["Arkitektens plan<br/>PDF, DWG, DXF"]
    FIRMA["firma.json<br/>din byrå och logotyp"]
  end
  BG["Bakgrund byggs"]
  RITA["Du placerar symboler<br/>i webbläsaren"]
  PL[("placering.json<br/>allt du gjort")]
  subgraph UT["Du får ut"]
    R["Ritning PDF och DXF"]
    M["Materiallista och objektlista"]
    IFC["IFC-modell"]
  end
  PDF --> BG --> RITA --> PL
  FIRMA --> R
  PL --> R
  PL --> M
  PL --> IFC
```

Fler scheman finns i [ARKITEKTUR.md](ARKITEKTUR.md).

## Reglerna bakom ritningen

Regler läggs i lager. Säger två lager olika om ett mått vinner det senare. Avviker ett mått från standarden säger programmet till.

```mermaid
flowchart TD
  A["Programmets grundregler<br/>följer med"]
  B["Standarder<br/>du köper dem och lägger in dem"]
  C["Din byrås egna regler"]
  D["Verksamheten<br/>förskola, restaurang …"]
  E["Beställarens krav"]
  F["Projektet och det enskilda rummet"]
  M[("Elmodellen<br/>höjder, placeringsmått och kontroller")]
  A --> B --> C --> D --> E --> F --> M
```

OpenElplan innehåller inga standardkrav i kontrollpunkterna. Du lägger in kraven själv. Med SS 437 01 02 och elinstallationsreglerna SS 436 40 00, som du köper från SEK, kan programmet kontrollera mycket mer. Utan dem arbetar det bara efter de regler som följer med. Programmet hämtar inga standarder själv.

Lägg dina regler i mappen `mina_regler/`, en fil per källa, till exempel `ss437.json`. Programmet hittar dem när det startar.
Säger två filer olika om samma kontrollpunkt vinner filen sist i namnordningen.
Mappen skrivs inte över vid uppdatering och kommer aldrig med till GitHub. Påhittat exempel:

```json
{"punkter": [{"id": "KOK-2", "text": "Diskmaskin: uttag i skåpet bredvid.", "hojd_mm": 450, "status": "forebild"}],
 "regler": [{"id": "avstand.uttag_innerhorn", "vad": "matt", "varde": 200}]}
```

## Prova själv (Windows)

Det kostar ingenting och kräver ingen AI.

1. Installera [Python](https://www.python.org/downloads/windows/), 3.12 eller nyare (provat med 3.14). Hämta
   **Python install manager**, dubbelklicka på filen och välj **Install**. Har du redan Python, hoppa över det här.
2. Hämta OpenElplan (knappen **Code** → **Download ZIP**). Högerklicka på filen och välj **Extrahera alla**.
3. Dubbelklicka på `starta.bat` i den uppackade mappen. Windows kan varna för en nedladdad fil: **Mer information** →
   **Kör ändå**. Första gången hämtas det programmet behöver, i mappen `.venv`.

Webbläsaren öppnar ett påhittat exempelprojekt. Välj **Färdig lägenhet** i listan överst för att se en lägenhet med el och
ledningar. En ruta, **Kom igång**, tar dig genom fem steg. Din egen ritning läser du in med knappen
**Nytt projekt (PDF, DWG eller DXF)**. För en PDF måste skalan stämma: programmet läser den ur ritningens text när den
står där, annars skriver du in den ur namnrutan. Kontrollera gärna mot ett känt mått. PDF och DXF läses direkt. För DWG hämtar `starta.bat` själv det fria programmet
[LibreDWG](https://www.gnu.org/software/libredwg/) (GPL) första gången. Låt det svarta fönstret vara öppet så
länge du arbetar.

**Kommandon längre ned** skrivs `python …`. I Windows efter `starta.bat` skriver du `.venv\Scripts\python` i stället,
till exempel `.venv\Scripts\python elplan/elplan.py --projekt projekt/lagenhet/elplan_projekt.json --kontroll`.

Mac (inte provat) och Linux (bara det automatiska starttestet): `pip install -r requirements.txt` och `python elplan/elplan.py`.

## Vad programmet kontrollerar, och vad du gör själv

Programmet är ett ritverktyg för den som projekterar el. Det ersätter inte behörighet eller egenkontroll. **Att det inte
klagar betyder inte att ritningen är rätt**, bara att de regler det har inte träffar något.

Efter varje export jämför **följdkontrollen** elen med förra exporten och säger vad som blivit sämre längs kedjan rum,
kabel, grupp, jordfelsbrytare, central och matning:

| Ord | Betyder |
|---|---|
| räcker | det som behövs ryms inom det som finns, för just det ledet (till exempel kabellängden mot utlösningen) |
| räcker inte | det behövs mer än det finns |
| vet inte | en uppgift saknas, så ledet är inte prövat |

**Lösa trådar** (knappen på sidan) är sådant som saknas eller inte är avgjort, inte ledningar.

Det här får du kontrollera själv: säkring mot kabelarea så länge du inte lagt in en kabeltabell, spänningsfall vid
verklig last, selektivitet, kortslutningsström, ljus, matarkablarnas längd, plats i schakt och på stegar, och att uttag
och lamputtag fortfarande sitter rätt när arkitekten flyttat ett **fönster** (programmet vet inte vad ett fönster är).

Får du en ny ritning: använd **Byt underlag**, och läs frågorna som visas efteråt.

## Låt en AI göra jobbet

En vanlig webbchatt räcker inte: assistenten måste kunna läsa filer och köra kommandon på din dator. Det kan till exempel

- [Claude-appen](https://code.claude.com/docs/en/desktop-quickstart), fliken **Code** (kräver betalt abonnemang),
- [Codex i ChatGPT-appen](https://developers.openai.com/codex/app/windows) (ingår i betalda abonnemang som Plus).

Bara Claude är provat. Uppgifterna om abonnemang är kontrollerade i december 2026.

Öppna den uppackade mappen i assistenten och skriv:

> Läs AGENTS.md, starta OpenElplan och hjälp mig att lägga upp ett projekt ur min ritning.

Assistenten kan lägga in rum och uttag. Du ser och rättar i webbläsaren.

Det assistenten lär sig om dig sparas i `mitt_trad/` (tom mall: `trad_mall/`). **Mappen säkerhetskopieras inte av sig
själv.** Vad du ska ta med vid en ny version står under [Dina filer](#dina-filer).

## Jag vill …

| Jag vill … | Gör så här |
|---|---|
| lära mig programmet | knappen **Kom igång** |
| börja på en ny ritning | **Nytt projekt (PDF, DWG eller DXF) …** |
| byta till arkitektens nya revision | **Byt underlag**, sedan **Vad ändrades i underlaget?** |
| se vad som inte är kopplat | **Lösa trådar** |
| se blad och kopplingar | **Översikt** |
| rätta något på en utskriven ritning | **Granskning** (i en terminal: `python elplan/granskning.py`) |
| se vilka regler som styr | **Regler i modellen**, egna regler i `mina_regler/` |
| få ritning och förteckningar | **Exportera DXF, PDF och material** |
| lämna ut | **Till granskning**, sedan **Till leverans** |
| se alla kommandon | `python elplan/elplan.py --help` |

Övriga dokument: [AGENTS.md](AGENTS.md) (för AI-assistenten), [ARKITEKTUR.md](ARKITEKTUR.md) (hur programmet är byggt),
[KATALOGER.md](KATALOGER.md) (produktkataloger och ljusfiler), [STANDARDER.md](STANDARDER.md) (egna standarder),
[LUCKOR.md](LUCKOR.md) (vad som saknas), [INTERNATIONELLT.md](INTERNATIONELLT.md) (utanför Sverige),
[CONTRIBUTING.md](CONTRIBUTING.md) (hjälpa till).

## Dina filer

Det här är ditt. Flytta med det när du hämtar en ny version:

- mapparna `mitt_trad/` (även egna symboler), `mina_regler/`, `mina_projekt/` och dina egna mappar i `projekt/`
- `min_projektmall.json`, `elplan/firma.json`, `elplan/logotyp.png`
- `elplan/serier_egna.json`, `elplan/kabeltabeller_egna.py` och dina ljusfiler i `elplan/ljusdata/` och mappen `mina_kataloger/`
- det du själv fyllt i: katalogfilerna `elplan/*_katalog.json` och `armaturtyper.json`, `normprodukter.json`, `produkter.json`,
  `regler.json`, `rumsregler.json`, `rumschecklistor.json`, `rumsrecept.json`, `rumsinnehall.json`
- databas- och navfiler, om du lagt dem i programmappen

## Två användare på var sin dator

Programmet körs på den enas dator, och båda ritar i samma projekt. Ändringarna slås ihop. Har båda ändrat samma sak gäller
den som sparar sist. Den andra når programmet genom en tunnel, till exempel Tailscale eller Cloudflare Tunnel med Access:

    python elplan/elplan.py --adress elplan.exempel.se

**Programmet har ingen egen inloggning.** Sätt aldrig upp tunneln utan en inloggning framför: den som når adressen kan läsa och
ändra allt i dina projekt. Filerna skrivs på datorn där programmet körs, så dela projektmappen (en synkad molnmapp) om den
andra ska ha PDF:erna. Byter en projekt byter båda.

## Databas, flera projekt och flera användare

Med en databas sparas varje ändring med vem och när, en tidigare version kan läggas tillbaka (knappen Historik) och du kan fråga
över alla projekt. Ritningsfilen finns kvar som förut. Lägg databasen på en lokal disk, inte i en synkad mapp.

    python elplan/elplan.py --databas C:/elplan/elplan.db

För flera användare och projekt finns ett nav. Var och en loggar in med en egen nyckel och är ägare, ritar eller bara läser:

    python elplan/nav.py --fil C:/elplan/nav.json projekt villan <sökväg till elplan_projekt.json>
    python elplan/nav.py --fil C:/elplan/nav.json anvandare anna
    python elplan/nav.py --fil C:/elplan/nav.json ge anna villan agare
    python elplan/nav.py --fil C:/elplan/nav.json kor

Navet lyssnar bara på den egna datorn. Utifrån nås det genom en tunnel (`--adress`). Den som får rita kan läsa det projektet helt
och skapa filer i dess mapp. Postgres/Supabase finns förberett (`lagring_pg.py`, `databas_postgres.sql`) men är **inte provat**.

## Dina uppgifter i namnrutan

Kopiera `elplan/firma.exempel.json` till `elplan/firma.json` och fyll i. Lägg eventuell logotyp
som `elplan/logotyp.png`. Båda filerna stannar på din dator.

## Vad som fungerar

Hur delarna hänger ihop: [ARKITEKTUR.md](ARKITEKTUR.md).

| Provat | Finns, inte provat | Vilande |
|---|---|---|
| Läsa in PDF-, DWG- och DXF-underlag |  | TB i Word |
| Placera och gruppera | Ljus- och nödljusberäkning (kräver rumsmodell) | Mall för nytt uppdrag |
| Export till PDF och DXF, materiallista | Egenkontroll, krav (kräver projektfiler) | Armaturtyper |
| IFC-export (`pip install ifcopenshell`) | DIALux-styrning, selektivitet (kräver egna data) | |
| Frågor om saknade mått, jämförelse med nytt underlag | Dörrkoppling, rumsrecept (kräver PDF-underlag) | |
| Kabelberäkning (med egna tabellvärden) | Enlinjeschema, ställverk (katalogen är tom), eldragningsförslag | |

IFC-exporten skriver IFC 2x3 med typobjekt, rum och kretsar. Objekt utan höjd tas inte med, apparaternas mått är
schabloner och ledningar saknas. Kabelstegar följer med. Uppsättningen «BIP» får `StoreyName` (våningens namn) och BIP-koden som `Typkod`; BSAB-koden anges i projektfilen under `ifc.bsab`. Exporten redovisar det som inte kom med. Väggar tas med om projektfilen har `"ifc": {"vaggar": true}`.

3D-visaren hämtar ett bibliotek från nätet och kräver internet. Kataloger och ljusfiler: [KATALOGER.md](KATALOGER.md).
Standarder: [STANDARDER.md](STANDARDER.md).

Vad som ingår och inte: [LUCKOR.md](LUCKOR.md).

## Metadata

Klicka på ett objekt i ritningen: rutan **Metadata** till höger visar allt som hör till det, med förklaring när du
håller muspekaren över en rad, och så som det står i filen.

Varje export skriver `<namn>_metadata.json` enligt `elplan/metadata_schema.json` (version `elplan-metadata/3`):

| Del | Innehåll |
|---|---|
| `projekt` | fast id (i `projekt_id.txt` bredvid placeringen), namn, plan, enhet, kodsystemens utgåvor |
| `typer` | per typ och montage: namn, BIP, BSAB, ATL-radnummer och hur säkra de är |
| `grupper` | säkring, kabel, matar |
| `rum` | namn och kontur |
| `objekt` | id, nyckel (projekt-id/objekt-id), ny eller befintlig, grupp, rum, läge, höjd och varifrån den kommer, tillverkare, artikelnummer och E-nummer, rumsnummer, central, systemkod, styrning, `bip_egenskaper`; linjer med punkter och längd |

`null` betyder att uppgiften saknas. Osäkra koder ligger i `bsab_kandidater` och `atl_kandidater`, aldrig i de fastlagda fälten.
DXF-filens entiteter bär objektets id och projekt-id (XDATA, `ELPLAN`), och IFC-filen har samma id. Befintliga objekt har inget id.

### I IFC-filen

| Uppsättning | Innehåll |
|---|---|
| `BIP` | det svenska beställare läser, med deras namn: `TypeID`, `BSABe`, `BSABwr`, `ObjectID`, `SpaceName`, `SpaceNumber`, `StoreyName`, `Central`, `Gruppnamn`, `SystemName`, `StatusConstruction`, `Manufacturer`, `ArticleNumber` (E-nummer) med flera |
| `Pset_ManufacturerTypeInformation` | IFC:s standard: `Manufacturer` och tillverkarens `ArticleNumber` |
| `Koder` | ATL-radnummer, möjliga koder och om en kod bara är ett förslag |
| klassifikation | BIP och BSAB som `IfcClassificationReference` |

Sidan, JSON-filen och IFC-filen hämtar värdena ur samma post, så att de inte kan säga olika.

### Var filerna hamnar

Varje nytt projekt blir en mapp i `mina_projekt/` med samma undermappar, och en `LÄS MIG.md` som säger vad som ligger var.

| Vad | Mapp i projektet |
|---|---|
| Arkitektens ritning (PDF, DWG eller DXF) | `3 Projektgemensamt/33 Underlag` |
| Programmets arbetsfiler, det du ritat | `4 Genomförande/43 CAD/Modell` |
| Utskrifter från Exportera | `4 Genomförande/43 CAD/Tilläggsfiler` |
| Till granskning | `5 Granskning/Intern Granskning` |
| Till leverans | `6 Leverans/<datum> …` och en zip-fil |

**Till granskning** och **Till leverans** skriver en PDF per handling. Första leveransen sätter ritningens stämpeldatum,
och en tidigare leveransmapp ändras aldrig.
Skedet står överstruket i namnrutan tills statusen är Godkänd (`--status Godkänd`). Vill du ha en annan struktur: kopiera `elplan/projektmall.json` till
`min_projektmall.json` överst i repot (bredvid mappen `elplan/`, inte i den) och ändra där. Projekt som redan finns flyttas inte.

### Regler i modellen

Knappen **Regler i modellen** visar vad som gäller i varje rum, även innan något är ritat: höjder, mått och krav, med källa.
Rummen ska vara ritade med verktyget Rum och ha ett namn eller en rumstyp.
Den öppna versionen har inga standardtexter: punkterna står tomma tills du fyller i dem.

### Exempelprodukter

För några symboler (i metadatarutan) och för dosor, slang och kabel (i materiallistan) går det att välja en exempelprodukt.
De står i `elplan/produktexempel.json`, kontrollerade på [E-nummersök](https://www.e-nummersok.se/) med länk och datum.
Det är ingen katalog och inget fylls i av sig självt.

### Vad saknas för beställaren?

Välj **Beställare** i metadatarutan (Locum eller Göteborgs stad). Då står det vad som saknas på objektet och på hela
ritningen, vad som fylls i först till relationshandlingen och vad beställaren kräver som programmet inte har. Listorna
ligger i `elplan/metadata_falt.json` med källa och datum. De är utdrag: läs beställarens egna handlingar för det
aktuella uppdraget.

`BSABe` (teknikområdets BSAB-kod) följer inte med programmet. Ange dina koder i projektfilen:
`"ifc": {"bsab": {"el": "…", "tele": "…", "kanalisation": "…"}}`.

## BIP, BSAB och ATL

Materiallistan, objektlistan, IFC:n och `_metadata.json` har BIP-kod, BSAB-kod och ATL-radnummer. BIP och BSAB kommer ur
BIM Alliances BIP-fil (MIT), se `elplan/koddata/KALLOR.txt`. För ATL följer bara radnumren med, som förslag: listan och
tiderna får du från rättighetsinnehavarna.

## Beräkningar direkt

- **Kabel per grupp:** `elplan/elplan.py --projekt <projektfil> --gruppkabel` räknar utlösning (C-kurva) och spänningsfall vid full säkringsström. Utan din
  kabeltabell räknas resistansen ur resistiviteten och **strömtåligheten kontrolleras inte**.
- **Ljus:** `elplan/elplan.py --projekt <projektfil> --ljusrum` (kräver `pip install numpy`) räknar lux på ritade rum med **påhittade armaturer**. Talen gäller ingen verklig armatur; byt i
  `elplan/ljus_auto.py` eller lägg in ljusfiler i projektfilen.
- **Selektivitet:** kräver tillverkarens tabeller, se `KATALOGER.md`.

## Lagernamn enligt SB 11

Vid export kan DXF:ens lager namnges enligt uppbyggnaden i SB 11 (till exempel `E-63----EB-`): rutan «Lager enligt SB 11
i DXF», eller `--export --sb11`. Översättningen står i `elplan/sb11_lager.json`. Den bygger på öppna beställarkrav, inte på
själva boken: stäm av mot beställarens lagerlista före leverans.

## Gatu- och utebelysning: swelux.ai

[swelux.ai](https://swelux.ai/) är en fristående webbtjänst som räknar gatubelysning enligt EN 13201. Den ingår inte i
OpenElplan, men den går bra att använda tillsammans med det.

**Så fungerar det.** Du beskriver gatan: körfält, bredd, vägyta, stolpar, höjd, avstånd och belysningsklass. Tjänsten
räknar, säger vad som inte uppfyller klassen, jämför armaturer ur sin katalog och kan söka fram bästa stolpavstånd.
Gratisplanen omfattar gatuprojekt, beräkningar och PDF-rapport. Varje beräkning räknas mot en månadskvot.

**Så använder du det.**

- I webbläsaren: skapa ett konto på [swelux.ai](https://swelux.ai/).
- Claude: lägg till [Swelux ur kopplingskatalogen](https://claude.ai/directory/swelux) och logga in.
- ChatGPT och andra assistenter: se [swelux.ai/ai](https://swelux.ai/ai). MCP-adressen är `https://swelux.ai/mcp`.

Säg sedan till assistenten, till exempel: «Räkna gångvägen i Swelux, stolpar 6 m, klass P2.» Stolparnas läge förs in på
planen i OpenElplan. Gratisplanen har gatuprojekt: en parkering kan där bara räknas ungefärligt, som ett spann mellan två
stolpar.

Utan Swelux räknar `elplan/ljus_ute.py` lux på marken ur armaturens LDT-fil. Det prövar ingen belysningsklass.

## Prova inläsningen på dina ritningar

```
python elplan/provkor_ritningar.py <mapp med DWG/DXF>
```

Du får en tabell och en förhandsbild per ritning i `<mapp>/provkorning`. Titta på bilderna: en fil kan läsas utan fel
och ändå bli tom. DWG kräver [LibreDWG](https://www.gnu.org/software/libredwg/), som `starta.bat` hämtar i Windows.

`exempel/testritningar/` har små egenritade DXF-filer som återger fel vi sett i riktiga underlag (hus i
kartkoordinater, meter som enhet, block i block, saknad referensfil). Testet: `python elplan/test_cad_import.py`.
Hittar du en ritning som går fel: rita en liten fil som ger samma fel, hellre än att skicka originalet. Arkitekten
har rätten till sin ritning.

## Hjälp till

Se [CONTRIBUTING.md](CONTRIBUTING.md). Fel och önskemål lämnas under **Issues**.

## Licens

© 2026 Fredrik Arvidsson, [SBKB – Södra Bohusläns konsultbyrå](https://sbkb.se)

[AGPL-3.0](LICENSE). Du får använda, ändra och sprida OpenElplan, även i betalda uppdrag. Sprider du en
ändrad version, eller erbjuder den som tjänst över nät, ska du visa din källkod under samma licens.
Ritningar och förteckningar du gör med OpenElplan är dina.
