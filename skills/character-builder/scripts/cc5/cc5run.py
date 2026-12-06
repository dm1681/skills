#!/usr/bin/env python3
"""Start, drive and stop Character Creator 5 unattended (Windows, standard library only).

  cc5run.py [--dir WORK] [--exe EXE] start | restart | stop | status | snap | dismiss
  cc5run.py [--dir WORK] send SCRIPT.py [--kind export|shaping|neutral] [--wait SEC]
  cc5run.py [--dir WORK] step NAME --args ARGS.json [--wait SEC]
  cc5run.py [--dir WORK] plan PLAN.json
  cc5run.py [--dir WORK] press BUTTON [--text TEXT]

WORK (--dir or CC5RUN_DIR) holds inbox/, done/, log/, heartbeat.json and session.json.
EXE comes from --exe, CC5_EXE, or the default install under %ProgramFiles%.
Every command prints one JSON object. Exit codes: 0 ok, 1 script error, 2 CC5 killed or
crashed, 3 no interactive desktop, 4 another CC5 is running, 5 CC5 did not start.

How it works
- CC5 needs the user's logged-in desktop. Agent shells usually run in session 0 with no
  desktop, so `start` launches CC5 through a one-shot interactive scheduled task
  (deleted again once CC5 is up) running `CharacterCreator.exe -RunPython WORK/bridge.py`.
  When this process itself runs on the active desktop, it launches CC5 directly.
- `start` refuses when no desktop session of the user is active, and when a CC5 is
  running that this work folder did not start (it is never touched).
- After a killed CC5, the next launch shows "Unsaved project data found"; `start`
  presses its Cancel through UI Automation when the bridge does not come up.
- `send` waits for the script's __STATUS__ line. A watchdog kills CC5 when its working
  set passes --mem-gb (default 24), when the bridge heartbeat stops while CC5 is idle,
  or when a script runs past --wait. The output says which.
- Kinds: `export` (OBJ/USD/FBX exports), `shaping` (sliders, morph creation) and
  `neutral`. By default `send` relaunches CC5 before a shaping script when the session has
  run an export (--relaunch-policy never turns that off). Earlier sessions saw shaping
  calls hang and leak memory after exports; in testing (CC5 5.13) the cause was list() on
  an RLPy pair proxy, which the bridge now makes safe, and shaping after OBJ, USD and FBX
  exports in one session worked. The relaunch costs about a minute and stays as insurance.
  After an export `send` watches CC5 for --grace seconds (scripted FBX exports have crashed
  CC5 a few seconds after returning; the file is complete) and restarts it on the next send.
  A script declares its kind on its first line, `# cc5run ... kind: export`, or with --kind.
"""
import argparse
import ctypes
import json
import os
import shutil
import subprocess
import sys
import time
import uuid
from ctypes import wintypes
from pathlib import Path

HERE = Path(__file__).resolve().parent
STEPS = HERE / "steps"
PROC_IMAGE = "CharacterCreator.exe"
KINDS = ("export", "shaping", "neutral")
RECOVERY_TEXT = "Unsaved project data found"


class Refuse(Exception):
    def __init__(self, code, message, **extra):
        super().__init__(message)
        self.code, self.message, self.extra = code, message, extra


# ------------------------------------------------------------------ Win32 helpers

k32 = ctypes.WinDLL("kernel32", use_last_error=True)
k32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
k32.OpenProcess.restype = wintypes.HANDLE
k32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
k32.CloseHandle.argtypes = (wintypes.HANDLE,)
INVALID_HANDLE = ctypes.c_void_p(-1).value


class PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD), ("th32ProcessID", wintypes.DWORD),
                ("th32DefaultHeapID", ctypes.c_size_t), ("th32ModuleID", wintypes.DWORD),
                ("cntThreads", wintypes.DWORD), ("th32ParentProcessID", wintypes.DWORD),
                ("pcPriClassBase", wintypes.LONG), ("dwFlags", wintypes.DWORD), ("szExeFile", wintypes.WCHAR * 260)]


class PROCESS_MEMORY_COUNTERS(ctypes.Structure):
    _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD),
                ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
                ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t), ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t)]


def find_pids(image=PROC_IMAGE):
    snap = k32.CreateToolhelp32Snapshot(0x2, 0)
    if not snap or snap == INVALID_HANDLE:
        out = subprocess.run(["tasklist", "/FO", "CSV", "/NH", "/FI", "IMAGENAME eq " + image],
                             capture_output=True, text=True).stdout
        return [int(l.split('","')[1]) for l in out.splitlines() if l.startswith('"')]
    e = PROCESSENTRY32W()
    e.dwSize = ctypes.sizeof(e)
    pids = []
    more = k32.Process32FirstW(snap, ctypes.byref(e))
    while more:
        if e.szExeFile.lower() == image.lower():
            pids.append(int(e.th32ProcessID))
        more = k32.Process32NextW(snap, ctypes.byref(e))
    k32.CloseHandle(snap)
    return pids


def session_of(pid):
    sid = wintypes.DWORD()
    return int(sid.value) if k32.ProcessIdToSessionId(wintypes.DWORD(pid), ctypes.byref(sid)) else None


def proc_info(pid):
    """Working set, private bytes, session and liveness of a process (None when it is gone)."""
    h = k32.OpenProcess(0x1000 | 0x00100000, False, pid)  # QUERY_LIMITED_INFORMATION | SYNCHRONIZE
    if not h:
        return None
    try:
        pmc = PROCESS_MEMORY_COUNTERS()
        pmc.cb = ctypes.sizeof(pmc)
        k32.K32GetProcessMemoryInfo(wintypes.HANDLE(h), ctypes.byref(pmc), pmc.cb)
        code = wintypes.DWORD()
        k32.GetExitCodeProcess(wintypes.HANDLE(h), ctypes.byref(code))
        return {"pid": pid, "alive": code.value == 259, "session": session_of(pid),
                "ws_gb": round(pmc.WorkingSetSize / 2 ** 30, 2), "private_gb": round(pmc.PagefileUsage / 2 ** 30, 2)}
    finally:
        k32.CloseHandle(h)


def kill(pid, wait_s=20):
    h = k32.OpenProcess(0x0001 | 0x00100000, False, pid)  # TERMINATE | SYNCHRONIZE
    if h:
        k32.TerminateProcess(wintypes.HANDLE(h), 1)
        k32.WaitForSingleObject(wintypes.HANDLE(h), int(wait_s * 1000))
        k32.CloseHandle(h)
    else:
        subprocess.run(["taskkill", "/F", "/PID", str(pid)], capture_output=True)
    for _ in range(int(wait_s)):
        i = proc_info(pid)
        if not i or not i["alive"]:
            return True
        time.sleep(1)
    return False


WTS_STATES = {0: "Active", 1: "Connected", 2: "ConnectQuery", 3: "Shadow", 4: "Disconnected", 5: "Idle",
              6: "Listen", 7: "Reset", 8: "Down", 9: "Init"}


def desktop_sessions():
    class WTS_SESSION_INFOW(ctypes.Structure):
        _fields_ = [("SessionId", wintypes.DWORD), ("pWinStationName", wintypes.LPWSTR), ("State", ctypes.c_int)]

    wts = ctypes.WinDLL("wtsapi32")
    p = ctypes.POINTER(WTS_SESSION_INFOW)()
    n = wintypes.DWORD()
    if not wts.WTSEnumerateSessionsW(None, 0, 1, ctypes.byref(p), ctypes.byref(n)):
        return None
    out = []
    for i in range(n.value):
        s = p[i]
        buf = wintypes.LPWSTR()
        ln = wintypes.DWORD()
        user = ""
        if wts.WTSQuerySessionInformationW(None, s.SessionId, 5, ctypes.byref(buf), ctypes.byref(ln)):
            user = buf.value or ""
            wts.WTSFreeMemory(buf)
        out.append({"id": int(s.SessionId), "station": s.pWinStationName, "user": user,
                    "state": WTS_STATES.get(s.State, s.State)})
    wts.WTSFreeMemory(p)
    return out


def desktop_check():
    """Is there an active desktop session of this user that a scheduled task can show CC5 in?"""
    user = os.environ.get("USERNAME", "")
    sessions = desktop_sessions() or []
    mine = [s for s in sessions if s["user"].lower() == user.lower()]
    active = [s for s in mine if s["state"] == "Active"]
    own = session_of(os.getpid())
    res = {"user": user, "own_session": own, "sessions": mine, "ok": bool(active),
           "direct": any(s["id"] == own for s in active), "session": active[0] if active else None}
    if not active:
        states = ", ".join("%s #%d %s" % (s["station"], s["id"], s["state"]) for s in mine) or "none"
        res["message"] = ("No active desktop session for %s (their sessions: %s). CC5 needs a logged-in, "
                          "connected desktop: the scheduled task cannot show it otherwise. Log in at the console "
                          "or connect over RDP, then retry." % (user, states))
    return res


def powershell(script, timeout=120):
    r = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                        "-Command", script], capture_output=True, text=True, encoding="utf-8",
                       errors="replace", timeout=timeout)
    return r.returncode, r.stdout.strip(), r.stderr.strip()


def psq(s):
    return "'" + str(s).replace("'", "''") + "'"


def run_in_desktop(exe, arguments, workdir, until=None, timeout=30.0):
    """Run exe in the user's desktop session through a one-shot interactive scheduled task;
    wait until until() is true or timeout, then delete the task."""
    name = "cc5run_" + uuid.uuid4().hex[:10]
    rc, out, err = powershell(f"""$ErrorActionPreference = 'Stop'
$u = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
$a = New-ScheduledTaskAction -Execute {psq(exe)} -Argument {psq(arguments)} -WorkingDirectory {psq(workdir)}
$p = New-ScheduledTaskPrincipal -UserId $u -LogonType Interactive -RunLevel Limited
$s = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit ([TimeSpan]::Zero)
Register-ScheduledTask -TaskName {psq(name)} -Action $a -Principal $p -Settings $s -Force | Out-Null
Start-ScheduledTask -TaskName {psq(name)}
'TASK_STARTED'""", 90)
    res = {"task": name, "started": "TASK_STARTED" in out}
    if not res["started"]:
        powershell(f"Unregister-ScheduledTask -TaskName {psq(name)} -Confirm:$false -ErrorAction SilentlyContinue")
        res["error"] = (err or out)[-1500:]
        return res
    t0 = time.time()
    res["condition_met"] = False
    while time.time() - t0 < timeout:
        if until is not None and until():
            res["condition_met"] = True
            break
        time.sleep(1.0)
    rc, out, err = powershell(f"""$i = Get-ScheduledTaskInfo -TaskName {psq(name)}
$t = Get-ScheduledTask -TaskName {psq(name)}
'TASKINFO ' + [string]$t.State + ' ' + [string]$i.LastTaskResult
Unregister-ScheduledTask -TaskName {psq(name)} -Confirm:$false""", 60)
    for line in out.splitlines():
        if line.startswith("TASKINFO "):
            parts = line.split()
            res["task_state"] = parts[1] if len(parts) > 1 else ""
            res["last_result"] = parts[2] if len(parts) > 2 else ""
    res["seconds"] = round(time.time() - t0, 1)
    return res


# ------------------------------------------------------------------ work folder

class Work:
    def __init__(self, path):
        self.root = Path(path).resolve()
        self.inbox, self.done, self.log = self.root / "inbox", self.root / "done", self.root / "log"
        self.heartbeat = self.root / "heartbeat.json"
        self.session_path = self.root / "session.json"
        for d in (self.inbox, self.done, self.log):
            d.mkdir(parents=True, exist_ok=True)

    def note(self, msg):
        with open(self.log / "runner.log", "a", encoding="utf-8") as f:
            f.write("%s %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), msg))

    def session(self):
        try:
            return json.loads(self.session_path.read_text(encoding="utf-8"))
        except Exception:
            return {"history": []}

    def save_session(self, s):
        tmp = self.session_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(s, indent=1), encoding="utf-8")
        os.replace(tmp, self.session_path)

    def hb(self):
        try:
            d = json.loads(self.heartbeat.read_text(encoding="utf-8"))
            d["age"] = round(time.time() - float(d["t"]), 1)
            return d
        except Exception:
            return None

    def next_seq(self):
        n = 0
        for d in (self.done, self.inbox):
            for p in d.glob("*.py"):
                try:
                    n = max(n, int(p.name.split("_", 1)[0]))
                except ValueError:
                    pass
        return n + 1

    def prepare_bridge(self):
        cfg = {"work": str(self.root), "inbox": str(self.inbox), "done": str(self.done), "log": str(self.log),
               "heartbeat": str(self.heartbeat), "lib": str(self.root / "cc5lib.py"),
               "heartbeat_every_s": 5, "tick_ms": 1000}
        cfg_path = self.root / "bridge_config.json"
        cfg_path.write_text(json.dumps(cfg, indent=1), encoding="utf-8")
        src = (HERE / "bridge.py").read_text(encoding="utf-8").replace("__CC5RUN_CONFIG__", str(cfg_path))
        (self.root / "bridge.py").write_text(src, encoding="utf-8")
        shutil.copyfile(HERE / "cc5lib.py", self.root / "cc5lib.py")
        if self.heartbeat.exists():
            self.heartbeat.unlink()
        stale = sorted(self.inbox.glob("*.py"))
        if stale:
            dest = self.log / ("stale_inbox_%d" % int(time.time()))
            dest.mkdir(parents=True, exist_ok=True)
            for p in stale:
                shutil.move(str(p), str(dest / p.name))
        return [p.name for p in stale]


def cc5_processes(work):
    """(ours, foreign): CC5 processes started from this work folder, and any other."""
    s, hb = work.session(), work.hb()
    mine_ids = {s.get("pid"), hb.get("pid") if hb else None} - {None}
    ours, foreign = [], []
    for pid in find_pids():
        info = proc_info(pid) or {"pid": pid, "alive": True, "session": session_of(pid)}
        (ours if pid in mine_ids else foreign).append(info)
    return ours, foreign


def find_exe(args):
    exe = args.exe or os.environ.get("CC5_EXE") or os.path.join(
        os.environ.get("ProgramFiles", r"C:\Program Files"), "Reallusion", "Character Creator 5", "Bin64",
        "CharacterCreator.exe")
    if not os.path.isfile(exe):
        raise Refuse(5, "CC5 executable not found: %s (pass --exe or set CC5_EXE)" % exe)
    return exe


# ------------------------------------------------------------------ UI helper

def ui(work, action, timeout=120, **params):
    res_path = work.log / ("ui_%s_%d.json" % (action, int(time.time() * 1000)))
    args = ['-NoProfile', '-ExecutionPolicy', 'Bypass', '-WindowStyle', 'Hidden', '-File',
            '"%s"' % (HERE / "cc5_ui.ps1"), '-Action', action, '-Out', '"%s"' % res_path]
    for k, v in params.items():
        args += ["-" + k, '"%s"' % v]
    task = run_in_desktop("powershell.exe", " ".join(args), str(work.root), until=res_path.exists, timeout=timeout)
    try:
        result = json.loads(res_path.read_text(encoding="utf-8-sig"))
    except Exception:
        result = {"result": "no result file (the helper did not run in a desktop session?)"}
    result["task"] = task
    work.note("ui %s: %s" % (action, json.dumps(result)[:400]))
    return result


def dismiss(work, seconds=60):
    return ui(work, "press", timeout=seconds + 40, Text=RECOVERY_TEXT, Button="Cancel", Seconds=seconds,
              Heartbeat=work.heartbeat)


# ------------------------------------------------------------------ start / stop

def start(work, args):
    exe = find_exe(args)
    ours, foreign = cc5_processes(work)
    if foreign:
        raise Refuse(4, "Another CharacterCreator is running that this work folder did not start; not touching it.",
                     processes=foreign)
    if any(p["alive"] for p in ours):
        hb = work.hb()
        if hb and hb["age"] < args.hb_timeout:
            return {"status": "already running", "pid": ours[0]["pid"], "heartbeat": hb}
        raise Refuse(2, "CC5 from this work folder is running but its bridge heartbeat is stale; "
                        "use restart.", processes=ours, heartbeat=hb)
    desk = desktop_check()
    if not desk["ok"]:
        raise Refuse(3, desk["message"], desktop=desk)
    stale = work.prepare_bridge()
    bridge = work.root / "bridge.py"
    t0 = time.time()
    launch = {"method": "direct" if desk["direct"] else "scheduled task"}
    if desk["direct"]:
        flags = 0x00000008 | 0x00000200  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
        subprocess.Popen([exe, "-RunPython", str(bridge)], cwd=str(work.root), creationflags=flags, close_fds=True)
    else:
        launch.update(run_in_desktop(exe, '-RunPython "%s"' % bridge, str(Path(exe).parent),
                                     until=lambda: bool(find_pids()), timeout=60))
        if not launch.get("started"):
            raise Refuse(5, "Could not create or start the interactive scheduled task.", launch=launch)
    pid = None
    for _ in range(60):
        pids = find_pids()
        if pids:
            pid = pids[0]
            break
        time.sleep(1)
    if not pid:
        raise Refuse(5, "The launch ran but no CharacterCreator process appeared within 60 s.", launch=launch,
                     desktop=desk)
    sess = session_of(pid)
    work.save_session({"pid": pid, "started": time.time(), "exported": False, "launch": launch["method"],
                       "history": work.session().get("history", [])[-50:]})
    work.note("launched CC5 pid %s in session %s via %s" % (pid, sess, launch["method"]))
    if sess == 0:
        kill(pid)
        raise Refuse(3, "CC5 started in session 0, which has no desktop; it cannot run there.", launch=launch)
    dismissals = []
    next_dismiss = t0 + args.dismiss_after
    while True:
        hb = work.hb()
        if hb and hb.get("pid") == pid:
            break
        info = proc_info(pid)
        if not info or not info["alive"]:
            raise Refuse(5, "CC5 exited during startup (crash?).", seconds=round(time.time() - t0, 1),
                         dismissals=dismissals)
        if info["ws_gb"] > args.mem_gb:
            kill(pid)
            raise Refuse(2, "Memory watchdog: CC5 working set %.1f GB > %.1f GB during startup; killed."
                         % (info["ws_gb"], args.mem_gb))
        if time.time() - t0 > args.start_timeout:
            snap = ui(work, "snap", timeout=60, Screenshot=work.log / ("start_timeout_%d.png" % int(time.time())))
            raise Refuse(5, "The bridge did not report within %d s; CC5 is left running for inspection (see the "
                            "snap). Use stop or restart." % args.start_timeout, dismissals=dismissals, snap=snap)
        if time.time() > next_dismiss:
            dismissals.append(dismiss(work, seconds=45))
            next_dismiss = time.time() + 60
        time.sleep(2)
    info = proc_info(pid) or {}
    return {"status": "started", "pid": pid, "session": sess, "seconds": round(time.time() - t0, 1),
            "launch": launch, "dismissals": dismissals, "ws_gb": info.get("ws_gb"),
            "stale_inbox_moved": stale, "bridge_start": _read_json(work.log / "bridge_start.json")}


def stop(work, args, reason="stop"):
    ours, foreign = cc5_processes(work)
    killed = []
    for p in ours:
        if p.get("alive"):
            killed.append({"pid": p["pid"], "gone": kill(p["pid"])})
    s = work.session()
    s.update({"pid": None, "exported": False, "stopped": time.time(), "stop_reason": reason})
    work.save_session(s)
    work.note("stop (%s): %s" % (reason, killed))
    out = {"status": "stopped" if killed else "not running", "killed": killed}
    if foreign:
        out["foreign_left_running"] = foreign
    return out


def restart(work, args, reason="restart"):
    stopped = stop(work, args, reason)
    started = start(work, args)
    return {"status": "restarted", "stop": stopped, "start": started}


def _read_json(p):
    try:
        return json.loads(Path(p).read_text(encoding="utf-8-sig"))
    except Exception:
        return None


# ------------------------------------------------------------------ send

def kind_of(text, override=None):
    if override:
        return override
    first = text.splitlines()[0] if text else ""
    if "kind:" in first:
        k = first.split("kind:", 1)[1].strip().split()[0].strip("|,;")
        if k in KINDS:
            return k
    return "neutral"


def status_line(log_path):
    try:
        lines = Path(log_path).read_text(encoding="utf-8", errors="replace").splitlines()
    except FileNotFoundError:
        return None, []
    for ln in reversed(lines):
        if ln.startswith("__STATUS__"):
            parts = ln.split()
            return parts[1], lines
    return None, lines


def send(work, args, text, name, kind):
    s = work.session()
    ours, foreign = cc5_processes(work)
    running = [p for p in ours if p.get("alive")]
    relaunch = None
    if not running:
        if args.no_start:
            raise Refuse(5, "CC5 is not running (start it, or drop --no-start).")
        relaunch = {"why": "CC5 was not running", "start": start(work, args)}
    elif kind == "shaping" and s.get("exported") and args.relaunch_policy == "export-then-shaping":
        relaunch = {"why": "shaping script after an export in this CC5 session",
                    "restart": restart(work, args, "shaping after export")}
    s = work.session()
    pid = s["pid"]
    seq = work.next_seq()
    stem = "%04d_%s" % (seq, "".join(c if c.isalnum() or c in "-_" else "_" for c in name)[:60])
    tmp = work.inbox / (stem + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, work.inbox / (stem + ".py"))
    work.note("queued %s (%s)" % (stem, kind))
    t0 = time.time()
    log_path = work.done / (stem + ".log")
    status, reason, peak = None, None, 0.0
    tried_dismiss, dialog = False, None
    while True:
        st, lines = status_line(log_path)
        if st:
            status = st
            break
        info = proc_info(pid)
        if not info or not info["alive"]:
            status, reason = "CRASHED", "CC5 exited while the script was queued or running"
            break
        peak = max(peak, info["ws_gb"])
        if info["ws_gb"] > args.mem_gb:
            kill(pid)
            status, reason = "KILLED_MEMORY", "memory watchdog: working set %.1f GB > %.1f GB" % (info["ws_gb"], args.mem_gb)
            break
        hb = work.hb() or {"age": time.time() - t0, "state": "none"}
        picked = not (work.inbox / (stem + ".py")).exists()
        if not picked and hb["age"] > args.hb_timeout:
            if not tried_dismiss:          # a modal dialog is the usual cause: try the recovery prompt once
                tried_dismiss = True
                dialog = dismiss(work, seconds=30)
                continue
            kill(pid)
            status = "KILLED_HEARTBEAT"
            reason = ("heartbeat watchdog: the bridge stopped ticking for %.0f s before the script started "
                      "(a modal dialog or a hang); killed" % hb["age"])
            break
        if time.time() - t0 > args.wait:
            snap = ui(work, "snap", timeout=60, Screenshot=work.log / ("%s_timeout.png" % stem))
            kill(pid)
            status = "KILLED_TIMEOUT"
            reason = {"message": "no __STATUS__ after %d s; heartbeat %.0f s old, state %s, script %s; killed"
                                 % (args.wait, hb["age"], hb.get("state"), hb.get("script")), "snap": snap}
            break
        time.sleep(1.0)
    seconds = round(time.time() - t0, 1)
    crashed_after = None
    s = work.session()
    if status in ("OK", "ERROR"):
        if kind == "export":
            s["exported"] = True
            grace_end = time.time() + args.grace
            while time.time() < grace_end:
                info = proc_info(pid)
                if not info or not info["alive"]:
                    crashed_after = round(time.time() - t0 - seconds, 1)
                    s["pid"], s["exported"] = None, False
                    break
                time.sleep(1.0)
    else:
        s["pid"], s["exported"] = None, False
    _, lines = status_line(log_path)
    out = {"script": stem, "kind": kind, "status": status, "seconds": seconds, "peak_ws_gb": peak,
           "log_tail": lines[-25:], "result": _read_json(work.done / (stem + ".result.json")),
           "relaunch": relaunch}
    if reason:
        out["watchdog"] = reason
    if dialog:
        out["dialog_dismiss"] = dialog
    if crashed_after is not None:
        out["cc5_exited_after_export_s"] = crashed_after
    s.setdefault("history", []).append({"script": stem, "kind": kind, "status": status, "seconds": seconds,
                                        "t": time.time(), "crashed_after": crashed_after})
    work.save_session(s)
    work.note("%s -> %s in %.1fs%s" % (stem, status, seconds, "" if crashed_after is None else
                                        " (CC5 exited %.0fs later)" % crashed_after))
    return out


def build_step(name, step_args):
    tpl_path = STEPS / (name + ".py")
    if not tpl_path.exists():
        raise Refuse(1, "no step %r; have: %s" % (name, sorted(p.stem for p in STEPS.glob("*.py"))))
    tpl = tpl_path.read_text(encoding="utf-8")
    kind = kind_of(tpl)
    prelude = ("# cc5run step: %s | kind: %s | generated %s\nimport json\nARGS = json.loads(%r)\n"
               % (name, kind, time.strftime("%Y-%m-%dT%H:%M:%S"), json.dumps(step_args)))
    return prelude + tpl, kind


def load_args(v):
    if not v:
        return {}
    v = v.strip()
    if v.startswith("{"):
        return json.loads(v)
    return json.loads(Path(v).read_text(encoding="utf-8-sig"))


# ------------------------------------------------------------------ CLI

def status(work, args):
    ours, foreign = cc5_processes(work)
    s = work.session()
    return {"work": str(work.root), "ours": ours, "foreign": foreign, "heartbeat": work.hb(),
            "session": {k: v for k, v in s.items() if k != "history"}, "history": s.get("history", [])[-8:],
            "inbox": sorted(p.name for p in work.inbox.glob("*.py")), "desktop": desktop_check()}


def common_options(suppress):
    """The shared options, accepted before or after the command (copies after it must not
    overwrite values given before it, hence SUPPRESS defaults there)."""
    p = argparse.ArgumentParser(add_help=False)

    def d(v):
        return argparse.SUPPRESS if suppress else v

    p.add_argument("--dir", default=d(os.environ.get("CC5RUN_DIR")), help="work folder (or CC5RUN_DIR)")
    p.add_argument("--exe", default=d(None), help="CharacterCreator.exe (or CC5_EXE)")
    p.add_argument("--mem-gb", type=float, default=d(24.0), help="kill CC5 above this working set (GB)")
    p.add_argument("--hb-timeout", type=float, default=d(90.0), help="idle heartbeat age that counts as dead")
    p.add_argument("--start-timeout", type=float, default=d(300.0))
    p.add_argument("--dismiss-after", type=float, default=d(25.0),
                   help="seconds after launch before pressing Cancel on the recovery prompt")
    p.add_argument("--relaunch-policy", choices=("export-then-shaping", "never"), default=d("export-then-shaping"),
                   help="relaunch CC5 before a shaping script in a session that exported (default), or never")
    return p


def main(argv=None):
    common = common_options(True)
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0], parents=[common_options(False)])
    sub = ap.add_subparsers(dest="cmd", required=True)
    for c in ("start", "restart", "stop", "status", "snap", "dismiss"):
        sub.add_parser(c, parents=[common])
    run_opts = argparse.ArgumentParser(add_help=False)
    run_opts.add_argument("--wait", type=float, default=900.0, help="seconds a script may run")
    run_opts.add_argument("--grace", type=float, default=None,
                          help="seconds to watch for a crash after an export (default 20, 0 for other kinds)")
    run_opts.add_argument("--no-start", action="store_true", help="fail instead of starting CC5")
    p = sub.add_parser("send", parents=[common, run_opts])
    p.add_argument("script")
    p.add_argument("--kind", choices=KINDS)
    p = sub.add_parser("step", parents=[common, run_opts])
    p.add_argument("name")
    p.add_argument("--args", default="{}", help="JSON file or inline JSON object")
    p.add_argument("--kind", choices=KINDS)
    p = sub.add_parser("plan", parents=[common, run_opts])
    p.add_argument("plan", help='JSON list of {"step": NAME, "args": {...}} or {"send": SCRIPT, "kind": K}')
    p = sub.add_parser("press", parents=[common])
    p.add_argument("button")
    p.add_argument("--text", default="")
    p.add_argument("--seconds", type=int, default=30)
    args = ap.parse_args(argv)
    if not args.dir:
        ap.error("give --dir or set CC5RUN_DIR")
    work = Work(args.dir)
    code = 0
    try:
        if args.cmd == "start":
            out = start(work, args)
        elif args.cmd == "restart":
            out = restart(work, args)
        elif args.cmd == "stop":
            out = stop(work, args)
        elif args.cmd == "status":
            out = status(work, args)
        elif args.cmd == "snap":
            out = ui(work, "snap", timeout=90, Screenshot=work.log / ("snap_%d.png" % int(time.time())))
        elif args.cmd == "dismiss":
            out = dismiss(work)
        elif args.cmd == "press":
            out = ui(work, "press", timeout=args.seconds + 40, Text=args.text, Button=args.button,
                     Seconds=args.seconds)
        else:
            items = []
            if args.cmd == "send":
                text = Path(args.script).read_text(encoding="utf-8")
                items.append((Path(args.script).stem, text, kind_of(text, args.kind)))
            elif args.cmd == "step":
                text, kind = build_step(args.name, load_args(args.args))
                items.append((args.name, text, args.kind or kind))
            else:
                for it in json.loads(Path(args.plan).read_text(encoding="utf-8-sig")):
                    if "step" in it:
                        text, kind = build_step(it["step"], it.get("args", {}))
                        items.append((it["step"], text, it.get("kind", kind)))
                    else:
                        text = Path(it["send"]).read_text(encoding="utf-8")
                        items.append((Path(it["send"]).stem, text, kind_of(text, it.get("kind"))))
            results = []
            for name, text, kind in items:
                if args.grace is None:
                    args_grace = 20.0 if kind == "export" else 0.0
                else:
                    args_grace = args.grace
                ns = argparse.Namespace(**vars(args))
                ns.grace = args_grace
                r = send(work, ns, text, name, kind)
                results.append(r)
                if r["status"] != "OK":
                    code = 1 if r["status"] == "ERROR" else 2
                    break
            out = results[0] if len(results) == 1 and args.cmd != "plan" else {"steps": results}
    except Refuse as e:
        out = dict({"status": "refused", "code": e.code, "message": e.message}, **e.extra)
        code = e.code
    print(json.dumps(out, indent=1, default=str))
    return code


if __name__ == "__main__":
    sys.exit(main())
