#!/usr/bin/env python3
"""Validate the common-epoch Horizons states for Janus and Epimetheus against NAIF SAT415."""
from __future__ import annotations

import json
import math
import re
import sys
import tempfile
from pathlib import Path
from urllib.request import Request, urlopen

SPK_URL = "https://naif.jpl.nasa.gov/pub/naif/generic_kernels/spk/satellites/sat415.bsp"
LSK_URL = "https://naif.jpl.nasa.gov/pub/naif/generic_kernels/lsk/naif0012.tls"
TARGETS = {"Janus": "610", "Epimetheus": "611", "Atlas": "615", "Prometheus": "616", "Pandora": "617", "Pan": "618"}

AU_KM = 149597870.7
SIM_UNITS_PER_AU = 5000.0
GM_SUN_KM3_S2 = 132712440041.279419
SECONDS_PER_SIM_UNIT = math.sqrt(
    ((AU_KM * 1000.0) / SIM_UNITS_PER_AU) ** 3
    / ((GM_SUN_KM3_S2 * 1.0e9) / 8000000.0)
)
KM_PER_SIM_UNIT = AU_KM / SIM_UNITS_PER_AU
KM_S_PER_SIM_VELOCITY_UNIT = KM_PER_SIM_UNIT / SECONDS_PER_SIM_UNIT

# Values recorded in the NAIF SAT415 kernel metadata (sat415.cmt).
EXPECTED_GM = {
    "Janus": 0.1266171470048143,
    "Epimetheus": 0.03513573795476823,
    "Atlas": 0.0003706118176942448,
    "Prometheus": 0.01070895671085887,
    "Pandora": 0.009257606767398299,
    "Pan": 0.00028,
}
EXPECTED_PARENTS = {
    "Metis": "Jupiter", "Adrastea": "Jupiter", "Elara": "Jupiter",
    "Atlas": "Saturn", "Prometheus": "Saturn", "Pandora": "Saturn", "Pan": "Saturn", "Helene": "Saturn",
    "Cordelia": "Uranus", "Ophelia": "Uranus", "Bianca": "Uranus", "Cressida": "Uranus",
    "Desdemona": "Uranus", "Juliet": "Uranus", "Portia": "Uranus", "Rosalind": "Uranus",
    "Belinda": "Uranus", "Puck": "Uranus", "Caliban": "Uranus", "Sycorax": "Uranus",
    "Naiad": "Neptune", "Thalassa": "Neptune", "Despina": "Neptune", "Galatea": "Neptune", "Hippocamp": "Neptune",
}
POSITION_TOLERANCE_KM = 1.0
VELOCITY_TOLERANCE_KM_S = 1.0e-3


def download(url: str, path: Path) -> None:
    req = Request(url, headers={"User-Agent": "Gravity-Simulator-3D SAT415 validation"})
    with urlopen(req, timeout=180) as response:
        data = response.read()
        if response.status != 200:
            raise RuntimeError(f"Download failed: {url} HTTP {response.status}")
    path.write_bytes(data)
    print(f"Downloaded {url} ({len(data):,} bytes)")


def load_payload(path: Path) -> dict:
    source = path.read_text(encoding="utf-8")
    match = re.search(
        r"window\.SOLAR_SYSTEM_EPHEMERIS\s*=\s*(\{.*\});",
        source,
        flags=re.DOTALL,
    )
    if not match:
        raise RuntimeError(f"Could not parse generated ephemeris from {path}")
    return json.loads(match.group(1))


def norm(values: list[float]) -> float:
    return math.sqrt(sum(value * value for value in values))


def main() -> None:
    import spiceypy as spice

    data_path = Path(sys.argv[1] if len(sys.argv) > 1 else "solar-system-ephemeris.js")
    payload = load_payload(data_path)
    bodies = {body["name"]: body for body in payload["bodies"]}

    if len(bodies) != 64:
        raise RuntimeError(f"Expected 64 Solar System bodies after additions; found {len(bodies)}")
    if "Saturn" not in bodies:
        raise RuntimeError("Generated ephemeris has no Saturn state")
    for name in TARGETS:
        if name not in bodies:
            raise RuntimeError(f"Generated ephemeris is missing {name}")

    epoch_utc = payload["epochUTC"]
    epoch_spice = epoch_utc.replace("T", " ").replace("Z", " UTC")

    with tempfile.TemporaryDirectory() as temp_dir:
        root = Path(temp_dir)
        spk = root / "sat415.bsp"
        lsk = root / "naif0012.tls"
        download(LSK_URL, lsk)
        download(SPK_URL, spk)

        spice.furnsh(str(lsk))
        spice.furnsh(str(spk))
        try:
            et = spice.utc2et(epoch_spice)
            saturn = bodies["Saturn"]

            for name, target in TARGETS.items():
                coverage = spice.cell_double(2000)
                spice.spkcov(str(spk), int(target), coverage)
                covered = any(
                    spice.wnfetd(coverage, i)[0] <= et <= spice.wnfetd(coverage, i)[1]
                    for i in range(spice.wncard(coverage))
                )
                if not covered:
                    raise RuntimeError(f"SAT415 does not cover {name} at {epoch_utc}")

                state, _ = spice.spkezr(target, et, "ECLIPJ2000", "NONE", "699")
                spice_position = [float(v) for v in state[:3]]
                spice_velocity = [float(v) for v in state[3:]]

                body = bodies[name]
                model_position = [
                    (body[axis] - saturn[axis]) * KM_PER_SIM_UNIT
                    for axis in ("x", "y", "z")
                ]
                model_velocity = [
                    (body[axis] - saturn[axis]) * KM_S_PER_SIM_VELOCITY_UNIT
                    for axis in ("vx", "vy", "vz")
                ]

                position_error = norm([
                    model_position[i] - spice_position[i] for i in range(3)
                ])
                velocity_error = norm([
                    model_velocity[i] - spice_velocity[i] for i in range(3)
                ])
                gm = body["massUnits"] * GM_SUN_KM3_S2 / 8000000.0

                print(json.dumps({
                    "name": name,
                    "epochUTC": epoch_utc,
                    "SPICE_position_km": spice_position,
                    "Horizons_relative_position_km": model_position,
                    "position_difference_km": position_error,
                    "SPICE_velocity_km_s": spice_velocity,
                    "Horizons_relative_velocity_km_s": model_velocity,
                    "velocity_difference_km_s": velocity_error,
                    "GM_km3_s2": gm,
                    "SAT415_GM_km3_s2": EXPECTED_GM[name],
                }))

                if position_error > POSITION_TOLERANCE_KM:
                    raise RuntimeError(
                        f"{name} Horizons/SPICE position mismatch {position_error:.6f} km "
                        f"(limit {POSITION_TOLERANCE_KM} km)"
                    )
                if velocity_error > VELOCITY_TOLERANCE_KM_S:
                    raise RuntimeError(
                        f"{name} Horizons/SPICE velocity mismatch {velocity_error:.9f} km/s "
                        f"(limit {VELOCITY_TOLERANCE_KM_S} km/s)"
                    )
                if abs(gm - EXPECTED_GM[name]) > 1e-10:
                    raise RuntimeError(f"{name} GM does not match the SAT415 kernel metadata")

            index_text = Path("index.html").read_text(encoding="utf-8")
            parent_match = re.search(r"var ORBIT_PARENT_BY_NAME=\\{([^}]*)\\};", index_text)
            if not parent_match:
                raise RuntimeError("Could not locate ORBIT_PARENT_BY_NAME in index.html")
            parent_map = dict(re.findall(r'([A-Za-z]+):"([A-Za-z]+)"', parent_match.group(1)))
            for name, parent in EXPECTED_PARENTS.items():
                if parent_map.get(name) != parent:
                    raise RuntimeError(f"{name} must have {parent} as its orbital-period parent")
            print("SAT415 coverage, Horizons state vectors, GMs, and Saturn period mappings verified.")
        finally:
            spice.kclear()


if __name__ == "__main__":
    main()
