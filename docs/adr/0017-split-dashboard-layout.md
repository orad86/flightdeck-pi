# ADR-0017 · Split-dashboard MFD: panes not tabs, floating sim, PFD NAV/FMS, appended approaches

**Status:** Accepted · **Date:** 2026-07-01
**Supersedes the layout of:** ADR-0009 (PFD tab), ADR-0014/0015 (mode/simulator UI
placement). **Refines the display of:** ADR-0008 (fusion pill), ADR-0010 (flight-plan
UI), ADR-0012 (OBS), ADR-0013 (approach mode). The instruments and nav math are
unchanged; this ADR is presentation + the command *surface* only (still ADR-0004
off the data path).

## Context

The web UI had grown dense and one-view-at-a-time: a brand header, a strip of
status "chips", a footer, and four segmented **tabs** (Status / Map / PFD / FPL).
An operator could not watch the PFD next to the Map or the flight plan, and the
same datum (FIX, ALT/GS/TRK, REC, client count) appeared as a header chip *and*
inside its own box. The operator asked for a professional, minimalist MFD where
each datum is shown once and several views share the screen. Two layout options
were weighed with the user (single-window split vs. detachable OS windows); the
**single-window split dashboard** was chosen as the most robust on a field tablet
(one WebSocket, always in sync), with the simulator controls as a **floating,
draggable in-app panel** rather than a separate window.

The web layer is still strictly off the data path (ADR-0004): this is a pure
presentation change — no logging/broadcast code is touched.

## Decision

1. **Panes, not tabs.** The four views become `.pane`s inside a horizontal flex
   `.dash`. A slim **dashbar** (replacing the header + tab bar) toggles each pane
   on/off (multi-select). Any subset can be visible at once; the whole thing
   stacks and scrolls below 900 px (phone/tablet portrait). Visibility and
   per-pane width persist in `localStorage`.

2. **Drag-to-resize between neighbours only.** `app.js` inserts a `.splitter`
   between each pair of visible panes. Dragging one transfers width between its
   two neighbours while holding their combined flex-grow constant, so the other
   panes don't move. The map is re-`invalidateSize()`d during/after a drag.

3. **All visible panes draw; hidden ones idle.** The dashboard manager calls each
   module's existing `onShow()/onHide()` per visibility (Leaflet, the PFD canvases,
   the FPL editor), so several graphical panes stay live off the single `/ws` feed.
   The PFD pane's toggle is shown only while the IMU is connected; losing the IMU
   removes the pane (never strands the operator).

4. **Each datum once — no header, no footer, no chips.** The header/footer and the
   status chip strip are deleted. The FIX indicator merges into the GPS box's
   quality pill; REC lives in the Recording box; the TCP client count moves to a
   Recording readout; TFC stays on the ADS-B box; the server-link state is one dot
   in the dashbar. The Status GPS ALT/GS/TRK pods are dropped (already on the PFD
   tapes + Map HUD).

5. **Simulator = a floating, draggable panel.** The simulator controls move out of
   the Status column into a `position: fixed` panel dragged by its header
   (position persisted), shown only in Simulator mode — so the operator can hand-
   fly while watching the PFD or Map. The playback bar stays docked in Status.

6. **PFD NAV | FMS mode selector (surfaces ADR-0012 OBS on the PFD).** A segmented
   NAV/FMS toggle appears whenever a plan is active. **FMS** is flight-plan
   navigation — magenta needles, the course bug slaved to the active leg's desired
   track, steppers locked. **NAV** engages VOR-style OBS to the active "TO"
   waypoint — green needles, the course bug is the OBS radial and its steppers are
   live. NAV → `POST /api/flightplan/obs` (no ident: the backend resolves the
   active waypoint), **seeding the radial with the current desired track** so the
   green needle starts aligned rather than on a stale bug; FMS → new
   `POST /api/flightplan/resume`, which restores the route stashed when OBS was
   engaged. The FPL editor **keeps showing the underlying route while NAV is
   engaged** (it does not mirror the single-station OBS plan), so the pilot's plan
   never appears to vanish. The OBS button is removed from the FPL page. The
   heading/course steppers also gain **press-and-hold acceleration** (1→5→10°) so a
   large change isn't a hundred taps.

7. **Approaches are appended from the destination airport row.** The standalone
   APPR button is replaced by an `APPR ▾` affordance on the destination airport
   row, listing only that airport's bundled approaches (ADR-0013). Selecting one
   appends its legs after the airport; picking another swaps them; "remove" strips
   them — so the approach is freely changeable. `PUT /api/flightplan` gains an
   `approach` flag so the combined route activates in approach mode (glideslope on
   the final legs).

8. **Instrument honesty pills only when they warn.** The PFD fusion pill (ADR-0008)
   is drawn only for the **DEGRADED** (amber) state; nominal FUSED/UNAIDED shows no
   badge (the removed green "LIVE" sticker carried no information). Redundant corner
   HDG/DTK/CRS/TRK text on the EHSI and the GPS-derived caption are removed — the
   heading box, bug bar, nav strip and needle colours already say it once. The
   **VNAV / ILS glideslope vertical-deviation needle moves from the EADI to the
   EHSI** (beside the compass), keeping the attitude ball uncluttered and grouping
   both deviation needles on the HSI.

9. **VNAV toggle + altitude preselect + colour scheme.** A **VNAV** button (amber)
   shows/hides the glideslope bar — independent of the lateral mode, so it can be on
   with either NAV or FMS. An **altitude preselect (ALT SEL)** follows the accepted
   PFD convention: a ± selector (100 ft steps, hold-accelerating) drives a cyan box
   at the top of the altitude tape plus a cyan bug on the tape. The PFD colour scheme
   is now: **NAV green · FMS magenta · VNAV amber · ALT SEL / heading cyan**. All are
   display-only, persisted in localStorage.

10. **VNAV standards (climb/descent).** The FPL pane sets the standard **descent
    glidepath** (default 3°, 2.5–4°) and **climb rate** (default 750 fpm, 200–3000)
    the VNAV path is built from (`vnav_target_alt_ft`): a descent holds level to the
    computed top-of-descent then follows the angle; a climb paces at the vertical rate
    via ground speed (straight-line fallback when GS is unknown, never synthetic). The
    rates live in `AppState` (off the data path), are read/written via
    `GET/POST /api/nav/vprofile` (bounds enforced → 422), and ride a `vProfile`
    telemetry block so every client stays in sync.

9. **FPL editor no longer self-clobbers.** The LEGS table is rebuilt only when the
   route structure changes and never while an altitude field is focused (it was
   rebuilt on every `/ws` tick, destroying edits + row buttons mid-interaction).
   The "MOD/ACTIVE/ERASE" banner becomes a single "Activate changes" button shown
   only when edits are pending; per-row actions are trimmed to Direct-To + remove.

## Consequences

- The PFD, Map, FPL and Status are visible together and independently resizable;
  the layout survives a reload and adapts to phone widths.
- No datum is shown twice; the "shiny sticker" density is gone.
- The change is HTML/CSS/JS only. Module lifecycles (`onShow/onHide/onTelemetry`)
  are reused verbatim, so each pane remained independently correct.

## Amendment (v0.1.65) · Panes are reorderable

Panes could be toggled and resized, but their left→right order was a fixed array
(`PANE_ORDER`). Operators want the same freedom for order that they have for
visibility and width, so the live order now lives in `dashState.order` (persisted in
the `dashLayout` localStorage key alongside `visible`/`grow`). `layoutDash()` drives
both the DOM order and the splitter insertion from it, and each pane header is an
HTML5 drag handle — grab a header, drop it on another pane to reorder. `normalizeOrder`
reconciles a stored order with the known panes so a newly added pane always appears and
a corrupt order can never hide one. The header drag is a separate gesture from the
splitter's pointer drag, so the two never conflict. HTML/CSS/JS only; no backend change.

## Alternatives considered

- **Detachable OS windows (one per view).** True multi-monitor, and matches "new
  window" literally, but awkward on a field tablet and multiplies `/ws` clients +
  moving parts. Rejected in favour of the single-window split.
- **Keep tabs, add a 2-up split toggle.** Less flexible than free pane toggles and
  still one-or-two views; rejected.
- **A 2×2 CSS grid with hide-collapsing cells.** Fiddlier to resize arbitrarily
  than a flex row of panes + splitters; rejected.
