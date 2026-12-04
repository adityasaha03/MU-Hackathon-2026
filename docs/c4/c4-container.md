# C4 Container Diagram — CHA-BAGAN OPS AI

```mermaid
flowchart TB
    UI["Operator Web UI\n(React + TypeScript + Vite + shadcn/ui)"]
    LB["HAProxy Load Balancer\n(:8000, httpchk /health/ready)"]
    API1["FastAPI Replica 1\n(api-1:8000)"]
    API2["FastAPI Replica 2\n(api-2:8000)"]
    Worker["Standalone Durable Worker\n(python -m app.worker)"]
    PG[("PostgreSQL 16+\n(Incidents, AuditStore, Outbox, Crypto)")]
    OTel["OTel Collector + Prom + Loki + Tempo"]
    Git["Git PR / CI / Sync Sandbox\n(:8090)"]

    UI -->|"HTTPS / JSON + Bearer JWT"| LB
    LB --> API1
    LB --> API2
    API1 -->|"SQLAlchemy + psycopg3"| PG
    API2 -->|"SQLAlchemy + psycopg3"| PG
    Worker -->|"FOR UPDATE SKIP LOCKED + lease_token"| PG
    API1 -->|"PromQL / LogQL / TraceQL"| OTel
    API2 -->|"PromQL / LogQL / TraceQL"| OTel
    Worker -->|"Compensable R11 Saga"| Git
```
