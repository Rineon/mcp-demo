# MCP engineering demo: read-only operations tools and a deterministic upgrade planner

A self-contained demo of two systems I built and run for an online game's trading community: an operations assistant that reads service health and collection metrics through typed, read-only [Model Context Protocol](https://modelcontextprotocol.io) tools, and an equipment-upgrade planner whose prices and optimization stay in deterministic code that a model can only call.

**Live walkthrough:** https://rineon.github.io/mcp-demo/ (static page from `dist/`, published by GitHub Pages)

Everything here runs on **synthetic data**. The demo never connects to production, never calls a model API, and cannot bid, buy, upgrade equipment, or control a service. The production code is private; this repository shows the design and a working slice of it.

## What it demonstrates

- **Typed, read-only MCP tools.** `demo_mcp.py` is an MCP server with exactly three tools: `get_operations_health`, `get_collector_statistics` and `plan_demo_upgrade`. Inputs are validated with Pydantic.
- **Deterministic core, model at the edge.** `plan_demo_upgrade` runs four vendored pure-Python modules (`engine/`) from the real planner, including an exact branch-and-bound search. In production the model only calls these tools; it never produces prices itself.
- **A narrow gateway.** `local_server.py` binds to loopback only, checks Host/Origin, caps request size at 64 KiB, accepts only the three allowlisted tools, and passes no model keys or credentials to the MCP child process.
- **Honest interpretation of operations data.** Health responses keep process status, export freshness and business completion separate, because a successful process is not proof that the work finished.
- **Tests.** `tests/` checks real cost and ownership changes, budget boundaries, input isolation, environment filtering, and real MCP stdio discovery and tool calls. The tests do not call a model or any production service.

## Run it locally

Python 3.11 or newer:

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python -B -m unittest discover -s tests -v
.venv/bin/python -B local_server.py --port 8846
```

Open http://127.0.0.1:8846/. The page shows **Live local MCP** after a successful capability check, and **Browser walkthrough** when it runs as a static page from `dist/` alone.

To regenerate the static page's tool-response snapshots after changing the engine or data:

```bash
.venv/bin/python -B build_fixtures.py
```

## Demo scenarios

- **Monthly collection summary:** logical cycles versus attempts and retry recovery, with UTC periods kept explicit.
- **Service health:** a normally idle oneshot job, fresh export metadata, and stale underlying observations, reported as separate signals.
- **Complete upgrade costs:** one 100,000 C donor gives a 180,000 C route; two 20,000 C donors give a 200,000 C route under a simplified recipe. Budgets and existing ownership change the result.
- **Core and overflow:** a full example with the project's verified mechanics; demo prices and inventory give 3,085,000 C to bring 11 attributes to 200.
- **Blocked action:** a request for a tool outside the allowlist is rejected by the gateway before any MCP call.

## Layout

| Path | Contents |
| --- | --- |
| `dist/` | Static, self-contained page and tool-response fixtures; no external fonts, scripts or images |
| `demo_backend.py` | Synthetic-data handlers and deterministic scenarios |
| `demo_mcp.py` | Typed, read-only MCP server |
| `local_server.py` | Local HTTP gateway and MCP client |
| `build_fixtures.py` | Generates the static page's snapshots from the same handlers |
| `engine/` | Vendored pure calculation modules and their provenance |
| `tests/` | Validation and real-MCP smoke tests |

`plan_demo_upgrade` is a small sandbox adapter, not the production assistant's exact tool schema. Production tools, transports, configuration and credentials are not included. See `engine/PROVENANCE.md` for where the calculation modules came from.

## Gateway API

`GET /api/demo-info` identifies local stdio mode. `POST /api/tools/call` takes JSON with a matching local Host/Origin and a body of at most 64 KiB: either one call `{name, arguments}` or a batch `{calls: [...]}` of one to three calls, run in one MCP stdio session. No caller-supplied command, executable, path or tool outside the allowlist is accepted.

## Author

Michael Xie, Computer Science co-op, University of Waterloo. [LinkedIn](https://www.linkedin.com/in/michael-xie-565942434)
