import threading
import time
import uuid

from ..settings import Settings
from .jobstore import JobStore
from .scanner import Scanner
from .scheduler import Scheduler
from .state import State


class Context:
    def __init__(self, base_dir, pipeline_root, mock=False, python=None):
        self.cfg = Settings(base_dir, pipeline_root, mock=mock, python=python)
        self.jobs = JobStore(self.cfg)
        self.scanner = Scanner(self.cfg)
        self.state = State(self.cfg, self.scanner, self.jobs)
        self.scheduler = Scheduler(self.cfg, self.jobs)
        self.plans = {}
        self._pl = threading.Lock()

    def survey_names(self):
        names = set(self.scanner.survey_names()) | {j["survey"] for j in self.jobs.active()}
        return sorted(names, key=lambda n: -int(n[6:]))

    def insv_growing(self, path, quiet_s=15):
        try:
            return time.time() - path.stat().st_mtime < quiet_s
        except OSError:
            return True

    def remember(self, req, plan, cores):
        with self._pl:
            now = time.time()
            for k in [k for k, v in self.plans.items() if now - v["ts"] > 1800]:
                self.plans.pop(k)
            pid = uuid.uuid4().hex[:12]
            self.plans[pid] = {"req": req, "hash": plan["hash"], "ts": now}
            return pid

    def recall(self, pid):
        with self._pl:
            return self.plans.get(pid)
