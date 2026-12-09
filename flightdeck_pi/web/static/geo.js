/*
 * geo.js — great-circle helpers shared by the map, traffic, terrain and FPL panes
 * ================================================================================
 * Spherical Earth, true degrees. Globals, loaded right after util.js. The backend
 * twin is flightdeck_pi/geodesy.py; both use the same Earth radius in nm.
 */

const EARTH_RADIUS_NM = 3440.065;
const EARTH_RADIUS_M = 6371000;

/** Great-circle distance between two points, in radians of arc. */
function _centralAngle(lat1, lon1, lat2, lon2) {
  const dLat = ((lat2 - lat1) * Math.PI) / 180;
  const dLon = ((lon2 - lon1) * Math.PI) / 180;
  const hav =
    Math.sin(dLat / 2) ** 2 +
    Math.cos((lat1 * Math.PI) / 180) * Math.cos((lat2 * Math.PI) / 180) * Math.sin(dLon / 2) ** 2;
  return 2 * Math.asin(Math.min(1, Math.sqrt(hav)));
}

/** Great-circle distance in nautical miles. */
function haversineNm(lat1, lon1, lat2, lon2) {
  return EARTH_RADIUS_NM * _centralAngle(lat1, lon1, lat2, lon2);
}

/** Great-circle distance in metres. */
function haversineM(lat1, lon1, lat2, lon2) {
  return EARTH_RADIUS_M * _centralAngle(lat1, lon1, lat2, lon2);
}

/** Initial true bearing from point 1 to point 2, degrees 0-360. */
function bearingDeg(lat1, lon1, lat2, lon2) {
  const p1 = (lat1 * Math.PI) / 180;
  const p2 = (lat2 * Math.PI) / 180;
  const dLon = ((lon2 - lon1) * Math.PI) / 180;
  const y = Math.sin(dLon) * Math.cos(p2);
  const x = Math.cos(p1) * Math.sin(p2) - Math.sin(p1) * Math.cos(p2) * Math.cos(dLon);
  return ((Math.atan2(y, x) * 180) / Math.PI + 360) % 360;
}

/** Destination [lat, lon] from a start, a true course (deg) and a distance (m). */
function destinationPoint(lat, lon, courseDeg, distM) {
  const arc = distM / EARTH_RADIUS_M;
  const brng = (courseDeg * Math.PI) / 180;
  const lat1 = (lat * Math.PI) / 180;
  const lon1 = (lon * Math.PI) / 180;
  const lat2 = Math.asin(
    Math.sin(lat1) * Math.cos(arc) + Math.cos(lat1) * Math.sin(arc) * Math.cos(brng),
  );
  const lon2 =
    lon1 +
    Math.atan2(
      Math.sin(brng) * Math.sin(arc) * Math.cos(lat1),
      Math.cos(arc) - Math.sin(lat1) * Math.sin(lat2),
    );
  return [(lat2 * 180) / Math.PI, (lon2 * 180) / Math.PI];
}
