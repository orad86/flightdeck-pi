// ESLint flat config for the web UI (dev-only tooling, ADR-0041).
//
// The UI is plain <script> files loaded in order by index.html, with no bundler.
// Each module publishes one global (e.g. MapTab) and reads the globals of the
// modules loaded before it, so those names are declared here as readonly.
import js from "@eslint/js";
import globals from "globals";

// Globals shared between the UI scripts, plus the vendored libraries.
const projectGlobals = Object.fromEntries(
  [
    // util.js helpers
    "esc",
    "escXml",
    "pollWhileVisible",
    "safe",
    "storageGet",
    "storageSet",
    "download",
    // geo.js
    "bearingDeg",
    "destinationPoint",
    "haversineM",
    "haversineNm",
    // shell: ws.js, status-pane.js, dashboard.js (called from app.js and each other)
    "connectStatusSocket",
    "layoutDash",
    "refreshDevices",
    "refreshFiles",
    "renderAdsb",
    "renderBroadcast",
    "renderConnection",
    "renderLogging",
    "renderStatus",
    "wireControls",
    "wireDash",
    // UI modules
    "Alerts",
    "ExportFormats",
    "FlightPlanTab",
    "Icons",
    "ImuTab",
    "Layers",
    "MapRotate",
    "MapTab",
    "ModePanel",
    "Overlays",
    "PfdDraw",
    "PfdTab",
    "PlaybackBar",
    "SimPanel",
    "Terrain",
    "Traffic",
    // vendor/: Leaflet and the georaster terrain decoder
    "L",
    "parseGeoraster",
    "GeoRasterLayer",
  ].map((name) => [name, "readonly"]),
);

export default [
  { ignores: ["flightdeck_pi/web/static/vendor/**", "node_modules/**"] },
  js.configs.recommended,
  {
    files: ["flightdeck_pi/web/static/**/*.js"],
    languageOptions: {
      ecmaVersion: 2022,
      sourceType: "script",
      globals: { ...globals.browser, ...projectGlobals },
    },
    rules: {
      // Top-level names are this module's public globals, used by other files.
      "no-unused-vars": ["error", { vars: "local", argsIgnorePattern: "^_" }],
      // Each module defines the global that the list above declares for the others.
      "no-redeclare": ["error", { builtinGlobals: false }],
      // Naming (CONTRIBUTING.md "Naming"). Object keys are exempt: they mirror the
      // JSON wire format (e.g. fd.lat_mode) and are a public contract.
      camelcase: ["error", { properties: "never", ignoreDestructuring: true }],
      "id-length": [
        "error",
        // i/j/k loop indices, x/y coordinates, t telemetry, e event, a/b sort comparators.
        {
          min: 2,
          properties: "never",
          exceptions: ["i", "j", "k", "x", "y", "t", "e", "a", "b", "_"],
        },
      ],
    },
  },
  {
    // Canvas geometry: (ctx, x, y, w, h, r) and unit vectors are the drawing vocabulary.
    files: ["flightdeck_pi/web/static/pfd-draw.js"],
    rules: { "id-length": "off" },
  },
];
