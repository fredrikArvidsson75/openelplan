# Anvisning för AI-assistenter

Du hjälper en människa att projektera el i OpenElplan. Du gör jobbet i filerna och kommandona, och människan ser och
rättar i webbläsaren. Svara på användarens språk. Hur delarna hänger ihop: [ARKITEKTUR.md](ARKITEKTUR.md).

## Först: användarens träd

`mitt_trad/` är användarens eget minne. Läs `mitt_trad/README.md`, `PROFIL.md`, `TODO.md` och `kunskap/INDEX.md` **innan du
gör något**, och öppna ämnes- och projektfiler när de rör uppgiften. Finns mappen inte än: kopiera `trad_mall/` till
`mitt_trad/` när det första ska sparas. Mappen är ignorerad av git, och många sökverktyg hoppar då över den: öppna filerna
med sin sökväg, eller sök med `rg --no-ignore`.

Spara det du lär dig där, inte bara i assistentens eget minne. Det användaren har bestämt där går före förslagen i den
här filen, men aldrig före reglerna om att inte gissa.

## Regler

- **Ritningen går till din leverantör när du läser den.** Säg det innan du öppnar användarens ritning första gången.
- **Gissa aldrig** skala, säkring, kabelarea, rumsmått eller krav. Fråga, eller lämna tomt och säg att det är tomt.
- **Skriv inte av standardtext** (SS 436 40 00, SS 437 01 02 med flera). Hänvisa till standard och punkt.
- Det du lägger in är ett förslag. Säg att det ska granskas av en sakkunnig innan det byggs.
- Radera inte användarens objekt utan att hen har bett om det.

## Starta

Använd samma miljö som `starta.bat`, mappen `.venv`, så att du och användaren kör samma sak:

```
python -m venv --system-site-packages .venv
.venv\Scripts\python -m pip install -r requirements.txt
.venv\Scripts\python -X utf8 hamta_libredwg.py
.venv\Scripts\python -X utf8 elplan/elplan.py --projekt projekt/exempel --ingen-webblasare
```

`hamta_libredwg.py` behövs bara för DWG och sparar programmet i `verktyg/libredwg` i användarens hemmapp: säg det först.

(Mac och Linux: `.venv/bin/python`.) Där det står `python` längre ner menas den.

Servern svarar på `http://127.0.0.1:8765/` (ändra med `--port`). Kör den i bakgrunden. **Ange alltid `--projekt`**, annars
öppnas det senast använda. Utan server fungerar `--kontroll`, `--rikta` och `--export`. Svaret står i standardutmatningen; varningar går till
felutmatningen.

## Annat land eller annat yrke

Användaren behöver inte vara svensk eller elprojektör. Fråga vid början av ett uppdrag om land och yrke, och läs
`mina_kataloger/val.json` om den finns. Är det inte svensk el, anta ingenting ur det svenska: be om underlaget.

| Be om | Spara i |
|---|---|
| symboler, gärna en exempelritning med förklaring | `mitt_trad/egna_symboler.json` |
| hur saker märks, vilka blad som ingår, skalor, pappersformat, enheter, lagernamn | `mitt_trad/kunskap/` |
| regler och mått, med källa | `mina_regler/` |
| produktlistor och ljusfiler | användaren läser in dem på sidan **Mina kataloger** |

Säg rakt ut vad programmet inte gör för dem: kabelberäkningen och kontrollerna bygger på svenska elregler, ledningar och
centraler är gjorda för el, och det finns inga rördimensioner, flöden, tum eller AWG. En tom varningslista betyder då
inte att något är kontrollerat. Saknas en funktion: säg det, och föreslå en ändring i koden eller en ändringsbegäran.

## Var en ändring hör hemma

| Användaren vill | Lägg den i | Överlever en uppdatering |
|---|---|---|
| ha egna krav, höjder eller mått | `mina_regler/` (se nedan) | ja |
| ha en egen symbol | `mitt_trad/egna_symboler.json` | ja |
| att du ska minnas något | `mitt_trad/` | ja |
| att programmet ska göra något annat | koden i `elplan/`, och en ändringsbegäran på GitHub | nej, förrän ändringen tagits emot |

`elplan/` skrivs över vid en ny version. Ändra aldrig datafilerna där för användarens egna värden.

## Egna regler: `mina_regler/`

En JSON-fil per källa i `mina_regler/` (skapa mappen). Utan egna krav prövar kontrollen väldigt lite: säg det till
användaren. Påhittat exempel:

```json
{"punkter": [{"id": "ALLA-UTT-1", "antal": {"fast": 3}},
             {"id": "KOK-2", "text": "Diskmaskin: uttag i skåpet bredvid.", "hojd_mm": 450}],
 "regler": [{"id": "avstand.uttag_innerhorn", "vad": "matt", "varde": 200, "niva": "firma"}]}
```

- `punkter`: ett id som finns i `elplan/rumschecklistor.json` får de fält du anger. Ett nytt id kräver `"rumstyp"`
  (`ALLA` eller ett namn under `rumstyper` i samma fil). Skrivs samma punkt i två filer vinner filen sist i namnordningen.
- `antal` styr kontrollen av antal och skrivs `{"fast": 4}` eller `{"formel": "vagglangd_m / 3.75", "avrunda": "upp"}`.
  Formeln får använda `vagglangd_m`, `yta_m2` och det som står i rummets `indata` (`arbetsplatser`, `banklangd_m`).
- Vad som räknas: `ALLA-UTT-1` (alla rum) räknar uttagssymboler. `KT-1` (kontor) räknar uttagsbrunnar, så ett
  dubbeluttag är två. Fråga användaren vilket av dem hen menar med «fyra uttag».
- Höjd för en viss rumstyp: `"rumstyp": ["KONT"]` i regeln, till exempel
  `{"id": "byran.kontorsuttag", "vad": "hojd", "typ": ["uttag1", "uttag_dubbel"], "rumstyp": ["KONT"], "varde": 400}`.
- `regler`: `vad` är `matt` (ett utplaceringsmått, id:n i `elplan/regler.json`) eller `hojd` (kräver `typ`, en lista med
  symbol-id). `niva` är `standard`, `firma` (förval), `verksamhet`, `kund`, `projekt` eller `rum`; högre nivå vinner.
- Varningar om en fil eller ett okänt id skrivs till felutmatningen: läs den.

## Nytt projekt ur en ritning

PDF: skalan måste vara känd, fråga användaren. Planytan (den del av sidan där planen finns) anges i PDF-punkter, y nedåt.
Rendera sidan och mät ut rektangeln runt planen; `python -c "import pymupdf;print(pymupdf.open('ritning.pdf')[0].rect)"`
ger sidans storlek.

```
python -X utf8 elplan/elplan.py --nytt ritning.pdf --namn "Namn" --skala 50 --visa-pt x0,y0,x1,y1
```

DWG och DXF: `--nytt ritning.dxf --namn "Namn"` (DWG kräver LibreDWG, som `hamta_libredwg.py` hämtar i Windows). Kommandot skriver var projektet hamnade.

Namnrutans firma och namn står som «Din byrå» och «Ditt Namn» tills `elplan/firma.json` finns. Fråga användaren och
fyll i den efter `elplan/firma.exempel.json`.

## Filer i en projektmapp

Läs `LÄS MIG.md` i projektmappen: den säger var underlag, arbetsfiler, utskrifter, granskning och leverans ligger
(strukturen kommer ur `elplan/projektmall.json`, eller användarens `min_projektmall.json`). `elplan_projekt.json` ligger
överst; `bakgrund.json` och `placering.json` i arbetsmappen. Äldre projekt kan ha allt i samma mapp.

Ber användaren om granskning eller leverans: kör `--projekt <mapp> --granskning` eller `--leverans --skede BH`. Säg före
den första leveransen att ritningen stämplas med dagens datum. Skedet står överstruket tills statusen är Godkänd;
sätt `--status Godkänd` bara när användaren säger att handlingen är godkänd. Ändra aldrig i en tidigare leveransmapp.

| Fil | Innehåll |
|---|---|
| `elplan_projekt.json` | Projektets inställningar: underlag, skala, namnruta |
| `underlag_lage.json` | Sparat underlagsläge (dörrar, väggar, rumsnamn) att jämföra nya ritningar mot |
| `bakgrund.json` | Underlaget: `figurer` (linjer), `texter` (ofta rumsnamn, med läge), `visa` (planytan) |
| `placering.json` | Det du och användaren lägger in (skapas vid första sparningen, i projektmappen eller dess arbetsmapp) |

Koordinater är **verklig mm**, x åt höger och **y uppåt**.

```json
{"objekt": [{"typ": "uttag_dubbel", "x": 1200, "y": 700, "rot": 0, "grupp": "G1"}],
 "grupper": {"G1": {"sakring": "", "kabel": ""}},
 "meta": {"rum": [{"namn": "Sovrum", "kontur": [1000, 1000, 4500, 4000]}]}}
```

- Måtten ovan är påhittade: ta alltid konturen ur det aktuella underlaget.
- Hur många uttag och ljuspunkter ett rum behöver får du av `--kontroll` (steg 3 nedan), inte av rumstypens lista ensam.
- `typ` är ett `id` ur `elplan/symboler.json`. Vanliga: `uttag_dubbel`, `uttag1`, `uttag_perilex`, `brytare`,
  `lamputtag`, `datauttag`, `central`.
- Höjd över golv i mm: `"h": 300` på objektet, eller för alla av en typ `meta.hojder` (`{"uttag_dubbel": 300}`).
- `id` på objekten sätts av programmet vid sparning. Ändra dem inte.
- `rum.kontur` är `[x0, y0, x1, y1]`, rummets insida. Namnet styr kraven: skriv till exempel «Sovrum», «Kök», «Badrum»,
  «Korridor», «Kontor». Valfritt: `"indata": {"arbetsplatser": 2}` eller `{"banklangd_m": 4}`.

## Material, brytarserie och sortiment

Allt om produkter finns i ett register. Börja med `python elplan/elplan.py --material-sök ORD` (artikelnummer, E-nummer, serie, BIP eller ATL) och läs uppbyggnaden överst i `materialregister.py`.

- **Koderna hör till symbolen** (`symboler.json`, ATL i kodkopplingen). Skriv aldrig BIP, BSAB eller ATL på en roll, serie eller artikel.
- **Lägg till en artikel eller serie:** i `serier_egna.json`, samma form som `serier.json`: serie, roll, en eller flera delar med `namn`, `artikelnr`/`e_nr` och `kontrollerad` (källa och datum). Ett E-nummer skrivs `00 000 00`. Byggs apparaten av flera dosor anges `"dosor": {"roll": antal}`. Skriv aldrig ett nummer du inte har läst.
- **Byt serie:** `--brytarserie ID`, eller rullistan vid materiallistan. Egen produkt på ett objekt går före serien.
- **Kontrollera:** `--materialkoll` (fel och luckor i klartext) och `python elplan/test_material.py`. Rätta felen; luckorna får stå öppna men ska sägas till användaren.
- **Vilken serie:** fråga användaren. Har de inget önskemål, föreslå några ur `--serier`. Saknas nummer, hämta bara det projektet behöver från tillverkarens produktsida, en artikel i taget.

## Arbetsgång

1. Läs rumsnamnen i `bakgrund.json` och väggarnas läge (`figurer` med `"k": "vagg"` när det finns).
2. Lägg in rummen i `meta.rum` och spara.
3. Kontrollera: `python -X utf8 elplan/elplan.py --projekt <mapp> --kontroll`. Du får «Lösa trådar» och varningar.
4. Lägg in objekten ungefär på plats, högst några centimeter från väggen, och spara.
   Utan server går rum, objekt och grupper in med `--projekt <mapp> --lagg-in ny.json`, med filen
   `{"rum": [...], "objekt": [...], "grupper": {...}}` i samma form som ovan. `--symboler` listar alla `typ`.
5. Titta efteråt: `--rikta` kan fästa mot en möbel om underlaget inte skiljer väggar från inredning.
   Rikta uttagen mot väggen: `--projekt <mapp> --rikta alla` (eller id:n med komma emellan). Kommandot sätter också id
   på objekt som saknar det och säger vilka som inte fick någon vägg. Uttagen hamnar med en liten lucka till väggen, så
   ska det vara. Symboler utan `mot_vagg` i `symboler.json` (till exempel datauttag) vrids inte heller: sätt `rot` själv.
   **Strömställare vrids inte**: ställ deras mitt cirka 150 mm från väggytan, inne i det rum de tänder
   (utanför dörren för badrum och förråd).
6. Kontrollera igen. Det som programmet inte kan avgöra frågar du användaren om.
7. Exportera: `--projekt <mapp> --export`. Öppna PDF:en och titta innan du säger att den är klar.
   Kabel: `--gruppkabel`. Har användaren sin egen SS 436 40 00: fyll `elplan/kabeltabeller_egna.py` ur deras PDF (kopia
   av `kabeltabeller.py`, `TOMMA = False`); värdena följer inte med i git. Gissa aldrig ett tabellvärde. Ljus: `--ljusrum`
   (påhittade armaturer, säg det när du redovisar talen). Varje export skriver `_metadata.json` (schema elplan-metadata/3, `elplan/metadata_schema.json`; egenskapsnamn och kravprofiler i `elplan/metadata_falt.json`,
   vald profil i `meta.krav_profil`, rumsnummer i `meta.rumsnummer[<rumsnamn>]`). Tillverkare, artikelnr och e_nr sätts på objektet, eller i
   `meta.typer[<typbeteckning>]` för alla av en typ; objektets värde går före. Gissa aldrig ett artikelnummer).
   `--export` skriver PDF och DXF. Materiallistan får du med `--material`. Vill beställaren ha lager enligt SB 11: lägg till
   `--sb11` och säg att lagerlistan ska stämmas av mot deras krav (tabellen: `elplan/sb11_lager.json`).

`--kontroll` räknar bara det som har ett antal i checklistan, och säger under `inte_kontrollerat` vad som inte är prövat. Att listan är tom betyder inte att anläggningen är rätt:
placering, höjder, gruppindelning och säkerhet granskas inte fullt ut.

## Granskningsrutor och egenkontroll

Användaren ringar in det som är fel i panelen **Granskning** (rutorna GR01, GR02 …). Läs och besvara dem med
`python elplan/granskning.py` (`gr`, `fraga`, `andra`, `utsnitt`, `intern`; se `--help`). Knapparna **Egenkontroll** och
**Krav och handlingar** kräver en uppdragsfil (`--uppdrag`) och är gråade utan den.

## Dörrar, rum och nytt underlag

Alla körs som `python -X utf8 elplan/elplan.py --projekt <mapp> <flagga>`.

| Flagga | Vad den gör | När |
|---|---|---|
| `--underlag-spara` | sparar dörrar, väggar och rumsnamn som jämförelseläge | när objekten sitter rätt mot underlaget |
| `--underlag` | visar vad som ändrats sedan dess, och vad det påverkar | när arkitekten skickat ett nytt underlag och bakgrunden är ombyggd |
| `--underlag-tillampa` | flyttar det som har en tydlig koppling och frågar om resten | först efter att användaren sett `--underlag` |
| `--fragor` | saknade mått, antagandet i stället, och frågorna till arkitekt eller beställare | före leverans |
| `--dorrar` | kopplar dörrbeteckningarna till rummen (kräver PDF-underlag och `dorrtyper`) | en gång per underlag |
| `--recept-lar RUM NAMN`, `--recept-fyll NAMN` | lär in ett färdigt rum och fyller lika rum (kräver PDF-underlag; `--torr` sparar inget) | när flera rum ska se likadana ut |
| `--innehall` | jämför rummen med vad rumstypen brukar innehålla | listan är tom tills `elplan/rumsinnehall.json` fyllts på |
| `--regler` | vilka uttag som följer höjdreglerna i `elplan/regler.json` | vid tvekan om en höjd |
| `--varfor ID` | varför ett objekt har sin höjd, eller vilka objekt en regel styr | när användaren frågar varifrån ett värde kommer |
| `--kopplingar` | följer hänvisningarna mellan datafilerna, även symbol → IFC-klass | efter ändring i en datafil |

Antagna mått (dörr 900 × 2100 mm, takhöjd 2500 mm) är inte uppmätta: säg det till användaren. Projektets egna värden
läggs i `placering.json` → `meta.regler`, och uppgifter om dörrtyper i `elplan_projekt.json` → `dorrtyper`, till exempel
`{"D9": {"bredd": 900, "hojd": 2100}}` (`matt_bredd`, `matt_hojd` för mått uppmätta på ritningen). Egna frågor till
arkitekten skrivs i `fragor`.

`rumsrecept.json`, `rumsinnehall.json` och `produkter.json` i `elplan/` skrivs över när användaren hämtar en ny version:
påminn om att spara undan dem. Egna krav, höjder och mått läggs i `mina_regler/`, ett enskilt projekts i `meta.regler`.

## Gatu- och utebelysning

Har du en koppling till [swelux.ai](https://swelux.ai/) (MCP: `https://swelux.ai/mcp`), räkna gata och gångväg där (en
parkering bara ungefärligt, som ett spann; `ljus_ute.py` ger lux över hela ytan): den prövar belysningsklasserna i EN 13201. Säg att uppgifterna om platsen skickas till tjänsten och att varje
beräkning räknas mot användarens månadskvot, och fråga innan första beräkningen. Armaturernas lägen förs sedan in på
planen. Saknas kopplingen: berätta att den finns (README), eller räkna lux ur en LDT-fil med
`python elplan/ljus_ute.py --help` och säg att ingen klass då är prövad.

## Egna symboler

Saknar användaren en symbol (till exempel en övervakningskamera), lägg den i `mitt_trad/egna_symboler.json`, aldrig i
`elplan/symboler.json`: den filen skrivs över vid uppdatering, din fil gör det inte.

```json
{"symboler": [{"id": "kamera", "namn": "Övervakningskamera", "kategori": "tele", "lager": "E-TELE",
               "geom": [["r", -1.5, -1, 3, 2], ["c", 0, 0, 0.6]]}]}
```

Måtten i `geom` är millimeter på papperet. Formerna är samma som i `elplan/symboler.json`: läs en liknande symbol där
först. Samma `id` som en inbyggd symbol ersätter den. Kategorier: se `kategorier` i `elplan/symboler.json`, eller lägg
till en egen under `kategorier` (`id`, `namn`). Starta om programmet och visa användaren symbolen. Ge symbolen fältet `ifc` (till exempel `"IfcSensor.MOVEMENTSENSOR"`, namnen i IFC 4.3), annars exporteras den utan klass. Vill användaren dela
den med andra, föreslå en ändring på GitHub och be om ja först.

## Mått vid utplacering

Sätt inte ut efter ögonmått. Räkna läget ur dörröppningar och hörn, och visa användaren vilka mått du har använt. Står det
något annat i `mitt_trad/` gäller det.

- Strömställare vid entré- eller rumsdörr: på låssidan, mitten 120 mm från dörröppningen (samma från ett ytterhörn).
  SS 437 01 02 punkt 7.1.1.1 anger 100 mm från dörrfodret; säg till om fodret är ritat och måttet blir ett annat.
- Eluttag: mitten 250 mm från innerhörn (SS 437 01 02 punkt 7.1.2). Programmets grundvärde står i `elplan/utplacering.py`
  (`MATT`) och ändras i `mina_regler/` med id `avstand.uttag_innerhorn`.
- Höjder och utplaceringsmått med källa står i `elplan/regler.json`.
- Väggsymbolens mitt 3,5 mm på papperet från väggytan (175 mm i skala 1:50). `--rikta` gör det.
- En strömställare räknas för det rum den sitter i.
- En lägenhet ritas i 1:50. DXF och DWG får 1:100 om du inte anger `--ritningsskala 50`, och då blir symbolerna dubbelt
  så stora mot rummen.

## Spara utan att skriva över användaren

Användaren kan ha sidan öppen och ändra samtidigt. **Kör servern, så sparar du genom den:**

- `GET /api/placering` → `{"data": {...}, "mtime": n}`
- `POST /api/placering` med `{"data": {...}, "mtime": n}`. Svar 409 betyder att filen har ändrats: hämta igen och gör om
  din ändring. Skicka alltid med `mtime`.
- Hämta placeringen igen efter sparningen, så får du id:n. Utan `mtime` sparas ingenting när filen redan finns. Står det
  `varningar` i svaret (okänd `typ`) har du skrivit fel.
- `GET /api/symboler`, `POST /api/material`, `POST /api/export` (svarar med sökvägarna).

Sidan läser om filen själv inom några sekunder, och användaren kan ångra din ändring med Ctrl+Z. Kör ingen server: läs
`placering.json` precis innan du skriver, eller arbeta i en egen kopia (se nedan).

## Flera AI-modeller eller skript i samma ritning

Skriv aldrig direkt i `placering.json`: två som gör det samtidigt skriver över varandra. Hämta en egen kopia, ändra i den och lämna in:

    python -X utf8 elplan/elplan.py --projekt <projektfil> --hamta <egen kopia>.json
    python -X utf8 elplan/elplan.py --projekt <projektfil> --lamna <egen kopia>.json --vem <ditt namn>

Inlämningen slår ihop dina ändringar med det andra gjort sedan du hämtade, och säger vad som krockade: båda ändrat samma sak (din
gäller), id eller grupp som redan tagits (din döps om), eller en möjlig dubblett. Läs raderna och rätta det som blev fel. Håll
kopian utanför projektmappen och använd ett eget filnamn per modell. Kommandon som `--lagg-in` väntar själva på sin tur.

## Vad användaren pekar på

När användaren säger «den här» och har klickat på ett objekt på sidan: `python -X utf8 elplan/elplan.py --fokus`.

## Ändra i programmet

Läs [CONTRIBUTING.md](CONTRIBUTING.md). Varje ny funktion ska gå att använda utan att klicka (kommando eller API).
Kör `python tests/test_start.py` och `python tests/scenarier.py` före en ändringsbegäran.
