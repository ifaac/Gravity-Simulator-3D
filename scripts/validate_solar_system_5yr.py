#!/usr/bin/env python3
"""Five-year, zero-softening Solar System integration vs JPL Horizons / NAIF SAT415."""
from __future__ import annotations

import argparse
import csv
import json
import math
import os
import re
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
from pathlib import Path
from statistics import median


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from fetch_solar_system_ephemeris import (  # noqa: E402
    TARGETS, SAT415_TARGETS, SAT415_SPK_URL, SAT415_LSK_URL,
    AU_KM, SIM_UNITS_PER_AU, GM_SUN_KM3_S2, SECONDS_PER_SIM_UNIT,
    VELOCITY_FACTOR,
)

EPOCH = datetime(2026, 12, 24, 14, 24, 55, tzinfo=timezone.utc)
END = datetime(2031, 12, 24, 14, 24, 55, tzinfo=timezone.utc)
# Five-year reference comparison is an isolated validation tool; it does not alter the simulator.
OUTER_DT = 0.01
SUBSTEPS = 8
SAMPLE_STRIDE = 6451
HORIZONS_URL = "https://ssd.jpl.nasa.gov/api/horizons.api"
PCK_URL = "https://naif.jpl.nasa.gov/pub/naif/generic_kernels/pck/pck00011.tpc"
# JPL Horizons planetary-system barycentre targets (DE441), not physical planet centres.
SYSTEM_BARYCENTRE_IDS = {
    "Mercury": "1", "Venus": "2", "Earth": "3", "Mars": "4",
    "Jupiter": "5", "Saturn": "6", "Uranus": "7", "Neptune": "8",
}

SAT415_NAMES = set(SAT415_TARGETS)
OUTPUT = ROOT / "validation-output"
OUTPUT.mkdir(exist_ok=True)


def load_payload():
    source = (ROOT / "solar-system-ephemeris.js").read_text(encoding="utf-8")
    match = re.search(r"window\.SOLAR_SYSTEM_EPHEMERIS\s*=\s*(\{.*\});", source, re.S)
    if not match:
        raise RuntimeError("Could not parse solar-system-ephemeris.js")
    payload = json.loads(match.group(1))
    if payload.get("epochUTC") != "2026-12-24T14:24:55Z" or len(payload.get("bodies", [])) != 64:
        raise RuntimeError("Unexpected ephemeris epoch or body count")
    moon_bodies = [body for body in payload["bodies"] if body["kind"] == "moon"]
    invalid_moons = [
        body["name"] for body in moon_bodies
        if not math.isfinite(float(body.get("massUnits", 0.0)))
        or float(body.get("massUnits", 0.0)) <= 0.0
    ]
    if len(moon_bodies) != 55 or invalid_moons:
        raise RuntimeError(
            "Every included moon must have a positive physical mass; "
            f"found {len(moon_bodies)} moons with invalid masses: {invalid_moons}"
        )
    return payload


def build_checkpoints():
    sim_days_per_unit = SECONDS_PER_SIM_UNIT / 86400.0
    outer_step_days = OUTER_DT * sim_days_per_unit
    duration = (END - EPOCH).total_seconds() / 86400.0
    total_steps = int(round(duration / outer_step_days))
    steps = list(range(0, total_steps + 1, SAMPLE_STRIDE))
    if steps[-1] != total_steps:
        steps.append(total_steps)
    times = [EPOCH + timedelta(seconds=step * OUTER_DT * SECONDS_PER_SIM_UNIT)
             for step in steps]
    return total_steps, steps, times, outer_step_days


def request_horizons(target, times):
    """Fetch one object's states at all checkpoints through the Horizons file API."""
    import requests

    stamps = [dt.strftime("%Y-%b-%d %H:%M:%S.%f") for dt in times]
    tlist = " ".join("'" + stamp + "'" for stamp in stamps)
    input_text = "\n".join([
        "!$$SOF",
        f"COMMAND='{target['id']}'",
        "OBJ_DATA='NO'",
        "MAKE_EPHEM='YES'",
        "EPHEM_TYPE='VECTORS'",
        "CENTER='@0'",
        f"TLIST={tlist}",
        "TLIST_TYPE='CAL'",
        "TIME_TYPE='UT'",
        "TIME_DIGITS='FRACSEC'",
        "OUT_UNITS='AU-D'",
        "VEC_TABLE='2'",
        "VEC_LABELS='NO'",
        "REF_PLANE='ECLIPTIC'",
        "VEC_CORR='NONE'",
        "CSV_FORMAT='YES'",
        "",
    ])
    url = "https://ssd.jpl.nasa.gov/api/horizons_file.api"
    last_error = None
    for attempt in range(6):
        try:
            response = requests.post(
                url,
                data={"format": "json"},
                files={"input": ("horizons_input.txt", input_text, "text/plain")},
                headers={"User-Agent": "Gravity-Simulator-3D/5-year-validation"},
                timeout=(30, 180),
            )
            response.raise_for_status()
            payload = response.json()
            if payload.get("error"):
                raise RuntimeError(payload["error"])
            result = payload.get("result", "")
            if "$$SOE" not in result or "$$EOE" not in result:
                raise RuntimeError(result[:1800] or json.dumps(payload)[:1800])
            block = result.split("$$SOE", 1)[1].split("$$EOE", 1)[0].strip()
            vectors = []
            for row in csv.reader(line for line in block.splitlines() if line.strip()):
                if not row:
                    continue
                numbers = []
                for field in row:
                    try:
                        numbers.append(float(field.strip().replace("D", "E")))
                    except ValueError:
                        pass
                if len(numbers) >= 7:
                    values = numbers[-6:]
                    if all(math.isfinite(value) for value in values):
                        vectors.append(values)
            if len(vectors) != len(times):
                raise RuntimeError(
                    f"{target['name']}: got {len(vectors)} vector rows, expected {len(times)}; "
                    + block[:600]
                )
            return target["name"], vectors
        except Exception as exc:  # noqa: BLE001
            last_error = exc
            if attempt < 5:
                delay = min(15 * (2 ** attempt), 120)
                print(
                    f"Retry {target['name']} after Horizons file-API error: {exc}; "
                    f"sleep {delay}s",
                    flush=True,
                )
                time.sleep(delay)
    raise RuntimeError(
        f"Horizons file API failed for {target['name']} (ID {target['id']}): {last_error}"
    )

def download(url, path):
    request = urllib.request.Request(url, headers={"User-Agent": "Gravity-Simulator-3D 5-year validation"})
    with urllib.request.urlopen(request, timeout=240) as response:
        data = response.read()
        if response.status != 200:
            raise RuntimeError(f"Download failed: {url} HTTP {response.status}")
    path.write_bytes(data)
    print(f"Downloaded {path.name}: {len(data):,} bytes", flush=True)




def fetch_planetary_pole_vectors():
    """Get each planet's north-pole direction in ECLIPJ2000 at the initial epoch."""
    import spiceypy as spice

    spice_dir = OUTPUT / "spice"
    spice_dir.mkdir(exist_ok=True)
    lsk = spice_dir / "naif0012.tls"
    pck = spice_dir / "pck00011.tpc"
    if not lsk.exists():
        download(SAT415_LSK_URL, lsk)
    if not pck.exists():
        download(PCK_URL, pck)

    spice.kclear()
    try:
        spice.furnsh(str(lsk))
        spice.furnsh(str(pck))
        utc = EPOCH.strftime("%Y %b %d %H:%M:%S UTC")
        et = spice.str2et(utc)
        eq_to_eclip = spice.pxform("J2000", "ECLIPJ2000", et)
        result = {}
        for name in ("Earth", "Mars", "Jupiter", "Saturn", "Uranus", "Neptune"):
            body_to_eq = spice.pxform(f"IAU_{name.upper()}", "J2000", et)
            # The third body-fixed basis vector is the north-pole direction.
            pole_eq = [float(body_to_eq[i][2]) for i in range(3)]
            pole_eclip = [
                math.fsum(float(eq_to_eclip[i][j]) * pole_eq[j] for j in range(3))
                for i in range(3)
            ]
            magnitude = math.sqrt(math.fsum(value*value for value in pole_eclip))
            if not math.isfinite(magnitude) or magnitude == 0.0:
                raise RuntimeError(f"Invalid SPICE pole vector for {name}: {pole_eclip}")
            result[name] = [value/magnitude for value in pole_eclip]
        print(
            "NAIF PCK pole vectors in ECLIPJ2000: "
            + "; ".join(f"{name}={values}" for name, values in result.items()),
            flush=True,
        )
        return result
    finally:
        spice.kclear()


def fetch_all_references(payload, times):
    targets = [t for t in TARGETS if t["name"] not in SAT415_NAMES]
    references = {}
    print(f"Fetching Horizons vectors for {len(targets)} targets at {len(times)} epochs...", flush=True)
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = {pool.submit(request_horizons, target, times): target for target in targets}
        for future in as_completed(futures):
            name, vectors = future.result()
            references[name] = vectors
            print(f"Horizons: {name} ({len(vectors)} epochs)", flush=True)

    saturn = references["Saturn"]
    spice_dir = OUTPUT / "spice"
    spice_dir.mkdir(exist_ok=True)
    spk = spice_dir / "sat415.bsp"
    lsk = spice_dir / "naif0012.tls"
    if not spk.exists():
        download(SAT415_SPK_URL, spk)
    if not lsk.exists():
        download(SAT415_LSK_URL, lsk)

    import spiceypy as spice
    spice.furnsh(str(lsk))
    spice.furnsh(str(spk))
    try:
        for name, target_id in SAT415_TARGETS.items():
            coverage = spice.cell_double(2000)
            spice.spkcov(str(spk), int(target_id), coverage)
            states = []
            for i, dt in enumerate(times):
                utc = dt.strftime("%Y %b %d %H:%M:%S.%f UTC")
                et = spice.utc2et(utc)
                covered = any(
                    spice.wnfetd(coverage, j)[0] <= et <= spice.wnfetd(coverage, j)[1]
                    for j in range(spice.wncard(coverage))
                )
                if not covered:
                    raise RuntimeError(f"SAT415 coverage does not include {name} at {utc}")
                state, _ = spice.spkezr(str(target_id), et, "ECLIPJ2000", "NONE", "699")
                sat = saturn[i]
                states.append([
                    sat[0] + float(state[0]) / AU_KM,
                    sat[1] + float(state[1]) / AU_KM,
                    sat[2] + float(state[2]) / AU_KM,
                    sat[3] + float(state[3]) * 86400.0 / AU_KM,
                    sat[4] + float(state[4]) * 86400.0 / AU_KM,
                    sat[5] + float(state[5]) * 86400.0 / AU_KM,
                ])
            references[name] = states
            print(f"SAT415: {name} ({len(states)} epochs)", flush=True)
    finally:
        spice.kclear()

    expected_names = {b["name"] for b in payload["bodies"]}
    if set(references) != expected_names:
        raise RuntimeError(
            f"Reference target mismatch; missing={sorted(expected_names-set(references))}, "
            f"extra={sorted(set(references)-expected_names)}"
        )
    return references


def fetch_system_barycentre_references(times):
    """Fetch direct JPL DE441 planetary-system barycentre states (IDs 1 through 8)."""
    targets = [
        {"name": host, "id": target_id}
        for host, target_id in SYSTEM_BARYCENTRE_IDS.items()
    ]
    references = {}
    print(
        "Fetching direct JPL planetary-system barycentres (DE441): "
        + ", ".join(f"{host}={target_id}" for host, target_id in SYSTEM_BARYCENTRE_IDS.items()),
        flush=True,
    )
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = {
            pool.submit(request_horizons, target, times): target
            for target in targets
        }
        for future in as_completed(futures):
            host, vectors = future.result()
            references[host] = vectors
            print(f"Horizons system barycentre: {host} ({len(vectors)} epochs)", flush=True)
    if set(references) != set(SYSTEM_BARYCENTRE_IDS):
        raise RuntimeError(
            "Direct system-barycentre reference mismatch; "
            f"missing={sorted(set(SYSTEM_BARYCENTRE_IDS)-set(references))}"
        )
    return references


CPP_SOURCE = r"""
#include <algorithm>
#include <cmath>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <sstream>
#include <string>
#include <vector>

constexpr double C_SIM = 0.0;
constexpr int RELATIVITY_MODE = 1; // 0 Newtonian, 1 pairwise Sun-planet 1PN, 2 full N-body EIH 1PN
constexpr int ZONAL_MODE = 0;
constexpr bool SKIP_MOON_MOON_COLLISIONS = false;

struct Body {
    std::string name;
    double m, x, y, z, vx, vy, vz, radius;
};

inline void kadd(std::vector<double>& sum, std::vector<double>& corr,
                 int index, double value) {
    const double adjusted = value - corr[index];
    const double next = sum[index] + adjusted;
    corr[index] = (next - sum[index]) - adjusted;
    sum[index] = next;
}

struct Work {
    std::vector<double> sx, sy, sz, cx, cy, cz;
    explicit Work(std::size_t n) : sx(n), sy(n), sz(n), cx(n), cy(n), cz(n) {}
};

bool is_planet_name(const std::string& name) {
    return name == "Mercury" || name == "Venus" || name == "Earth" ||
           name == "Mars" || name == "Jupiter" || name == "Saturn" ||
           name == "Uranus" || name == "Neptune";
}


struct ZonalField {
    const char* name;
    double radiusKm;
    double J[6]; // J2, J4, J6, J8, J10, J12
    double pole[3]; // fixed inertial pole in the simulator's J2000 ecliptic frame
};

// Reference radii and zonal coefficients are dimensionless and use the
// source-specific reference radius. Pole vectors are transformed from the
// NAIF pck00011.tpc J2000 equatorial pole directions into J2000 ecliptic axes.
// Coefficients: Earth/Mars (standard gravity fields), Jupiter (DUR2020),
// Saturn (Cassini Grand Finale), Uranus (current satellite/ring solution),
// Neptune (Voyager-derived field).
const ZonalField* find_zonal_field(const std::string& name) {
    static const ZonalField fields[] = {
        {"Earth", 6378.1363, { 1.08262668e-3, -1.61962159e-6, 5.406812e-7, 0.0, 0.0, 0.0 }, __POLE_EARTH__},
        {"Mars", 3396.2, { 1.96045e-3, 0.0, 0.0, 0.0, 0.0, 0.0 }, __POLE_MARS__},
        {"Jupiter", 71492.0, { 1.46965735e-2, -5.866085e-4, 3.42007e-5,
                                  -2.422e-6, 1.81e-7, 6.2e-8 }, __POLE_JUPITER__},
        {"Saturn", 60330.0, { 1.6290573e-2, -9.35314e-4, 8.6340e-5,
                                 -1.4624e-5, 4.672e-6, -9.97e-7 }, __POLE_SATURN__},
        {"Uranus", 25559.0, { 3.508967e-3, -3.5793e-5, 5.75e-7, 0.0, 0.0, 0.0 }, __POLE_URANUS__},
        {"Neptune", 25225.0, { 3.40843e-3, -3.340e-5, 0.0, 0.0, 0.0, 0.0 }, __POLE_NEPTUNE__}
    };
    for (const auto& field : fields) if (name == field.name) return &field;
    return nullptr;
}

void add_planetary_zonal_harmonics(const std::vector<Body>& b, Work& w) {
    const int n = static_cast<int>(b.size());
    const double kmPerSimUnit = 149597870.7 / 5000.0;
    for (int p = 0; p < n; ++p) {
        const ZonalField* field = find_zonal_field(b[p].name);
        if (!field || !(b[p].m > 0.0)) continue;
        const double mu = b[p].m;
        const double radius = field->radiusKm / kmPerSimUnit;
        const double kx = field->pole[0], ky = field->pole[1], kz = field->pole[2];
        for (int i = 0; i < n; ++i) {
            if (i == p) continue;
            const double rx = b[i].x - b[p].x;
            const double ry = b[i].y - b[p].y;
            const double rz = b[i].z - b[p].z;
            const double r2 = rx*rx + ry*ry + rz*rz;
            if (!(r2 > 0.0)) continue;
            const double r = std::sqrt(r2), invR = 1.0/r;
            const double ex = rx*invR, ey = ry*invR, ez = rz*invR;
            const double sinLat = std::max(-1.0, std::min(1.0, ex*kx + ey*ky + ez*kz));
            const double cosLat = std::sqrt(std::max(0.0, 1.0 - sinLat*sinLat));
            const double ratio = radius*invR, ratio2 = ratio*ratio;
            double ratioPower = ratio2;
            double p0 = 1.0, p1 = sinLat;
            double dp0 = 0.0, dp1 = 1.0;
            double radialSum = 0.0, latitudeSum = 0.0;
            for (int degree = 2; degree <= 12; ++degree) {
                const double pn = ((2.0*degree - 1.0)*sinLat*p1 - (degree - 1.0)*p0) / degree;
                const double dpn = ((2.0*degree - 1.0)*(p1 + sinLat*dp1) - (degree - 1.0)*dp0) / degree;
                if ((degree % 2) == 0) {
                    const double J = field->J[degree/2 - 1];
                    if (J != 0.0) {
                        radialSum += (degree + 1.0)*J*ratioPower*pn;
                        latitudeSum += J*ratioPower*cosLat*dpn;
                    }
                    ratioPower *= ratio2;
                }
                p0 = p1; p1 = pn;
                dp0 = dp1; dp1 = dpn;
            }
            const double common = mu/r2;
            const double radialAcceleration = common*radialSum;
            const double latitudeAcceleration = -common*latitudeSum;
            double ax = radialAcceleration*ex;
            double ay = radialAcceleration*ey;
            double az = radialAcceleration*ez;
            if (cosLat > 1.0e-12) {
                const double lx = (kx - sinLat*ex)/cosLat;
                const double ly = (ky - sinLat*ey)/cosLat;
                const double lz = (kz - sinLat*ez)/cosLat;
                ax += latitudeAcceleration*lx;
                ay += latitudeAcceleration*ly;
                az += latitudeAcceleration*lz;
            }
            kadd(w.sx, w.cx, i, ax);
            kadd(w.sy, w.cy, i, ay);
            kadd(w.sz, w.cz, i, az);
            // Apply the equal-and-opposite reaction to the extended planet
            // so the added force does not translate the system COM.
            const double reaction = -b[i].m/mu;
            kadd(w.sx, w.cx, p, reaction*ax);
            kadd(w.sy, w.cy, p, reaction*ay);
            kadd(w.sz, w.cz, p, reaction*az);
        }
    }
}

void acceleration(const std::vector<Body>& b, Work& w) {
    const int n=static_cast<int>(b.size());
    std::fill(w.sx.begin(),w.sx.end(),0.0); std::fill(w.sy.begin(),w.sy.end(),0.0); std::fill(w.sz.begin(),w.sz.end(),0.0);
    std::fill(w.cx.begin(),w.cx.end(),0.0); std::fill(w.cy.begin(),w.cy.end(),0.0); std::fill(w.cz.begin(),w.cz.end(),0.0);
    // Newtonian N-body acceleration is the base model.
    for(int i=0;i<n;++i) {
        const Body& a=b[i];
        for(int j=i+1;j<n;++j) {
            const Body& c=b[j];
            const double dx=c.x-a.x,dy=c.y-a.y,dz=c.z-a.z,d2=dx*dx+dy*dy+dz*dz;
            if(d2==0.0) continue;
            const double f=1.0/(d2*std::sqrt(d2));
            kadd(w.sx,w.cx,i,c.m*f*dx); kadd(w.sy,w.cy,i,c.m*f*dy); kadd(w.sz,w.cz,i,c.m*f*dz);
            kadd(w.sx,w.cx,j,-a.m*f*dx); kadd(w.sy,w.cy,j,-a.m*f*dy); kadd(w.sz,w.cz,j,-a.m*f*dz);
        }
    }
    if(ZONAL_MODE==1) add_planetary_zonal_harmonics(b, w);
    if(RELATIVITY_MODE==1) {
    // Add the leading conservative 1PN correction for each Sun-planet pair.
    // The correction is evaluated from the relative two-body state in harmonic
    // coordinates, then distributed between the pair by mass so its Newtonian
    // centre-of-mass acceleration remains zero. Planet-planet and moon forces
    // remain Newtonian: this is not the complete N-body PPN/EIH model.
    int sunIndex = -1;
    for (int i = 0; i < n; ++i) {
        if (b[i].name == "Sun") { sunIndex = i; break; }
    }
    if (sunIndex >= 0) {
        const Body& sun = b[sunIndex];
        const double c2 = C_SIM * C_SIM;
        for (int i = 0; i < n; ++i) {
            if (i == sunIndex || !is_planet_name(b[i].name)) continue;
            const Body& planet = b[i];
            const double rx = planet.x - sun.x;
            const double ry = planet.y - sun.y;
            const double rz = planet.z - sun.z;
            const double vx = planet.vx - sun.vx;
            const double vy = planet.vy - sun.vy;
            const double vz = planet.vz - sun.vz;
            const double r2 = rx*rx + ry*ry + rz*rz;
            if (r2 == 0.0) continue;
            const double r = std::sqrt(r2);
            const double totalMass = sun.m + planet.m;
            const double eta = sun.m * planet.m / (totalMass * totalMass);
            const double v2 = vx*vx + vy*vy + vz*vz;
            const double radialVelocity = (rx*vx + ry*vy + rz*vz) / r;
            const double radial2 = radialVelocity * radialVelocity;
            const double radialCoefficient =
                (4.0 + 2.0*eta) * totalMass/r
                - (1.0 + 3.0*eta) * v2
                + 1.5*eta*radial2;
            const double velocityCoefficient = (4.0 - 2.0*eta) * radialVelocity;
            const double factor = totalMass / (c2 * r2);
            const double dax = factor * (
                radialCoefficient * rx/r + velocityCoefficient * vx);
            const double day = factor * (
                radialCoefficient * ry/r + velocityCoefficient * vy);
            const double daz = factor * (
                radialCoefficient * rz/r + velocityCoefficient * vz);

            // a_planet - a_sun = delta_a; mass-weighted pair sum is zero.
            kadd(w.sx, w.cx, i, sun.m/totalMass * dax);
            kadd(w.sy, w.cy, i, sun.m/totalMass * day);
            kadd(w.sz, w.cz, i, sun.m/totalMass * daz);
            kadd(w.sx, w.cx, sunIndex, -planet.m/totalMass * dax);
            kadd(w.sy, w.cy, sunIndex, -planet.m/totalMass * day);
            kadd(w.sz, w.cz, sunIndex, -planet.m/totalMass * daz);
        }
    }
    } else if(RELATIVITY_MODE==2) {
        // Einstein-Infeld-Hoffmann equations in harmonic barycentric coordinates, through 1PN.
        // Acceleration-dependent terms use Newtonian a_B; 1PN pieces there are 2PN order.
        const double invC2=1.0/(C_SIM*C_SIM);
        const std::vector<double> nx=w.sx,ny=w.sy,nz=w.sz;
        // Precompute U_A = sum_{C != A} m_C/r_AC once per acceleration call.
        // This keeps the EIH evaluation O(N^2), rather than recomputing it per pair.
        std::vector<double> potential(n,0.0);
        for(int i=0;i<n;++i) for(int k=0;k<n;++k) if(k!=i) {
            const double dx=b[k].x-b[i].x,dy=b[k].y-b[i].y,dz=b[k].z-b[i].z;
            const double d=std::sqrt(dx*dx+dy*dy+dz*dz);
            if(d>0.0) potential[i]+=b[k].m/d;
        }
        for(int i=0;i<n;++i) {
            const Body& A=b[i];
            const double vi2=A.vx*A.vx+A.vy*A.vy+A.vz*A.vz;
            for(int j=0;j<n;++j) {
                if(j==i || b[j].m==0.0) continue;
                const Body& B=b[j];
                const double rBAx=B.x-A.x,rBAy=B.y-A.y,rBAz=B.z-A.z;
                const double r2=rBAx*rBAx+rBAy*rBAy+rBAz*rBAz;
                if(r2==0.0) continue;
                const double r=std::sqrt(r2),invR=1.0/r,invR2=1.0/r2;
                const double nBAx=rBAx*invR,nBAy=rBAy*invR,nBAz=rBAz*invR;
                const double nABx=-nBAx,nABy=-nBAy,nABz=-nBAz;
                const double vj2=B.vx*B.vx+B.vy*B.vy+B.vz*B.vz;
                const double vivj=A.vx*B.vx+A.vy*B.vy+A.vz*B.vz;
                const double nABvB=nABx*B.vx+nABy*B.vy+nABz*B.vz;
                const double potentialA=potential[i],potentialB=potential[j];
                const double aBdotR=rBAx*nx[j]+rBAy*ny[j]+rBAz*nz[j];
                const double scalar=vi2+2.0*vj2-4.0*vivj-1.5*nABvB*nABvB-4.0*potentialA-potentialB+0.5*aBdotR;
                const double velProj=nABx*(4.0*A.vx-3.0*B.vx)+nABy*(4.0*A.vy-3.0*B.vy)+nABz*(4.0*A.vz-3.0*B.vz);
                const double factor=B.m*invR2*invC2,pairFactor=factor*scalar,velFactor=factor*velProj,accFactor=3.5*B.m*invR*invC2;
                kadd(w.sx,w.cx,i,pairFactor*nBAx+velFactor*(A.vx-B.vx)+accFactor*nx[j]);
                kadd(w.sy,w.cy,i,pairFactor*nBAy+velFactor*(A.vy-B.vy)+accFactor*ny[j]);
                kadd(w.sz,w.cz,i,pairFactor*nBAz+velFactor*(A.vz-B.vz)+accFactor*nz[j]);
            }
        }
    }
}
bool collision_found(const std::vector<Body>& b, int step, int substep) {
    const int n = static_cast<int>(b.size());
    for (int i = 0; i < n; ++i) {
        for (int j = i + 1; j < n; ++j) {
            const bool i_is_moon = b[i].name != "Sun" && !is_planet_name(b[i].name);
            const bool j_is_moon = b[j].name != "Sun" && !is_planet_name(b[j].name);
            if (SKIP_MOON_MOON_COLLISIONS && i_is_moon && j_is_moon) continue;
            const double dx=b[i].x-b[j].x, dy=b[i].y-b[j].y, dz=b[i].z-b[j].z;
            const double d2=dx*dx+dy*dy+dz*dz;
            const double radius_sum=b[i].radius+b[j].radius;
            if (d2 < radius_sum*radius_sum) {
                const double d=std::sqrt(d2);
                std::cerr << "COLLISION_OVERLAP step=" << step
                          << " substep=" << substep << " pair="
                          << b[i].name << "/" << b[j].name
                          << " distance=" << std::setprecision(17) << d
                          << " radii=" << radius_sum << "\n";
                return true;
            }
        }
    }
    return false;
}

int main(int argc, char** argv) {
    if (argc != 4) {
        std::cerr << "usage: simulator initial.csv checkpoints.txt trajectory.csv\n";
        return 2;
    }
    std::vector<Body> b;
    {
        std::ifstream in(argv[1]);
        std::string line;
        while (std::getline(in, line)) {
            if (line.empty()) continue;
            std::stringstream ss(line);
            std::vector<std::string> f;
            std::string x;
            while (std::getline(ss, x, ',')) f.push_back(x);
            if (f.size() != 9) { std::cerr << "Bad initial row: " << line << "\n"; return 3; }
            b.push_back({f[0], std::stod(f[1]), std::stod(f[2]), std::stod(f[3]),
                         std::stod(f[4]), std::stod(f[5]), std::stod(f[6]),
                         std::stod(f[7]), std::stod(f[8])});
        }
    }
    std::vector<int> checkpoints;
    {
        std::ifstream in(argv[2]);
        int s;
        while (in >> s) checkpoints.push_back(s);
    }
    if (b.size() != 64 || checkpoints.empty() || checkpoints.front() != 0) {
        std::cerr << "Unexpected input body/checkpoint count\n"; return 4;
    }
    std::ofstream out(argv[3]);
    out << std::setprecision(17);
    auto write_sample = [&](int sample, int step) {
        for (const auto& q : b)
            out << sample << "," << step << "," << q.name << ","
                << q.x << "," << q.y << "," << q.z << ","
                << q.vx << "," << q.vy << "," << q.vz << "," << q.m << "\n";
        out.flush();
    };
    write_sample(0, 0);
    Work w(b.size());
    std::vector<double> ax(b.size()), ay(b.size()), az(b.size());
    bool accOK = false;
    int sample = 1;
    const int totalSteps = checkpoints.back();
    const double DT = 0.01, sub = 8, dt = DT/sub, h = dt/2.0;
    for (int step = 1; step <= totalSteps; ++step) {
        for (int k = 0; k < static_cast<int>(sub); ++k) {
            if (k > 0 && collision_found(b, step, k)) return 42;
            if (!accOK) {
                acceleration(b, w);
                for (std::size_t i=0;i<b.size();++i) {
                    ax[i]=w.sx[i]; ay[i]=w.sy[i]; az[i]=w.sz[i];
                }
                accOK = true;
            }
            for (std::size_t i=0;i<b.size();++i) {
                b[i].vx += ax[i]*h; b[i].vy += ay[i]*h; b[i].vz += az[i]*h;
                b[i].x += b[i].vx*dt; b[i].y += b[i].vy*dt; b[i].z += b[i].vz*dt;
            }
            acceleration(b, w);
            for (std::size_t i=0;i<b.size();++i) {
                ax[i]=w.sx[i]; ay[i]=w.sy[i]; az[i]=w.sz[i];
                b[i].vx += ax[i]*h; b[i].vy += ay[i]*h; b[i].vz += az[i]*h;
            }
        }
        // The page checks collisions after every outer fixed step.
        if (collision_found(b, step, 4)) return 42;
        if (sample < static_cast<int>(checkpoints.size()) && step == checkpoints[sample]) {
            write_sample(sample, step);
            ++sample;
        }
        if (step % 50000 == 0) {
            std::cerr << "Integrated " << step << "/" << totalSteps
                      << " outer steps; t=" << (step*DT) << " simulator units\n";
        }
    }
    if (sample != static_cast<int>(checkpoints.size())) {
        std::cerr << "Not all requested checkpoints were emitted\n"; return 5;
    }
    return 0;
}
"""


def write_inputs(payload, steps, moon_gravity_enabled=True, relativistic_model="pairwise", substeps=SUBSTEPS, planetary_zonal_harmonics=False, planet_poles=None):
    input_path = OUTPUT / "initial.csv"
    with input_path.open("w", encoding="utf-8") as f:
        for body in payload["bodies"]:
            mass = (
                body["massUnits"]
                if body["kind"] != "moon" or moon_gravity_enabled
                else 0.0
            )
            radius = body["visualRadius"] / (payload.get("visualRadiusFactor") or 20.0)
            values = [body["x"], body["y"], body["z"],
                      body["vx"], body["vy"], body["vz"], radius]
            f.write(body["name"] + "," + ",".join([format(mass, ".17g")] +
                    [format(v, ".17g") for v in values]) + "\n")
    checkpoints_path = OUTPUT / "checkpoints.txt"
    checkpoints_path.write_text("\n".join(map(str, steps)) + "\n", encoding="utf-8")
    cpp_path = OUTPUT / "simulator.cpp"
    length_per_sim_unit_m = AU_KM * 1000.0 / SIM_UNITS_PER_AU
    c_sim = (299792458.0 * SECONDS_PER_SIM_UNIT / length_per_sim_unit_m
             if relativistic_model != "newtonian" else 1.0e150)
    mode_id = {"newtonian": 0, "pairwise": 1, "eih": 2}[relativistic_model]
    cpp_source = CPP_SOURCE.replace(
        "constexpr double C_SIM = 0.0;",
        f"constexpr double C_SIM = {c_sim:.17g};",
    ).replace(
        "constexpr int RELATIVITY_MODE = 1; // 0 Newtonian, 1 pairwise Sun-planet 1PN, 2 full N-body EIH 1PN",
        f"constexpr int RELATIVITY_MODE = {mode_id};",
    ).replace(
        "constexpr int ZONAL_MODE = 0;",
        f"constexpr int ZONAL_MODE = {1 if planetary_zonal_harmonics else 0};",
    ).replace(
        "const double DT = 0.01, sub = 8, dt = DT/sub, h = dt/2.0;",
        f"const double DT = 0.01, sub = {substeps}, dt = DT/sub, h = dt/2.0;",
    ).replace(
        "constexpr bool SKIP_MOON_MOON_COLLISIONS = false;",
        f"constexpr bool SKIP_MOON_MOON_COLLISIONS = {'true' if not moon_gravity_enabled else 'false'};",
    )
    if planet_poles is None:
        planet_poles = {}
    for pole_name in ("Earth", "Mars", "Jupiter", "Saturn", "Uranus", "Neptune"):
        vector = planet_poles.get(pole_name, [0.0, 0.0, 1.0])
        if len(vector) != 3 or not all(math.isfinite(float(value)) for value in vector):
            raise RuntimeError(f"Invalid planetary pole vector for {pole_name}: {vector}")
        pole_literal = "{ " + ", ".join(format(float(value), ".17g") for value in vector) + " }"
        cpp_source = cpp_source.replace(f"__POLE_{pole_name.upper()}__", pole_literal)
    if cpp_source == CPP_SOURCE:
        raise RuntimeError("Could not inject the speed of light in simulator units")
    cpp_path.write_text(cpp_source, encoding="utf-8")
    binary = OUTPUT / "simulator"
    subprocess.run(["g++", "-O3", "-march=native", "-ffp-contract=off",
                    str(cpp_path), "-o", str(binary)], check=True)
    return input_path, checkpoints_path, binary, OUTPUT / "trajectory.csv"


def calculate_diagnostics(rows, masses):
    T = math.fsum(0.5*masses[name]*(v[3]**2+v[4]**2+v[5]**2)
                  for name, v in rows.items())
    U = math.fsum(-masses[a]*masses[b] /
                  math.sqrt((rows[b][0]-rows[a][0])**2 +
                            (rows[b][1]-rows[a][1])**2 +
                            (rows[b][2]-rows[a][2])**2)
                  for i, a in enumerate(rows) for b in list(rows)[i+1:])
    P = [math.fsum(masses[n]*rows[n][3+k] for n in rows) for k in range(3)]
    L = [
        math.fsum(masses[n]*(rows[n][1]*rows[n][5]-rows[n][2]*rows[n][4]) for n in rows),
        math.fsum(masses[n]*(rows[n][2]*rows[n][3]-rows[n][0]*rows[n][5]) for n in rows),
        math.fsum(masses[n]*(rows[n][0]*rows[n][4]-rows[n][1]*rows[n][3]) for n in rows),
    ]
    return {"T": T, "U": U, "E": T+U, "P": P, "L": L}


def norm(v):
    return math.sqrt(math.fsum(x*x for x in v))


def percentile(values, p):
    values = sorted(values)
    if not values:
        return None
    x = (len(values)-1)*p
    lo = int(math.floor(x)); hi = int(math.ceil(x))
    if lo == hi:
        return values[lo]
    return values[lo]*(hi-x) + values[hi]*(x-lo)


def physical_mass_units(payload):
    """Return physical masses from the single generated ephemeris source."""
    result = {}
    for body in payload["bodies"]:
        mass = float(body["massUnits"])
        if body["kind"] == "moon" and (not math.isfinite(mass) or mass <= 0.0):
            raise ValueError(f"Moon {body['name']} has no positive physical mass")
        result[body["name"]] = mass
    return result

def satellite_system_groups(payload, physical_masses):
    """Map each known massive satellite to its host using JPL satellite-ID prefixes."""
    host_by_prefix = {
        "3": "Earth",
        "4": "Mars",
        "5": "Jupiter",
        "6": "Saturn",
        "7": "Uranus",
        "8": "Neptune",
    }
    target_ids = {target["name"]: str(target["id"]) for target in TARGETS}
    groups = {}
    for body in payload["bodies"]:
        if body["kind"] != "moon" or physical_masses[body["name"]] <= 0.0:
            continue
        target_id = target_ids.get(body["name"], "")
        host = host_by_prefix.get(target_id[:1])
        if host:
            groups.setdefault(host, []).append(body["name"])
    return groups


def payload_at_satellite_system_barycentres(payload, physical_masses, groups):
    """Move each host body to its planet-plus-massive-moons barycentre."""
    result = dict(payload)
    result["bodies"] = [dict(body) for body in payload["bodies"]]
    by_name = {body["name"]: body for body in result["bodies"]}
    state_fields = ("x", "y", "z", "vx", "vy", "vz")
    for host, moon_names in groups.items():
        members = [host] + moon_names
        total_mass = math.fsum(physical_masses[name] for name in members)
        if total_mass <= 0.0:
            raise RuntimeError(f"Non-positive mass for {host} satellite system")
        for field in state_fields:
            by_name[host][field] = math.fsum(
                physical_masses[name] * by_name[name][field] for name in members
            ) / total_mass
        by_name[host]["massUnits"] = total_mass
    return result


def reference_satellite_system_barycentres(references, physical_masses, groups):
    """Build JPL-referenced planet+massive-moon barycentric states at every checkpoint."""
    result = {}
    for host, moon_names in groups.items():
        members = [host] + moon_names
        total_mass = math.fsum(physical_masses[name] for name in members)
        states = []
        for sample_index in range(len(references[host])):
            states.append([
                math.fsum(
                    physical_masses[name] * references[name][sample_index][axis]
                    for name in members
                ) / total_mass
                for axis in range(6)
            ])
        result[host] = states
    return result


def align_payload_system_barycentres_to_de441(
    payload, physical_masses, groups, references, direct_references, times
):
    """Rigidly translate and boost each planetary system to its direct DE441 barycentre."""
    if set(direct_references) != set(SYSTEM_BARYCENTRE_IDS):
        raise RuntimeError("DE441 alignment requires references for all eight planetary systems")

    result = dict(payload)
    result["bodies"] = [dict(body) for body in payload["bodies"]]
    by_name = {body["name"]: body for body in result["bodies"]}
    raw_states = reference_satellite_system_barycentres(references, physical_masses, groups)
    aligned_references = {
        name: [list(state) for state in states] for name, states in references.items()
    }
    total_mass = math.fsum(physical_masses.values())
    if not math.isfinite(total_mass) or total_mass <= 0.0:
        raise RuntimeError("Invalid total mass while aligning DE441 system barycentres")

    systems = {}
    for host, target_id in SYSTEM_BARYCENTRE_IDS.items():
        members = [host] + list(groups.get(host, []))
        missing = [name for name in members if name not in by_name or name not in physical_masses]
        if missing:
            raise RuntimeError(host + ": missing alignment members: " + ", ".join(missing))
        raw = raw_states[host][0] if host in raw_states else references[host][0]
        target = direct_references[host][0]
        dp = [target[k] - raw[k] for k in range(3)]
        dv = [target[k + 3] - raw[k + 3] for k in range(3)]
        group_mass = math.fsum(physical_masses[name] for name in members)

        # A common translation and boost preserves every internal relative state.
        for name in members:
            body = by_name[name]
            for k, field in enumerate(("x", "y", "z")):
                body[field] += dp[k] * SIM_UNITS_PER_AU
            for k, field in enumerate(("vx", "vy", "vz")):
                body[field] += dv[k] * VELOCITY_FACTOR
            for sample_index, sample_time in enumerate(times):
                elapsed_days = (sample_time - EPOCH).total_seconds() / 86400.0
                state = aligned_references[name][sample_index]
                for k in range(3):
                    state[k] += dp[k] + dv[k] * elapsed_days
                    state[k + 3] += dv[k]

        systems[host] = {
            "de441_target_id": target_id,
            "members": members,
            "mass_units": group_mass,
            "raw_constructed_position_error_km": norm([
                (raw[k] - target[k]) * AU_KM for k in range(3)
            ]),
            "raw_constructed_velocity_error_km_s": norm([
                (raw[k + 3] - target[k + 3]) * AU_KM / 86400.0 for k in range(3)
            ]),
            "applied_position_shift_km_xyz": [value * AU_KM for value in dp],
            "applied_position_shift_km": norm([value * AU_KM for value in dp]),
            "applied_velocity_shift_km_s_xyz": [
                value * AU_KM / 86400.0 for value in dv
            ],
            "applied_velocity_shift_km_s": norm([
                value * AU_KM / 86400.0 for value in dv
            ]),
        }

    # Restore a global barycentric coordinate frame after shifting the systems.
    recenter_position = [
        math.fsum(physical_masses[b["name"]] * b[field] for b in result["bodies"]) / total_mass
        for field in ("x", "y", "z")
    ]
    recenter_velocity = [
        math.fsum(physical_masses[b["name"]] * b[field] for b in result["bodies"]) / total_mass
        for field in ("vx", "vy", "vz")
    ]
    for body in result["bodies"]:
        for k, field in enumerate(("x", "y", "z")):
            body[field] -= recenter_position[k]
        for k, field in enumerate(("vx", "vy", "vz")):
            body[field] -= recenter_velocity[k]
    result["comPositionAU"] = [
        payload["comPositionAU"][k] + recenter_position[k] / SIM_UNITS_PER_AU
        for k in range(3)
    ]
    result["comVelocityAUPerDay"] = [
        payload["comVelocityAUPerDay"][k] + recenter_velocity[k] / VELOCITY_FACTOR
        for k in range(3)
    ]

    # Verify the full model state against DE441 after the global recenter.
    position_residuals = []
    velocity_residuals = []
    for host in SYSTEM_BARYCENTRE_IDS:
        members = [host] + list(groups.get(host, []))
        group_mass = math.fsum(physical_masses[name] for name in members)
        actual = []
        for k, field in enumerate(("x", "y", "z")):
            actual.append(math.fsum(
                physical_masses[name] * (
                    by_name[name][field] / SIM_UNITS_PER_AU + result["comPositionAU"][k]
                ) for name in members
            ) / group_mass)
        for k, field in enumerate(("vx", "vy", "vz")):
            actual.append(math.fsum(
                physical_masses[name] * (
                    by_name[name][field] / VELOCITY_FACTOR + result["comVelocityAUPerDay"][k]
                ) for name in members
            ) / group_mass)
        target = direct_references[host][0]
        pos_residual = [(actual[k] - target[k]) * AU_KM for k in range(3)]
        vel_residual = [
            (actual[k + 3] - target[k + 3]) * AU_KM / 86400.0 for k in range(3)
        ]
        systems[host]["post_alignment_position_residual_km_xyz"] = pos_residual
        systems[host]["post_alignment_position_residual_km"] = norm(pos_residual)
        systems[host]["post_alignment_velocity_residual_km_s_xyz"] = vel_residual
        systems[host]["post_alignment_velocity_residual_km_s"] = norm(vel_residual)
        position_residuals.append(norm(pos_residual))
        velocity_residuals.append(norm(vel_residual))

    alignment = {
        "method": "Rigid translation and velocity boost of every planet and its included massive moons; internal relative states preserved; global COM recentered.",
        "target": "Direct JPL Horizons DE441 planetary-system barycentres, IDs 1 through 8",
        "systems": systems,
        "max_initial_position_residual_km": max(position_residuals),
        "max_initial_velocity_residual_km_s": max(velocity_residuals),
        "global_recenter_position_km_xyz": [
            value / SIM_UNITS_PER_AU * AU_KM for value in recenter_position
        ],
        "global_recenter_velocity_km_s_xyz": [
            value / VELOCITY_FACTOR * AU_KM / 86400.0 for value in recenter_velocity
        ],
    }
    return result, aligned_references, alignment



def simulated_satellite_system_barycentre(sim, host, moon_names, physical_masses):
    """Build one simulated planet+massive-moon barycentric state."""
    members = [host] + moon_names
    total_mass = math.fsum(physical_masses[name] for name in members)
    return [
        math.fsum(
            physical_masses[name] * sim[name][axis] for name in members
        ) / total_mass
        for axis in range(6)
    ]


def main():
    parser = argparse.ArgumentParser(description="Five-year Solar System ephemeris validation")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--massless-moons", action="store_true",
        help="keep all moon trajectories but set every moon gravitational mass to zero",
    )
    mode.add_argument(
        "--planetary-system-barycentres", action="store_true",
        help="put each planet at its planet-plus-known-massive-moons barycentre, fold their masses into it, and retain moons as massless tracers",
    )
    mode.add_argument(
        "--compare-satellite-system-barycentres", action="store_true",
        help="keep full moon gravity and compare simulated mass-weighted planetary-system barycentres with JPL system barycentres",
    )
    relativistic = parser.add_mutually_exclusive_group()
    relativistic.add_argument("--newtonian-control", action="store_true",
        help="disable all relativistic corrections for a matched Newtonian control run")
    relativistic.add_argument("--eih-1pn", action="store_true",
        help="use full N-body Einstein-Infeld-Hoffmann 1PN equations in harmonic barycentric coordinates")
    parser.add_argument(
        "--planetary-zonal-harmonics", action="store_true",
        help="include static axisymmetric planetary gravity harmonics (available J2-J12 coefficients)",
    )
    parser.add_argument(
        "--align-system-barycentres-to-de441", action="store_true",
        help="rigidly translate and boost each planet-plus-included-moons group to direct DE441 initial conditions",
    )
    parser.add_argument(
        "--substeps", type=int, default=SUBSTEPS,
        help="number of KDK substeps per outer step (for convergence tests)",
    )
    args = parser.parse_args()
    if args.align_system_barycentres_to_de441 and not args.compare_satellite_system_barycentres:
        parser.error("--align-system-barycentres-to-de441 requires --compare-satellite-system-barycentres")
    if args.substeps < 1 or args.substeps > 128:
        parser.error("--substeps must be between 1 and 128")
    relativistic_model = "newtonian" if args.newtonian_control else ("eih" if args.eih_1pn else "pairwise")
    relativistic_enabled = relativistic_model != "newtonian"
    planetary_system_barycentres = args.planetary_system_barycentres
    compare_satellite_system_barycentres = args.compare_satellite_system_barycentres
    compare_system_barycentres = (
        planetary_system_barycentres or compare_satellite_system_barycentres
    )
    moon_gravity_enabled = not (args.massless_moons or planetary_system_barycentres)

    payload = load_payload()
    physical_masses = physical_mass_units(payload)
    system_groups = (
        satellite_system_groups(payload, physical_masses)
        if compare_system_barycentres else {}
    )
    total_steps, steps, times, outer_step_days = build_checkpoints()
    print(f"Five-year span: {EPOCH.isoformat()} -> {END.isoformat()}", flush=True)
    if planetary_system_barycentres:
        moon_mode = "planetary-system barycentres; massive moon GMs folded into host bodies; moons retained as massless tracers"
    elif compare_satellite_system_barycentres:
        moon_mode = "full moon gravity; comparing simulated planetary-system barycentres"
    elif moon_gravity_enabled:
        moon_mode = "full moon gravity"
    else:
        moon_mode = "massless moons (no moon gravitational back-reaction)"
    print(f"64 bodies, {moon_mode}, no softening, {args.substeps} KDK substeps, "
          f"{total_steps:,} outer steps, {len(times)} checkpoints, "
          f"{outer_step_days:.15g} day/outer step", flush=True)

    references = fetch_all_references(payload, times)
    planet_pole_vectors = (
        fetch_planetary_pole_vectors() if args.planetary_zonal_harmonics else None
    )
    if planet_pole_vectors is not None:
        (OUTPUT / "planetary_pole_vectors.json").write_text(
            json.dumps(planet_pole_vectors, indent=2), encoding="utf-8"
        )
    system_reference_states = (
        reference_satellite_system_barycentres(references, physical_masses, system_groups)
        if compare_system_barycentres else {}
    )
    direct_system_barycentre_references = (
        fetch_system_barycentre_references(times) if compare_system_barycentres else {}
    )
    alignment_info = None
    aligned_references = references
    if args.align_system_barycentres_to_de441:
        payload, aligned_references, alignment_info = align_payload_system_barycentres_to_de441(
            payload, physical_masses, system_groups, references,
            direct_system_barycentre_references, times,
        )
        print(
            "Aligned planetary-system initial states to direct DE441; maximum residual "
            + str(alignment_info["max_initial_position_residual_km"]) + " km, "
            + str(alignment_info["max_initial_velocity_residual_km_s"]) + " km/s",
            flush=True,
        )
    if planetary_system_barycentres:
        payload = payload_at_satellite_system_barycentres(
            payload, physical_masses, system_groups
        )
    if compare_system_barycentres:
        print(
            "Planetary-system barycentre groups: "
            + "; ".join(f"{host} ({len(moons)} massive moons)" for host, moons in system_groups.items()),
            flush=True,
        )
    ref_file = OUTPUT / "reference_vectors.json"
    ref_file.write_text(json.dumps({
        name: vectors for name, vectors in references.items()
    }, separators=(",", ":")), encoding="utf-8")
    direct_ref_file = OUTPUT / "direct_system_barycentre_reference_vectors.json"
    direct_ref_file.write_text(json.dumps(
        direct_system_barycentre_references, separators=(",", ":")
    ), encoding="utf-8")
    if alignment_info is not None:
        (OUTPUT / "aligned_reference_vectors.json").write_text(
            json.dumps(aligned_references, separators=(",", ":")), encoding="utf-8"
        )
        (OUTPUT / "system_barycentre_alignment.json").write_text(
            json.dumps(alignment_info, indent=2), encoding="utf-8"
        )

    initial_path, checkpoints_path, binary, trajectory_path = write_inputs(
        payload, steps, moon_gravity_enabled=moon_gravity_enabled,
        relativistic_model=relativistic_model,
        substeps=args.substeps,
        planetary_zonal_harmonics=args.planetary_zonal_harmonics,
        planet_poles=planet_pole_vectors,
    )
    run_start = time.time()
    completed = subprocess.run(
        [str(binary), str(initial_path), str(checkpoints_path), str(trajectory_path)],
        text=True, capture_output=True
    )
    if completed.stdout:
        print(completed.stdout, flush=True)
    if completed.stderr:
        print(completed.stderr, flush=True)
    if completed.returncode != 0:
        raise RuntimeError(
            f"Native integration failed with code {completed.returncode}; "
            f"see collision or integration diagnostics above."
        )
    print(f"Native integration wall time: {time.time()-run_start:.1f} s", flush=True)

    by_sample = {}
    with trajectory_path.open(encoding="utf-8") as f:
        for row in csv.DictReader(f, fieldnames=[
            "sample", "step", "name", "x", "y", "z", "vx", "vy", "vz", "mass"
        ]):
            idx = int(row["sample"])
            by_sample.setdefault(idx, {})[row["name"]] = [
                float(row[k]) for k in ("x", "y", "z", "vx", "vy", "vz")
            ]
    if len(by_sample) != len(times):
        raise RuntimeError(f"Trajectory has {len(by_sample)} samples, expected {len(times)}")

    sim_days_per_unit = SECONDS_PER_SIM_UNIT / 86400.0
    com_p = payload["comPositionAU"]
    com_v = payload["comVelocityAUPerDay"]
    initial_rows = by_sample[0]
    masses = physical_mass_units(payload)
    if not moon_gravity_enabled:
        for body in payload["bodies"]:
            if body["kind"] == "moon":
                masses[body["name"]] = 0.0
    energy0 = calculate_diagnostics(initial_rows, masses)
    energy_samples = []
    position_errors = {b["name"]: [] for b in payload["bodies"]}
    velocity_errors = {b["name"]: [] for b in payload["bodies"]}
    planet_center_names = [
        b["name"] for b in payload["bodies"] if b["kind"] == "planet"
    ]
    planet_center_position_errors = {name: [] for name in planet_center_names}
    planet_center_velocity_errors = {name: [] for name in planet_center_names}
    planetary_system_error_vectors = {name: [] for name in planet_center_names}
    direct_system_barycentre_position_errors = {
        host: [] for host in direct_system_barycentre_references
    }
    direct_system_barycentre_velocity_errors = {
        host: [] for host in direct_system_barycentre_references
    }
    direct_system_barycentre_error_vectors = {
        host: [] for host in direct_system_barycentre_references
    }
    constructed_reference_barycentre_offsets = {
        host: [] for host in direct_system_barycentre_references
    }
    rows_by_name = {b["name"]: b for b in payload["bodies"]}
    initial_error_max = 0.0

    for idx, step in enumerate(steps):
        sim = by_sample[idx]
        day = step * OUTER_DT * sim_days_per_unit
        p_offset = [com_p[k] + com_v[k]*day for k in range(3)]
        for name, state in sim.items():
            # Record each planet's centre independently of its planet-moon
            # system barycentre. This preserves the reflex displacement caused
            # by its moons instead of replacing the planet state with the COM.
            if name in planet_center_position_errors and not planetary_system_barycentres:
                center_ref = aligned_references[name][idx] if alignment_info is not None else references[name][idx]
                center_model_p = [
                    state[k]/SIM_UNITS_PER_AU + p_offset[k] for k in range(3)
                ]
                center_delta_p = [
                    (center_model_p[k]-center_ref[k])*AU_KM for k in range(3)
                ]
                planet_center_position_errors[name].append(norm(center_delta_p))
                center_model_v = [
                    state[k+3]/VELOCITY_FACTOR + com_v[k] for k in range(3)
                ]
                center_delta_v = [
                    (center_model_v[k]-center_ref[k+3])*AU_KM/86400.0
                    for k in range(3)
                ]
                planet_center_velocity_errors[name].append(norm(center_delta_v))
            if alignment_info is not None and name in direct_system_barycentre_references:
                ref = direct_system_barycentre_references[name][idx]
            elif alignment_info is not None:
                ref = aligned_references[name][idx]
            else:
                ref = (
                    system_reference_states[name][idx]
                    if compare_system_barycentres and name in system_reference_states
                    else references[name][idx]
                )
            comparison_state = state
            if compare_satellite_system_barycentres and name in system_groups:
                comparison_state = simulated_satellite_system_barycentre(
                    sim, name, system_groups[name], physical_masses
                )
            model_p = [
                comparison_state[k]/SIM_UNITS_PER_AU + p_offset[k] for k in range(3)
            ]
            delta_p = [(model_p[k]-ref[k])*AU_KM for k in range(3)]
            p_err = norm(delta_p)
            model_v = [
                comparison_state[k+3]/VELOCITY_FACTOR + com_v[k] for k in range(3)
            ]
            delta_v = [(model_v[k]-ref[k+3])*AU_KM/86400.0 for k in range(3)]
            v_err = norm(delta_v)
            if name in planetary_system_error_vectors:
                planetary_system_error_vectors[name].append((delta_p, delta_v))
            position_errors[name].append(p_err)
            velocity_errors[name].append(v_err)
            if idx == 0:
                initial_error_max = max(initial_error_max, p_err)

        for host, direct_reference in direct_system_barycentre_references.items():
            direct_ref = direct_reference[idx]
            if host in system_groups and not planetary_system_barycentres:
                system_state = simulated_satellite_system_barycentre(
                    sim, host, system_groups[host], physical_masses
                )
            else:
                system_state = sim[host]
            system_model_p = [
                system_state[k]/SIM_UNITS_PER_AU + p_offset[k] for k in range(3)
            ]
            system_delta_p = [
                (system_model_p[k]-direct_ref[k])*AU_KM for k in range(3)
            ]
            system_model_v = [
                system_state[k+3]/VELOCITY_FACTOR + com_v[k] for k in range(3)
            ]
            system_delta_v = [
                (system_model_v[k]-direct_ref[k+3])*AU_KM/86400.0
                for k in range(3)
            ]
            direct_system_barycentre_position_errors[host].append(norm(system_delta_p))
            direct_system_barycentre_velocity_errors[host].append(norm(system_delta_v))
            direct_system_barycentre_error_vectors[host].append((system_delta_p, system_delta_v))

            constructed_ref = (
                system_reference_states[host][idx]
                if host in system_reference_states else references[host][idx]
            )
            constructed_reference_barycentre_offsets[host].append([
                (constructed_ref[k]-direct_ref[k])*AU_KM for k in range(3)
            ])

        diag = calculate_diagnostics(sim, masses)
        energy_samples.append({
            "day": day,
            "relative_energy_error": (diag["E"]-energy0["E"])/abs(energy0["E"]),
            "relative_angular_momentum_change": norm([
                diag["L"][k]-energy0["L"][k] for k in range(3)
            ])/norm(energy0["L"]),
            "relative_momentum_change": norm([
                diag["P"][k]-energy0["P"][k] for k in range(3)
            ])/max(norm(energy0["P"]), 1e-300),
        })

    per_body = {}
    for name in position_errors:
        pe = position_errors[name]
        ve = velocity_errors[name]
        kind = rows_by_name[name]["kind"]
        max_idx = max(range(len(pe)), key=pe.__getitem__)
        per_body[name] = {
            "kind": kind,
            "position_error_km_initial": pe[0],
            "position_error_km_final": pe[-1],
            "position_error_km_max": pe[max_idx],
            "position_error_day_max": steps[max_idx] * OUTER_DT * sim_days_per_unit,
            "position_error_km_p95": percentile(pe[1:], 0.95),
            "velocity_error_km_s_initial": ve[0],
            "velocity_error_km_s_final": ve[-1],
            "velocity_error_km_s_max": max(ve),
        }

    all_pos = [e for name, vals in position_errors.items() for e in vals[1:]]
    all_vel = [e for name, vals in velocity_errors.items() for e in vals[1:]]
    def group_summary(kind):
        names = [name for name, info in per_body.items() if info["kind"] == kind]
        vals = [e for name in names for e in position_errors[name][1:]]
        finals = [per_body[name]["position_error_km_final"] for name in names]
        return {
            "body_count": len(names),
            "median_position_error_km_all_checkpoints": median(vals) if vals else None,
            "p95_position_error_km_all_checkpoints": percentile(vals, 0.95),
            "max_position_error_km": max(vals) if vals else None,
            "median_final_position_error_km": median(finals) if finals else None,
            "max_final_position_error_km": max(finals) if finals else None,
        }

    planet_centres = {}
    for name, errors in planet_center_position_errors.items():
        if not errors:
            continue
        max_idx = max(range(len(errors)), key=errors.__getitem__)
        velocity_errors_for_planet = planet_center_velocity_errors[name]
        planet_centres[name] = {
            "position_error_km_initial": errors[0],
            "position_error_km_final": errors[-1],
            "position_error_km_max": errors[max_idx],
            "position_error_day_max": steps[max_idx] * OUTER_DT * sim_days_per_unit,
            "position_error_km_p95": percentile(errors[1:], 0.95),
            "velocity_error_km_s_initial": velocity_errors_for_planet[0],
            "velocity_error_km_s_final": velocity_errors_for_planet[-1],
            "velocity_error_km_s_max": max(velocity_errors_for_planet),
        }

    direct_barycentre_csv = OUTPUT / "direct_system_barycentre_error_history.csv"
    with direct_barycentre_csv.open("w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow([
            "day_since_start", "planet",
            "simulated_vs_direct_JPL_position_error_km",
            "simulated_vs_direct_JPL_velocity_error_km_s",
            "sim_error_x_km", "sim_error_y_km", "sim_error_z_km",
            "sim_velocity_error_x_km_s", "sim_velocity_error_y_km_s", "sim_velocity_error_z_km_s",
            "constructed_reference_vs_direct_JPL_x_km",
            "constructed_reference_vs_direct_JPL_y_km",
            "constructed_reference_vs_direct_JPL_z_km",
        ])
        for idx, step in enumerate(steps):
            day = step * OUTER_DT * sim_days_per_unit
            for host in sorted(direct_system_barycentre_references):
                pos_vec, vel_vec = direct_system_barycentre_error_vectors[host][idx]
                ref_offset = constructed_reference_barycentre_offsets[host][idx]
                writer.writerow([
                    f"{day:.9f}", host,
                    f"{direct_system_barycentre_position_errors[host][idx]:.12g}",
                    f"{direct_system_barycentre_velocity_errors[host][idx]:.12g}",
                    *[f"{x:.12g}" for x in pos_vec],
                    *[f"{x:.12g}" for x in vel_vec],
                    *[f"{x:.12g}" for x in ref_offset],
                ])

    history_csv = OUTPUT / "planet_error_history.csv"
    with history_csv.open("w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow([
            "day_since_start", "planet",
            "comparison_position_error_km", "comparison_velocity_error_km_s",
            "error_x_km", "error_y_km", "error_z_km",
            "velocity_error_x_km_s", "velocity_error_y_km_s", "velocity_error_z_km_s",
            "planet_centre_position_error_km", "planet_centre_velocity_error_km_s",
        ])
        for idx, step in enumerate(steps):
            day = step * OUTER_DT * sim_days_per_unit
            for name in sorted(planet_center_position_errors):
                writer.writerow([
                    f"{day:.9f}", name,
                    f"{position_errors[name][idx]:.12g}",
                    f"{velocity_errors[name][idx]:.12g}",
                    *[f"{x:.12g}" for x in planetary_system_error_vectors[name][idx][0]],
                    *[f"{x:.12g}" for x in planetary_system_error_vectors[name][idx][1]],
                    f"{planet_center_position_errors[name][idx]:.12g}" if planet_center_position_errors[name] else "",
                    f"{planet_center_velocity_errors[name][idx]:.12g}" if planet_center_velocity_errors[name] else "",
                ])

    report = {
        "title": "Five-year Solar System N-body integration vs JPL Horizons / NAIF SAT415",
        "start_epoch_utc": payload["epochUTC"],
        "requested_end_epoch_utc": END.isoformat(),
        "final_sim_epoch_utc": times[-1].isoformat(),
        "actual_simulated_days": steps[-1]*OUTER_DT*sim_days_per_unit,
        "center": payload["center"],
        "reference_frame": payload["referenceFrame"],
        "reference_sources": {
            "planets_and_non_SAT415_satellites": "NASA/JPL Horizons geometric vectors, barycentric @0, J2000 ecliptic, NONE correction",
            "Janus_Epimetheus_Atlas_Prometheus_Pandora_Pan": "NAIF SAT415 relative to Saturn, combined with Horizons Saturn barycentric state",
        },
        "model": {
            "body_count": len(payload["bodies"]),
            "moon_count": sum(1 for b in payload["bodies"] if b["kind"] == "moon"),
            "estimated_moon_masses": {b["name"]: b.get("massEstimateNote", "") for b in payload["bodies"] if b["kind"] == "moon" and b.get("massEstimated")},
            "moon_gravity_enabled": moon_gravity_enabled,
            "moon_mass_mode": (
                "massive moon GMs folded into host planet-system barycentre masses; moon bodies are massless tracers"
                if planetary_system_barycentres else
                "ephemeris physical masses, including explicitly flagged estimates" if moon_gravity_enabled else
                "all moon masses set to zero; moons retained as test particles"
            ),
            "planetary_system_barycentres": planetary_system_barycentres,
            "full_mass_system_barycentre_comparison": compare_satellite_system_barycentres,
            "system_barycentre_alignment_enabled": alignment_info is not None,
            "satellite_system_groups": system_groups,
            "planetary_reference_mode": (
                "direct JPL DE441 planetary-system barycentres with aligned satellite references"
                if alignment_info is not None else
                "planet-plus-known-massive-moons barycentres" if compare_system_barycentres
                else "individual planet centres"
            ),
            "planetary_zonal_harmonics_enabled": args.planetary_zonal_harmonics,
            "planetary_zonal_pole_vectors_eclipj2000": planet_pole_vectors,
            "planetary_zonal_pole_source": (
                "NAIF pck00011.tpc evaluated by SPICE at the simulation initial epoch"
                if args.planetary_zonal_harmonics else None
            ),
            "planetary_zonal_harmonics_model": (
                "static axisymmetric zonal fields: Earth/Mars J2, Jupiter J2-J12, "
                "Saturn J2-J12, Uranus J2/J4/J6, Neptune J2/J4; fixed 2026 J2000-ecliptic poles"
                if args.planetary_zonal_harmonics else "disabled (point-mass planetary fields)"
            ),
            "planetary_zonal_harmonics_limitations": (
                "no tesseral harmonics, tidal dissipation, time-varying tides, or spin-state evolution"
                if args.planetary_zonal_harmonics else None
            ),
            "gravitational_softening": 0.0,
            "integrator": "KDK/leapfrog, exact simulator update order",
            "outer_dt_sim_units": OUTER_DT,
            "substeps_per_outer_step": args.substeps,
            "substep_dt_sim_units": OUTER_DT/args.substeps,
            "outer_steps": total_steps,
            "force_evaluations": total_steps*args.substeps*2,
            "sample_count": len(times),
            "sample_interval_days_approx": SAMPLE_STRIDE*outer_step_days,
            "collision_model": (
                "physical-radius overlap check at the simulator's collision-check points; "
                "in massless-moon tracer mode only moon-moon overlaps are ignored, while "
                "all Sun/planet-involving overlaps still abort"
                if not moon_gravity_enabled else
                "physical-radius overlap check at the simulator's collision-check points; run aborts if an overlap occurs"
            ),
            "relativistic_model": {
                "newtonian": "disabled for matched Newtonian control",
                "pairwise": "conservative pairwise 1PN Sun-planet correction in harmonic coordinates; all other interactions remain Newtonian",
                "eih": "full N-body Einstein-Infeld-Hoffmann 1PN point-mass equations in harmonic barycentric coordinates; acceleration-dependent terms evaluated with Newtonian accelerations",
            }[relativistic_model],
            "relativistic_model_id": relativistic_model,
            "relativistic_correction_enabled": relativistic_enabled,
            "speed_of_light_sim_units": 299792458.0 * SECONDS_PER_SIM_UNIT / (AU_KM * 1000.0 / SIM_UNITS_PER_AU),
        },
        "initial_energy": energy0,
        "energy_error_max_abs_sampled": max(abs(x["relative_energy_error"]) for x in energy_samples),
        "energy_error_final": energy_samples[-1]["relative_energy_error"],
        "angular_momentum_relative_change_max_sampled": max(x["relative_angular_momentum_change"] for x in energy_samples),
        "angular_momentum_relative_change_final": energy_samples[-1]["relative_angular_momentum_change"],
        "position_error_initial_max_km": initial_error_max,
        "position_error_all_bodies_all_checkpoints": {
            "median_km": median(all_pos),
            "p95_km": percentile(all_pos, 0.95),
            "max_km": max(all_pos),
        },
        "velocity_error_all_bodies_all_checkpoints": {
            "median_km_s": median(all_vel),
            "p95_km_s": percentile(all_vel, 0.95),
            "max_km_s": max(all_vel),
        },
        "planets": group_summary("planet"),
        "planet_centres": planet_centres,
        "planet_centres_reference_applicable": not planetary_system_barycentres,
        "planetary_system_error_vectors": {
            name: [
                {"position_error_km_xyz": pos, "velocity_error_km_s_xyz": vel}
                for pos, vel in samples
            ]
            for name, samples in planetary_system_error_vectors.items()
        },
        "direct_system_barycentre_reference_ids": SYSTEM_BARYCENTRE_IDS,
        "direct_system_barycentre_error_vectors": {
            name: [
                {"position_error_km_xyz": pos, "velocity_error_km_s_xyz": vel}
                for pos, vel in samples
            ]
            for name, samples in direct_system_barycentre_error_vectors.items()
        },
        "constructed_reference_barycentre_offsets": constructed_reference_barycentre_offsets,
        "system_barycentre_alignment": alignment_info,
        "system_barycentre_alignment_file": "system_barycentre_alignment.json" if alignment_info is not None else None,
        "aligned_reference_vectors_file": "aligned_reference_vectors.json" if alignment_info is not None else None,
        "direct_system_barycentre_position_error_final_km": {
            name: values[-1] for name, values in direct_system_barycentre_position_errors.items()
        },
        "direct_system_barycentre_velocity_error_final_km_s": {
            name: values[-1] for name, values in direct_system_barycentre_velocity_errors.items()
        },
        "planet_error_history_csv": history_csv.name,
        "direct_system_barycentre_error_history_csv": direct_barycentre_csv.name,
        "moons": group_summary("moon"),
        "sun": per_body["Sun"],
        "per_body": per_body,
        "checkpoints": energy_samples,
    }
    report_path = OUTPUT / "five_year_report.json"
    report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    summary = [
        "# Five-year Solar System validation",
        "",
        f"- Span: {payload['epochUTC']} to {times[-1].isoformat()} ({report['actual_simulated_days']:.6f} days)",
        f"- Bodies: 64 total, 55 moons; "
        + ("massive moon GMs folded into planet-system barycentres; moons are massless tracers"
           if planetary_system_barycentres else
           "full moon gravity; measured system barycentres" if compare_satellite_system_barycentres else
           "moon gravity enabled" if moon_gravity_enabled else
           "moon gravity disabled (massless test particles)")
        + "; gravitational softening = 0",
        f"- Relativistic correction: { {'newtonian': 'disabled (Newtonian control)', 'pairwise': 'pairwise 1PN Sun-planet', 'eih': 'full N-body EIH 1PN'}[relativistic_model] }",
        f"- Planetary zonal harmonics: {'enabled (static J2-J12 fields where tabulated)' if args.planetary_zonal_harmonics else 'disabled (point-mass fields)'}",
        f"- Integration: KDK/leapfrog, {args.substeps} substeps (substep dt {OUTER_DT/args.substeps:.6g} simulator units); {total_steps:,} outer steps; {total_steps*args.substeps*2:,} force evaluations",
        f"- Initial reference alignment: max position difference {initial_error_max:.6g} km",
        f"- Position error (all bodies/checkpoints): median {median(all_pos):.6g} km; p95 {percentile(all_pos,0.95):.6g} km; max {max(all_pos):.6g} km",
        f"- Final planet position error: max {group_summary('planet')['max_final_position_error_km']:.6g} km",
        f"- Final moon position error: max {group_summary('moon')['max_final_position_error_km']:.6g} km",
        f"- Max sampled relative energy deviation: {report['energy_error_max_abs_sampled']:.6g}",
        f"- Max sampled relative angular-momentum change: {report['angular_momentum_relative_change_max_sampled']:.6g}",
        "",
        "## Largest final position errors",
        "",
        "| Body | Class | Final position error (km) | Max error (km) | Final velocity error (km/s) |",
        "|---|---|---:|---:|---:|",
    ]
    if alignment_info is not None:
        summary += [
            "- DE441 initial alignment maximum position residual: "
            + str(alignment_info["max_initial_position_residual_km"]) + " km",
            "- DE441 initial alignment maximum velocity residual: "
            + str(alignment_info["max_initial_velocity_residual_km_s"]) + " km/s",
            "- Each planet and included massive moons received one rigid translation and velocity boost; internal relative states were preserved.",
        ]
    for name, info in sorted(per_body.items(), key=lambda item: item[1]["position_error_km_final"], reverse=True)[:20]:
        summary.append(
            f"| {name} | {info['kind']} | {info['position_error_km_final']:.6g} | "
            f"{info['position_error_km_max']:.6g} | {info['velocity_error_km_s_final']:.6g} |"
        )
    planet_rows = [
        (name, info) for name, info in per_body.items()
        if info["kind"] == "planet"
    ]
    planet_rows.sort(key=lambda item: item[1]["position_error_km_final"], reverse=True)
    summary += [
        "",
        "## Planet-by-planet accuracy (planet-system barycentres where satellite systems exist)" if compare_system_barycentres
        else "## Planet-by-planet accuracy",
        "",
        "| Planet | Initial position error (km) | Final position error (km) | Maximum position error (km) | Day of maximum | Initial velocity error (km/s) | Final velocity error (km/s) |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for name, info in planet_rows:
        summary.append(
            f"| {name} | {info['position_error_km_initial']:.9g} | "
            f"{info['position_error_km_final']:.6g} | {info['position_error_km_max']:.6g} | "
            f"{info['position_error_day_max']:.3f} | "
            f"{info['velocity_error_km_s_initial']:.9g} | "
            f"{info['velocity_error_km_s_final']:.6g} |"
        )
    summary += [
        "",
        ("## Individual planet-centre accuracy (not planet-system barycentres)"
         if not planetary_system_barycentres else
         "## Individual planet-centre accuracy omitted (host coordinates are planetary-system barycentres)"),
        "",
        "| Planet | Initial position error (km) | Final position error (km) | Maximum position error (km) | Day of maximum | Initial velocity error (km/s) | Final velocity error (km/s) |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for name, info in sorted(
        planet_centres.items(),
        key=lambda item: item[1]["position_error_km_final"],
        reverse=True,
    ):
        summary.append(
            f"| {name} | {info['position_error_km_initial']:.9g} | "
            f"{info['position_error_km_final']:.6g} | "
            f"{info['position_error_km_max']:.6g} | "
            f"{info['position_error_day_max']:.3f} | "
            f"{info['velocity_error_km_s_initial']:.9g} | "
            f"{info['velocity_error_km_s_final']:.6g} |"
        )
    if alignment_info is not None:
        summary += [
            "",
            "## Applied rigid alignment at the initial epoch",
            "",
            "| Planet | Included bodies | Position shift (km) | Velocity shift (km/s) | Residual after alignment (km) |",
            "|---|---:|---:|---:|---:|",
        ]
        for host in sorted(alignment_info["systems"]):
            item = alignment_info["systems"][host]
            summary.append(
                "| " + host + " | " + str(len(item["members"])) + " | "
                + str(item["applied_position_shift_km"]) + " | "
                + str(item["applied_velocity_shift_km_s"]) + " | "
                + str(item["post_alignment_position_residual_km"]) + " |"
            )
    if direct_system_barycentre_references:
        summary += [
            "",
            "## Direct JPL DE441 planetary-system barycentre comparison",
            "",
            "| Planet | Simulated system-barycentre error (km) | Initial constructed-reference offset (km) | Final constructed-reference offset (km) |",
            "|---|---:|---:|---:|",
        ]
        for host in sorted(direct_system_barycentre_references):
            offsets = constructed_reference_barycentre_offsets[host]
            summary.append(
                f"| {host} | {direct_system_barycentre_position_errors[host][-1]:.9g} | "
                f"{norm(offsets[0]):.9g} | {norm(offsets[-1]):.9g} |"
            )
        summary += [
            "",
            "## Uranus direct JPL system-barycentre checkpoint history",
            "",
            "| Day | Position error (km) | Velocity error (km/s) | Error X (km) | Error Y (km) | Error Z (km) |",
            "|---:|---:|---:|---:|---:|---:|",
        ]
        for idx, step in enumerate(steps):
            pos_vec, vel_vec = direct_system_barycentre_error_vectors["Uranus"][idx]
            summary.append(
                f"| {step*OUTER_DT*sim_days_per_unit:.3f} | "
                f"{direct_system_barycentre_position_errors['Uranus'][idx]:.9g} | "
                f"{direct_system_barycentre_velocity_errors['Uranus'][idx]:.9g} | "
                + " | ".join(f"{x:.9g}" for x in pos_vec) + " |"
            )

    summary += ["", "## Uranus checkpoint error history", ""]
    if planetary_system_barycentres:
        summary += [
            "| Day | System-barycentre position error (km) | Velocity error (km/s) | Error X (km) | Error Y (km) | Error Z (km) |",
            "|---:|---:|---:|---:|---:|---:|",
        ]
        for idx, step in enumerate(steps):
            pos_vec, vel_vec = planetary_system_error_vectors["Uranus"][idx]
            summary.append(
                f"| {step*OUTER_DT*sim_days_per_unit:.3f} | "
                f"{position_errors['Uranus'][idx]:.9g} | "
                f"{velocity_errors['Uranus'][idx]:.9g} | "
                + " | ".join(f"{x:.9g}" for x in pos_vec) + " |"
            )
    else:
        summary += [
            "| Day | Comparison-state position error (km) | Uranus centre position error (km) | Comparison-state velocity error (km/s) | Uranus centre velocity error (km/s) |",
            "|---:|---:|---:|---:|---:|",
        ]
        for idx, step in enumerate(steps):
            summary.append(
                f"| {step*OUTER_DT*sim_days_per_unit:.3f} | "
                f"{position_errors['Uranus'][idx]:.9g} | "
                f"{planet_center_position_errors['Uranus'][idx]:.9g} | "
                f"{velocity_errors['Uranus'][idx]:.9g} | "
                f"{planet_center_velocity_errors['Uranus'][idx]:.9g} |"
            )
    summary += [
        "",
        "## Energy checkpoints",
        "",
        "| Day | Relative energy error | Relative angular-momentum change |",
        "|---:|---:|---:|",
    ]
    for item in energy_samples:
        summary.append(f"| {item['day']:.3f} | {item['relative_energy_error']:.6g} | {item['relative_angular_momentum_change']:.6g} |")
    text = "\n".join(summary) + "\n"
    summary_path = OUTPUT / "summary.md"
    summary_path.write_text(text, encoding="utf-8")
    print(text, flush=True)
    github_summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if github_summary:
        with open(github_summary, "a", encoding="utf-8") as f:
            f.write(text)
    print(f"REPORT_JSON={report_path}", flush=True)


if __name__ == "__main__":
    main()
