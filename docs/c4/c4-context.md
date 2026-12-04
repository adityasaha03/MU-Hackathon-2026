# C4 System Context Diagram — CHA-BAGAN OPS AI

```mermaid
flowchart TB
    SRE["SRE / Platform Engineer / Service Owner\n(6 RBAC Roles via Operator UI)"]
    Viewer["Engineering Manager / Viewer / Security Reviewer"]
    System["CHA-BAGAN OPS AI\n(Autonomous SRE Incident Commander)"]
    Telemetry["Kolapata Pay Telemetry\n(OTel Collector, Prometheus, Loki, Tempo)"]
    GitOps["Mesh & GitOps Repositories\n(Bare Git Sandbox, ArgoCD / Flux)"]
    LLM["Google Gemini API\n(Guarded by E05-A DLP & R16 Output Gate)"]

    SRE -->|"Investigate, Approve, Replay, Kill Switch"| System
    Viewer -->|"Read-Only Ops, Calibration, PIR, Security Audit"| System
    System -->|"PromQL / LogQL / TraceQL Queries"| Telemetry
    System -->|"Revert PRs, CI Checks, Sync"| GitOps
    System -->|"Sanitized Attribution Prompts"| LLM
```
