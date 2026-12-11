# Diagrams

Sources are Mermaid (`*.mmd`, also embedded in [ARCHITECTURE.md](../ARCHITECTURE.md)); PNG (1920 px wide, 2× scale,
for slides) and SVG are rendered from them.

| Diagram | Source | Image |
|---|---|---|
| HLD — containers, CP and AP paths | [hld.mmd](hld.mmd) | [png](hld.png) · [svg](hld.svg) |
| ERD — 13 tables, keys, constraints | [erd.mmd](erd.mmd) | [png](erd.png) · [svg](erd.svg) |
| LLD — routers and services (class diagram) | [lld-classes.mmd](lld-classes.mmd) | [png](lld-classes.png) · [svg](lld-classes.svg) |
| LLD — domain model (class diagram) | [lld-domain.mmd](lld-domain.mmd) | [png](lld-domain.png) · [svg](lld-domain.svg) |
| Sequence — end a ride | [seq-ride-end.mmd](seq-ride-end.mmd) | [png](seq-ride-end.png) · [svg](seq-ride-end.svg) |
| Sequence — telemetry ingestion and worker | [seq-telemetry.mmd](seq-telemetry.mmd) | [png](seq-telemetry.png) · [svg](seq-telemetry.svg) |

Re-render after editing a source (Node.js required; uses a locally installed browser):

```bash
npx -p @mermaid-js/mermaid-cli mmdc -i docs/diagrams/erd.mmd -o docs/diagrams/erd.png -w 1920 -s 2 -b white
```
