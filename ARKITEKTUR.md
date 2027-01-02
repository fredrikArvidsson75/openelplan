# Hur OpenElplan hänger ihop

## Arbetsgången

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

## Delarna

```mermaid
flowchart TB
  WEB["Webbläsaren<br/>index.html"] <--> SRV["Servern på din dator<br/>elplan.py"]
  SRV --> UND["Underlag<br/>cad_import, strak"]
  SRV --> EL["El<br/>belastning, enlinje, huvudledning, stallverk"]
  SRV --> LJUS["Ljus<br/>ljusberakning, ljus_*, nodljus"]
  SRV --> KONT["Kontroll<br/>egenkontroll, krav, littera"]
  SRV --> D3["3D<br/>ifc_arbetsmodell, ifc_vy"]
  KAB["Kabelberäkning<br/>kabelmotor"] --> SRV
  EGNA[/"kabeltabeller_egna.py<br/>dina tabellvärden"/] --> KAB
  KATALOG[/"Mina kataloger: ljusfiler och<br/>produktlistor du läser in"/] --> EL
  KATALOG --> LJUS
  REGLER[/"Regler och checklistor"/] --> KONT

  classDef egen stroke-dasharray: 5 5
  class EGNA,KATALOG egen
```

Streckade rutor är sådant du själv lägger till.

## Mått, rum och nya underlag

```mermaid
flowchart LR
  BG["Bakgrund"] --> MATT["Dörrar, rum, mått<br/>skap, forutsattningar"]
  REGLER[/"regler.json, produkter.json"/] --> PLAC["Lägen och höjder<br/>utplacering, regler"]
  MATT --> PLAC --> PL[("placering.json")]
  RECEPT[/"Recept och rumsinnehåll<br/>recept, rumsinnehall"/] --> PL
  MATT --> FR["Frågor till arkitekt<br/>och beställare"]
  BG --> BEV["Jämförelse med sparat läge<br/>underlagsbevakning"]
  PL --> BEV
  BEV --> FR
  BEV -->|flyttar det tydliga| PL

  classDef egen stroke-dasharray: 5 5
  class RECEPT egen
```
