# Production readiness and reliability audit

Audit baseline: `13113979a11f6903eb346d27d378f7c965de941f`, 2026-12-07.
Scope: source code, actual CI artifacts, isolated services, offline UI output.
No Telegram client connection, real credentials, production database or server deployment was authorized or used.

**Release decision: remain alpha.** Passing synthetic workloads and application tests do not establish live streaming reliability.

## Findings and remediation

| ID | Severity | Evidence in baseline | Remediation / residual risk |
| --- | --- | --- | --- |
| R01 | High | `playlist_repo.add_to_queue` locks existing rows, so an empty queue cannot serialize concurrent inserts. `advance_queue` reads the new head after committing. | All four repository mutators now share a PostgreSQL transaction advisory lock, with a single-process SQLite test fallback; stable ordering uses position and ID; next head is read inside the transaction. Existing duplicate positions are not automatically repaired, and atomic DB/Telegram side effects remain a separate problem. |
| R02 | High | `transcode_pool` writes directly to the advertised cache path, accepts nonempty output, and does not reap canceled processes. | Central subprocess lifecycle, path-scoped writer serialization, atomic publish from a unique same-directory temporary file, bounded kill/reap; regression checks for concurrent writers and cancellation. Existing cached files are not retroactively verified; same-stem source name collisions, stale partials after SIGKILL and native library child processes still need staging verification. |
| R03 | High | `get_for_helper` and `stop_helper` use different locks; `stop_all` ignores starting helpers; canceled startup skips cleanup. | Shared per-helper lifecycle lock, drain starting helpers during shutdown, cancellation cleanup for both voice and client resources. Upstream transport disconnect/reconnect events and cross-instance reuse of the same Telegram account still require authorized staging tests. |
| R04 | High | Independent callbacks can advance/leave/join concurrently; repeat end events can also overlap. | Local transition ownership coalesces overlapping advances and serializes explicit leave. No distributed fencing or guarantee against delayed sequential duplicate stream-end events. Pause/seek/speed and queue intent/transport reconciliation need a unified generation protocol. |
| R05 | High | Seek tracker adds wall-clock ticks when paused; canceled tracker flushes stale position. Persisted state omits track duration and initial offset. | Use active playback anchors, do not flush retired tasks, persist duration/seek at track transitions, explicitly flush current positions on ordinary shutdown. Startup snapshot reads retry briefly; skip already active or joining chats. A failed DB write is still best-effort; do not claim exactly-once resume. |
| R06 | Critical | Runtime continues indefinitely on failed Redis renewal and does not probe its PostgreSQL lease connection. | Bounded renewal deadline and timeouts, PostgreSQL backend identity probe, shutdown request on ownership loss, nonzero exit after ownership-loss shutdown, skip final seek flush if lease is lost. Systemd control-group termination is explicit. This is fail-stop mitigation, not fencing against all scheduler stalls, failover or partitions. |
| R07 | High | Inner manual backup pipeline lacks pipefail; gzip can publish a failed dump. Restore may ignore SQL errors. | Restricted temporary output, pipeline failure propagation, gzip integrity check, no-overwrite publication; restore uses ON_ERROR_STOP and a single transaction; manual migration requires inactive unit. WSL controller test uses command doubles, not a restored real backup. |
| R08 | High | Open Dependabot advisory covers cryptography >=44,<50. Current source pin was 49.0.0. | Pin 50.0.0 (published distribution verified); CI must pass. Published 0.1.0 remains immutable and retains its previous dependency pin. Re-scan exact installed dependencies and publish a reviewed security update separately. |
| R09 | High | Recovery can delete persisted source after a resolver returns None, which can conflate an unsafe source with transient DNS/HTTP failure. Queue advancement commits before voice transport confirms change. | Open: introduce typed transient/permanent source errors and an idempotent playback-intent/outbox or generation protocol. Never bypass source validation. |
| R10 | High | Per-instance Redis and PostgreSQL leases do not prove global helper account exclusivity across independent databases. | Open: define exclusive account ownership across deployments, validate helper identity duplication and revoke/rotate compromised sessions. No unauthorized account probes. |
| R11 | Medium | Large `call_service.py` and admin modules have interleaved I/O, policy and state. | Extracted repeated media subprocess and queue transaction boundaries because their duplication caused real reliability defects. Avoid speculative wholesale refactor; future split of playback state/transport and administrative commands should preserve callback contracts. |
| R12 | Medium | Local runtime directory defaults could inherit permissive umask; manual DB commands still pass a credential-bearing URI to subprocess arguments. | Newly created runtime directories default to 0700; generated service already uses UMask=0077 and scoped writable paths; retain encrypted helper sessions and in-memory helper clients. Open: use restricted libpq passfiles or equivalent credential-free argv, review existing modes and symlinks, and rotate real credentials if exposed. |

## Baseline and benchmark evidence

First validated commit: `771f0ab0f50e37705288cab5eb5b64d8dafc2eae`.
[Real-service workflow run 47849497815](https://github.com/dibbed/telegram-voice-streamer/actions/runs/47849497815) produced JSON and JUnit artifacts.
The first workload run used Linux / Python 3.12.16 / 4 logical CPUs, PostgreSQL 16, Redis 7, and FFmpeg.
Each process used one disposable instance ID. These were sequential, independent scenario runs, not co-located simultaneous multi-instance bots.

| Metric | 4 chats / 8 tracks each | 12 chats / 12 tracks each |
| --- | ---: | ---: |
| App startup to DB and Redis readiness, ms | 1751.051 | 1608.085 |
| Queue append p95, ms | 1011.435 | 964.894 |
| Queue advance p95, ms | 75.750 | 213.507 |
| 2-second synthetic audio transcode p95, ms | 161.673 | 560.824 |
| Sampled peak process-tree RSS, MiB | 325.887 | 371.297 |
| Sampled peak process-tree CPU, % of one logical CPU | 339.70 | 377.10 |
| Total workload duration, seconds | 1.485 | 3.850 |
| Remaining child processes | 0 | 0 |

All queue positions/titles were unique; expected heads were drained in order. Real Redis had one owner under contention, cancellation released a real PostgreSQL transaction lock, and ffprobe recognized Opus outputs. The load script samples RSS/CPU every 50ms; short-lived peaks can be missed. Process-tree RSS can double-count shared pages. CPU and RAM exclude DB/Redis containers. Startup does not include Telegram login. No RTP/WebRTC packets, call bitrate, live helper limit, production concurrency or SLA is measured. Single-run numbers are observations, not performance regression thresholds.

Reproduce via `Real Service Validation` workflow on a reviewed branch. The script refuses non-loopback PostgreSQL, databases other than `streamer_test`, Redis outside DB 15, missing explicit audit opt-in, or a different instance ID. Never reuse that name for a real deployment.

## Security and operations review

- Reviewed helper session encryption/decryption and in-memory MTProto client construction in `helper_pool_service.py`; role checks and callback authorization are covered by existing tests. No real sessions were read.
- Reviewed the generated installer unit: restricted umask, no-new-privileges, private temporary space, systemd restart budget, isolated writable directories. These are source observations, not an installed host permissions audit.
- Review of current tracked file names found no actual .env, config.env, session, private key or SQLite database files. This is not a full secret scan of repository history or runtime credentials.
- No administrative production operation was executed. Before beta, exercise forbidden-role callback attacks, billing and broadcast idempotency, backup permissions, secrets rotation and access review in a disposable environment.
- Upgrade: drain all instances before moving between pre-audit and post-audit binaries. Back up DB and encrypted session/config material (separately, access-controlled); record source revision, Python dependency lock and migration head. Never share instance directories or databases.
- Backup: validate compressed file and checksum; restore into a NEW disposable database first. Check schema head, row counts, configuration ownership, and an authorized smoke test before any production cutover. Restore into an existing populated database is not a safe automatic rollback.
- Rollback: stop workers, restore compatible source/dependencies, and if migration is irreversible restore a separately verified pre-upgrade backup into a new database. Do not downgrade automatically without migration-specific evidence.
- Monitor readiness, Redis renewal failure, database pool wait/timeout, queue depth and p95/p99 latency, helper availability/quarantine, active calls, FFmpeg child count, disk pressure and cache cleanup. Alert on lease loss, repeated restarts, persisted-state write failure and pending intents. Keep logs free of credentials.

## Offline demonstration

`scripts/render_offline_panel_preview.py` renders actual application localization and keyboard factory output for player, developer and group panels (English/Persian) using synthetic input. The screenshot is a browser-rendered preview, not a live Telegram client screenshot. No actions are dispatched by the buttons. A real device capture requires an explicitly authorized test account and private group.

## Proposed alpha → beta gates (not attained)

These are proposed acceptance targets, not measured production guarantees. Agree targets with the operator before executing the staging phase.

| Gate | Required evidence |
| --- | --- |
| Correctness | All unit, integration, handler, packaging and real-service checks green on exact candidate SHA; record every skip and its reason. No untriaged critical/high findings. |
| Queue/transport | Fault-injection tests for stale stream-end, simultaneous next/stop/seek, Redis and DB disconnect, helper eviction, worker SIGKILL during playback, and repeated callback deliveries. No duplicate next, lost queued track, unauthorized action or stale owner mutation across at least 100 deterministic trials per failure class. |
| Capacity | On a named staging host, repeat synthetic profiles 10 times with raw per-instance CPU/RSS and p50/p95/p99 latencies, explicit warm/cold start. Establish baseline; gate p95 queue append <= 1.5 s, queue advance <= 300 ms for the 12x12 profile, and zero remaining children. Report variance; reevaluate budgets from real measurements rather than advertising these targets. |
| Multi-instance | Two concurrent workers with separate databases, Redis namespaces, media paths and distinct authorized helper accounts. No cross-instance leakage, same-account collisions or overlapping owners during network partition and recovery. |
| Live voice | Explicit authorization for private test groups and accounts, staged progression 1/2/4 concurrent calls, 60-minute soak, reconnect and seek tests, audio/video continuity and actual loss/latency observations. Stop if platform limits or safety risks arise; never test real users or advertise higher capacity without evidence. |
| Recovery | Define and measure recovery time and recovery point objectives for DB/Redis outage, helper disconnect, abrupt worker termination. Demonstrate persisted-state reconciliation with safe retry and bounded backoff. |
| Install/upgrade | Clean Ubuntu installation, package install from public PyPI, independent DB migrations, upgrade from previous release, controlled restart, full verified backup/restore on disposable services and documented rollback drill. |
| Security | Secret/history scan, exact dependency audit, session and backup permissions, authorization matrix, credential rotation procedure, independent review of residual high risks. Resolve genuine advisories on the shipped release; do not dismiss stale alerts without evidence. |
| Release | Reproducible wheel/sdist, versioned artifacts, source revision, checksums/attestations, limitations, migration instructions, changelog, and signed-off staging report. Never label production-ready solely because CI passes. |

The reliability update remains alpha; release 0.1.1 includes the reviewed fixes, but does not establish production readiness.

## Follow-up reliability hardening

- Waiting queue entries are read without deletion. On accepted transport, the exact head ID is acknowledged and playback state persisted in the same PostgreSQL transaction. If acknowledgment fails, the local pending marker blocks subsequent advances until reconciliation; seek writes skip pending acknowledgments. A crash between external transport acceptance and DB commit still permits replay. This is at-least-once recovery, not exactly-once Telegram delivery.
- A manual playlist start consumes its accepted head; ordinary playback/favorites queues are waiting-only. Before upgrading from older binaries, stop/drain workers and inspect existing queues for a legacy current entry; do not bulk-delete queue entries based on URLs alone.
- Recovery preserves ambiguous network and redirect-validation failures and never bypasses SSRF checks. Only deterministic invalid sources or explicitly denied media are discarded. The watchdog no longer deletes persisted state merely because it is old or kills FFmpeg by age. It probes the assigned helper rather than a global voice engine, and ignores stream-end updates from superseded helpers. A complete transport-generation protocol and cross-deployment helper exclusivity remain open.
- Readiness returns HTTP 503 until startup completes, on ownership loss, or when bounded PostgreSQL/Redis probes fail. Local metrics report active calls, pending queue acknowledgments, pooled helpers, registered FFmpeg children and Python RSS. Use an external alerting system on private monitoring endpoints; scrape thresholds are operator decisions.
- The isolated-worker/backup probe uses the exact PostgreSQL service container tools (server/client major versions must match), verifies a restored sentinel in a new disposable database and exercises synthetic worker SIGKILL/restart. Repeated workload emits raw RSS samples and latency results, not a long-term leak-free claim.
- Local Gitleaks v8.30.1 scan with verified release checksum, --all and 100% redaction found seven generic-api-key matches in available history; these matched synthetic/placeholder/repeated patterns in test workflows, documentation and tests. No credential was emitted; pattern scan does not establish absence of secrets. No history rewrite performed.

## Final hardening candidate

- The shared voice-helper coordinator is opt-in via `HELPER_COORDINATION_REDIS_URL`. All cooperating servers must use the exact same private Redis authority and database, with durable persistence and no eviction. Drain old versions before enabling it. Registered Telegram user IDs are required and checked against the connected client's identity before voice startup. Claims are deliberately persistent: after an abrupt crash, do not delete a claim until the old worker and account's voice transport are confirmed stopped. An ambiguous stop or Redis error retains the claim. This protects cooperating **voice runtimes**; standalone admin clients, account login tools and independent Redis authorities are outside this guarantee. It is not a consensus or fencing protocol.
- Stream-end events for stopped calls or replaced helpers are ignored. Repeat and advance share the same pending-ack check. A delayed duplicate event with no track generation is still indistinguishable from a genuine end event; external Telegram side effects and PostgreSQL cannot commit atomically. Do not claim exactly-once playback.
- The native installer rejects upgrades of an active unit. The disposable native validation workflow exercises setup, upgrade and same-schema source rollback without starting Telegram. A schema-changing rollback needs its own backup restore rehearsal.
- The short soak smoke emits incremental evidence. For an explicitly provisioned disposable loopback test environment, `python scripts/run_reliability_soak.py --seconds 86400 --interval 5 --output reports/soak-24h.jsonl` performs a 24-hour synthetic soak (259200 seconds for 72 hours). Set the audit environment required by the script; never use production resources. Only a final completed record proves the duration actually ran.
- Health and metrics probes use disposable services. External alerting still needs operator configuration (private endpoints, scrape and alert routing); no production alert delivery is assumed.

### Follow-up regression fixes

- HTTP health and metrics handlers consume bounded request headers before closing the TCP connection. This addresses the Linux connection-reset failure observed in the real-service workflow.
- Repeat and stream-end processing use a single serialized transition. A failed repeat attempt retains the waiting queue rather than silently advancing it.
- Shared helper ownership cannot be bypassed by a fallback voice engine or a cached unclaimed engine. Normal release requires both verified voice-call shutdown and client disconnection. PyTgCalls 3.x uses its public calls property and leave_call API; an uncertain result retains ownership.
- These checks are offline and do not establish end-to-end live Telegram fencing. All participating voice deployments must share one durable, private Redis authority; independently operated services that do not participate are outside this guarantee. Crash recovery intentionally prioritizes retaining queued work over an unprovable exactly-once external media side effect.
