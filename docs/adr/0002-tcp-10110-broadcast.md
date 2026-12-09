# ADR-0002 · Broadcast NMEA over TCP on port 10110

**Status:** Accepted · **Date:** 2026-06-07

## Context

iOS navigation apps need to consume the F9P's position over the Pi's WiFi
network. The apps in scope (iNavX, Aqua Map, SEAiq, iSailor, Navionics Boating)
accept NMEA-0183 over the network as a TCP or UDP source.

## Decision

Run a **TCP server on port 10110** and fan validated NMEA sentences out to every
connected client. 10110 is the de-facto standard "NMEA-0183-over-IP" port, so
apps recognise it with minimal user setup.

- Each nav app connects as a TCP client; the server tracks the set of clients.
- Each client has a **bounded** send buffer. On overflow the **oldest** queued
  sentence is dropped and a counter is incremented (a fresh fix matters more
  than a complete backlog) — see [ADR-0004](0004-fastapi-off-the-data-path.md)
  for the queue-sizing rationale.
- The raw **log** is never affected by broadcast behavior; logging gets the full
  unfiltered stream first.

## Alternatives considered

- **UDP broadcast:** simplest server, but no delivery guarantee and some apps
  require TCP. Rejected as the sole mechanism; may be added later if needed.
- **TCP + UDP both:** more surface area for little gain right now.

## Consequences

- We implement a small threaded TCP server (acceptor + per-client dispatch).
- Slow or dead clients degrade only their own stream, and visibly (drop count).
