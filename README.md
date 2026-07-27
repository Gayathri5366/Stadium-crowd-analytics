# Stadium Fog Network — Multi-Venue Monitoring (MQTT + AWS Serverless)

A network-scale rebuild: one sensor process simulates **every stadium in
`stadiums.yaml`** (64 real Irish GAA/League of Ireland/rugby grounds,
easily extendable), each reporting 5 metrics, all flowing through a single
fog node into a scalable AWS serverless backend. A local Flask
`cloud_stub` mirrors the AWS contract exactly, so you can develop and demo
everything before touching AWS.

**Note on the roster:** `stadiums.yaml` ships with 64 real, named venues
(32 GAA county grounds + League of Ireland grounds + IRFU rugby grounds +
a few well-known GAA club grounds), not fabricated data. It is not
hard-capped at 64 — add more rows in the same shape to grow it toward 104;
every other component already scales to however many entries are in the
file.

## The 5 metrics (per stadium)

| Metric | Interval | Unit | Alert rule |
|---|---|---|---|
| `gate_counter` | 2s | people (delta + cumulative) | delta ≥ 20 in one tick → `GATE_SURGE` |
| `occupancy` | 3s | percent | > 90% → `OVER_CAPACITY` |
| `environment` | 30s | °C / % humidity (**real weather** via Open-Meteo) | temp ≥ 30°C → `EXTREME_HEAT`; humidity ≥ 90% → `HIGH_HUMIDITY` |
| `noise` | 5s | dB | ≥ 100dB → `NOISE_EXCEEDED` |
| `wifi_density` | 8s | devices | device count > 60% of capacity → `CONNECTIVITY_STRAIN` |

## Architecture

```
sensor_simulator/          fog_node/               cloud_stub/ (local)
  ONE process, ONE      -->  ONE process,       -->      OR
  thread per stadium,       stadium/+/+  MQTT      aws_backend/ (SAM: API GW -> SQS
  publishes                 subscribe, rule            -> Lambda -> DynamoDB,
  stadium/<zone>/            eval, 10s batch,           + dashboard Lambda)
  <sensor_type>               immediate alert,                |
                              disk WAL                        v
                                                   dashboard_static/ (searchable
                                                   table + drill-down, relative
                                                   paths for API Gateway safety)
```

Two-stage system, same as before:

1. **Local stage** — MQTT broker, the simulator, the fog node, and
   `cloud_stub`. Run this first.
2. **AWS stage** — `aws_backend/` is a SAM project; deploy it, then
   re-point the fog node's `--backend-url`. Both backends share the same
   JSON envelope contract, so nothing else changes.

## Prerequisites

- Python 3.11+
- An MQTT broker running locally (Mosquitto, as before) — you likely
  already have this from the previous version of this project.
- Internet access for the simulator's `environment` sensor to fetch real
  weather from Open-Meteo (falls back to synthetic values if unreachable).
- (Only for the AWS stage) AWS CLI + SAM CLI + an AWS account.

## Part 1 — Run everything locally (VS Code)

Open 3 integrated terminals.

### Terminal 1 — cloud_stub (local backend + dashboard)

```powershell
cd cloud_stub
python -m venv venv
venv\Scripts\Activate.ps1
pip install -r requirements.txt

python app.py
```
Dashboard: **http://localhost:5000**

### Terminal 2 — fog node (covers all stadiums)

```powershell
cd fog_node
python -m venv venv
venv\Scripts\Activate.ps1
pip install -r requirements.txt

python fog_node.py --broker localhost --backend-url http://localhost:5000/ingest
```

### Terminal 3 — sensor simulator (all stadiums, one process)

```powershell
cd sensor_simulator
python -m venv venv
venv\Scripts\Activate.ps1
pip install -r requirements.txt

python multi_sensor_simulator.py
```

Open **http://localhost:5000** — the venue table should populate with all
64 stadiums within about 30 seconds (the `environment` sensor only fires
every 30s per stadium, staggered). Use the search box to filter by name
or city, click any column header to sort, and click a row to see full
detail + that venue's recent alerts.

### Verifying the write-ahead-log behaviour

Stop Terminal 1 for ~15 seconds while the fog node keeps running — you'll
see `backend unreachable ... appending to WAL`, and a `wal_fog.jsonl` file
appear in `fog_node/`. Restart `cloud_stub` and watch the next batch cycle
drain it (`retrying N WAL-buffered envelope(s)...`).

## Part 2 — Deploy the real AWS backend

```powershell
cd aws_backend
sam build
sam deploy --guided
```

Creates `IngestFunction`, `ProcessFunction`, `DashboardFunction`, the
`TelemetryQueue` (SQS), and `ReadingsTable` (DynamoDB). After deploy,
re-point the fog node:

```powershell
python fog_node.py --broker localhost --backend-url https://<api-id>.execute-api.<region>.amazonaws.com/Prod/ingest
```

Open the printed `DashboardUrl` — same dashboard, live DynamoDB data.

**If you edit `dashboard_static/`,** run `aws_backend/sync_dashboard.sh`
before `sam build`.

## Known simplifications

- No authentication on `/ingest` or the dashboard.
- The all-venues table (`/api/stadiums`) uses a DynamoDB Scan; the
  per-venue detail drill-down uses an efficient Query on a known
  partition key, so it scales fine even as the roster grows.
- A single fog node process handles the whole network — fine for a demo;
  a production version would likely shard fog nodes by region.
- Deployment is manual (`sam build && sam deploy`), not CI/CD.

## Project layout

```
stadiums.yaml                Real Irish venue roster (extensible)
common/schema.py             Shared thresholds + MQTT topic scheme
sensor_simulator/            One process, one thread per stadium
fog_node/                    Single fog node: rules, batching, WAL
cloud_stub/                  Local Flask stand-in for the AWS backend
dashboard_static/            Searchable table + drill-down dashboard
aws_backend/                 SAM template + 3 Lambda functions
```
