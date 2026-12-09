# ADR-0022 · On-device copilot: a local LLM driving the shared command path

**Status:** Superseded by [ADR-0035](0035-copilot-not-in-public-release.md) (feature removed) · **Date:** 2026-07-02
**Builds on:** ADR-0004 (web layer off the data path), ADR-0010 / ADR-0011 (one command
path + trust model shared by humans and agents), ADR-0020 (web router split), ADR-0021
(the flight log the copilot will later enrich).

## Context

We want the appliance to be "AI-agentic": an operator (or an agent) should be able to drive
it in natural language — build a route, ask status — with the model running **on the Pi,
fully offline** (no cloud). Three hard constraints shape the design:

- **Lean dependencies** (CLAUDE.md rule 9): runtime deps are exactly pyserial, PyYAML,
  fastapi, uvicorn; anything else needs an ADR — so we want to add **none**.
- **Recording integrity is paramount** (ADR-0004): a copilot failure or heavy inference must
  never affect logging or broadcast.
- **The Pi is thermally constrained**: sustained CPU inference throttles the SoC.

## Decision

1. **The model runs as a SEPARATE OS process** — llama.cpp's `llama-server`, which exposes an
   OpenAI-compatible HTTP API — provisioned outside pip (a deploy script fetches the binary +
   a GGUF model; that provisioning is a follow-on PR). The web layer talks to it over the
   **standard library** (`urllib`), so the copilot adds **zero new Python runtime
   dependencies**. `HttpModelClient` is the real client; a `StubModelClient` drives tests.

2. **No agent framework.** The agent is a small, hand-written loop
   (`copilot/agent.py`) — no LangChain / LlamaIndex / cloud SDK. Rationale: a framework is a
   large dependency tree (usually cloud-oriented), whereas the loop is a short, auditable,
   offline, unit-testable function. This keeps rule 9 intact and the behaviour transparent.

3. **Off by default, isolated, bounded.** `copilot.enabled: false` ships safe (the copilot
   needs an active cooler). It is strictly off the data path (ADR-0004): a **single-flight**
   lock allows one turn at a time, the model call runs in a worker thread
   (`asyncio.to_thread`) so the event loop is never blocked, and the loop is bounded by
   `max_turns × timeout_s`. If the model server is down/slow, the endpoint returns **503** —
   logging and broadcast are untouched. When the real on-device model lands, it will be
   CPU-capped/niced in its systemd unit so it can never starve the data path.

4. **Constrained output.** The model is asked for JSON-object responses and a single-action
   contract (ADR-0023); grammar/`json_schema`-constrained decoding is the hardening path
   (small-model *native* tool-calling is unreliable).

5. **Injectable model client** (`ModelClient` Protocol) makes the whole copilot testable on
   macOS with no model and no network — the stub scripts each turn's reply.

## Consequences

- **Zero new runtime deps**; the wheel stays pyserial/PyYAML/fastapi/uvicorn.
- Fully testable offline (stub model); `/api/copilot` reports **503 until provisioned**, so
  merging this is safe on any unit.
- The tool catalog reuses the **one** command path (ADR-0010/0011), so the copilot can never
  drift from the human UI, and it can never reach the data path.
- Worst-case latency is bounded and single-flight; a hung model degrades to 503, not a wedge.
- Follow-ons: the deploy/systemd provisioning (CPU/mem caps, active-cooler note), the Copilot
  tab UI, and the model filling the flight log's `## Log` (ADR-0021).

## Alternatives considered

- **An agent framework (LangChain/LlamaIndex/AutoGen).** Heavy dependency tree, largely
  cloud-oriented, and overkill for a five-tool loop. Rejected (rule 9 + auditability).
- **A cloud LLM.** Violates the offline-in-the-field requirement. Rejected.
- **In-process inference (`llama-cpp-python`).** A heavy new runtime dependency that must be
  built on the Pi and would share the process (and GIL/*memory*) with the data path. Rejected
  in favour of a separate, isolatable server process reached over stdlib HTTP.
