/*
 * pfd-draw.js — canvas drawing primitives for the PFD (EADI + EHSI)
 * =================================================================
 * Exports window.PfdDraw: the palette and stateless drawing functions that
 * pfd-tab.js composes into the two instruments. Every function draws only from
 * its arguments (a 2D context plus values); none reads telemetry or tab state.
 */

window.PfdDraw = (() => {
  /* ---- palette (shared with the EFB theme) ---- */
  const SKY = "#1a6fa8",
    EARTH = "#8b5e3c",
    WHITE = "#ffffff";
  const ORANGE = "#ff5a1f"; // ownship boresight / aircraft symbol
  const MAGENTA = "#e85cff"; // FMS flight-plan course / FD command bars
  const CYAN = "#27d3ff"; // selected heading
  const GREEN = "#2fd07a"; // GPS track / NAV (OBS) course / active FMA
  const VNAV_COLOR = "#f0b429"; // VNAV / glideslope deviation (amber)
  const DIM = "#7e8b9c"; // inactive FMA text
  const TAPE_BG = "rgba(8,11,16,0.82)";
  const PX_PER_DEG = 4.0; // pitch ladder scale

  /* ------------------------------------------------------------------ */
  /* Small helpers                                                       */
  /* ------------------------------------------------------------------ */

  function pad3(n) {
    return String(((Math.round(n) % 360) + 360) % 360).padStart(3, "0");
  }

  function roundRect(ctx, x, y, w, h, r) {
    ctx.beginPath();
    ctx.moveTo(x + r, y);
    ctx.arcTo(x + w, y, x + w, y + h, r);
    ctx.arcTo(x + w, y + h, x, y + h, r);
    ctx.arcTo(x, y + h, x, y, r);
    ctx.arcTo(x, y, x + w, y, r);
    ctx.closePath();
  }

  function setupCanvas(id, w, h) {
    const c = document.getElementById(id);
    if (!c) return null;
    const dpr = window.devicePixelRatio || 1;
    c.style.width = w + "px";
    c.style.height = h + "px";
    c.width = w * dpr;
    c.height = h * dpr;
    const ctx = c.getContext("2d");
    ctx.scale(dpr, dpr);
    return ctx;
  }

  /* ------------------------------------------------------------------ */
  /* EADI primitives                                                     */
  /* ------------------------------------------------------------------ */

  // Attitude ball. +pitch (nose up) drops the horizon (more sky); +roll (right
  // wing down) tilts the horizon "/" — corrected attitude-indicator behaviour.
  function drawBall(ctx, cx, cy, r, roll, pitch) {
    ctx.save();
    ctx.beginPath();
    ctx.arc(cx, cy, r, 0, Math.PI * 2);
    ctx.clip();

    ctx.save();
    ctx.translate(cx, cy + pitch * PX_PER_DEG);
    ctx.rotate((-roll * Math.PI) / 180);
    ctx.fillStyle = SKY;
    ctx.fillRect(-r * 2, -r * 2, r * 4, r * 2);
    ctx.fillStyle = EARTH;
    ctx.fillRect(-r * 2, 0, r * 4, r * 2);
    ctx.strokeStyle = WHITE;
    ctx.lineWidth = 2;
    ctx.beginPath();
    ctx.moveTo(-r * 2, 0);
    ctx.lineTo(r * 2, 0);
    ctx.stroke();
    // pitch ladder ±30° in 5° steps (labelled every 10°)
    ctx.strokeStyle = "rgba(255,255,255,.78)";
    ctx.fillStyle = "rgba(255,255,255,.78)";
    ctx.font = "bold 10px 'Spline Sans Mono', monospace";
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    for (let d = -30; d <= 30; d += 5) {
      if (d === 0) continue;
      const y = -d * PX_PER_DEG,
        maj = Math.abs(d) % 10 === 0,
        len = maj ? 34 : 18;
      ctx.lineWidth = maj ? 1.5 : 1;
      ctx.beginPath();
      ctx.moveTo(-len, y);
      ctx.lineTo(len, y);
      ctx.stroke();
      if (maj) {
        ctx.fillText(Math.abs(d), len + 13, y);
        ctx.fillText(Math.abs(d), -len - 13, y);
      }
    }
    ctx.restore();

    // roll arc (fixed) + moving bank pointer
    ctx.save();
    ctx.translate(cx, cy);
    ctx.strokeStyle = "rgba(255,255,255,.6)";
    ctx.lineWidth = 1.5;
    ctx.beginPath();
    ctx.arc(
      0,
      0,
      r - 10,
      (-150 * Math.PI) / 180 - Math.PI / 2,
      (-30 * Math.PI) / 180 - Math.PI / 2,
    );
    ctx.stroke();
    [-60, -45, -30, -20, -10, 0, 10, 20, 30, 45, 60].forEach((td) => {
      const a = ((td - 90) * Math.PI) / 180,
        o = r - 10,
        i = o - (Math.abs(td) % 30 === 0 ? 12 : 7);
      ctx.lineWidth = Math.abs(td) % 30 === 0 ? 2 : 1;
      ctx.beginPath();
      ctx.moveTo(Math.cos(a) * i, Math.sin(a) * i);
      ctx.lineTo(Math.cos(a) * o, Math.sin(a) * o);
      ctx.stroke();
    });
    const a = ((roll - 90) * Math.PI) / 180,
      tipR = r - 26,
      baseR = r - 9,
      hw = 6;
    const px = -Math.sin(a),
      py = Math.cos(a);
    ctx.fillStyle = WHITE;
    ctx.beginPath();
    ctx.moveTo(Math.cos(a) * tipR, Math.sin(a) * tipR);
    ctx.lineTo(Math.cos(a) * baseR + px * hw, Math.sin(a) * baseR + py * hw);
    ctx.lineTo(Math.cos(a) * baseR - px * hw, Math.sin(a) * baseR - py * hw);
    ctx.closePath();
    ctx.fill();
    // fixed aircraft boresight
    [
      ["rgba(0,0,0,.5)", 5],
      [ORANGE, 3],
    ].forEach(([col, lw]) => {
      ctx.strokeStyle = col;
      ctx.lineWidth = lw;
      ctx.lineCap = "round";
      ctx.beginPath();
      ctx.moveTo(-38, 0);
      ctx.lineTo(-12, 0);
      ctx.moveTo(-12, 0);
      ctx.lineTo(-6, 7);
      ctx.moveTo(38, 0);
      ctx.lineTo(12, 0);
      ctx.moveTo(12, 0);
      ctx.lineTo(6, 7);
      ctx.stroke();
    });
    ctx.fillStyle = ORANGE;
    ctx.beginPath();
    ctx.arc(0, 0, 2.5, 0, Math.PI * 2);
    ctx.fill();
    ctx.restore();

    ctx.restore();
    // bezel
    ctx.strokeStyle = "#1e242e";
    ctx.lineWidth = 3;
    ctx.beginPath();
    ctx.arc(cx, cy, r, 0, Math.PI * 2);
    ctx.stroke();
  }

  // Single-cue flight-director command bars: a magenta inverted-V wedge the pilot flies
  // the fixed orange boresight into (ADR-0028). Positioned by the commanded pitch offset
  // (relative to current pitch) and banked to the commanded roll (relative to current
  // roll), clamped inside the ball. Advisory only — never controls the aircraft.
  function drawFdBars(ctx, cx, cy, r, roll, pitch, fd) {
    if (!fd || !fd.on || !fd.valid) return;
    const dPitch = (fd.pitchCmdDeg || 0) - pitch; // + ⇒ command is above (pull up)
    let by = cy - dPitch * PX_PER_DEG;
    by = Math.max(cy - r * 0.72, Math.min(cy + r * 0.72, by));
    const dRoll = (fd.rollCmdDeg || 0) - roll; // relative bank to fly
    ctx.save();
    ctx.beginPath();
    ctx.arc(cx, cy, r, 0, Math.PI * 2);
    ctx.clip();
    ctx.translate(cx, by);
    ctx.rotate((dRoll * Math.PI) / 180);
    // Wedge: two wings sloping up to a shallow centre notch (classic single-cue V-bar).
    const wing = 46,
      drop = 11,
      inner = 8,
      dip = 3;
    [
      ["rgba(0,0,0,.55)", 7],
      [MAGENTA, 4],
    ].forEach(([col, lw]) => {
      ctx.strokeStyle = col;
      ctx.lineWidth = lw;
      ctx.lineCap = "round";
      ctx.lineJoin = "round";
      ctx.beginPath();
      ctx.moveTo(-wing, drop);
      ctx.lineTo(-inner, 0);
      ctx.lineTo(0, dip);
      ctx.lineTo(inner, 0);
      ctx.lineTo(wing, drop);
      ctx.stroke();
    });
    ctx.restore();
  }

  // Vertical moving tape (ground speed / GPS altitude). o = {px, step, major,
  // allowNeg, fmt, tickSide, label}. The value box points toward the ball.
  function drawVTape(ctx, x, y, w, h, value, o) {
    const yc = y + h / 2;
    ctx.save();
    roundRect(ctx, x, y, w, h, 8);
    ctx.fillStyle = TAPE_BG;
    ctx.fill();
    ctx.save();
    roundRect(ctx, x, y, w, h, 8);
    ctx.clip();
    ctx.font = "bold 12px 'Spline Sans Mono', monospace";
    ctx.textBaseline = "middle";
    const lo = value - h / 2 / o.px - o.step,
      hi = value + h / 2 / o.px + o.step;
    for (let v = Math.ceil(lo / o.step) * o.step; v <= hi; v += o.step) {
      if (v < 0 && !o.allowNeg) continue;
      const yy = yc - (v - value) * o.px,
        major = Math.round(v) % o.major === 0;
      ctx.strokeStyle = "rgba(255,255,255,.55)";
      ctx.lineWidth = major ? 1.5 : 1;
      ctx.beginPath();
      if (o.tickSide === "right") {
        ctx.moveTo(x + w, yy);
        ctx.lineTo(x + w - (major ? 12 : 7), yy);
      } else {
        ctx.moveTo(x, yy);
        ctx.lineTo(x + (major ? 12 : 7), yy);
      }
      ctx.stroke();
      if (major) {
        ctx.fillStyle = "rgba(255,255,255,.85)";
        ctx.textAlign = o.tickSide === "right" ? "right" : "left";
        ctx.fillText(o.fmt(v), o.tickSide === "right" ? x + w - 15 : x + 15, yy);
      }
    }
    ctx.restore();
    const bw = w + 10,
      bh = 26,
      by = yc - bh / 2,
      bx = o.tickSide === "right" ? x - 10 : x;
    ctx.fillStyle = "#0c0f14";
    ctx.strokeStyle = WHITE;
    ctx.lineWidth = 1.5;
    roundRect(ctx, bx, by, bw, bh, 5);
    ctx.fill();
    ctx.stroke();
    ctx.fillStyle = WHITE;
    ctx.font = "bold 15px 'Spline Sans Mono', monospace";
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    ctx.fillText(o.fmt(value), bx + bw / 2, yc);
    ctx.restore();
    ctx.fillStyle = "#9fb0c2";
    ctx.font = "700 11px 'Saira Semi Condensed', sans-serif";
    ctx.textAlign = "center";
    ctx.textBaseline = "alphabetic";
    ctx.fillText(o.label, x + w / 2, y - 5);
  }

  // Vertical-speed BAR growing from the centre zero (climb up / descent down).
  function drawVSIbar(ctx, x, y, w, h, fpm) {
    const yc = y + h / 2,
      max = 2000,
      span = h * 0.46;
    ctx.save();
    roundRect(ctx, x, y, w, h, 5);
    ctx.fillStyle = TAPE_BG;
    ctx.fill();
    ctx.save();
    roundRect(ctx, x, y, w, h, 5);
    ctx.clip();
    ctx.font = "9px 'Spline Sans Mono', monospace";
    ctx.textAlign = "left";
    [-2000, -1000, 1000, 2000].forEach((v) => {
      const yy = yc - (v / max) * span;
      ctx.strokeStyle = "rgba(255,255,255,.35)";
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.moveTo(x, yy);
      ctx.lineTo(x + w, yy);
      ctx.stroke();
      if (Math.abs(v) === 2000) {
        ctx.fillStyle = "rgba(255,255,255,.6)";
        ctx.textBaseline = v > 0 ? "top" : "bottom";
        ctx.fillText(Math.abs(v / 1000), x + 2, yy + (v > 0 ? 1 : -1));
      }
    });
    ctx.strokeStyle = "rgba(255,255,255,.85)";
    ctx.lineWidth = 1.5;
    ctx.beginPath();
    ctx.moveTo(x, yc);
    ctx.lineTo(x + w, yc);
    ctx.stroke();
    const f = Math.max(-max, Math.min(max, fpm)),
      yEnd = yc - (f / max) * span;
    ctx.fillStyle = f >= 0 ? "rgba(47,208,122,.9)" : "rgba(255,177,77,.9)";
    ctx.fillRect(x + 2, Math.min(yc, yEnd), w - 4, Math.abs(yc - yEnd));
    ctx.restore();
    ctx.fillStyle = "#fff";
    ctx.font = "bold 10px 'Spline Sans Mono', monospace";
    ctx.textAlign = "center";
    ctx.textBaseline = f >= 0 ? "bottom" : "top";
    ctx.fillText(Math.round(Math.abs(fpm)), x + w / 2, yEnd + (f >= 0 ? -2 : 2));
    ctx.restore();
    ctx.fillStyle = "#9fb0c2";
    ctx.font = "700 10px 'Saira Semi Condensed', sans-serif";
    ctx.textAlign = "center";
    ctx.fillText("VSI", x + w / 2, y - 5);
  }

  /* ------------------------------------------------------------------ */
  /* EHSI primitives (drawn inside the rotated card frame: pass a bearing) */
  /* ------------------------------------------------------------------ */

  // Cyan notched heading bug on the rim.
  function drawHdgBug(ctx, brg, R) {
    const a = ((brg - 90) * Math.PI) / 180;
    ctx.save();
    ctx.translate(Math.cos(a) * (R + 2), Math.sin(a) * (R + 2));
    ctx.rotate(a + Math.PI / 2);
    ctx.fillStyle = CYAN;
    ctx.beginPath();
    ctx.moveTo(-8, 0);
    ctx.lineTo(8, 0);
    ctx.lineTo(8, 9);
    ctx.lineTo(2.5, 9);
    ctx.lineTo(0, 3.5);
    ctx.lineTo(-2.5, 9);
    ctx.lineTo(-8, 9);
    ctx.closePath();
    ctx.fill();
    ctx.restore();
  }

  // Green GPS-track diamond on the rim.
  function drawTrackBug(ctx, brg, R) {
    const a = ((brg - 90) * Math.PI) / 180,
      x = Math.cos(a) * (R - 4),
      y = Math.sin(a) * (R - 4);
    ctx.save();
    ctx.fillStyle = GREEN;
    ctx.strokeStyle = "#101216";
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.moveTo(x, y - 6);
    ctx.lineTo(x + 5, y);
    ctx.lineTo(x, y + 6);
    ctx.lineTo(x - 5, y);
    ctx.closePath();
    ctx.fill();
    ctx.stroke();
    ctx.restore();
  }

  // Lateral CDI: deviation bar + dots, scaled by the telemetry-driven full-scale
  // (±2.0/1.0/0.3 nm — FMS auto-scaling). Drawn inside the rotated card on the
  // course geometry. Only ever called with an active nav source (ADR-0010); the
  // deviation is real cross-track, never synthetic.
  function drawCDI(ctx, brg, xtkNm, scaleNm, toFrom, R, color = MAGENTA) {
    const a = ((brg - 90) * Math.PI) / 180;
    const d = [Math.cos(a), Math.sin(a)],
      p = [-Math.sin(a), Math.cos(a)];
    const MAXDEV = 44,
      dotStep = MAXDEV / 2,
      barHalf = R - 60;
    ctx.save();
    // Five reference dots (centre + ±1, ±2) along the perpendicular.
    ctx.fillStyle = "rgba(255,255,255,.85)";
    [-2, -1, 1, 2].forEach((k) => {
      ctx.beginPath();
      ctx.arc(p[0] * k * dotStep, p[1] * k * dotStep, 2.6, 0, Math.PI * 2);
      ctx.fill();
    });
    // Deviation bar: the course line shifts to the side opposite the aircraft's
    // cross-track (positive xtk = right of course → bar to the left → fly left).
    const dev = Math.max(-1, Math.min(1, xtkNm / scaleNm)) * MAXDEV;
    const ox = -p[0] * dev,
      oy = -p[1] * dev;
    ctx.strokeStyle = color;
    ctx.lineWidth = 4;
    ctx.lineCap = "round";
    ctx.beginPath();
    ctx.moveTo(ox - d[0] * barHalf, oy - d[1] * barHalf);
    ctx.lineTo(ox + d[0] * barHalf, oy + d[1] * barHalf);
    ctx.stroke();
    // TO/FROM triangle near the centre (points along course for TO, against for FROM).
    const s = toFrom === "FROM" ? -1 : 1;
    const tx = d[0] * s * 20,
      ty = d[1] * s * 20;
    ctx.fillStyle = WHITE;
    ctx.beginPath();
    ctx.moveTo(tx + d[0] * s * 7, ty + d[1] * s * 7);
    ctx.lineTo(tx - d[0] * s * 4 + p[0] * 5, ty - d[1] * s * 4 + p[1] * 5);
    ctx.lineTo(tx - d[0] * s * 4 - p[0] * 5, ty - d[1] * s * 4 - p[1] * 5);
    ctx.closePath();
    ctx.fill();
    ctx.restore();
  }

  // Magenta course pointer (selected-course reference arrow through the centre).
  // With an active route the caller slews this to the desired track; otherwise it
  // is the pilot-set course bug. The CDI bar/dots are drawn separately.
  function drawCourse(ctx, brg, R, color = MAGENTA) {
    const a = ((brg - 90) * Math.PI) / 180,
      d = [Math.cos(a), Math.sin(a)],
      p = [-Math.sin(a), Math.cos(a)];
    const head = R - 6,
      tail = R - 46;
    ctx.save();
    ctx.strokeStyle = color;
    ctx.fillStyle = color;
    ctx.lineWidth = 3;
    ctx.lineCap = "round";
    ctx.beginPath();
    ctx.moveTo(-d[0] * head, -d[1] * head);
    ctx.lineTo(-d[0] * tail, -d[1] * tail);
    ctx.stroke();
    ctx.beginPath();
    ctx.moveTo(d[0] * tail, d[1] * tail);
    ctx.lineTo(d[0] * (head - 12), d[1] * (head - 12));
    ctx.stroke();
    const hx = d[0] * head,
      hy = d[1] * head;
    ctx.beginPath();
    ctx.moveTo(hx, hy);
    ctx.lineTo(hx - d[0] * 13 + p[0] * 8, hy - d[1] * 13 + p[1] * 8);
    ctx.lineTo(hx - d[0] * 13 - p[0] * 8, hy - d[1] * 13 - p[1] * 8);
    ctx.closePath();
    ctx.fill();
    ctx.restore();
  }

  // VNAV vertical-deviation needle: a compact glideslope-style scale beside the
  // compass. Full-scale defaults to ±700 ft; approach mode passes the angular
  // glideslope scale (nv.vnavScaleFt) and a "GS" label. Above the path → diamond
  // below centre (standard sense). Only drawn with an active VNAV path (ADR-0010).
  function drawVDev(ctx, cx, top, h, devFt, scaleFt, label, color) {
    const mid = top + h / 2,
      span = h * 0.42,
      max = scaleFt && scaleFt > 0 ? scaleFt : 700;
    const dia = color || VNAV_COLOR; // match the active guidance-mode colour
    ctx.save();
    ctx.strokeStyle = "rgba(255,255,255,.45)";
    ctx.lineWidth = 1.5;
    ctx.beginPath();
    ctx.moveTo(cx, top);
    ctx.lineTo(cx, top + h);
    ctx.stroke();
    ctx.strokeStyle = WHITE;
    ctx.lineWidth = 2;
    ctx.beginPath();
    ctx.moveTo(cx - 7, mid);
    ctx.lineTo(cx + 7, mid);
    ctx.stroke();
    ctx.fillStyle = "rgba(255,255,255,.8)";
    [-1, -0.5, 0.5, 1].forEach((k) => {
      ctx.beginPath();
      ctx.arc(cx, mid + k * span, 2, 0, Math.PI * 2);
      ctx.fill();
    });
    const dev = Math.max(-1, Math.min(1, devFt / max));
    const py = mid + dev * span;
    // Bigger, brighter diamond with a white outline so it reads clearly against the
    // horizon (the deviation bar alone is enough — no numeric readout).
    ctx.fillStyle = dia;
    ctx.strokeStyle = WHITE;
    ctx.lineWidth = 1.5;
    ctx.beginPath();
    ctx.moveTo(cx - 10, py);
    ctx.lineTo(cx, py - 7);
    ctx.lineTo(cx + 10, py);
    ctx.lineTo(cx, py + 7);
    ctx.closePath();
    ctx.fill();
    ctx.stroke();
    ctx.fillStyle = "#9fb0c2";
    ctx.font = "700 9px 'Saira Semi Condensed', sans-serif";
    ctx.textAlign = "center";
    ctx.fillText(label || "VNAV", cx, top - 5);
    ctx.restore();
  }

  // Altitude preselect (ALT SEL), drawn over the GPS-ALT tape: the standard cyan
  // box at the top of the tape (the primary reference) + a cyan bug on the tape at
  // the selected altitude (clamped to the tape edges when it is off-scale). ``pxv``
  // matches the tape's px-per-foot so the bug tracks the same scale.
  function drawAltSel(ctx, tx, ty, tw, th, curAlt, selAlt, pxv) {
    const bw = tw + 12,
      bx = tx + tw / 2 - bw / 2,
      bh = 22,
      by = 6;
    ctx.save();
    ctx.fillStyle = "#0c1016";
    ctx.strokeStyle = CYAN;
    ctx.lineWidth = 1.5;
    roundRect(ctx, bx, by, bw, bh, 4);
    ctx.fill();
    ctx.stroke();
    ctx.fillStyle = CYAN;
    ctx.font = "bold 14px 'Spline Sans Mono', monospace";
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    ctx.fillText(String(Math.round(selAlt)), bx + bw / 2, by + bh / 2);
    // Cyan bug on the ball-facing (left) edge of the tape.
    const yc = ty + th / 2;
    const yb = Math.max(ty + 5, Math.min(ty + th - 5, yc - (selAlt - curAlt) * pxv));
    ctx.fillStyle = CYAN;
    ctx.strokeStyle = "#0c0f14";
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.moveTo(tx, yb - 7);
    ctx.lineTo(tx + 11, yb - 7);
    ctx.lineTo(tx + 11, yb - 3);
    ctx.lineTo(tx + 5, yb);
    ctx.lineTo(tx + 11, yb + 3);
    ctx.lineTo(tx + 11, yb + 7);
    ctx.lineTo(tx, yb + 7);
    ctx.closePath();
    ctx.fill();
    ctx.stroke();
    ctx.restore();
  }
  function noImu(ctx, w, h) {
    ctx.clearRect(0, 0, w, h);
    ctx.fillStyle = "#7e8b9c";
    ctx.font = "600 16px 'Saira Semi Condensed', sans-serif";
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    ctx.fillText("NO IMU", w / 2, h / 2);
  }

  return {
    SKY,
    EARTH,
    WHITE,
    ORANGE,
    MAGENTA,
    CYAN,
    GREEN,
    VNAV_COLOR,
    DIM,
    TAPE_BG,
    PX_PER_DEG,
    pad3,
    roundRect,
    setupCanvas,
    drawBall,
    drawFdBars,
    drawVTape,
    drawVSIbar,
    drawHdgBug,
    drawTrackBug,
    drawCDI,
    drawCourse,
    drawVDev,
    drawAltSel,
    noImu,
  };
})();
