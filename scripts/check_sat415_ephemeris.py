#!/usr/bin/env python3
"""Compare MULTI-SAT 2026 Janus/Epimetheus vectors with the NAIF SAT415 SPK."""
from pathlib import Path
from urllib.request import Request, urlopen
import json
import math
import tempfile

SPK_URL = "https://naif.jpl.nasa.gov/pub/naif/generic_kernels/spk/satellites/sat415.bsp"
LSK_URL = "https://naif.jpl.nasa.gov/pub/naif/generic_kernels/lsk/naif0012.tls"
MULTISAT = {
 "Janus": ([84368.87264,107549.99770,-64838.52541],
           [-1135844.21348,719493.42704,-269850.34509]),
 "Epimetheus": ([-103418.00396,101867.87388,-44331.61210],
                [-985238.31511,-797280.64128,512052.49501]),
}

def download(url, path):
    with urlopen(Request(url,headers={"User-Agent":"Gravity-Simulator-3D ephemeris research"}),timeout=120) as r:
        data=r.read()
        print("DOWNLOADED",url,"HTTP",r.status,"BYTES",len(data))
    path.write_bytes(data)

def norm(v):
    return math.sqrt(sum(x*x for x in v))

def main():
    import spiceypy as spice
    with tempfile.TemporaryDirectory() as td:
        root=Path(td)
        spk=root/"sat415.bsp"; lsk=root/"naif0012.tls"
        download(LSK_URL,lsk)
        download(SPK_URL,spk)
        spice.furnsh(str(lsk))
        spice.furnsh(str(spk))
        et=spice.utc2et("2026 DEC 24 14:24:55 UTC")
        print("ET",et)
        for name,target in (("Janus","610"),("Epimetheus","611")):
            state,lt=spice.spkezr(target,et,"ECLIPJ2000","NONE","699")
            pos=list(state[:3]); vel=list(state[3:])
            mpos,mvel_day=MULTISAT[name]
            mvel=[x/86400.0 for x in mvel_day]
            dp=[pos[i]-mpos[i] for i in range(3)]
            dv=[vel[i]-mvel[i] for i in range(3)]
            print(json.dumps({
              "name":name,
              "SPICE_position_km":pos,
              "SPICE_velocity_km_s":vel,
              "MULTISAT_position_km":mpos,
              "MULTISAT_velocity_km_s":mvel,
              "position_difference_km":dp,
              "position_difference_magnitude_km":norm(dp),
              "velocity_difference_km_s":dv,
              "velocity_difference_magnitude_km_s":norm(dv),
              "SPICE_radius_km":norm(pos),
              "MULTISAT_radius_km":norm(mpos),
            }))
        spice.kclear()

if __name__=="__main__":
    main()
