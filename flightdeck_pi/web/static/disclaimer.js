/*
 * disclaimer.js — "not for navigation" first-run acknowledgement
 * ==============================================================
 * The first time a browser opens the UI it shows the safety notice (the same
 * words as the repo's NOTICE) and waits for "I understand". The answer is kept
 * in localStorage, so each browser asks once; bump ACK_KEY's version to ask
 * again after the wording changes. The permanent "NOT FOR NAVIGATION" badge in
 * the top bar is plain HTML (index.html) and needs no script.
 *
 * UI only: the dialog never touches recording or the NMEA broadcast, which keep
 * running whether or not anyone has clicked it.
 */

(() => {
  "use strict";
  const ACK_KEY = "disclaimer.ack.v1";

  function acknowledged() {
    try {
      return localStorage.getItem(ACK_KEY) === "yes";
    } catch {
      return false; // storage disabled: ask every time rather than never
    }
  }

  function init() {
    const dialog = document.getElementById("disclaimer");
    if (!dialog || acknowledged()) return;
    dialog.hidden = false;
    const ok = document.getElementById("disclaimer-ok");
    ok.focus();
    ok.addEventListener("click", () => {
      try {
        localStorage.setItem(ACK_KEY, "yes");
      } catch {
        /* can't remember it; the notice will show again next time */
      }
      dialog.hidden = true;
    });
  }

  document.addEventListener("DOMContentLoaded", init);
})();
