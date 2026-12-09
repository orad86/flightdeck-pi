/*
 * imu-tab.js — Status-tab IMU readout (RSX-UM7), text only
 * ========================================================
 * Exports window.ImuTab with the standard tab lifecycle. The graphical
 * artificial horizon now lives on the dedicated PFD tab (pfd-tab.js); the
 * Status tab keeps the IMU box as a plain readout table so Status is purely
 * tables / textual data.
 *
 *   ImuTab.init()         — no-op (kept for a uniform tab API)
 *   ImuTab.onShow()       — no-op (text updates are cheap + unconditional)
 *   ImuTab.onHide()       — no-op
 *   ImuTab.onTelemetry(t) — every WebSocket push; fills the six IMU pods
 *                           (ROLL/PITCH/HDG/TRK/MAG/V·S) + the fusion pill from
 *                           t.imu. t.imu === null means the IMU is disconnected
 *                           (app.js hides the whole box) — we show "NO IMU".
 *
 * Live only: values come straight from the backend; there is no mock. The
 * fusion mode (FUSED / DEGRADED / UNAIDED) drives the pill so the operator
 * knows when the attitude is GPS-aided (ADR-0008). The pod element ids are
 * imu-prefixed so they never collide with the GPS box (which also has a TRK).
 */

window.ImuTab = (() => {
  function _fmt1(value) {
    return value == null ? "—" : value.toFixed(1);
  }
  function _fmt0(value) {
    return value == null ? "—" : String(Math.round(value));
  }

  function _set(id, text) {
    const el = document.getElementById(id);
    if (el) el.textContent = text;
  }

  // Fusion mode → pill text + colour. The pill is the operator's honesty cue.
  const _PILL = {
    FUSED: { text: "FUSED", cls: "is-good" },
    DEGRADED: { text: "DEGRADED", cls: "is-warn" },
    UNAIDED: { text: "LIVE", cls: "is-good" },
  };

  function _setPill(mode) {
    const pill = document.getElementById("imu-pill");
    if (!pill) return;
    const spec = _PILL[mode] || _PILL.UNAIDED;
    pill.textContent = spec.text;
    pill.classList.remove("is-good", "is-warn");
    pill.classList.add(spec.cls);
  }

  function _updateReadouts(t) {
    _set("imu-roll", _fmt1(t.rollDeg));
    _set("imu-pitch", _fmt1(t.pitchDeg));
    _set("imu-hdg", _fmt0(t.headingDeg));
    _set("imu-trk", _fmt0(t.gpsTrackDeg));
    _set("imu-mag", _fmt0(t.magHeadingDeg));
    _set("imu-vs", t.verticalSpeedFpm == null ? "—" : String(Math.round(t.verticalSpeedFpm)));
    // The authoritative heading is GPS-true when fused-and-moving, else magnetic.
    _set("imu-unit-hdg", t.headingIsTrue ? "°T" : "°M");
  }

  function onTelemetry(t) {
    if (t.imu == null) {
      // IMU disconnected — app.js hides the box; blank the pill so a reconnect
      // starts clean. No mock data is ever synthesised.
      const pill = document.getElementById("imu-pill");
      if (pill) {
        pill.textContent = "NO IMU";
        pill.classList.remove("is-good", "is-warn");
      }
      return;
    }
    _setPill(t.imu.fusionMode);
    _updateReadouts(t.imu);
  }

  function init() {}
  function onShow() {}
  function onHide() {}

  return { init, onShow, onHide, onTelemetry };
})();
