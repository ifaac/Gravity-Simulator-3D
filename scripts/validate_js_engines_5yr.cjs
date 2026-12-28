#!/usr/bin/env node
"use strict";

/*
 * Five-year validation of the actual modular JavaScript physics engines in this branch.
 * Initial states come from the production Solar System preset. JPL Horizons / NAIF
 * checkpoint vectors are reused from the immutable five-year reference artifact.
 */

const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const assert = require("node:assert/strict");

const ROOT = path.resolve(__dirname, "..");
const SOURCE_ROOT = path.resolve(process.env.SOURCE_DIR || ROOT);
const REF_DIR = process.env.REFERENCE_DIR ||
  path.join(ROOT, "previous-validation", "validation-output-eih");
const OUTPUT = process.env.OUTPUT_DIR || path.join(ROOT, "validation-output-js-5yr");
fs.mkdirSync(OUTPUT, { recursive: true });

global.window = global;
function loadSource(relativePath) {
  const fullPath = path.join(SOURCE_ROOT, relativePath);
  vm.runInThisContext(fs.readFileSync(fullPath, "utf8"), { filename: relativePath });
}

loadSource("physics/newtonian.js");
loadSource("physics/eih-1pn.js");
loadSource("integrators/leapfrog-kdk.js");
loadSource("integrators/runge-kutta-4.js");
loadSource("presets/solar-system-ephemeris.js");

const payload = global.SOLAR_SYSTEM_EPHEMERIS;
assert(payload && payload.epochUTC === "2026-12-24T14:24:55Z", "Unexpected Solar System ephemeris epoch.");
assert.equal(payload.bodies.length, 64, "Expected the production 64-body Solar System preset.");
const moonBodies = payload.bodies.filter(body => body.kind === "moon");
assert.equal(moonBodies.length, 55, "Expected all 55 moons in the production preset.");

const references = JSON.parse(fs.readFileSync(path.join(REF_DIR, "reference_vectors.json"), "utf8"));
const checkpoints = fs.readFileSync(path.join(REF_DIR, "checkpoints.txt"), "utf8")
  .trim().split(/\s+/).map(Number);
assert.equal(checkpoints[0], 0);
assert(checkpoints.length >= 60, "Reference set is missing five-year checkpoints.");
for (const body of payload.bodies) {
  assert(Array.isArray(references[body.name]), "Missing JPL reference vectors for " + body.name);
  assert.equal(references[body.name].length, checkpoints.length,
    "Checkpoint count mismatch for " + body.name);
}

const AU_KM = 149597870.7;
const secondsPerDay = 86400;
const unitsPerAU = payload.simulatorUnitsPerAU || 5000;
const metersPerLengthUnit = AU_KM * 1000 / unitsPerAU;
const solarGM = 1.32712440041279419e20;
const kgPerMassUnit = (solarGM / 6.67430e-11) / 8000000;
const secondsPerTimeUnit = Math.sqrt(
  Math.pow(metersPerLengthUnit, 3) / (solarGM / 8000000)
);
const simVelocityToAUPerDay = unitsPerAU * secondsPerTimeUnit / secondsPerDay;
const comPosition = payload.comPositionAU;
const comVelocity = payload.comVelocityAUPerDay;
const outerTimeStep = 0.01;
const substeps = Number(process.env.SUBSTEPS || 4);
assert(Number.isInteger(substeps) && substeps >= 1, "SUBSTEPS must be a positive integer.");

const settings = { G: 1, softening: 0 };
const units = {
  metersPerLengthUnit,
  kilometresPerLengthUnit: metersPerLengthUnit / 1000,
  kilogramsPerMassUnit: kgPerMassUnit,
  secondsPerTimeUnit,
  kilometresPerVelocityUnit: metersPerLengthUnit / (secondsPerTimeUnit * 1000),
  simulatorUnitsPerAU: unitsPerAU,
  secondsPerDay
};

function cloneInitialBodies() {
  return payload.bodies.map(source => ({
    name: source.name,
    kind: source.kind,
    m: source.massUnits,
    x: source.x, y: source.y, z: source.z,
    vx: source.vx, vy: source.vy, vz: source.vz,
    ax: 0, ay: 0, az: 0
  }));
}
function median(values) {
  const sorted = values.slice().sort((a, b) => a - b);
  if (!sorted.length) return 0;
  const middle = Math.floor(sorted.length / 2);
  return sorted.length % 2 ? sorted[middle] : (sorted[middle - 1] + sorted[middle]) / 2;
}
function percentile(values, p) {
  const sorted = values.slice().sort((a, b) => a - b);
  if (!sorted.length) return 0;
  return sorted[Math.min(sorted.length - 1, Math.ceil(p * sorted.length) - 1)];
}
function kmPositionError(body, ref) {
  const dx = body.x / unitsPerAU - (ref[0] - comPosition[0]);
  const dy = body.y / unitsPerAU - (ref[1] - comPosition[1]);
  const dz = body.z / unitsPerAU - (ref[2] - comPosition[2]);
  return Math.hypot(dx, dy, dz) * AU_KM;
}
function kmPerSecondVelocityError(body, ref) {
  const dx = body.vx / simVelocityToAUPerDay - (ref[3] - comVelocity[0]);
  const dy = body.vy / simVelocityToAUPerDay - (ref[4] - comVelocity[1]);
  const dz = body.vz / simVelocityToAUPerDay - (ref[5] - comVelocity[2]);
  return Math.hypot(dx, dy, dz) * AU_KM / secondsPerDay;
}
function runEngine(name, model, integrator) {
  const bodies = cloneInitialBodies();
  let accelerationValid = false;
  let evaluations = 0;
  const metrics = Object.create(null);
  const lastStep = checkpoints[checkpoints.length - 1];
  let checkpointIndex = 0;

  function computeAccelerations() {
    evaluations++;
    model.computeAccelerations({
      bodies,
      G: settings.G,
      softening: settings.softening,
      settings: {},
      units
    });
    accelerationValid = true;
  }
  function record(step) {
    const day = step * outerTimeStep * secondsPerTimeUnit / secondsPerDay;
    for (const body of bodies) {
      const ref = references[body.name][checkpointIndex];
      const positionError = kmPositionError(body, ref);
      const velocityError = kmPerSecondVelocityError(body, ref);
      let item = metrics[body.name];
      if (!item) item = metrics[body.name] = {
        kind: body.kind,
        initialPositionErrorKm: positionError,
        finalPositionErrorKm: positionError,
        maxPositionErrorKm: positionError,
        maxPositionErrorDay: day,
        finalVelocityErrorKmS: velocityError,
        maxVelocityErrorKmS: velocityError,
        samples: 0
      };
      item.finalPositionErrorKm = positionError;
      item.finalVelocityErrorKmS = velocityError;
      item.maxPositionErrorKm = Math.max(item.maxPositionErrorKm, positionError);
      if (positionError >= item.maxPositionErrorKm) item.maxPositionErrorDay = day;
      item.maxVelocityErrorKmS = Math.max(item.maxVelocityErrorKmS, velocityError);
      item.samples++;
    }
    checkpointIndex++;
  }

  console.log(name + ": starting " + bodies.length + " bodies, " + substeps +
    " substeps, " + lastStep.toLocaleString("en-US") + " outer steps.");
  record(0);

  const started = Date.now();
  for (let step = 1; step <= lastStep; step++) {
    integrator.advance({
      bodies,
      getBodies: () => bodies,
      timeStep: outerTimeStep,
      substeps,
      computeAccelerations,
      accelerationIsValid: () => accelerationValid,
      collide: () => {}
    });
    if (step === checkpoints[checkpointIndex]) {
      record(step);
      if (checkpointIndex % 10 === 0 || step === lastStep) {
        console.log(name + ": checkpoint " + checkpointIndex + "/" + checkpoints.length +
          " at day " + (step * outerTimeStep * secondsPerTimeUnit / secondsPerDay).toFixed(3));
      }
    }
    if (!Number.isFinite(bodies[0].x) || !Number.isFinite(bodies[0].vx)) {
      throw new Error(name + " produced a non-finite state at outer step " + step);
    }
  }
  assert.equal(checkpointIndex, checkpoints.length, name + " did not reach every reference checkpoint.");
  const elapsedSeconds = (Date.now() - started) / 1000;
  console.log(name + ": finished in " + elapsedSeconds.toFixed(1) +
    " s; " + evaluations.toLocaleString("en-US") + " acceleration evaluations.");

  return {
    name,
    metrics,
    finalBodies: bodies.map(body => ({
      name: body.name, kind: body.kind, m: body.m,
      x: body.x, y: body.y, z: body.z,
      vx: body.vx, vy: body.vy, vz: body.vz
    })),
    accelerationEvaluations: evaluations,
    elapsedSeconds
  };
}

const newtonian = runEngine(
  "Newtonian KDK",
  global.GravityPhysicsModels.newtonian,
  global.GravityIntegrators.leapfrogKDK
);
const eih = runEngine(
  "EIH 1PN RK4",
  global.GravityPhysicsModels.eih1pn,
  global.GravityIntegrators.rungeKutta4
);

const newtonianByName = Object.fromEntries(newtonian.finalBodies.map(body => [body.name, body]));
const eihByName = Object.fromEntries(eih.finalBodies.map(body => [body.name, body]));
const modelDifferences = payload.bodies.map(source => {
  const a = newtonianByName[source.name];
  const b = eihByName[source.name];
  return {
    name: source.name,
    kind: source.kind,
    finalModelSeparationKm: Math.hypot(a.x - b.x, a.y - b.y, a.z - b.z) / unitsPerAU * AU_KM,
    finalModelVelocitySeparationKmS: Math.hypot(
      a.vx - b.vx, a.vy - b.vy, a.vz - b.vz
    ) * metersPerLengthUnit / secondsPerTimeUnit / 1000
  };
});
const differenceByName = Object.fromEntries(modelDifferences.map(item => [item.name, item]));

const moons = moonBodies.map(source => {
  const n = newtonian.metrics[source.name];
  const e = eih.metrics[source.name];
  return {
    name: source.name,
    EIH_final_km: e.finalPositionErrorKm,
    EIH_max_km: e.maxPositionErrorKm,
    Newtonian_final_km: n.finalPositionErrorKm,
    Newtonian_max_km: n.maxPositionErrorKm,
    EIH_minus_Newtonian_final_km: e.finalPositionErrorKm - n.finalPositionErrorKm,
    EIH_vs_Newtonian_final_separation_km: differenceByName[source.name].finalModelSeparationKm,
    EIH_max_day: e.maxPositionErrorDay,
    Newtonian_max_day: n.maxPositionErrorDay
  };
}).sort((a, b) => b.EIH_max_km - a.EIH_max_km);

const moonFinalEih = moons.map(row => row.EIH_final_km);
const moonFinalNewtonian = moons.map(row => row.Newtonian_final_km);
const moonMaxEih = moons.map(row => row.EIH_max_km);
const moonMaxNewtonian = moons.map(row => row.Newtonian_max_km);
const moonSeparation = moons.map(row => row.EIH_vs_Newtonian_final_separation_km);
const bodyDifferences = modelDifferences.filter(row => row.kind !== "moon");
const totalSimDays = checkpoints[checkpoints.length - 1] * outerTimeStep *
  secondsPerTimeUnit / secondsPerDay;
const endTime = new Date(Date.parse(payload.epochUTC) + totalSimDays * secondsPerDay * 1000).toISOString();

const summary = {
  title: "Five-year validation of the modular JavaScript Newtonian and EIH 1PN engines",
  epochUTC: payload.epochUTC,
  simulatedThroughUTC: endTime,
  simulatedDays: totalSimDays,
  outerSteps: checkpoints[checkpoints.length - 1],
  outerTimeStep,
  substeps,
  bodies: payload.bodies.length,
  moons: moonBodies.length,
  reference: "JPL Horizons / NAIF SAT415 checkpoint vectors from the previous immutable five-year validation artifact; direct barycentric vectors, translated into the preset's single global COM frame",
  initialConditions: "Production Solar System preset ephemeris, no per-planet-system rigid alignment",
  forceModel: "Point masses only; no planetary zonal harmonics, ring forces, tides, finite-size effects, or moon-specific perturbation models",
  integrators: {
    newtonian: "Production leapfrog KDK",
    eih1pn: "Production classical RK4"
  },
  newtonian: {
    accelerationEvaluations: newtonian.accelerationEvaluations,
    elapsedSeconds: newtonian.elapsedSeconds,
    moonFinalMedianKm: median(moonFinalNewtonian),
    moonFinalP95Km: percentile(moonFinalNewtonian, 0.95),
    moonFinalMaxKm: Math.max(...moonFinalNewtonian),
    moonMaxMedianKm: median(moonMaxNewtonian),
    moonMaxP95Km: percentile(moonMaxNewtonian, 0.95),
    moonMaxMaxKm: Math.max(...moonMaxNewtonian)
  },
  eih1pn: {
    accelerationEvaluations: eih.accelerationEvaluations,
    elapsedSeconds: eih.elapsedSeconds,
    moonFinalMedianKm: median(moonFinalEih),
    moonFinalP95Km: percentile(moonFinalEih, 0.95),
    moonFinalMaxKm: Math.max(...moonFinalEih),
    moonMaxMedianKm: median(moonMaxEih),
    moonMaxP95Km: percentile(moonMaxEih, 0.95),
    moonMaxMaxKm: Math.max(...moonMaxEih)
  },
  modelDifference: {
    moonFinalMedianKm: median(moonSeparation),
    moonFinalP95Km: percentile(moonSeparation, 0.95),
    moonFinalMaxKm: Math.max(...moonSeparation),
    largestMoonDifference: modelDifferences.filter(row => row.kind === "moon")
      .sort((a, b) => b.finalModelSeparationKm - a.finalModelSeparationKm)[0],
    nonMoonFinalPositionMaxKm: Math.max(...bodyDifferences.map(row => row.finalModelSeparationKm))
  }
};

const md = [
  "# " + summary.title,
  "",
  "- Epoch: " + summary.epochUTC,
  "- Simulated endpoint: " + summary.simulatedThroughUTC,
  "- Actual span: " + summary.simulatedDays.toFixed(6) + " days",
  "- Bodies: " + summary.bodies + " total; " + summary.moons + " moons",
  "- Integration: dt=" + outerTimeStep + " simulator units; " + substeps + " substeps; " +
    summary.outerSteps.toLocaleString("en-US") + " outer steps",
  "- Initial state: the production Solar System preset, without the per-system rigid alignment used in the earlier experiment",
  "- Reference: direct JPL Horizons / NAIF SAT415 vectors, translated into the preset's global COM frame",
  "- Physics: unsoftened point masses; no zonal harmonics, ring forces, tides or finite-size effects",
  "",
  "## Moon position error against JPL / NAIF references",
  "",
  "| Metric | Newtonian KDK | EIH 1PN RK4 |",
  "|---|---:|---:|",
  "| Final median (km) | " + summary.newtonian.moonFinalMedianKm.toFixed(3) + " | " + summary.eih1pn.moonFinalMedianKm.toFixed(3) + " |",
  "| Final 95th percentile (km) | " + summary.newtonian.moonFinalP95Km.toFixed(3) + " | " + summary.eih1pn.moonFinalP95Km.toFixed(3) + " |",
  "| Final maximum (km) | " + summary.newtonian.moonFinalMaxKm.toFixed(3) + " | " + summary.eih1pn.moonFinalMaxKm.toFixed(3) + " |",
  "| Maximum over all checkpoints (km) | " + summary.newtonian.moonMaxMaxKm.toFixed(3) + " | " + summary.eih1pn.moonMaxMaxKm.toFixed(3) + " |",
  "",
  "## Difference between the two JavaScript engines",
  "",
  "- Median final moon separation: " + summary.modelDifference.moonFinalMedianKm.toFixed(3) + " km",
  "- 95th percentile final moon separation: " + summary.modelDifference.moonFinalP95Km.toFixed(3) + " km",
  "- Largest final moon separation: " + summary.modelDifference.moonFinalMaxKm.toFixed(3) + " km (" +
    summary.modelDifference.largestMoonDifference.name + ")",
  "",
  "## Per-moon results",
  "",
  "| Moon | EIH final (km) | EIH max (km) | Newtonian final (km) | Newtonian max (km) | EIH−N final (km) | EIH/N separation (km) |",
  "|---|---:|---:|---:|---:|---:|---:|",
  ...moons.map(row => "| " + row.name + " | " + row.EIH_final_km.toFixed(2) + " | " +
    row.EIH_max_km.toFixed(2) + " | " + row.Newtonian_final_km.toFixed(2) + " | " +
    row.Newtonian_max_km.toFixed(2) + " | " + row.EIH_minus_Newtonian_final_km.toFixed(2) +
    " | " + row.EIH_vs_Newtonian_final_separation_km.toFixed(2) + " |"),
  "",
  "## Interpretation limits",
  "",
  "This is a comparison of the actual JavaScript acceleration and integrator modules in this branch, not the earlier C++ validator. The force model is point-mass only. Large moon residuals cannot be attributed to relativity or its absence alone: planetary oblateness and other satellite-specific effects are excluded. The initial ephemeris includes a small number of estimated satellite masses. This run uses the production preset's four substeps; it is a model-comparison run, not by itself a timestep-convergence proof.",
  "",
  "Endpoint is set by the nearest whole 0.01-unit outer step, so the simulated span may differ slightly from exactly 1,826 days."
].join("\n") + "\n";

fs.writeFileSync(path.join(OUTPUT, "summary.md"), md);
fs.writeFileSync(path.join(OUTPUT, "results.json"), JSON.stringify({
  summary, moonErrors: moons, modelDifferences, newtonianMetrics: newtonian.metrics,
  eihMetrics: eih.metrics, newtonianFinalBodies: newtonian.finalBodies,
  eihFinalBodies: eih.finalBodies
}, null, 2));
fs.writeFileSync(path.join(OUTPUT, "moon-errors.csv"),
  ["Moon,EIH final km,EIH max km,Newtonian final km,Newtonian max km,EIH minus Newtonian final km,final EIH-Newtonian separation km",
   ...moons.map(row => [
     row.name, row.EIH_final_km, row.EIH_max_km, row.Newtonian_final_km,
     row.Newtonian_max_km, row.EIH_minus_Newtonian_final_km,
     row.EIH_vs_Newtonian_final_separation_km
   ].join(","))].join("\n") + "\n");

console.log("\n" + md.split("\n").slice(0, 24).join("\n"));
console.log("\nWrote five-year JavaScript engine comparison to " + OUTPUT);
