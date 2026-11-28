/* SPDX-License-Identifier: AGPL-3.0-or-later
   /twin/ live refresh (031 Part B): every 30 s, fetch this day's data from the same instance (same login)
   and redraw the summary, the region table with sparklines, the minute rows and the latest readings.
   Values come as stored; null is shown as "–", never 0. No library, no other host. */
(function () {
  "use strict";
  var box = document.getElementById("twin-live");
  if (!box || !window.fetch) { return; }
  var REGIONS = [["neck", "Neck"], ["back", "Back"], ["shL", "Left shoulder"], ["shR", "Right shoulder"]];

  function esc(s) {
    return String(s).replace(/[&<>"']/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
    });
  }
  function fmt(v, digits) {
    return (typeof v === "number") ? v.toFixed(digits === undefined ? 1 : digits) : "\u2013";
  }
  function get(o, k) { return (o && typeof o === "object") ? o[k] : null; }

  function draw(d) {
    var s = d.summary, h = [];
    h.push('<p class="note" id="twin-updated">Updated ' + esc(new Date().toLocaleTimeString()) +
           "; refreshes every 30 seconds.</p>");
    var keys = Object.keys(d.extras || {});
    if (keys.length) {
      h.push('<h2>Latest readings</h2><dl class="flags" id="twin-extras">');
      keys.forEach(function (k) {
        h.push("<dt>" + esc(k) + "</dt><dd><code>" + esc(JSON.stringify(d.extras[k])) + "</code></dd>");
      });
      h.push("</dl>");
    }
    if (!s.minutes) {
      h.push("<p>No dtom minutes on this day.</p>");
      box.innerHTML = h.join("");
      return;
    }
    h.push('<h2>Day summary</h2><dl class="flags"><dt>Minutes recorded</dt><dd>' + s.minutes + "</dd>" +
           "<dt>Sitting</dt><dd>" + fmt(s.sitting_min, 0) + " min</dd><dt>Blink rate</dt><dd>" +
           fmt(s.blinks_per_min) + " per min (average)</dd><dt>Looking at the screen</dt><dd>" +
           fmt(s.screen_pct, 0) + " % (average)</dd></dl>");
    h.push('<div class="table-wrap"><table><caption>Load by region (% of capacity, estimated)</caption>' +
           '<thead><tr><th scope="col">Region</th><th scope="col">Average</th><th scope="col">Max</th>' +
           '<th scope="col">Minutes above ' + s.threshold_pct + ' %</th><th scope="col">Max fatigue</th>' +
           '<th scope="col">Through the day</th></tr></thead><tbody>');
    REGIONS.forEach(function (r) {
      var segs = (d.spark || {})[r[0]] || [], spark = "\u2013";
      if (segs.length) {
        spark = '<svg class="spark" viewBox="0 0 200 30" width="120" height="18" role="img" aria-label="' +
                esc(r[1]) + ' average load through the day">' + segs.map(function (p) {
                  return '<polyline points="' + esc(p) + '" class="line"/>';
                }).join("") + "</svg>";
      }
      h.push("<tr><td>" + r[1] + "</td><td>" + fmt(s.load_avg[r[0]]) + "</td><td>" + fmt(s.load_max[r[0]]) +
             "</td><td>" + s.minutes_above[r[0]] + "</td><td>" + fmt(s.fatigue_max[r[0]], 2) + "</td><td>" +
             spark + "</td></tr>");
    });
    h.push("</tbody></table></div><h2>Minutes</h2>");
    if (d.hidden_rows) {
      h.push('<p class="note">Newest ' + d.rows.length + " minutes shown; " + d.hidden_rows +
             " earlier ones are in the summary above.</p>");
    }
    h.push('<div class="table-wrap"><table><thead><tr><th scope="col">Time</th><th scope="col">Sit s</th>' +
           '<th scope="col">Stand s</th>' + REGIONS.map(function (r) {
             return '<th scope="col">' + r[1] + " %</th>";
           }).join("") + '<th scope="col">Blinks</th><th scope="col">Screen %</th><th scope="col">Events</th>' +
           "</tr></thead><tbody>");
    d.rows.forEach(function (m) {
      h.push("<tr><td>" + esc(m.time) + "</td><td>" + fmt(get(m.posture, "sitting_s"), 0) + "</td><td>" +
             fmt(get(m.posture, "standing_s"), 0) + "</td>" + REGIONS.map(function (r) {
               return "<td>" + fmt(get(m.load_pct_avg, r[0])) + "</td>";
             }).join("") + "<td>" + fmt(m.blinks_per_min, 0) + "</td><td>" + fmt(m.screen_pct, 0) + "</td><td>" +
             m.events + "</td></tr>");
    });
    h.push("</tbody></table></div>");
    box.innerHTML = h.join("");
  }

  function refresh() {
    if (document.hidden) { return; }
    fetch(box.getAttribute("data-url"), { credentials: "same-origin", headers: { Accept: "application/json" } })
      .then(function (resp) { return resp.ok ? resp.json() : null; })
      .then(function (d) { if (d && d.summary) { draw(d); } })
      .catch(function () { /* offline or restarting: keep what is shown, try again next time */ });
  }
  window.setInterval(refresh, 30000);
  document.addEventListener("visibilitychange", function () { if (!document.hidden) { refresh(); } });
})();
