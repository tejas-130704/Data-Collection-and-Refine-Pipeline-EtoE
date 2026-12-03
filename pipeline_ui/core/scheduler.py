"""Single-flight job runner. Launches detached processes, tracks them by pid/exit_code/heartbeat."""
import logging
import os
import shutil
import subprocess
import sys
import threading
import time

from . import trash
from .fsutil import write_json

log = logging.getLogger("pipeline_ui.scheduler")


def pid_alive(pid):
    if not pid:
        return False
    try:
        import psutil
        return psutil.pid_exists(pid)
    except ImportError:
        pass
    if os.name == "nt":
        out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}"], capture_output=True, text=True).stdout
        return str(pid) in out
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


class Scheduler:
    def __init__(self, cfg, jobs):
        self.cfg, self.jobs = cfg, jobs
        self.procs = {}
        self._t = None
        self._stop = threading.Event()

    def start(self):
        if self._t:
            return
        trash.purge_expired(self.cfg)
        self._t = threading.Thread(target=self._loop, daemon=True, name="pipeline-ui-scheduler")
        self._t.start()

    def _loop(self):
        while not self._stop.is_set():
            try:
                self.tick()
            except Exception:
                log.exception("scheduler tick failed")
            self._stop.wait(1.0)

    # ------------------------------------------------------------------
    def tick(self):
        running = [j for j in self.jobs.list(200) if j["status"] in ("running", "cancelling")]
        for j in running:
            self._check(j)
        if not any(j["status"] in ("running", "cancelling") for j in self.jobs.list(200)):
            queued = [j for j in self.jobs.list(200) if j["status"] == "queued"]
            if queued:
                self._launch(min(queued, key=lambda x: x["created"]))

    def _finish(self, j, status, error=None, code=None):
        self.jobs.update(j["id"], status=status, ended=time.time(), error=error, exit_code=code)
        self.procs.pop(j["id"], None)

    def _check(self, j):
        jd = self.jobs.dir(j["id"])
        h = self.procs.get(j["id"])
        if h:
            h.poll()
        ec_file = jd / "exit_code"
        if ec_file.exists():
            try:
                code = int(ec_file.read_text().strip() or -1)
            except ValueError:
                code = -1
            if j["status"] == "cancelling":
                return self._finish(j, "cancelled", code=code)
            return self._finish(j, "done" if code == 0 else "failed",
                                None if code == 0 else f"exit code {code}", code)
        if not pid_alive(j.get("pid")) or (h and h.returncode is not None):
            return self._finish(j, "cancelled" if j["status"] == "cancelling" else "interrupted",
                                None if j["status"] == "cancelling" else "process vanished without exit code")
        hb = jd / "heartbeat"
        if hb.exists() and time.time() - hb.stat().st_mtime > self.cfg.heartbeat_stale_s:
            self._kill(j)
            self._finish(j, "interrupted", "heartbeat stale")

    def _kill(self, j):
        pid = j.get("pid")
        if not pid:
            return
        try:
            if os.name == "nt":
                subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True)
            else:
                import signal
                os.killpg(os.getpgid(pid), signal.SIGTERM)
        except (OSError, ProcessLookupError):
            pass

    def cancel(self, jid):
        j = self.jobs.get(jid)
        if not j:
            raise KeyError(jid)
        if j["status"] == "queued":
            return self.jobs.update(jid, status="cancelled", ended=time.time())
        if j["status"] == "running":
            self.jobs.update(jid, status="cancelling")
            self._kill(j)
        return self.jobs.get(jid)

    # ------------------------------------------------------------------
    def _prep(self, j, jd):
        """Apply insv/video moves and move old outputs to trash before the run."""
        lines = []
        for src, dst in j["prep"].get("moves", []):
            s, d = self.cfg.base / src, self.cfg.base / dst
            if s.exists() and not d.exists():
                os.makedirs(d.parent, exist_ok=True)
                try:
                    os.rename(s, d)
                except OSError:
                    shutil.move(str(s), str(d))
                lines.append(f"moved {src} -> {dst}")
            elif not s.exists() and not d.exists():
                raise FileNotFoundError(f"missing {src}")
        clear = [self.cfg.base / p for p in j["prep"].get("clear", [])]
        tid = trash.move_many(self.cfg, clear, label=f"{j['survey']} job {j['id']}")
        if tid:
            lines.append(f"trashed {len([c for c in clear if True])} paths -> trash {tid}")
        (jd / "prep.log").write_text("\n".join(lines) + "\n", encoding="utf-8")

    def build_cmd(self, j):
        cfg = self.cfg
        cmd = [cfg.python, "-m", "pipeline_ui.tools.fake_run", "--base", str(cfg.base), "--root", str(cfg.root)] \
            if cfg.mock else [cfg.python, str(cfg.root / "run.py")]
        cmd += ["--survey", j["survey"][6:], "--phases", ",".join(map(str, j["phases"]))]
        for p, u in j["units"].items():
            if u:
                cmd += ["--only", f"{p}=" + ",".join(u)]
        if j.get("force"):
            cmd.append("--force")
        for p, vals in (j.get("params") or {}).items():
            for k, v in vals.items():
                v = ",".join(v) if isinstance(v, list) else ("true" if v is True else "false" if v is False else v)
                cmd += ["--param", f"{p}.{k}={v}"]
        return cmd

    def _launch(self, j):
        jd = self.jobs.dir(j["id"])
        try:
            self._prep(j, jd)
        except Exception as e:
            return self._finish(j, "failed", f"prep failed: {e}")
        cmd = self.build_cmd(j)
        wrap = [sys.executable, "-m", "pipeline_ui.core.jobwrap", str(jd), "--"] + cmd
        env = dict(os.environ)
        pkg_parent = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        env["PYTHONPATH"] = pkg_parent + os.pathsep + env.get("PYTHONPATH", "")
        env["PIPELINE_CWD"] = str(self.cfg.root)
        kw = {"start_new_session": True} if os.name != "nt" else \
            {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.DETACHED_PROCESS}
        try:
            h = subprocess.Popen(wrap, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL, **kw)
        except OSError as e:
            return self._finish(j, "failed", f"launch failed: {e}")
        self.procs[j["id"]] = h
        write_json(jd / "cmd.json", cmd)
        self.jobs.update(j["id"], status="running", started=time.time(), pid=h.pid)
