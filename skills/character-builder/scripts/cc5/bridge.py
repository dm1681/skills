"""cc5run bridge. Runs inside Character Creator 5, started as `CharacterCreator.exe -RunPython bridge.py`.

Do not run this file yourself: `cc5run.py start` copies it into the work folder,
writes bridge_config.json beside the copy and launches CC5 with it.

Every *.py file that appears in the inbox runs once, oldest name first, inside CC5's
Python. For a script NAME.py the bridge writes:
  done/NAME.py           the script (moved before it runs, so a crash never re-runs it)
  done/NAME.log          its log lines, ending with "__STATUS__ OK|ERROR <seconds>s"
  done/NAME.result.json  the script's RESULT dict
Scripts see `log(*args)`, `defer(fn, tag)` (run fn on a later event-loop turn; the
status line waits for it), `RESULT` (dict), `WORK` (work folder), `LOGDIR`, `SCRIPT`
(the script's name) and every helper in cc5lib.py.
heartbeat.json is rewritten every few seconds while CC5's event loop turns. A script
blocks the loop while it runs, so the heartbeat says which script is running and since
when; cc5run.py uses that to tell a long call from a dead CC5.
sys.stdout is never swapped: an earlier bridge that did crashed after scripted exports.
At start the bridge gives RLPy's pair proxies (FloatPair, RRangePair, ...) a real iterator:
as shipped, list(pair) never ends and eats memory until CC5 dies.
"""
import builtins
import json
import os
import shutil
import sys
import time
import traceback

from PySide2.QtCore import QTimer

_CONFIG_FALLBACK = r"__CC5RUN_CONFIG__"  # cc5run.py writes the config path here in the copy it launches


def _config_path():
    try:
        p = os.path.join(os.path.dirname(os.path.abspath(__file__)), "bridge_config.json")
        if os.path.exists(p):
            return p
    except NameError:
        pass
    return _CONFIG_FALLBACK


with open(_config_path(), encoding="utf-8") as _f:
    CFG = json.load(_f)
INBOX, DONE, LOGDIR, HEARTBEAT = CFG["inbox"], CFG["done"], CFG["log"], CFG["heartbeat"]
LIB = CFG.get("lib", "")
HB_EVERY = float(CFG.get("heartbeat_every_s", 5.0))
TICK_MS = int(CFG.get("tick_ms", 1000))


def _write_json(path, data):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=1, default=str)
    os.replace(tmp, path)


class Bridge:
    def __init__(self):
        self.busy = False
        self.pending = 0
        self.current = None
        self.since = None
        self.ticks = 0
        self.last_hb = 0.0

    def heartbeat(self, force=False):
        now = time.time()
        if not force and now - self.last_hb < HB_EVERY:
            return
        self.last_hb = now
        try:
            _write_json(HEARTBEAT, {"t": now, "pid": os.getpid(), "ticks": self.ticks,
                                    "state": "running" if (self.busy or self.pending) else "idle",
                                    "script": self.current, "since": self.since})
        except Exception:
            pass

    def tick(self):
        self.ticks += 1
        self.heartbeat()
        if self.busy or self.pending:
            return
        try:
            names = sorted(n for n in os.listdir(INBOX) if n.endswith(".py"))
        except Exception:
            return
        if names:
            self.run(names[0])

    def run(self, name):
        src = os.path.join(INBOX, name)
        stem = name[:-3]
        log_path = os.path.join(DONE, stem + ".log")
        result_path = os.path.join(DONE, stem + ".result.json")
        ctx = {"status": "OK", "t0": time.time(), "pending": 0, "body_done": False, "finished": False}
        self.busy, self.current, self.since = True, name, ctx["t0"]
        self.heartbeat(force=True)

        def log(*args):
            with open(log_path, "a", encoding="utf-8") as f:
                f.write(" ".join(str(a) for a in args) + "\n")

        g = {"__name__": "__cc5run__", "log": log, "RESULT": {}, "WORK": CFG["work"], "LOGDIR": LOGDIR,
             "SCRIPT": stem}

        def finish():
            if ctx["finished"]:
                return
            ctx["finished"] = True
            try:
                _write_json(result_path, g.get("RESULT", {}))
            except Exception:
                log(traceback.format_exc())
            log("__STATUS__ %s %.1fs" % (ctx["status"], time.time() - ctx["t0"]))
            self.current, self.since = None, None
            self.heartbeat(force=True)

        def defer(fn, tag="deferred", delay_ms=0):
            ctx["pending"] += 1
            self.pending += 1

            def wrapped():
                t1 = time.time()
                try:
                    fn()
                    log("__DEFERRED_OK__ %s %.1fs" % (tag, time.time() - t1))
                except BaseException:
                    log(traceback.format_exc())
                    log("__DEFERRED_ERROR__ " + tag)
                    ctx["status"] = "ERROR"
                finally:
                    ctx["pending"] -= 1
                    self.pending -= 1
                    if ctx["pending"] == 0 and ctx["body_done"]:
                        finish()

            QTimer.singleShot(int(delay_ms), wrapped)

        g["defer"] = defer
        try:
            with open(src, encoding="utf-8") as f:
                code = f.read()
            shutil.move(src, os.path.join(DONE, name))
            if LIB and os.path.exists(LIB):
                with open(LIB, encoding="utf-8") as f:
                    exec(compile(f.read(), LIB, "exec"), g)
            exec(compile(code, name, "exec"), g)
        except BaseException:
            log(traceback.format_exc())
            ctx["status"] = "ERROR"
        ctx["body_done"] = True
        self.busy = False
        if ctx["pending"] == 0:
            finish()
        else:
            log("__SCRIPT_DONE__ waiting for %d deferred call(s)" % ctx["pending"])


def _safe_pairs():
    """RLPy's std::pair proxies (FloatPair, RRangePair, ...) answer __getitem__ for every index
    (index % 2) and never raise IndexError, so list()/tuple()/unpacking them never ends and memory
    grows ~30 GB/min until CC5 dies. That was the "shaping calls hang after an export" seen in
    earlier sessions (list(GetShapingMorphMinMax(...))). Give them a proper two-item iterator."""
    patched = []
    try:
        import RLPy
        for name in dir(RLPy):
            cls = getattr(RLPy, name)
            if (isinstance(cls, type) and name.endswith("Pair") and isinstance(getattr(cls, "first", None), property)
                    and isinstance(getattr(cls, "second", None), property)):
                cls.__iter__ = lambda self: iter((self.first, self.second))
                patched.append(name)
    except Exception:
        pass
    return patched


def _start():
    old = getattr(builtins, "_cc5run_bridge", None)
    if old:
        try:
            old["timer"].stop()
        except Exception:
            pass
    for d in (INBOX, DONE, LOGDIR):
        os.makedirs(d, exist_ok=True)
    bridge = Bridge()
    timer = QTimer()
    timer.timeout.connect(bridge.tick)
    timer.start(TICK_MS)
    builtins._cc5run_bridge = {"timer": timer, "bridge": bridge}
    info = {"t": time.time(), "pid": os.getpid(), "python": sys.version, "config": _config_path(),
            "pairs_made_iterable": _safe_pairs()}
    try:
        import RLPy
        info["product"] = [RLPy.RApplication.GetProductName(), list(RLPy.RApplication.GetProductVersion())]
    except Exception as e:
        info["product"] = "unavailable: %s" % e
    try:
        _write_json(os.path.join(LOGDIR, "bridge_start.json"), info)
    except Exception:
        pass
    bridge.heartbeat(force=True)


_start()
