# Operational Runbook -- Selva Office

> [!IMPORTANT]
> MADFAM-ENCLII-FIRST-LEGACY-RAW v1: This document contains legacy raw infrastructure command examples.
> Routine production operations must use Enclii web, API, or CLI. Treat raw
> `kubectl`, `helm`, SSH, provider CLI/API, `docker exec`, and direct container
> access as platform bootstrap or documented break-glass only, and record any
> missing Enclii adapter gap.


**Audience**: On-call engineers, platform team, SREs
**Last updated**: 2026-03-13
**Related docs**: [ARCHITECTURE.md](./ARCHITECTURE.md) | [DISASTER_RECOVERY.md](./DISASTER_RECOVERY.md) | [INTEGRATION.md](./INTEGRATION.md)

---

## Table of Contents

1. [Service Architecture](#service-architecture)
2. [Service Restart Procedures](#service-restart-procedures)
3. [Health Check Endpoints](#health-check-endpoints)
4. [Queue Depth Monitoring and Remediation](#queue-depth-monitoring-and-remediation)
5. [Worker Crash Recovery](#worker-crash-recovery)
6. [Redis Failover](#redis-failover)
7. [Database Failover](#database-failover)
8. [Approval Timeout Handling](#approval-timeout-handling)
9. [Scaling Procedures](#scaling-procedures)
10. [Alert Response Procedures](#alert-response-procedures)
11. [Useful Redis Commands](#useful-redis-commands)

---

## Service Architecture

Selva Office runs six application services backed by PostgreSQL and Redis.

```
                    +-----------------+
                    |   office-ui     |
                    | Next.js/Phaser  |
                    |    :4301        |
                    +--------+--------+
                             |
               +-------------+-------------+
               |                           |
        REST + WebSocket             Colyseus WS
               |                           |
      +--------v--------+       +---------v---------+
      |   nexus-api      |       |   colyseus        |
      |   FastAPI         |       |   Node.js         |
      |    :4300          |       |    :4303          |
      +--------+---------+       +-------------------+
               |
    +----------+----------+
    |                     |
+---v-------+      +-----v------+        +-------------+
| PostgreSQL |      |   Redis    | <----> |   workers   |
|   :5432    |      |   :6379    |        |  LangGraph  |
+------------+      +-----+------+        |  :4305      |
                          |               +-------------+
                    +-----v------+
                    |  gateway   |      +-------------+
                    |  OpenClaw  |      |   admin     |
                    |   :4304    |      |   :4302     |
                    +------------+      +-------------+
```

### Service Inventory

| Service | Port | Technology | Stateful | Purpose |
|---------|------|-----------|----------|---------|
| nexus-api | 4300 | FastAPI, SQLAlchemy | Yes (PostgreSQL, Redis) | Central REST API, WebSocket hub, task dispatch |
| office-ui | 4301 | Next.js 14, Phaser 3 | No | Landing page (`/`), demo mode (`/demo`), office (`/office`), approval UI |
| admin | 4302 | Next.js | No | Admin dashboard (reads from nexus-api) |
| colyseus | 4303 | Colyseus (Node.js) | Ephemeral (in-memory state) | Real-time game state synchronization |
| gateway | 4304 | Node.js (OpenClaw) | No | Cron-based heartbeat daemon, GitHub event scraper |
| workers | 4305 (health) | Python, LangGraph | No | Task execution with HITL interrupts |

### Infrastructure Dependencies

| Dependency | Port | Purpose | Configuration |
|-----------|------|---------|---------------|
| PostgreSQL 16 | 5432 | Persistent state (agents, tasks, approvals, ledger) | AOF enabled |
| Redis 7 | 6379 | Task stream, pub/sub, rate limiting, caching | `appendonly yes`, `maxmemory 256mb`, `allkeys-lru` |

### Data Flow

Tasks flow through the system as follows:

1. User dispatches a task via the UI or the API
2. nexus-api creates a `SwarmTask` row in PostgreSQL (status: `queued`) and publishes to `selva:task-stream` (Redis Streams)
3. A worker validates the delivery and selects an explicit graph. A parent that dispatches children must claim its start once. Inspect the quarantine reference for an unsupported delivery.
4. For coding tasks: `plan()` creates a git worktree, `implement()` writes files (after permission check), `test()` runs pytest, `review()` self-reviews changes
5. If a tool invocation requires approval, `interrupt()` pauses execution and creates an `ApprovalRequest`
6. nexus-api broadcasts the approval request over WebSocket to connected clients
7. The tactician approves or denies via the Phaser UI
8. The coding worker checks for a dedicated Git identity after a positive human decision. Publication is currently disabled. Preserve the checkout and inspect the task before taking any recovery action.
9. For deployment tasks: `validate()` checks permissions, `deploy_gate()` requests HITL approval, `deploy()` triggers Enclii, `monitor()` checks deploy status
10. On completion: the worker PATCHes the task to `completed` or `failed` with result details
11. On timeout or exception: the worker PATCHes the task to `failed` with error details

---

## Service Restart Procedures

### Kubernetes (Production)

Restart a single service:

```bash
kubectl rollout restart deployment/<service> -n selva
```

Restart all services:

```bash
for svc in nexus-api office-ui admin colyseus gateway workers; do
  kubectl rollout restart deployment/$svc -n selva
done
```

Verify rollout completion:

```bash
kubectl rollout status deployment/<service> -n selva --timeout=120s
```

### Docker Compose (Staging / CI)

Restart a single service:

```bash
docker compose -f infra/docker/docker-compose.yml restart <service>
```

Restart all application services:

```bash
docker compose -f infra/docker/docker-compose.yml restart nexus-api office-ui colyseus
```

Rebuild and restart (after code changes):

```bash
docker compose -f infra/docker/docker-compose.yml up -d --build <service>
```

### Local Development

Start all services:

```bash
make dev
```

Start only TypeScript services:

```bash
pnpm dev
```

Start only the worker process:

```bash
make worker
```

Start only infrastructure (PostgreSQL + Redis):

```bash
make docker-dev
```

### Restart Order

When restarting multiple services after an outage, follow this order to respect dependencies:

1. PostgreSQL (wait for healthcheck: `pg_isready`)
2. Redis (wait for healthcheck: `redis-cli ping`)
3. nexus-api (wait for `/api/v1/health/ready` to return 200)
4. colyseus, gateway, workers, admin, office-ui (can start in parallel)

---

## Health Check Endpoints

### Summary Table

| Service | Endpoint | Method | Expected | Purpose |
|---------|----------|--------|----------|---------|
| nexus-api | `/api/v1/health/health` | GET | 200 | Liveness probe |
| nexus-api | `/api/v1/health/ready` | GET | 200 (503 if degraded) | Readiness probe (checks DB + Redis) |
| nexus-api | `/api/v1/health/detail` | GET | 200 with pool metrics | Deep health (checks DB + Redis + Colyseus) |
| nexus-api | `/api/v1/health/queue-stats` | GET | 200 with queue statistics | Stream length, DLQ, consumer groups |
| nexus-api | `/metrics` | GET | 200 | Prometheus metrics (via `prometheus-fastapi-instrumentator`) |
| colyseus | `:4303/health` | GET | 200 `{"status":"healthy"}` | Liveness probe |
| gateway | `:4304/health` | GET | 200 with heartbeat stats | Liveness + heartbeat telemetry |
| gateway | `:4304/metrics` | GET | 200 | Prometheus metrics |
| workers | `:4305/health` | GET | 200 with task stats | Worker status, queue connection, task counts |
| workers | `:4305/metrics` | GET | 200 | Prometheus metrics (via `prometheus_client`) |
| office-ui | `/api/health` | GET | 200 `{"status":"ok","api":"connected"}` | Liveness and readiness probe |
| admin | `/api/health` | GET | 200 `{"status":"ok","api":"connected"}` | Liveness and readiness probe |

The office-ui and admin pages answer 200 whatever nexus-api does, so an API that is
down never restarts them. Read `api` in the body instead: `connected`, or
`degraded` (office-ui, the API answered with an error) and `unreachable` (no answer;
admin uses it for both and sets `status` to `degraded`). Both ask nexus-api for
`/api/v1/health/health` at its public address, so check that address before
suspecting the API.

### Kubernetes Probe Configuration

nexus-api uses HTTP probes (defined in `infra/k8s/production/nexus-api.yaml`):

- **Liveness**: `GET /api/v1/health/health` every 30s, 5s timeout, 3 failures to restart
- **Readiness**: `GET /api/v1/health/health` every 15s, 5s timeout, 3 failures to remove from service

### Quick Health Verification

Check all services from inside the cluster:

```bash
# nexus-api
curl -sf http://nexus-api:4300/api/v1/health/ready | jq .

# colyseus
curl -sf http://colyseus:4303/health | jq .

# gateway
curl -sf http://gateway:4304/health | jq .

# workers (from within the pod or via port-forward)
kubectl port-forward deploy/workers 4305:4305 -n selva &
curl -sf http://localhost:4305/health | jq .
```

### nexus-api `/ready` Response Interpretation

```json
{
  "status": "ready",
  "checks": {
    "database": "ok",
    "redis": "ok"
  }
}
```

- `"status": "ready"` -- all dependencies healthy, 200 returned
- `"status": "degraded"` -- at least one dependency unavailable, 503 returned
- Check the `checks` object to identify which dependency is failing

### nexus-api `/detail` Response Interpretation

Extends `/ready` with Colyseus connectivity and Redis pool metrics:

```json
{
  "status": "healthy",
  "version": "0.1.0",
  "service": "nexus-api",
  "checks": {
    "database": "ok",
    "redis": "ok",
    "colyseus": "ok"
  },
  "redis_pool": { ... }
}
```

### Workers `/health` Response Interpretation

```json
{
  "status": "healthy",
  "service": "worker",
  "current_task": null,
  "current_graph_type": null,
  "last_completed_at": 1710300000.0,
  "tasks_processed": 42,
  "tasks_failed": 1,
  "queue_connected": true,
  "uptime_seconds": 3600.0
}
```

- `current_task` is non-null when the worker is actively processing
- `queue_connected: false` indicates the worker lost its Redis connection
- Compare `tasks_failed` across checks to detect a rising error rate

---

## Queue Depth Monitoring and Remediation

### Checking Queue Depth

**Redis Streams (primary queue)**:

```bash
# Total messages in the stream (including delivered but unacknowledged)
redis-cli XLEN selva:task-stream

# Pending messages by consumer group (unacknowledged)
redis-cli XPENDING selva:task-stream selva-workers

# Detailed pending per consumer (shows idle time)
redis-cli XPENDING selva:task-stream selva-workers - + 10

# Dead letter queue depth
redis-cli XLEN selva:task-dlq
```

**API endpoint** (aggregated view):

```bash
curl -sf http://nexus-api:4300/api/v1/health/queue-stats | jq .
```

Example response:

```json
{
  "stream_length": 12,
  "dlq_depth": 0,
  "consumer_groups": [
    {
      "name": "selva-workers",
      "consumers": 2,
      "pending": 3,
      "last_delivered_id": "1710300000000-0"
    }
  ],
  "redis_pool": { ... }
}
```

### Remediation Thresholds

| Metric | Warning | Critical | Action |
|--------|---------|----------|--------|
| `stream_length` | > 25 | > 50 | Scale workers |
| `dlq_depth` | > 0 | > 10 | Inspect DLQ, fix root cause |
| `pending` per consumer | > 10 | > 25 | Check for stalled consumers |

### Scaling Workers for High Queue Depth

When `stream_length` exceeds 50 or is growing faster than workers can process:

```bash
# Manual scale (K8s)
kubectl scale deployment/workers --replicas=5 -n selva

# Verify scale-up
kubectl get pods -l app.kubernetes.io/name=workers -n selva

# Monitor queue draining
watch -n 5 'redis-cli XLEN selva:task-stream'
```

The workers HPA (`infra/k8s/production/hpa.yaml`) scales from 1 to 5 replicas at 70% CPU. If the queue is deep but CPU is low (I/O-bound tasks waiting on LLM providers), manual scaling is necessary.

After the backlog clears, scale back down:

```bash
kubectl scale deployment/workers --replicas=1 -n selva
```

---

## Worker Crash Recovery

### Automatic Recovery

Workers use Redis Streams consumer groups. When a worker crashes:

- Messages it was processing remain in the Pending Entries List (PEL)
- On startup, workers run `XAUTOCLAIM` to reclaim stalled messages from dead consumers
- No manual intervention is required for normal crash-recovery cycles

### Before deploying explicit execution choices

Keep this change in review until the API, workers and every submitting client
can move together. Inventory callers and count the affected pending and queued
tasks by kind through approved read-only reporting. Confirm retention for the
task stream and dead-letter queue (DLQ). Keep the proposed A2A v1 handler off
until it handles new work and continuations separately.

1. Update callers to send an explicit `graph_type`. The ordinary dispatch
   endpoint and SDK accept the fixed graphs in the generated `DispatchRequest`
   schema. A `custom` task also needs a saved, valid workflow ID. Voice and
   the office panel offer six choices. For incoming A2A tasks the supported
   choice is explicit `research` only. The shared external account cannot
   start parents or spend on their children. Keep intake disabled until
   caller attribution, quotas and metering have been reviewed. Successful
   and failed runs can both accrue usage. Peer descriptions need no change.
   The ordinary dispatch endpoint reserves source `a2a` and the shared
   bridge tenant for the dedicated route. New ordinary requests with either
   return HTTP 422 before billing. An exact replay can read its saved result.
2. Check the inputs to automated dispatch. CRM lead and opportunity events
   use `crm` when a matching playbook is enabled. Approved waves accept
   `pr_review_requested`, `ci_failure`, `escalation` and `sla_breach`.
   Unknown events cannot select a default graph.
3. Pause submissions and coordinate the change with the operator. Let active
   work finish. Stop the previous consumers and outbox publishers before
   starting the new ones. An older worker can still choose coding or silently
   acknowledge an unsupported kind. During rollback keep intake paused and
   keep unreviewed deliveries away from any older worker.
4. In isolated staging check a supported submission, a rejected missing
   kind and an unchanged historical lookup. Confirm that rejects create no
   task, budget entry or outbox row. Verify a matching idempotent retry can
   still read the original cached response. Keep `sequential`, `parallel`
   and unknown historical kinds out of execution, recovery and stale cleanup.
   Compare held rows and DLQ counts before reopening intake.

Board imports and `kanban create` create cards. They never request execution.
A `pending` card without an outbox row has no delivery to recover. This also
applies to messages missing from the period before durable outbox adoption.
Keep the originals intact.

### Verify work before reporting completion

A tenant worker must first read a queued parent and claim its start once.
The claim is a status update with `action` set to `start_once` and the exact
parent kind. Use it only for an existing project or a coordinator configured
to dispatch children. Keep remote coordination off unless the operator has
already authorized it. A board card supplies no such authorization.

The worker validates the plan before dispatch. A child requires an explicit
`coding` or `research` kind, a unique slot and the normal admission and budget
checks. It submits once, then reads the child through the tenant API. Check the
parent link, task identity, kind, description, terminal time and result before
continuing. Every planned child must be accounted for. A missed response,
rejection, pending child or timeout stops the sequence. Earlier tasks can
continue or incur usage. Inspect those records before any manual decision.
Never resubmit to resolve an uncertain outcome.

A child may be visible as pending before the outbox commits its queued status.
The worker checks the same slot again briefly without writing. If it stays
pending, the delivery stays unacknowledged. Reclaimed child deliveries only
read existing state. Check the parent, child, queue and prior debits together
before any intervention.

The status API locks a task before changing it. A second start or a write
after completion, failure or cancellation returns 409. A parent can finish
successfully only when the same tenant's worker supplies the ordered IDs of
its completed children and every admitted slot has evidence. A local
Puppeteer run without worker children must supply a summary and matching
success and subtask counts. The worker reads the committed parent outcome
before announcing it. An unconfirmed transition produces no outcome event.
Look for `Task status unconfirmed` in quarantine and reconcile it against
the task record. A missing event alone does not imply that a write failed.

Keep publication and deployment held for review. A future cutover must
drain old consumers before enabling this API and matching workers. Older
workers can continue after rejected writes. Review the existing backlog
first. Work created before slot keys may be indistinguishable from ordinary
standalone requests. Do not infer parentage from descriptions or backfill
provenance.

The API reserves `selva-child:` for tenant workers and records the worker
creator on admission. A child must claim its queued row once against the
still-running parent and exact slot. A recovered child delivery can only
read the outcome. Check the terminal time and result after a single write,
including a lost response. For an unconfirmed outcome, preserve only the
stream reference in quarantine before acknowledgement. If a reclaim
finds the child still running or quarantine cannot be confirmed, leave
delivery pending. Reconcile legacy, cancelled,
or in-flight work against the original task and history. A quarantine
receipt never indicates successful work.

For research, require attributable search results, synthesis and a nonempty
report. Missing search configuration or a failed step yields an error.
A prose report cannot stand in for a caller's structured domain response.
For coding, require a passing pytest run for the current iteration,
review and explicit human approval. Publication is disabled in this version.
The worker has no approved integration that can confirm its own dedicated
identity, host, repository and task branch. It stops before staging and keeps
the worktree. A parent waiting for this child cannot report success.

An integration must recheck the binding before each operation. Plain tokens,
operator logins and repository configuration cannot authorize publication.
Keep existing credentials untouched. If a result is uncertain, preserve
the checkout and check the branch and PR independently. Do not retry the
operation automatically. A push alone establishes neither PR creation nor
deployment. Keep historical records unchanged.

For a saved custom workflow the simple local path checks every step in one
uninterrupted chain of literals, pass-through steps and single-pass counters.
It verifies the final checkpoint. Treat branching, tools, UI steps and other
workflow shapes separately. This check does not certify them or any optional
learning provider.


### Tasks saved while Redis was down

Nexus saves the task and its outbox message together. On a publish failure
the task can stay `pending` and its outbox row becomes `retryable`. Workers
check due rows about every five seconds. They skip held rows while looking for
eligible work. Compare outbox depth and stale counts with the inventory.
A held row can remain visible in both gauges. Its presence alone does not
justify a replay.

Check that the task is unstarted, its state is pending or queued, its kind
is supported, and the stream, task, organization and kind agree. A saved
custom definition also has to pass validation. Leave mismatches for the
owner. Preserve existing records, identifiers and statuses. Do not edit
the payload, convert a kind to coding or enqueue a replacement.

### Stalled deliveries and DLQ inspection

Use the normal worker recovery path for stalled deliveries. Check the
pending summary, consumers and DLQ depth first.

```bash
redis-cli XPENDING selva:task-stream selva-workers
redis-cli XINFO CONSUMERS selva:task-stream selva-workers
redis-cli XLEN selva:task-dlq
```

The DLQ also contains receipts with only `original_id` and a fixed `error`.
`Malformed task stream data` means the transport could not decode the entry.
`Unroutable task envelope` means the worker could not select a graph,
including an invalid stored definition. `Parent start unconfirmed` means a
worker could not prove it owns the start. The parent may already be running.
Inspect the parent, its children and their receipts. Keep these records out
of automated replay. Deliveries require a confirmed dead-letter write before
acknowledgement. If writing or acknowledging has
an uncertain outcome, the original can stay pending and receipts can repeat.
Correlate by source stream ID. A receipt does not prove durable replication
or successful execution. Entries already lost to trimming may have no
recoverable reference.

Use the restricted incident process for record review. Older DLQ entries
can contain complete task payloads. Keep those and organization details
out of tickets and logs. Preserve both streams, pending entries and
consumers. Avoid manual claims, replay, deletion or blanket trimming.
Escalate unresolved records to the owner with counts and fixed reasons.

---

## Redis Failover

### Managed Redis (Recommended for Production)

When using AWS ElastiCache or GCP Memorystore:

- Failover is automatic with replica promotion
- Application reconnection is handled by the Redis client library
- No operator action required beyond monitoring for failover completion

### Self-Hosted Redis

Use Redis Sentinel or Redis Cluster for high availability:

- Sentinel monitors the primary and promotes a replica on failure
- Ensure `REDIS_URL` uses a Sentinel-aware connection string
- Workers and nexus-api will reconnect automatically after a brief interruption

### Impact of Redis Loss

| Capability | Impact | Recovery |
|-----------|--------|----------|
| Task stream | New tasks cannot be enqueued or dequeued | Tasks persist as `pending` in PostgreSQL; re-enqueue after Redis recovers |
| Pub/sub (approval events) | Real-time approval notifications stop | Workers fall back to polling PostgreSQL for approval status changes |
| Rate limiting | Rate limits not enforced | Middleware degrades gracefully; requests pass through |
| Caching | Cache misses; slightly higher DB load | Self-healing on reconnect |
| Colyseus (Redis DB 1) | Game state sync may degrade | Colyseus recovers on reconnect; ephemeral state rebuilt from API |

### Recovery Steps

```bash
# 1. Verify Redis is down
redis-cli -h <redis-host> PING

# 2. Restart Redis
kubectl rollout restart deployment/redis -n selva
# or
docker compose -f infra/docker/docker-compose.yml restart redis

# 3. Wait for healthcheck
kubectl wait --for=condition=ready pod -l app=redis -n selva --timeout=60s

# 4. Verify connectivity
redis-cli -h <redis-host> PING

# 5. Check for held deliveries before reconnecting the current workers.
redis-cli XPENDING selva:task-stream selva-workers
redis-cli XLEN selva:task-dlq

# 6. Follow Worker Crash Recovery. Preserve pending and historical tasks.
```

---

## Database Failover

### Backup Operations

```bash
# Create a backup
make db-backup

# Restore from a backup
make db-restore BACKUP_FILE=./backups/selva_20260313_020000.dump

# Verify a backup's integrity
make db-verify-backup BACKUP_FILE=./backups/selva_20260313_020000.dump
```

Automated backups run daily at 02:00 UTC via a Kubernetes CronJob
(`infra/k8s/production/backup-cronjob.yaml`). Retention: 30 daily, 12 weekly.

### Check Migration State

```bash
uv run --directory apps/nexus-api alembic current
```

Expected output includes the latest migration revision. If the revision is behind
the codebase, run migrations:

```bash
uv run --directory apps/nexus-api alembic upgrade head
```

In production the `nexus-api-migrate` PreSync job runs them, and a failure
blocks the deploy. The database can refuse a new pod for its first seconds, so the
job retries the connection for up to `MIGRATION_DB_WAIT_SECONDS` (120) in each
of its three attempts. If its log ends in a connection error after that wait,
check PgBouncer and the network policies, then sync again.

### Recovery Procedure

See [DISASTER_RECOVERY.md](./DISASTER_RECOVERY.md) for full database loss scenarios.

Quick reference for single-database recovery:

```bash
# 1. Check if PostgreSQL is reachable
psql "$DATABASE_URL" -c "SELECT 1;"

# 2. If the instance is up but data is corrupt, restore from backup
make db-restore BACKUP_FILE=<path-to-dump>

# 3. Run migrations to ensure schema is current
make db-migrate

# 4. Verify table presence and row counts
make db-verify-backup BACKUP_FILE=<path-to-dump>

# 5. Restart services to clear stale connection pools
kubectl rollout restart deployment/nexus-api -n selva
kubectl rollout restart deployment/workers -n selva
kubectl rollout restart deployment/gateway -n selva

# 6. Verify API health
curl -sf http://nexus-api:4300/api/v1/health/ready | jq .
```

### Connection Pool Exhaustion

Symptoms: nexus-api returns 500 errors, logs show `QueuePool limit reached` or
`connection pool exhausted`.

```bash
# Check for long-running transactions
psql "$DATABASE_URL" -c "
  SELECT pid, now() - xact_start AS duration, query
  FROM pg_stat_activity
  WHERE state = 'active' AND xact_start < now() - interval '5 minutes'
  ORDER BY duration DESC;
"

# Terminate long-running queries if necessary
psql "$DATABASE_URL" -c "SELECT pg_terminate_backend(<pid>);"

# Restart nexus-api to reset connection pools
kubectl rollout restart deployment/nexus-api -n selva
```

---

## Approval Timeout Handling

Approval requests that remain in `pending` status indicate a tactician has not
responded. This can happen when no user is connected to the office UI or when
WebSocket delivery fails.

### Find Stale Approvals

```sql
SELECT id, agent_id, tool_name, created_at,
       now() - created_at AS age
FROM approval_requests
WHERE status = 'pending'
  AND created_at < now() - interval '1 hour'
ORDER BY created_at;
```

### Auto-Deny Stale Approvals

Apply a blanket timeout denial for approvals older than 1 hour:

```sql
UPDATE approval_requests
SET status = 'denied',
    feedback = 'Auto-denied: timeout (>1 hour without response)'
WHERE status = 'pending'
  AND created_at < now() - interval '1 hour';
```

After denying stale approvals, the corresponding workers (if still waiting) will
receive the denial and abort their current task. If the workers have already
timed out, the associated `swarm_tasks` rows may also need cleanup:

```sql
UPDATE swarm_tasks
SET status = 'failed',
    error_message = 'Approval timed out'
WHERE status = 'in_progress'
  AND id IN (
    SELECT DISTINCT task_id
    FROM approval_requests
    WHERE status = 'denied'
      AND feedback LIKE 'Auto-denied: timeout%'
  );
```

---

## Scaling Procedures

### When to Scale

| Trigger | Metric | Threshold | Action |
|---------|--------|-----------|--------|
| High CPU | CPU utilization | > 70% sustained (5 min) | HPA handles automatically |
| Deep queue | `stream_length` | > 50 | Scale workers manually if CPU-based HPA has not triggered |
| High latency | p95 response time | > 500ms | Scale nexus-api |
| Memory pressure | Memory utilization | > 85% | Investigate leaks, then scale |

### HPA Configuration

HPA definitions are in `infra/k8s/production/hpa.yaml`:

| Service | Min Replicas | Max Replicas | CPU Target |
|---------|-------------|-------------|------------|
| nexus-api | 2 | 6 | 70% |
| office-ui | 2 | 4 | 70% |
| workers | 1 | 5 | 70% |

### Manual Scaling

```bash
# Scale nexus-api
kubectl scale deployment/nexus-api --replicas=4 -n selva

# Scale workers
kubectl scale deployment/workers --replicas=5 -n selva

# Scale office-ui
kubectl scale deployment/office-ui --replicas=3 -n selva

# Verify
kubectl get pods -n selva -l app.kubernetes.io/part-of=selva-office
```

### Colyseus Scaling

Colyseus is a stateful WebSocket server with in-memory game state. It runs as a
**single instance** and cannot be horizontally scaled without session affinity and
a shared state backend. See `docs/COLYSEUS_SCALING.md` for architectural options.

For now, the PodDisruptionBudget (`infra/k8s/production/pdb.yaml`) ensures at
least 1 colyseus pod remains available during rolling updates.

### Pod Disruption Budgets

| Service | `minAvailable` |
|---------|---------------|
| nexus-api | 1 |
| office-ui | 1 |
| colyseus | 1 |

---

## Alert Response Procedures

### High Queue Depth

**Alert**: `stream_length > 50` or `pending > 25`

1. Check worker health: `curl -sf http://workers:4305/health | jq .`
2. If `queue_connected: false`, workers lost Redis connection. Restart workers.
3. If workers are healthy but slow, check LLM provider latency and availability.
4. Scale workers: `kubectl scale deployment/workers --replicas=5 -n selva`
5. Monitor queue drain: `watch -n 5 'redis-cli XLEN selva:task-stream'`
6. Scale back down after the backlog clears.

### Redis Circuit Breaker Open

**Alert**: nexus-api logs `Redis readiness check failed` or `/ready` returns `"redis": "unavailable"`

1. Check Redis connectivity: `redis-cli -h <redis-host> PING`
2. Check Redis memory: `redis-cli INFO memory | grep used_memory_human`
3. If Redis is OOM (`maxmemory` reached), check for key bloat:
   `redis-cli INFO keyspace`
4. Restart Redis if unresponsive.
5. Restart nexus-api and workers after Redis recovers.

### Database Connection Pool Exhausted

**Alert**: nexus-api returns 503, logs show pool errors

1. Check for long-running transactions (see [Database Failover](#database-failover)).
2. Terminate stuck queries if safe.
3. Restart nexus-api to reset connection pools.
4. If recurring, increase pool size in nexus-api configuration.

### Worker Task Timeout

**Alert**: Worker health shows `current_task` with no change for > 10 minutes

1. Check LLM provider health (the provider URL is in worker environment variables).
2. Check DLQ depth and follow [DLQ inspection](#stalled-deliveries-and-dlq-inspection).
3. Check worker logs: `kubectl logs deploy/workers -n selva --tail=200`
4. If the worker is truly stuck, restart it:
   `kubectl rollout restart deployment/workers -n selva`
5. Stalled messages will be auto-claimed by the restarted worker.

### Sentry Error Spike

**Alert**: Sentry reports elevated error rate for any service

1. Check the Sentry dashboard for the specific error and affected service.
2. Correlate with recent deployments:
   `kubectl rollout history deployment/<service> -n selva`
3. If the error was introduced by a recent deployment, roll back:
   `kubectl rollout undo deployment/<service> -n selva`
4. If not deployment-related, investigate the root cause using logs and traces.

### Colyseus Disconnection Cascade

**Alert**: Multiple clients report disconnection, office-ui shows no agents

1. Check colyseus health: `curl -sf http://colyseus:4303/health`
2. If unresponsive, restart: `kubectl rollout restart deployment/colyseus -n selva`
3. Clients will automatically reconnect and rebuild state from the API.
4. Check for OOM: `kubectl describe pod -l app.kubernetes.io/name=colyseus -n selva`
   (look for `OOMKilled` in last termination reason).

---

## Useful Redis Commands

### Connection and General

```bash
# Test connectivity
redis-cli PING

# Server info summary
redis-cli INFO server | grep -E "redis_version|uptime"

# Memory usage
redis-cli INFO memory | grep -E "used_memory_human|maxmemory_human|mem_fragmentation_ratio"

# Keyspace summary
redis-cli INFO keyspace

# Connected clients
redis-cli INFO clients | grep connected_clients

# Slow log (last 10 slow commands)
redis-cli SLOWLOG GET 10
```

### Task Stream Operations

```bash
# Stream length (total messages)
redis-cli XLEN selva:task-stream

# Stream info (first/last entry, groups)
redis-cli XINFO STREAM selva:task-stream

# Consumer group info
redis-cli XINFO GROUPS selva:task-stream

# Per-consumer details (name, pending, idle time)
redis-cli XINFO CONSUMERS selva:task-stream selva-workers

# Read the 5 most recent messages
redis-cli XREVRANGE selva:task-stream + - COUNT 5

# Read the 5 oldest messages
redis-cli XRANGE selva:task-stream - + COUNT 5

# Pending entry list summary
redis-cli XPENDING selva:task-stream selva-workers

# Detailed pending (with consumer name and idle time)
redis-cli XPENDING selva:task-stream selva-workers - + 10
```

### Dead Letter Queue

```bash
# DLQ depth
redis-cli XLEN selva:task-dlq

# View DLQ entries
redis-cli XRANGE selva:task-dlq - + COUNT 10

# Delete a specific DLQ entry after investigation
redis-cli XDEL selva:task-dlq <message-id>

# Clear entire DLQ (use with caution)
redis-cli XTRIM selva:task-dlq MAXLEN 0
```

### Pub/Sub Debugging

```bash
# List active pub/sub channels
redis-cli PUBSUB CHANNELS

# Subscribe to a channel for debugging (blocks terminal)
redis-cli SUBSCRIBE selva:approvals

# Count subscribers on a channel
redis-cli PUBSUB NUMSUB selva:approvals
```

### Rate Limiting Keys

```bash
# selva:ratelimit:account:<sub>:<minute>  a signed-in account
# selva:ratelimit:<address>:<minute>      everyone else, by client address
redis-cli KEYS "selva:ratelimit:*"

# Check TTL on a rate limit key
redis-cli TTL "selva:ratelimit:<key>"

# Clear all rate limit state (use during incidents if rate limiting is blocking recovery)
redis-cli EVAL "for _,k in pairs(redis.call('KEYS','selva:ratelimit:*')) do redis.call('DEL',k) end" 0
```

### Maintenance

```bash
# Trigger an AOF rewrite (reduces file size)
redis-cli BGREWRITEAOF

# Check AOF rewrite status
redis-cli INFO persistence | grep aof

# Flush a specific database (DB 0 = nexus-api, DB 1 = colyseus)
# WARNING: destroys all data in that database
redis-cli -n 0 FLUSHDB
redis-cli -n 1 FLUSHDB
```

---

## Running Multiple Workers

### How Consumer Group Sharing Works

All worker instances share the Redis Streams consumer group `selva-workers`.
Each worker registers as a unique consumer (hostname + PID). Redis guarantees
that each stream message is delivered to exactly one consumer within the group,
providing automatic work distribution.

### Concurrency Within a Single Worker

Each worker process runs up to `MAX_CONCURRENT_TASKS` (default 3) tasks in
parallel using an `asyncio.Semaphore`. The worker reads `count=MAX_CONCURRENT_TASKS`
messages per stream read and processes them concurrently.

Set this via the `MAX_CONCURRENT_TASKS` environment variable:

```bash
MAX_CONCURRENT_TASKS=5  # Allow 5 concurrent tasks per worker
```

### Starting Multiple Workers

```bash
# K8s: scale the deployment
kubectl scale deployment/workers --replicas=3 -n selva

# Local: run multiple worker processes
LOCAL_WORKER=yes MAX_CONCURRENT_TASKS=3 make worker &
LOCAL_WORKER=yes MAX_CONCURRENT_TASKS=3 make worker &
```

### Verifying Consumer Group Membership

```bash
# List all consumers and their status
redis-cli XINFO CONSUMERS selva:task-stream selva-workers
```

Each consumer entry shows:
- **name**: unique consumer ID (hostname + PID)
- **pending**: number of messages currently being processed
- **idle**: milliseconds since last interaction

### Graceful Shutdown

Workers drain active tasks on shutdown. When receiving SIGTERM or SIGINT:
1. The worker stops reading new messages from the stream.
2. Active tasks continue until completion (or graph timeout).
3. The process exits after all active tasks finish.

Unacknowledged messages from a killed worker (SIGKILL) are reclaimed by other
workers via `XAUTOCLAIM` on their next startup.

### Retained coding work

A worker reports aged worktrees at startup and on its existing interval.
`WORKTREE_STALE_HOURS` controls reporting. Inspect sibling `_worktrees`
directories as well. A quiet report cannot establish that all work is gone.

A coding job reserves its own task directory. A duplicate reservation stops
the new attempt. Author and committer details apply to a single commit.
The worker attempts removal only for a clean checkout with an acknowledged
push, successful PR step and synchronized branch. A reservation can remain
after removal to prevent accidental reuse.

Preserve ignored files, pending approvals, uncertain pushes and local commits.
Verify disk capacity, task history, branch ownership and remote state before
retiring a checkout. The separate operator cleanup target can erase work
based solely on its age. Keep it out of automatic recovery and collision
handling.

### Stale Task Reaping

The operator endpoint `POST /api/v1/swarms/tasks/reap-stale` marks supported
queued or pending tasks older than one hour as failed across tenants.
It skips retired and unknown kinds, incompatible bridge messages and
external tasks that are not research. Internal project records remain
eligible. Inspect any held outbox rows before considering this operation.
Never use it to clear a backlog.

### DLQ Monitoring

Check the DLQ depth via the health endpoint:

```bash
curl -sf http://nexus-api:4300/api/v1/health/dlq-stats | jq .
```

Depth includes both quarantine receipts and tasks that exhausted retries.
The `recent` entries may contain full task payloads. Follow the restricted
incident process and [DLQ inspection](#stalled-deliveries-and-dlq-inspection).
Only authorized operators using the existing worker token may read them.

```bash
curl -sf -H "Authorization: Bearer $WORKER_API_TOKEN" \
  http://nexus-api:4300/api/v1/health/dlq-stats | jq .recent
```

---

## Appendix: Environment Variables

Key environment variables referenced in this runbook. Secrets are stored in the
`selva-secrets` Kubernetes Secret. Non-secret configuration is in the
`selva-config` ConfigMap (`infra/k8s/production/configmap.yaml`).

| Variable | Service | Description |
|----------|---------|-------------|
| `DATABASE_URL` | nexus-api, workers | PostgreSQL connection string |
| `REDIS_URL` | nexus-api, workers, colyseus | Redis connection string (DB 0 for nexus-api/workers, DB 1 for colyseus) |
| `NEXUS_API_PORT` | nexus-api | HTTP port (default: 4300) |
| `COLYSEUS_PORT` | colyseus | WebSocket port (default: 4303) |
| `GATEWAY_HEALTH_PORT` | gateway | Health server port (default: 4304) |
| `HEARTBEAT_CRON` | gateway | Cron schedule for heartbeat ticks (default: `*/30 * * * *`) |
| `SECRET_KEY` | nexus-api, workers | Application secret for token signing |
| `JANUA_ISSUER_URL` | nexus-api, office-ui | Janua authentication issuer URL |
| `GITHUB_TOKEN` | legacy worker setting | Ignored for coding task publication. Leave unset for this path. |
| `ENCLII_API_URL` | workers | Base URL of the Enclii deployment API |
| `ENCLII_DEPLOY_TOKEN` | workers | Bearer token for authenticating with Enclii deploy API |
| `PORKBUN_API_KEY` | workers | Porkbun registrar API key used by Selva DNS tools for domain inventory and nameserver operations |
| `PORKBUN_SECRET_KEY` | workers | Porkbun registrar secret key paired with `PORKBUN_API_KEY`; stored only in `selva-secrets` |
| `ENVIRONMENT` | all | `development` / `production` |

---

## Appendix: File Locations

| File | Purpose |
|------|---------|
| `infra/docker/docker-compose.yml` | Full Docker Compose stack |
| `infra/docker/docker-compose.dev.yml` | Development-only (PostgreSQL + Redis) |
| `infra/k8s/production/hpa.yaml` | HorizontalPodAutoscaler definitions |
| `infra/k8s/production/pdb.yaml` | PodDisruptionBudget definitions |
| `infra/k8s/production/service-monitors.yaml` | Prometheus ServiceMonitor definitions |
| `infra/k8s/production/configmap.yaml` | Non-secret configuration |
| `infra/k8s/production/backup-cronjob.yaml` | Automated daily backup CronJob |
| `scripts/backup-postgres.sh` | Manual backup script |
| `scripts/restore-postgres.sh` | Manual restore script |
| `scripts/verify-backup.sh` | Backup integrity verification |
| `apps/nexus-api/nexus_api/routers/health.py` | Health and readiness endpoints |
| Worker package `health.py` | Worker health server |
| `apps/gateway/src/index.ts` | Gateway health server |
| `apps/colyseus/src/index.ts` | Colyseus health endpoint |
