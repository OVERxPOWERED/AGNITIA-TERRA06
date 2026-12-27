# TERRA — System Architecture

TERRA forecasts hourly solar + wind generation (24–48 h) for a **virtual hybrid plant** (a digital twin calibrated on real data) and turns the forecast into alerts, battery dispatch, and deviation (DSM) risk. This page shows how the pieces fit together. Diagrams are Mermaid and render on GitHub.

> Related: [`architecture.md`](./architecture.md) (data provenance and leakage controls) · [`deployment.md`](./deployment.md) · [`model-card.md`](./model-card.md)

---

## 1. High-level view

```mermaid
flowchart TB
  USER(["👤 Plant operator<br/>(browser / phone)"])

  subgraph EXT["External services"]
    OM["Open-Meteo<br/>Previous Runs · Archive · Forecast<br/>(CC BY 4.0)"]
    WA["WhatsApp<br/>Meta Cloud API / Twilio"]
    GH["GitHub<br/>Actions · Releases · weather-data branch"]
    KG["Kaggle 2×T4<br/>Chronos-2 inference"]
  end

  subgraph FE["Frontend · Next.js (App Router) + TypeScript · :3000"]
    PAGES["Pages: Control Room · Forecast · Models · Trust · Alerts<br/>Dispatch · What-if · Deviation Shield · Impact · Location<br/>Assumptions · Setup · Settings · Login"]
    LIB["TanStack Query hooks · typed API client<br/>ECharts · Tailwind / shadcn/ui · EventSource (SSE)"]
  end

  subgraph BE["Backend · FastAPI + Pydantic v2 · :8000"]
    ROUTES["REST + SSE routers<br/>forecast · models · alerts · dispatch · dsm · impact<br/>whatif · locations · account · assumptions · health"]
    SVC["Services<br/>runs · whatif · locations · auth · notify"]
    SCHED["APScheduler<br/>ForecastJob (hourly) · plant monitor (30 min)"]
    DB[("SQLite / SQLModel<br/>runs · alerts · users · sessions<br/>plants · schedules · notifications")]
  end

  subgraph ML["ML core · ml/terra (pure Python, no web code)"]
    DATA["data/<br/>Open-Meteo client · solar + wind twin<br/>realism · demand · dataset build"]
    FEAT["features/<br/>framing (issue_time, lead_h)<br/>leak-free feature builder"]
    MODELS["models/<br/>Persistence · Week-mean · Physics<br/>LightGBM-Quantile · Chronos-2 ZS<br/>Ensemble → CQR bands"]
    ENG["engines/<br/>hybrid · trust · alerts · dispatch (LP)<br/>dsm · deviation_watch · impact · whatif"]
    PIPE["pipelines/<br/>train · evaluate · forecast · multisite · bundle"]
    EVAL["eval/<br/>metrics · backtest · report"]
  end

  subgraph STORE["Config and artifacts"]
    CFG["config/*.yaml<br/>site · dsm · locations · gbm_params · calibration"]
    ART[("artifacts/<br/>models · multisite · backtests · runs<br/>(gitignored, shipped as a Release asset)")]
  end

  USER --> PAGES
  PAGES --> LIB
  LIB -- "HTTPS JSON" --> ROUTES
  LIB -. "SSE /alerts/stream" .- ROUTES
  ROUTES --> SVC --> DB
  SCHED --> SVC
  SVC -- "calls" --> PIPE
  PIPE --> FEAT --> MODELS --> ENG
  DATA --> FEAT
  PIPE --> EVAL
  ENG --> ART
  MODELS --> ART
  SVC -- "reads latest run" --> ART
  CFG --> ML
  CFG --> BE
  OM --> DATA
  GH -- "prefetched weather JSON" --> DATA
  SVC -- "alert messages" --> WA
  WA -.-> USER
  KG -.-> MODELS
  OM -.-> GH
```

---

## 2. ML pipeline (offline: build → train → evaluate)

```mermaid
flowchart LR
  subgraph IN["Inputs"]
    PR["Open-Meteo Previous Runs<br/>fx1_ (24 h-old) · fx2_ (48 h-old)"]
    AR["Open-Meteo Archive<br/>act_* actual weather"]
    RD["Real datasets R1–R5<br/>plants · SCADA · Grid-India · CEA"]
  end

  RD --> CAL["real/<br/>calibration"]
  CAL --> TWIN
  AR --> TWIN["Digital twin<br/>pvlib (solar) + windpowerlib (wind)<br/>+ realism"]
  TWIN --> DS[("dataset.parquet<br/>target: generation MW")]

  PR --> FRAME["Framing<br/>issue_time + lead_h<br/>strict lead mapping (ADR-009)"]
  DS --> FRAME
  FRAME --> FEATS["~34 leak-free features<br/>fx* weather · calendar · solar geometry<br/>generation ≤ issue time"]

  FEATS --> M0["Persistence / Week-mean"]
  FEATS --> M1["Physics"]
  FEATS --> M2["LightGBM-Quantile<br/>(pooled multi-site)"]
  FEATS --> M3["Chronos-2 zero-shot<br/>(Kaggle GPU benchmark)"]

  M0 & M1 & M2 & M3 --> ENS["Ensemble"]
  ENS --> CQR["Conformal (CQR)<br/>80 % / 90 % bands"]
  CQR --> EV["eval/<br/>MAE · RMSE · coverage<br/>backtest + leave-one-site-out"]
  EV --> REP["docs/ reports<br/>(numbers only from harness)"]
  CQR --> BUNDLE["artifacts/models + multisite<br/>meta.json (wall-clock, params)"]
  BUNDLE --> REL["GitHub Release asset<br/>make bundle"]

  classDef rule fill:#fff3cd,stroke:#b58900,color:#000;
  class FRAME,FEATS rule;
```

Rules enforced here: **no `act_*` columns as features**, time-based splits only, UTC internally (IST only for display).

---

## 3. Runtime flow (live / replay)

```mermaid
sequenceDiagram
  autonumber
  participant S as APScheduler<br/>(ForecastJob)
  participant P as pipelines/forecast.py
  participant W as Weather source<br/>(prefetch → Open-Meteo)
  participant M as Models + CQR
  participant E as Engines
  participant D as SQLite + artifacts/runs
  participant A as FastAPI
  participant U as Next.js UI

  S->>P: tick(issue_time = now | replay clock)
  P->>W: forecast weather for site
  W-->>P: fx* hourly series
  P->>M: features → quantile forecasts
  M-->>P: P10 / P50 / P90 per lead
  P->>E: hybrid · trust · alerts · dispatch · DSM · impact
  E-->>P: results
  P->>D: save run (parquet) + alert rows
  D-->>A: latest run
  A-->>U: SSE event (new alert / run)
  U->>A: GET /forecast, /alerts, /dispatch, /dsm/summary, /impact
  A-->>U: typed JSON
  U->>A: POST /whatif (on demand, cached)
  A->>E: recompute with user parameters
  E-->>A: whatif result
  A-->>U: response
```

### 3a. WhatsApp alert monitor

```mermaid
flowchart LR
  CRON["GitHub Actions cron<br/>monitor-alerts.yml · every 30 min"] -- "POST /internal/monitor<br/>X-Monitor-Token" --> API["FastAPI"]
  TIMER["In-process monitor timer<br/>(APScheduler)"] --> MON
  API --> MON["notify.monitor<br/>plants with WhatsApp on"]
  MON --> PLANT[("PlantRow + ScheduleRow<br/>saved plant + submitted schedule")]
  MON --> DEV["deviation_watch + alerts engine<br/>on the user's own plant"]
  DEV --> GATE{"New critical alert?<br/>under daily cap?"}
  GATE -- yes --> SEND["send_whatsapp()<br/>Meta template / Twilio content template"]
  GATE -- no --> SKIP["skip"]
  SEND --> LOG[("NotificationRow<br/>sent · failed · logged")]
  SEND --> PHONE(["📱 Operator's WhatsApp"])
```

The cron exists because a free host sleeps when idle, so an in-process timer alone can miss alerts.

---

## 4. Frontend → API map

| Page (`frontend/src/app/…`) | Backend endpoints |
|---|---|
| `/` Control Room | `/site`, `/forecast`, `/alerts`, `/alerts/stream` (SSE) |
| `/forecast` | `/forecast`, `/forecast/history` |
| `/models` | `/models/compare` |
| `/trust` | `/trust` |
| `/alerts` | `/alerts`, `/alerts/{id}/ack`, `/alerts/stream` |
| `/dispatch` | `/dispatch` |
| `/whatif` | `POST /whatif` |
| `/deviation` | `/dsm/summary`, `/dsm/schedule.csv` |
| `/impact` | `/impact` |
| `/location` | `/locations`, `POST /locations/{id}/forecast`, `/locations/jobs/{id}[/result]` |
| `/setup`, `/settings` | `/profile/schema`, `POST /profile/check`, `/me/plant`, `/calibration`, `/me/schedule`, `/me/notify/*`, `/me/notifications` |
| `/login` | `/auth/signup`, `/auth/login`, `/auth/logout`, `/auth/me` |
| `/assumptions` | `/assumptions` |

---

## 5. Deployment view

> Deployment is **on hold** until the user says to deploy (roadmap 8.5). The files below are configuration and CI that already exist; nothing here claims a live deployment.

```mermaid
flowchart LR
  subgraph GITHUB["GitHub"]
    REPO["Repository (main)"]
    REL["Release asset<br/>terra-artifacts-*.zip + SHA-256"]
    WXB["weather-data branch<br/>(force-pushed JSON per site)"]
    CI["Workflows<br/>ci.yml · prefetch-weather.yml (30 min)<br/>monitor-alerts.yml (30 min)"]
  end

  subgraph HOST["Container host (e.g. Render, Docker Compose locally)"]
    API["terra-api<br/>backend/Dockerfile · python:3.11-slim<br/>uvicorn app.main:app · /health"]
    VOL[("/app/artifacts + terra.db")]
  end

  subgraph WEBH["Web host"]
    WEB["Next.js app<br/>NEXT_PUBLIC_API_BASE → API"]
  end

  OM["Open-Meteo"]
  WAP["WhatsApp provider"]
  BROWSER(["Browser"])

  REPO -- "docker build" --> API
  REL -- "curl + sha256 at build time" --> API
  API --- VOL
  CI -- "fetch weather" --> OM
  CI --> WXB
  WXB -- "TERRA_WEATHER_PREFETCH_URL" --> API
  CI -- "POST /internal/monitor" --> API
  API -- "alerts" --> WAP
  BROWSER --> WEB --> API
```

Key environment variables: `TERRA_MODE` (live/replay), `TERRA_SCHEDULER_ENABLED`, `TERRA_DB_URL`, `TERRA_CORS_ORIGINS`, `TERRA_WEATHER_PREFETCH_URL`, `TERRA_WHATSAPP_PROVIDER` (+ `META_WA_*` / `TWILIO_*`), `TERRA_MONITOR_TOKEN`.

---

## 6. Data model (SQLite via SQLModel)

```mermaid
erDiagram
  USER ||--o{ SESSION : "bearer tokens"
  USER ||--o| PLANT : "saved plant"
  USER ||--o{ SCHEDULE : "submitted day-ahead schedules"
  USER ||--o{ NOTIFICATION : "WhatsApp send log"
  RUN }o--o{ ALERT : "same issue_time_utc"

  USER {
    string email
    string name
    string password_hash "scrypt"
  }
  SESSION {
    string token_hash "SHA-256"
    datetime expires_at
  }
  PLANT {
    string site_id
    bool live_home
    json values_json
    json calibration_json
    int version
  }
  SCHEDULE {
    string date "IST day"
    string source
    json blocks_json "15-min blocks"
    int revision
  }
  NOTIFICATION {
    string alert_key
    string channel
    string status "sent|failed|logged"
  }
  RUN {
    string name PK
    string issue_time_utc
    string mode
    int n_alerts
  }
  ALERT {
    string type
    string severity
    float probability
    float magnitude_mw
    bool acknowledged
  }
```

*Simplified; see `backend/app/db/models.py` for every column.*

---

## Component → code location

| Component | Path |
|---|---|
| Weather client, twins, dataset build | `ml/terra/data/` |
| Real-data loaders and calibration | `ml/terra/real/` |
| Framing and features | `ml/terra/features/` |
| Models, ensemble, conformal | `ml/terra/models/` |
| Hero-feature engines | `ml/terra/engines/` |
| Train / evaluate / forecast / bundle | `ml/terra/pipelines/` |
| Metrics and backtests | `ml/terra/eval/` |
| API routes, services, scheduler, DB | `backend/app/` |
| UI pages, components, hooks, API client | `frontend/src/` |
| Config | `config/` |
| GPU notebooks | `ml/kaggle/` |
| CI and cron | `.github/workflows/` |

*Weather data by Open-Meteo.com (CC BY 4.0). The plant is a virtual digital twin at a real location, not a real operator's telemetry.*
