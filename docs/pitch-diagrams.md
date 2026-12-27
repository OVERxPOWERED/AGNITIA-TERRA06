# TERRA — Pitch & Presentation Diagrams

Diagrams for the pitch deck (see [`pitch-deck-outline.md`](./pitch-deck-outline.md)). Every diagram has a slide-ready image in [`images/pitch/`](./images/pitch/) (SVG for vector, PNG for PowerPoint/Keynote).

**How these are produced**
- **Flow diagrams** are Mermaid blocks in this file (the source of truth). Edit them here, then run `python scripts/render_pitch_diagrams.py`.
- **Charts** (`03`, `05`, `08b`, `10`) are drawn from the evaluation artifacts by `scripts/make_pitch_charts.py`. **No metric is typed by hand**; the Mermaid diagrams contain no performance numbers.
- Charts `04`, `07b` and `09` are copied from [`jury-evidence/`](../jury-evidence/), which is built by `scripts/make_jury_evidence.py`.

| # | Diagram | Slide | Image |
|---|---|---|---|
| 1 | [Problem → solution](#1-problem--solution) | 2–3 | `01_problem_solution` |
| 2 | [TERRA in one picture](#2-terra-in-one-picture) | 3 | `02_terra_overview` |
| 3 | [Leak-free lead mapping](#3-leak-free-lead-mapping) | 8 | `03_lead_mapping` |
| 4 | [Forecast with uncertainty band](#4-forecast-with-uncertainty-band) | 5 | `04_forecast_vs_actual` |
| 5 | [Impact: backup, cost and DSM](#5-impact-backup-cost-and-deviation-charges) | 7 | `05a_impact_backup_cost`, `05b_dsm_savings` |
| 6 | [Alert → action → WhatsApp](#6-alert--action--whatsapp) | 6 | `06_alert_journey` |
| 7 | [Trust score explained](#7-trust-score-explained) | 6 | `07a_trust_explainer`, `07b_trust_vs_error` |
| 8 | [Dispatch decision logic](#8-dispatch-decision-logic) | 7 | `08a_dispatch_logic`, `08b_dispatch_example` |
| 9 | [Model comparison](#9-model-comparison) | 5 | `09_model_comparison` |
| 10 | [Multi-site scaling map](#10-multi-site-scaling) | 10 | `10_multisite_map` |
| 11 | [Data provenance](#11-data-provenance-whats-real-whats-virtual) | 10 | `11_data_provenance` |
| 12 | [Business model](#12-business-model) | 9 | `12_business_model` |
| 13 | [Roadmap](#13-roadmap) | 10 | `13_roadmap` |

---

## 1. Problem → solution

*Slide 2–3. The story slide: why forecasts matter, and what TERRA changes.*

```mermaid
%%{init: {"theme":"base","themeVariables":{"fontFamily":"FreeSans, Arial, Helvetica, sans-serif","fontSize":"17px","primaryColor":"#dce6df","primaryBorderColor":"#1d5a45","primaryTextColor":"#17251f","lineColor":"#4a5a52","clusterBkg":"#fbfbf7","clusterBorder":"#b8c4bd"},"flowchart":{"htmlLabels":true,"curve":"basis","nodeSpacing":40,"rankSpacing":50}}}%%
%% file: 01_problem_solution
flowchart LR
  subgraph TODAY["Without a good forecast"]
    direction TB
    A["Generation forecast<br/>is off"] --> B["Plant deviates from<br/>its submitted schedule"]
    B --> C["Outside the DSM band<br/>±5 % solar · ±10 % wind"]
    C --> D["Deviation penalties"]
    B --> E["Shortfall covered by<br/>fossil backup"]
    E --> F["Extra cost and CO₂"]
  end
  subgraph WITH["With TERRA"]
    direction TB
    G["Calibrated forecast<br/>+ uncertainty band"] --> H["Early alerts<br/>(Control Room + WhatsApp)"]
    G --> I["Battery dispatch<br/>advisor"]
    G --> J["Deviation Shield:<br/>revise schedule in time"]
    H --> K["Fewer penalties<br/>Less backup · less CO₂"]
    I --> K
    J --> K
  end
  TODAY ==> WITH
  classDef bad fill:#f6dcd5,stroke:#b5472f,color:#17251f;
  classDef good fill:#d3ebe5,stroke:#1f8a7d,color:#17251f;
  classDef win fill:#1d5a45,stroke:#1d5a45,color:#ffffff;
  class A,B,C,D,E,F bad;
  class G,H,I,J good;
  class K win;
```

---

## 2. TERRA in one picture

*Slide 3. The simplified architecture: inputs → forecast → four decisions → outcome. The full technical version is in [`system-architecture.md`](./system-architecture.md).*

```mermaid
%%{init: {"theme":"base","themeVariables":{"fontFamily":"FreeSans, Arial, Helvetica, sans-serif","fontSize":"17px","primaryColor":"#dce6df","primaryBorderColor":"#1d5a45","primaryTextColor":"#17251f","lineColor":"#4a5a52","clusterBkg":"#fbfbf7","clusterBorder":"#b8c4bd"},"flowchart":{"htmlLabels":true,"curve":"basis","nodeSpacing":35,"rankSpacing":60}}}%%
%% file: 02_terra_overview
flowchart LR
  subgraph IN["Inputs"]
    direction TB
    W["Weather forecasts<br/>Open-Meteo"]
    H["Plant generation<br/>history"]
    P["Plant profile<br/>solar · wind · battery · demand"]
  end

  CORE["<b>TERRA forecaster</b><br/>Calibrated digital twin<br/>+ LightGBM ensemble<br/>+ calibrated uncertainty band<br/>+ trust score<br/><i>24–48 h ahead, hourly</i>"]

  subgraph OUT["Decisions"]
    direction TB
    AL["<b>Alerts</b><br/>low · high · ramp<br/>deviation risk"]
    DI["<b>Dispatch advisor</b><br/>battery + backup plan"]
    DS["<b>Deviation Shield</b><br/>schedule vs DSM band"]
    WI["<b>What-if simulator</b><br/>test a change before acting"]
  end

  CH["Control Room (web)<br/>+ WhatsApp alerts"]
  WIN["Fewer penalties<br/>Less fossil backup<br/>Lower CO₂"]

  W --> CORE
  H --> CORE
  P --> CORE
  CORE --> AL
  CORE --> DI
  CORE --> DS
  CORE --> WI
  AL --> CH
  DI --> CH
  DS --> CH
  WI --> CH
  CH --> WIN

  classDef core fill:#1d5a45,stroke:#1d5a45,color:#ffffff;
  classDef win fill:#d3ebe5,stroke:#1f8a7d,color:#17251f;
  class CORE core;
  class WIN win;
```

---

## 3. Leak-free lead mapping

*Slide 8. Why our accuracy numbers can be trusted. This is a chart: [`images/pitch/03_lead_mapping.png`](./images/pitch/03_lead_mapping.png).*

![Leak-free lead mapping](./images/pitch/03_lead_mapping.png)

**Say it in one sentence:** *Every input the model sees was already knowable at the moment the forecast is issued: forecasts that were published before the issue time, history up to the issue time, and fixed calendar/sun geometry. Actual weather is never a feature.* (ADR-009)

---

## 4. Forecast with uncertainty band

*Slide 5. One real forecast against what happened, with the calibrated 80 % range.*

![Forecast vs actual](./images/pitch/04_forecast_vs_actual.png)

Source: [`jury-evidence/06_forecast_vs_actual_example.png`](../jury-evidence/06_forecast_vs_actual_example.png), from the held-out test period.

---

## 5. Impact: backup, cost and deviation charges

*Slide 7. What better forecasts are worth over the 179-day test period. Figures are read from `artifacts/evaluation/`.*

![Backup and cost](./images/pitch/05a_impact_backup_cost.png)

![DSM savings](./images/pitch/05b_dsm_savings.png)

> DSM charge rates in `config/dsm.yaml` are **illustrative** (`verify: true`); the chart carries that label.

---

## 6. Alert → action → WhatsApp

*Slide 6. One alert's journey, from forecast to a decision the operator can act on.*

```mermaid
%%{init: {"theme":"base","themeVariables":{"fontFamily":"FreeSans, Arial, Helvetica, sans-serif","fontSize":"16px","primaryColor":"#dce6df","primaryBorderColor":"#1d5a45","primaryTextColor":"#17251f","lineColor":"#4a5a52","actorBkg":"#1d5a45","actorTextColor":"#ffffff","actorBorder":"#1d5a45","signalColor":"#4a5a52","noteBkgColor":"#fff3d6","noteBorderColor":"#b0700f","noteTextColor":"#17251f","activationBkgColor":"#d3ebe5"},"sequence":{"mirrorActors":true,"messageAlign":"left","wrap":true,"width":190}}}%%
%% file: 06_alert_journey
sequenceDiagram
  autonumber
  participant F as Forecast engine
  participant A as Alert engine
  participant N as WhatsApp notifier
  participant O as Plant operator
  participant G as Load despatch centre

  F->>A: New forecast (every hour)
  A->>A: Compare forecast with the schedule already submitted (15-minute blocks)
  Note over A: 4+ blocks in a row outside the DSM tolerance band becomes a critical "Revise your schedule" alert
  A->>N: Critical alert (checked every 30 min, daily cap, no repeats)
  N->>O: WhatsApp: what, which source, when, what to do, window and value
  O->>G: Revises the schedule before the window starts
  Note over O,G: Deviation penalty avoided or reduced
  O->>A: Acknowledges the alert in the Control Room
```

---

## 7. Trust score explained

*Slide 6. "How do I know when to believe the forecast?"*

```mermaid
%%{init: {"theme":"base","themeVariables":{"fontFamily":"FreeSans, Arial, Helvetica, sans-serif","fontSize":"17px","primaryColor":"#dce6df","primaryBorderColor":"#1d5a45","primaryTextColor":"#17251f","lineColor":"#4a5a52","clusterBkg":"#fbfbf7","clusterBorder":"#b8c4bd"},"flowchart":{"htmlLabels":true,"curve":"basis","nodeSpacing":40,"rankSpacing":60}}}%%
%% file: 07a_trust_explainer
flowchart LR
  SIG["<b>Four signals, per forecast hour</b><br/><br/>Width of the uncertainty band<br/>Disagreement between models<br/>Lead time (how far ahead)<br/>How wrong recent forecasts were"]
  FIT["Weights fitted on validation data<br/>to predict the expected error<br/>(non-negative least squares)"]
  SC["Trust score<br/>0 – 100"]
  HI["High  ≥ 70"]
  ME["Medium  40 – 69"]
  LO["Low  &lt; 40"]
  UI["Trust ribbon + plain-English reason<br/>e.g. “models disagree”"]
  AL["Low-confidence alert:<br/>keep extra reserve"]

  SIG --> FIT --> SC
  SC --> HI --> UI
  SC --> ME --> UI
  SC --> LO --> UI
  LO --> AL

  classDef hi fill:#d3ebe5,stroke:#1f8a7d,color:#17251f;
  classDef me fill:#f8e8c6,stroke:#b0700f,color:#17251f;
  classDef lo fill:#f6dcd5,stroke:#b5472f,color:#17251f;
  classDef core fill:#1d5a45,stroke:#1d5a45,color:#ffffff;
  class HI hi;
  class ME me;
  class LO lo;
  class SC core;
```

**Does it work?** Lower trust really does mean bigger errors on the held-out test period:

![Trust vs real error](./images/pitch/07b_trust_vs_error.png)

Source: [`jury-evidence/08_trust_score_vs_real_error.png`](../jury-evidence/08_trust_score_vs_real_error.png).

---

## 8. Dispatch decision logic

*Slide 7. How the battery advisor turns a forecast into an hour-by-hour plan.*

```mermaid
%%{init: {"theme":"base","themeVariables":{"fontFamily":"FreeSans, Arial, Helvetica, sans-serif","fontSize":"17px","primaryColor":"#dce6df","primaryBorderColor":"#1d5a45","primaryTextColor":"#17251f","lineColor":"#4a5a52","clusterBkg":"#fbfbf7","clusterBorder":"#b8c4bd"},"flowchart":{"htmlLabels":true,"curve":"basis","nodeSpacing":30,"rankSpacing":45}}}%%
%% file: 08a_dispatch_logic
flowchart LR
  IN["<b>Inputs</b><br/><br/>Expected generation (median forecast)<br/>Pessimistic generation (low end of band)<br/>Demand to be served<br/>Battery size, efficiency, charge limits<br/>Costs: backup, curtailment, battery wear"]
  LP["<b>Linear program<br/>solved every run</b><br/><br/>Minimise backup cost<br/>+ curtailment penalty<br/>+ battery wear<br/><br/>Keep the energy balance<br/>and battery limits<br/>Keep a reserve for the<br/>next hour's shortfall"]
  Q{"Each hour:<br/>generation<br/>vs demand"}
  SUR["Surplus"]
  DEF["Deficit"]
  CHG["Charge the battery"]
  FULL["Battery full:<br/>curtail the rest"]
  DIS["Discharge the battery"]
  BAK["Still short:<br/>run backup power"]
  OUT["Hour-by-hour plan<br/>+ backup MWh, cost,<br/>CO₂ avoided"]

  IN --> LP --> Q
  Q -->|"more than demand"| SUR --> CHG
  Q -->|"less than demand"| DEF --> DIS
  CHG -->|"no room left"| FULL
  DIS -->|"battery at reserve"| BAK
  CHG --> OUT
  FULL --> OUT
  DIS --> OUT
  BAK --> OUT

  classDef core fill:#1d5a45,stroke:#1d5a45,color:#ffffff;
  classDef good fill:#d3ebe5,stroke:#1f8a7d,color:#17251f;
  classDef warn fill:#f8e8c6,stroke:#b0700f,color:#17251f;
  class LP core;
  class CHG,DIS good;
  class FULL,BAK warn;
```

**A real 48-hour plan** (replay run, issue time `2026-04-10T00:00Z`), read from `artifacts/runs/`:

![Dispatch example](./images/pitch/08b_dispatch_example.png)

---

## 9. Model comparison

*Slide 5. Six models on the same held-out test period. Solar is scored on daylight hours, wind on all hours.*

![Model comparison](./images/pitch/09_model_comparison.png)

Source: [`jury-evidence/03_model_comparison.png`](../jury-evidence/03_model_comparison.png). Chronos-2 is a comparison-only benchmark and is not served.

---

## 10. Multi-site scaling

*Slide 10 (vision). The same plant design, placed at eight Indian sites on live weather.*

![Multi-site map](./images/pitch/10_multisite_map.png)

Schematic positions (latitude/longitude, not a map of borders). Skill is from the pooled multi-site model on each site's held-out test period.

---

## 11. Data provenance: what's real, what's virtual

*Slide 10. Our honesty slide, framed as a strength.*

```mermaid
%%{init: {"theme":"base","themeVariables":{"fontFamily":"FreeSans, Arial, Helvetica, sans-serif","fontSize":"17px","primaryColor":"#dce6df","primaryBorderColor":"#1d5a45","primaryTextColor":"#17251f","lineColor":"#4a5a52","clusterBkg":"#fbfbf7","clusterBorder":"#b8c4bd"},"flowchart":{"htmlLabels":true,"curve":"basis","nodeSpacing":35,"rankSpacing":55}}}%%
%% file: 11_data_provenance
flowchart LR
  subgraph REAL["REAL"]
    direction TB
    R1["Weather forecasts and actuals<br/>Open-Meteo (CC BY 4.0)"]
    R2["Real Indian plant data<br/>solar plants · wind-turbine SCADA<br/>Grid-India demand · CEA capacity factors"]
    R3["Real location<br/>Dewas wind belt, Madhya Pradesh"]
  end
  CAL["Calibration<br/>fit the twin to real behaviour"]
  subgraph VIRT["VIRTUAL"]
    direction TB
    V1["Digital-twin plant<br/>40 MW solar + 50 MW wind + battery<br/>pvlib + windpowerlib + realism"]
    V2["Generation history<br/>produced by the twin"]
  end
  subgraph PROOF["HOW WE TEST"]
    direction TB
    T1["Time-based splits only<br/>never shuffled"]
    T2["Strict leak-free lead mapping"]
    T3["Numbers come only from<br/>the evaluation harness"]
  end
  SW["<b>Swap point</b><br/>a customer's real SCADA<br/>replaces the twin"]

  R2 --> CAL --> V1
  R1 --> V1
  R3 --> V1
  V1 --> V2
  V2 --> T1
  R1 --> T2
  T1 --> T3
  T2 --> T3
  V2 -.-> SW

  classDef real fill:#d3ebe5,stroke:#1f8a7d,color:#17251f;
  classDef virt fill:#f8e8c6,stroke:#b0700f,color:#17251f;
  classDef proof fill:#e7e3f5,stroke:#6e5fb8,color:#17251f;
  classDef swap fill:#1d5a45,stroke:#1d5a45,color:#ffffff;
  class R1,R2,R3 real;
  class V1,V2 virt;
  class T1,T2,T3 proof;
  class SW swap;
```

> The plant is a **virtual digital twin at a real location**, calibrated on real data. It is not a real operator's telemetry.

---

## 12. Business model

*Slide 9. All pricing and market figures are hypotheses (see [`business-case.md`](./business-case.md)); label them "illustrative" on the slide.*

```mermaid
%%{init: {"theme":"base","themeVariables":{"fontFamily":"FreeSans, Arial, Helvetica, sans-serif","fontSize":"17px","primaryColor":"#dce6df","primaryBorderColor":"#1d5a45","primaryTextColor":"#17251f","lineColor":"#4a5a52","clusterBkg":"#fbfbf7","clusterBorder":"#b8c4bd"},"flowchart":{"htmlLabels":true,"curve":"basis","nodeSpacing":30,"rankSpacing":55}}}%%
%% file: 12_business_model
flowchart LR
  subgraph WHO["Who pays"]
    direction TB
    C1["Plant owners / IPPs<br/>avoid deviation charges"]
    C2["QCAs<br/>better portfolio schedules"]
    C3["C&I buyers<br/>reliable green power"]
    C4["SLDC / DISCOMs<br/>visibility, less peaker use"]
    C1 ~~~ C2 ~~~ C3 ~~~ C4
  end
  subgraph WHAT["What they get"]
    direction TB
    P1["Control Room dashboard"]
    P2["Forecast + alert API"]
    P3["WhatsApp alerts"]
    P4["Dispatch and deviation advice"]
    P1 ~~~ P2 ~~~ P3 ~~~ P4
  end
  subgraph HOW["How we charge  (illustrative)"]
    direction TB
    M1["SaaS: per MW of capacity<br/>per month"]
    M2["API-only: per site<br/>per month"]
    M1 ~~~ M2
  end
  subgraph LAND["How we land"]
    direction TB
    G1["1. Pilot with one plant<br/>via its QCA (Dewas / Omkareshwar)"]
    G2["2. Replace the twin<br/>with the plant's SCADA data"]
    G3["3. Expand across MP,<br/>then nationwide"]
  end
  RISK["Watch: regulatory changes,<br/>weather-data licence cost,<br/>15-minute scheduling uptime"]

  WHO --> WHAT --> HOW
  G1 --> G2 --> G3
  HOW --> LAND
  LAND -.-> RISK

  classDef who fill:#d3ebe5,stroke:#1f8a7d,color:#17251f;
  classDef what fill:#e7e3f5,stroke:#6e5fb8,color:#17251f;
  classDef how fill:#f8e8c6,stroke:#b0700f,color:#17251f;
  classDef land fill:#dce6df,stroke:#1d5a45,color:#17251f;
  classDef risk fill:#f6dcd5,stroke:#b5472f,color:#17251f;
  class C1,C2,C3,C4 who;
  class P1,P2,P3,P4 what;
  class M1,M2 how;
  class G1,G2,G3 land;
  class RISK risk;
```

---

## 13. Roadmap

*Closing slide. Now / Next / Later. "Now" is what exists today; "Next" and "Later" are plans, not promises.*

```mermaid
%%{init: {"theme":"base","themeVariables":{"fontFamily":"FreeSans, Arial, Helvetica, sans-serif","fontSize":"17px","primaryColor":"#dce6df","primaryBorderColor":"#1d5a45","primaryTextColor":"#17251f","lineColor":"#4a5a52","clusterBkg":"#fbfbf7","clusterBorder":"#b8c4bd"},"flowchart":{"htmlLabels":true,"curve":"basis","nodeSpacing":40,"rankSpacing":70}}}%%
%% file: 13_roadmap
flowchart LR
  NOW["<b>NOW · built and tested</b><br/><br/>Forecast on real Open-Meteo weather,<br/>24–48 h, with uncertainty band<br/>Six models compared, ensemble served<br/>Alerts · trust score · dispatch<br/>Deviation Shield · what-if<br/>WhatsApp alerts, accounts, saved plant<br/>Eight-site pooled model"]
  NEXT["<b>NEXT · near-term</b><br/><br/>Fine-tune Chronos-2 on a Kaggle GPU<br/>Tune LightGBM further<br/>Recalibrate wind bands<br/>for monsoon conditions<br/>Deploy (on hold until we decide)"]
  LATER["<b>LATER · with a pilot partner</b><br/><br/>Real plant SCADA replaces the twin<br/>Verified DSM charge rates<br/>QCA portfolio view<br/>More sites and<br/>live-weather monitoring"]
  NOW ==> NEXT ==> LATER

  classDef now fill:#1d5a45,stroke:#1d5a45,color:#ffffff;
  classDef next fill:#d3ebe5,stroke:#1f8a7d,color:#17251f;
  classDef later fill:#f8e8c6,stroke:#b0700f,color:#17251f;
  class NOW now;
  class NEXT next;
  class LATER later;
```

---

*Weather data by Open-Meteo.com (CC BY 4.0). The plant is a virtual digital twin at a real location, calibrated on real data. DSM rates and market figures are illustrative.*
