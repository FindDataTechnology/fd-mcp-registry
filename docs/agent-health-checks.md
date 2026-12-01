# Periodic agent health checks

## The gap

The background health loop covered MCP servers only. An A2A agent's
`health_status` was written by three routes and nothing else:

- `POST /api/agents/register` (only when registration left it enabled)
- `POST /api/agents/{path}/toggle` (every enable re-probes)
- `POST /api/agents/{path}/health` (manual)

Nothing re-probed on a schedule. `_refresh_agent_health`'s own docstring said so:
"the periodic health loop only covers MCP servers".

The consequence is a route that outlives its backend. An agent enabled while its
runner was listening reads `healthy` forever; when that runner goes away the row
still says `healthy`, and the nginx generator keeps the `/agent/...` block
because it only skips agents that are not healthy.

Measured on the production registry, 2026-12-01:

- 33 enabled A2A agents, 30 of them with a `last_health_check` older than seven days
- 2 of those 33 backends were already dead (ports 8793 and 8791 refused connections)

## What changed

`HealthMonitoringService._run_health_checks` now calls
`_perform_agent_health_checks` after the MCP sweep, on the same beat.

Each enabled A2A agent is re-probed through the existing
`_probe_agent_backend_health` (the same function the toggle and manual `/health`
routes use, so the three can never disagree about what "healthy" means). A
changed status is persisted and marks nginx dirty, which withdraws or restores
the route.

MCP-shaped agent rows are skipped: they have no `/agent/` route, so a probe
result would be a number nobody reads.

A probe that raises is logged and the sweep continues. One unreachable backend
does not abandon the remaining agents.

## Configuration

| Variable | Default | Meaning |
|---|---|---|
| `AGENT_HEALTH_CHECK_ENABLED` | `true` | Set `false` to restore the old behaviour |
| `AGENT_HEALTH_CHECK_INTERVAL_SECONDS` | `0` | `0` follows `HEALTH_CHECK_INTERVAL_SECONDS` |
| `AGENT_HEALTH_CHECK_FAILURES_BEFORE_UNHEALTHY` | `2` | Consecutive failed probes before a seat is marked unhealthy |

The sweep is throttled by `_last_agent_check` so a longer agent cadence can ride
a shorter main beat without probing more often than configured.

## Why one failed probe is not enough

The probe tries the agent-card GETs first and falls back to a HEAD ping. For a
live backend the GETs are refused and only the HEAD answers, so the first result
of a sweep is not reliable evidence. On the first production sweep (2026-12-01)
that single result marked 27 live seats unhealthy and withdrew their routes for
one beat; the next sweep restored all of them.

A seat is therefore marked unhealthy only after
`AGENT_HEALTH_CHECK_FAILURES_BEFORE_UNHEALTHY` consecutive failures (default 2).
One success clears the count immediately: a seat that answers is healthy, and
there is nothing to average.

## What this does not do

It does not enable agents. A row is probed only while it is enabled, so an agent
that is disabled stays disabled. That is deliberate: the registry cannot know
whether a disabled agent's absence is intended.

It also does not fix the reverse case. An agent disabled because the registration
security scan failed (the scan fetches the backend card; the runner has not
started listening yet) is re-enabled by the platform's deploy path, not here.
