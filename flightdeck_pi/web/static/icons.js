/*
 * icons.js — the UI's few action icons as inline SVG (no emoji, no icon font)
 * ==========================================================================
 * Exports window.Icons:
 *   Icons.el(name)   — an <svg> element, for DOM-built rows
 *   Icons.html(name) — the same as markup, for template strings
 * Icons are stroke-only, sized by the .icon rule in css/controls.css, and take
 * the button's text colour. Always give the button an aria-label: the icon
 * itself is aria-hidden.
 */

window.Icons = (() => {
  const SVG_NS = "http://www.w3.org/2000/svg";
  const EYE = [
    "M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7S2 12 2 12z",
    "M12 9a3 3 0 1 0 0 6a3 3 0 1 0 0-6z",
  ];
  const PATHS = {
    trash: ["M4 7h16", "M10 11v6", "M14 11v6", "M6 7l1 13h10l1-13", "M9 7V4h6v3"],
    eye: EYE,
    eyeOff: [...EYE, "M3 3l18 18"],
    close: ["M6 6l12 12", "M18 6L6 18"],
  };

  function el(name) {
    const svg = document.createElementNS(SVG_NS, "svg");
    svg.setAttribute("class", "icon");
    svg.setAttribute("viewBox", "0 0 24 24");
    svg.setAttribute("aria-hidden", "true");
    for (const pathData of PATHS[name]) {
      const path = document.createElementNS(SVG_NS, "path");
      path.setAttribute("d", pathData);
      svg.appendChild(path);
    }
    return svg;
  }

  function html(name) {
    const paths = PATHS[name].map((pathData) => `<path d="${pathData}"/>`).join("");
    return `<svg class="icon" viewBox="0 0 24 24" aria-hidden="true">${paths}</svg>`;
  }

  return { el, html };
})();
