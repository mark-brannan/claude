# dashboards

Grafana dashboards for Claude's telemetry, provisioned from files by the
telemetry stack, which mounts this folder from the checkout at `$CLAUDE_CHECKOUT`.
Change the JSON here, never in the Grafana UI.

They expect these data sources, by uid:

| uid | Type | Reads |
|---|---|---|
| `victoriametrics` | `victoriametrics-metrics-datasource` | Claude Code's OTel metrics, desk input from `bin/input-telemetry-export`, and the desk presence radar scraped from Home Assistant |
| `claude-sqlite` | `frser-sqlite-datasource` | `metrics.db` from `bin/metrics-db`, read-only |

| Dashboard | Shows |
|---|---|
| `claude-spend.json` | spend and tokens by model and UTC day |
| `desk-typing.json` | typing rate over a day, the fastest 5 s of each minute over its average |
| `desk-presence.json` | time at the desk, sittings and the desk radar's readings |
