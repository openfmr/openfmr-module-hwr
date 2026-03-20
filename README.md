# OpenFMR Module — Health Worker Registry (HWR)

The **Health Worker Registry (HWR)** module is part of the [OpenFMR](https://github.com/openfmr) ecosystem — a modular, fully FHIR-native Health Information Exchange.

This module maintains a canonical registry of **Practitioner** and **PractitionerRole** resources. It follows a federated architecture where it syncs with an external Master Worker Registry but **quarantines data conflicts** for manual review by a Data Steward.

---

## Architecture Overview

```
┌────────────────────────────┐
│  External Master Worker    │
│       Registry             │
└────────────┬───────────────┘
             │  POST /sync/worker
             ▼
┌────────────────────────────┐
│   hwr-sync-worker          │  ← FastAPI webhook receiver
│   (Python / FastAPI)       │
└─────┬────────────┬─────────┘
      │            │
      ▼            ▼
┌───────────┐  ┌────────────────┐
│ hwr-fhir  │  │ hwr-staging    │
│  -server  │  │  -postgres     │
│ (HAPI R4) │  │ (Conflicts DB) │
└─────┬─────┘  └────────────────┘
      │
      ▼
┌───────────┐
│ hwr-      │
│ postgres  │
│ (FHIR DB) │
└───────────┘
```

## Services

| Service               | Image                      | Purpose                                  | Port  |
| --------------------- | -------------------------- | ---------------------------------------- | ----- |
| `hwr-postgres`        | `postgres:15`              | Database for HAPI FHIR server            | —     |
| `hwr-fhir-server`     | `hapiproject/hapi:latest`  | Local FHIR R4 registry                   | 8084  |
| `hwr-staging-postgres` | `postgres:15`             | Conflict quarantine database             | —     |
| `hwr-sync-worker`     | Custom (Python 3.12)       | Webhook receiver & reconciliation engine | 8085  |

## Quick Start

```bash
# 1. Ensure the shared OpenFMR network exists
docker network create openfmr_global_net 2>/dev/null || true

# 2. Copy and adjust environment variables
cp .env.example .env

# 3. Start all services
docker-compose up -d --build

# 4. Verify
curl http://localhost:8085/health
# → {"status":"healthy","module":"hwr-sync-worker"}
```

## Sync Endpoint

### `POST /sync/worker`

Accepts a FHIR `Practitioner` or `PractitionerRole` JSON body.

**Workflow:**

1. Validate `resourceType` is `Practitioner` or `PractitionerRole`.
2. Extract the primary professional identifier (e.g., Medical Council licence number).
3. Search the local FHIR server for a matching resource.
4. **No match** → create the resource locally (`201 Created`).
5. **Match found, identical** → skip (`200 OK`, idempotent).
6. **Match found, conflict** → quarantine in the staging DB (`209 Quarantined`).

### Example Request

```bash
curl -X POST http://localhost:8085/sync/worker \
  -H "Content-Type: application/json" \
  -d '{
    "resourceType": "Practitioner",
    "identifier": [
      {
        "system": "http://nmc.org.np/fhir/sid/license-number",
        "value": "NMC-12345"
      }
    ],
    "active": true,
    "name": [
      {
        "family": "Shrestha",
        "given": ["Ramesh"]
      }
    ]
  }'
```

## File Structure

```
openfmr-module-hwr/
├── docker-compose.yml          # Service definitions
├── .env.example                # Environment variable template
├── README.md                   # This file
├── config/
│   └── hapi-application.yaml   # HAPI FHIR Spring Boot config
└── sync-worker/
    ├── Dockerfile              # Sync worker container build
    ├── requirements.txt        # Python dependencies
    └── app/
        ├── main.py             # FastAPI app & /sync/worker endpoint
        ├── fhir_client.py      # Async HAPI FHIR HTTP client
        ├── staging_db.py       # Async staging DB (asyncpg) client
        └── models.py           # Pydantic models
```

## Networking

This module does **not** create its own Docker network. All services attach to `openfmr_global_net`, which is created and managed by the `openfmr-core` infrastructure.

## License

See the root OpenFMR repository for licence details.
