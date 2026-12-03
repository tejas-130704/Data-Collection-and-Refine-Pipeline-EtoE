import hashlib
import json
import os
import threading
import time
import uuid

from .fsutil import read_json, write_json

ACTIVE = ("queued", "running", "cancelling")


class JobStore:
    def __init__(self, cfg):
        self.cfg = cfg
        self.lock = threading.Lock()
        os.makedirs(cfg.jobs, exist_ok=True)

    def dir(self, jid):
        return self.cfg.jobs / jid

    def get(self, jid):
        return read_json(self.dir(jid) / "job.json")

    def save(self, job):
        write_json(self.dir(job["id"]) / "job.json", job)

    def list(self, limit=60):
        try:
            names = sorted(os.listdir(self.cfg.jobs), reverse=True)[:limit]
        except OSError:
            return []
        return [j for j in (self.get(n) for n in names) if j]

    def active(self):
        return [j for j in self.list(200) if j["status"] in ACTIVE]

    def active_for(self, S):
        for j in self.active():
            if j["survey"] == S:
                return j
        return None

    def latest_for(self, S):
        for j in self.list(100):
            if j.get("survey") == S:
                return j
        return None

    @staticmethod
    def key(core):
        return hashlib.sha1(json.dumps(core, sort_keys=True).encode()).hexdigest()

    def create(self, **f):
        with self.lock:
            for j in self.active():
                if j.get("key") == f.get("key"):
                    return j, False
            jid = f"{int(time.time() * 1000)}-{uuid.uuid4().hex[:4]}"
            job = {"id": jid, "status": "queued", "created": time.time(), "started": None, "ended": None,
                   "pid": None, "exit_code": None, "error": None, **f}
            self.save(job)
            return job, True

    def update(self, jid, **kw):
        with self.lock:
            j = self.get(jid)
            if j:
                j.update(kw)
                self.save(j)
            return j
