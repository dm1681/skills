"""Client for blender_server.py: start it, talk to it, stop it."""
import glob
import json
import os
import shutil
import socket
import subprocess
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent


def find_blender(explicit=None):
    cands = [explicit, os.environ.get("BLENDER")]
    cands += sorted(glob.glob(os.path.expanduser("~/scoop/apps/blender/[0-9]*/blender.exe")))[::-1]
    cands += sorted(glob.glob(r"C:/Program Files/Blender Foundation/Blender */blender.exe"))[::-1]
    cands += ["/Applications/Blender.app/Contents/MacOS/Blender", shutil.which("blender")]
    for c in cands:
        if c and Path(c).is_file():
            return c
    raise SystemExit("Blender not found: pass --blender or set BLENDER")


class Server:
    """A resident blender_server.py. Use as a context manager, or call close()."""

    def __init__(self, blender=None, log=None, timeout=120):
        self.tmp = Path(tempfile.mkdtemp(prefix="cm_bs_"))
        port_file = self.tmp / "port.txt"
        self.log = open(log or self.tmp / "server.log", "w")
        self.proc = subprocess.Popen(
            [find_blender(blender), "-b", "--factory-startup", "-P", str(HERE / "blender_server.py"),
             "--", "--port-file", str(port_file)], stdout=self.log, stderr=subprocess.STDOUT)
        t0 = time.time()
        while not port_file.exists() or not port_file.read_text().strip():
            if self.proc.poll() is not None:
                raise RuntimeError(f"blender_server exited early; see {self.log.name}")
            if time.time() - t0 > timeout:
                raise RuntimeError("blender_server did not start")
            time.sleep(0.1)
        self.sock = socket.create_connection(("127.0.0.1", int(port_file.read_text())))
        self.f = self.sock.makefile("rwb")

    def call(self, **msg):
        self.f.write((json.dumps(msg) + "\n").encode())
        self.f.flush()
        line = self.f.readline()
        if not line:
            raise RuntimeError(f"blender_server closed the connection; see {self.log.name}")
        out = json.loads(line)
        if "error" in out:
            raise RuntimeError(f"blender_server {msg.get('cmd')}: {out['error']}")
        return out

    def close(self):
        try:
            self.call(cmd="quit")
        except Exception:
            pass
        try:
            self.proc.wait(timeout=20)
        except subprocess.TimeoutExpired:
            self.proc.kill()
        self.log.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


class MeshSession:
    """A loaded GLB in a Server, addressed by GLB rows and rig-frame arrays.

    Blender's glTF importer drops vertices no face references, so its vertex i is
    the i-th referenced GLB row; this class keeps that map and verifies it on load
    (a mismatch would make every edit land on the wrong vertices)."""

    def __init__(self, server, glb_path, front_axis="-Y", samples=64, workdir=None):
        import numpy as np
        import meshkit as mk
        self.np, self.s = np, server
        self.dir = Path(workdir or tempfile.mkdtemp(prefix="cm_ms_"))
        self.dir.mkdir(parents=True, exist_ok=True)
        self.g = mk.GLB(str(glb_path))
        self.frame = mk.Frame(self.g.P, front_axis)
        self.V = self.frame.to_rig(self.g.P)
        n = self.frame.vec_to_rig(self.g.N)
        self.N = n / np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-20)
        self.ref = np.unique(self.g.F)
        self.info = server.call(cmd="load", path=str(glb_path), front_axis=front_axis, samples=samples)
        server.call(cmd="dump", path=str(self.dir / "co.npy"))
        co = np.load(self.dir / "co.npy")
        if co.shape != (len(self.ref), 3) or np.abs(co - self.V[self.ref]).max() > 1e-5:
            raise RuntimeError("Blender's vertex order does not match the GLB's referenced rows")
        self.set(self.V, self.N)

    def set(self, V_rig, N_rig):
        np = self.np
        np.save(self.dir / "p.npy", V_rig[self.ref])
        np.save(self.dir / "n.npy", N_rig[self.ref])
        return self.s.call(cmd="set", positions=str(self.dir / "p.npy"), normals=str(self.dir / "n.npy"))

    def reset(self):
        return self.set(self.V, self.N)

    def render(self, shots):
        return self.s.call(cmd="render", shots=shots)

    def project_points(self, rows, camera, res=None):
        """(N, 2) pixel coordinates of GLB rows (rows Blender dropped come back NaN)."""
        np = self.np
        rows = np.asarray(rows)
        ok = np.isin(rows, self.ref)
        np.save(self.dir / "pprow.npy", np.searchsorted(self.ref, rows[ok]))
        self.s.call(cmd="project_points", rows=str(self.dir / "pprow.npy"), camera=camera,
                    res=res or camera.get("res"), out=str(self.dir / "pp.npy"))
        out = np.full((len(rows), 2), np.nan)
        out[ok] = np.load(self.dir / "pp.npy")
        return out

    def project(self, rows, camera, res=None):
        np = self.np
        rows = np.asarray(rows)
        rows = rows[np.isin(rows, self.ref)]
        np.save(self.dir / "prow.npy", np.searchsorted(self.ref, rows))
        return self.s.call(cmd="project", rows=str(self.dir / "prow.npy"), camera=camera,
                           res=res or camera.get("res"))["box"]

    def visible(self, rows, camera, box, res=None):
        np = self.np
        rows = np.asarray(rows)
        rows = rows[np.isin(rows, self.ref)]
        np.save(self.dir / "rows.npy", np.searchsorted(self.ref, rows))
        r = self.s.call(cmd="visible", rows=str(self.dir / "rows.npy"), camera=camera, box=box,
                        res=res or camera.get("res"))
        r["visible_rows"] = [int(self.ref[i]) for i in r["visible_rows"]]
        return r
