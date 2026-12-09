/*
 * export-formats.js — GPX / KML / CSV writers and GPX reading helpers
 * ==================================================================
 * Exports window.ExportFormats. Pure string building / DOM-node reading, no
 * state: the map pane exports the flown track, the layers pane exports and
 * imports waypoints, routes and tracks.
 */

window.ExportFormats = (() => {
  const MIME = {
    gpx: "application/gpx+xml",
    kml: "application/vnd.google-earth.kml+xml",
    csv: "text/csv",
  };

  function trackToGpx(pts) {
    const seg = pts.map(([la, lo]) => `      <trkpt lat="${la}" lon="${lo}"/>`).join("\n");
    return (
      '<?xml version="1.0" encoding="UTF-8"?>\n' +
      '<gpx version="1.1" creator="flightdeck-pi" xmlns="http://www.topografix.com/GPX/1/1">\n' +
      "  <trk><name>GNSS track</name><trkseg>\n" +
      seg +
      "\n  </trkseg></trk>\n</gpx>\n"
    );
  }

  function trackToKml(pts) {
    // KML coordinates are lon,lat[,alt] tuples.
    const coords = pts.map(([la, lo]) => `${lo},${la}`).join(" ");
    return (
      '<?xml version="1.0" encoding="UTF-8"?>\n' +
      '<kml xmlns="http://www.opengis.net/kml/2.2"><Document>\n' +
      "  <Placemark><name>GNSS track</name><LineString>\n" +
      `    <coordinates>${coords}</coordinates>\n` +
      "  </LineString></Placemark>\n</Document></kml>\n"
    );
  }

  function trackToCsv(pts) {
    const rows = pts.map(([la, lo], i) => `${i},${la},${lo}`);
    return "index,latitude,longitude\n" + rows.join("\n") + "\n";
  }

  function wptToGpx(wpts) {
    const body = wpts
      .map(
        (wpt) => `  <wpt lat="${wpt.lat}" lon="${wpt.lon}"><name>${escXml(wpt.name)}</name></wpt>`,
      )
      .join("\n");
    return (
      '<?xml version="1.0" encoding="UTF-8"?>\n' +
      '<gpx version="1.1" creator="flightdeck-pi" xmlns="http://www.topografix.com/GPX/1/1">\n' +
      body +
      "\n</gpx>\n"
    );
  }

  function wptToKml(wpts) {
    const body = wpts
      .map(
        (wpt) =>
          `  <Placemark><name>${escXml(wpt.name)}</name>` +
          `<Point><coordinates>${wpt.lon},${wpt.lat}</coordinates></Point></Placemark>`,
      )
      .join("\n");
    return (
      '<?xml version="1.0" encoding="UTF-8"?>\n' +
      '<kml xmlns="http://www.opengis.net/kml/2.2"><Document>\n' +
      body +
      "\n</Document></kml>\n"
    );
  }

  function wptToCsv(wpts) {
    const rows = wpts.map(
      (wpt) =>
        `${csvCell(wpt.name)},${wpt.lat},${wpt.lon},${csvCell(wpt.symbol)},${csvCell(wpt.color)}`,
    );
    return "name,latitude,longitude,symbol,color\n" + rows.join("\n") + "\n";
  }

  function csvCell(value) {
    return /[",\n]/.test(value) ? `"${String(value).replace(/"/g, '""')}"` : String(value);
  }

  function collectPoints(parent, tag, sink) {
    const pts = [];
    Array.prototype.forEach.call(parent.getElementsByTagName(tag), (node) => {
      const ll = gpxLatLng(node);
      if (ll) {
        pts.push(ll);
        sink.push(ll);
      }
    });
    return pts;
  }

  function gpxLatLng(node) {
    const lat = parseFloat(node.getAttribute("lat"));
    const lon = parseFloat(node.getAttribute("lon"));
    return Number.isFinite(lat) && Number.isFinite(lon) ? [lat, lon] : null;
  }

  function firstTagText(parent, tag) {
    const t = parent.getElementsByTagName(tag)[0];
    return t ? t.textContent.trim() : "";
  }

  return {
    MIME,
    track: { gpx: trackToGpx, kml: trackToKml, csv: trackToCsv },
    waypoints: { gpx: wptToGpx, kml: wptToKml, csv: wptToCsv },
    collectPoints,
    gpxLatLng,
    firstTagText,
  };
})();
