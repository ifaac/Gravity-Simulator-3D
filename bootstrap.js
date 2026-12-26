/* Ordered browser entry point. Keep preset and model dependencies out of index.html. */
window.GRAVITY_SIMULATOR_SCRIPT_FILES = [
  "data/physical-metadata.js",
  "physics/newtonian.js",
  "physics/merge-overlap.js",
  "integrators/leapfrog-kdk.js",
  "presets/physical-display.js",
  "presets/registry.js",
  "presets/solar-system-ephemeris.js",
  "presets/solar-system.js",
  "presets/sun-earth-moon.js",
  "presets/star-four-planets.js",
  "presets/binary-star.js",
  "presets/figure-eight.js",
  "presets/comet-flyby.js",
  "presets/disc-200.js",
  "ui/physics-help.js",
  "engine/engine.js"
];

(function (root) {
  "use strict";
  var files = root.GRAVITY_SIMULATOR_SCRIPT_FILES;
  var currentScript = document.currentScript;
  var baseUrl = currentScript && currentScript.src ? currentScript.src : document.baseURI;
  var assetVersion = "20261227-continuous-teleport-trails-1";

  function showLoadError(path) {
    var hud = document.getElementById("hud");
    if (hud) hud.textContent = "Unable to load simulator module: " + path;
  }

  function loadNext(index) {
    if (index >= files.length) return;
    var path = files[index];
    var script = document.createElement("script");
    script.async = false;
    script.src = new URL(path, baseUrl).href + "?v=" + encodeURIComponent(assetVersion);
    script.onload = function () { loadNext(index + 1); };
    script.onerror = function () { showLoadError(path); };
    document.head.appendChild(script);
  }

  loadNext(0);
})(window);
