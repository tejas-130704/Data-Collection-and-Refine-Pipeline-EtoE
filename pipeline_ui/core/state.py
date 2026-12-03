"""Merge scanner (disk truth) + running-job overlay + survey.json overlay -> status incl. chips."""
import copy
import os

from .fsutil import read_json

ALL = [0, 1, 2, 3, 4]


def rollup(statuses):
    s = [x for x in statuses if x != "blocked"]
    if not s:
        return "pending"
    if "failed" in s:
        return "failed"
    if "running" in s:
        return "running"
    if all(x == "done" for x in s):
        return "done"
    if any(x in ("done", "incomplete") for x in s):
        return "incomplete"
    return "pending"


class State:
    def __init__(self, cfg, scanner, jobs):
        self.cfg, self.scanner, self.jobs = cfg, scanner, jobs
        self._ov = {}

    def overlay(self, S):
        p = self.cfg.log_dir(S) / "survey.json"
        try:
            mt = os.stat(p).st_mtime_ns
        except OSError:
            return {}
        c = self._ov.get(S)
        if c and c[0] == mt:
            return c[1]
        d = read_json(p, {}) or {}
        self._ov[S] = (mt, d)
        return d

    def expand(self, tokens, res):
        out = []
        for t in tokens:
            out += res["recs"][t[4:]]["segs"] if t.startswith("rec:") and t[4:] in res["recs"] else [t]
        return out

    def status(self, S):
        res = copy.deepcopy(self.scanner.scan(S))
        job = self.jobs.active_for(S)
        if job and job.get("kind") == "create":
            for r in job["units"].get("0", []):
                res["recs"].setdefault(r, {"insv": "inbox", "segs": [], "phases": {
                    0: {"s": "pending"}, 1: {"s": "pending"}, 2: {"s": "pending"}}})
        if job and job["status"] in ("running", "cancelling"):
            for p in job["phases"]:
                toks = job["units"].get(str(p)) or []
                for u in toks:
                    if u.startswith("rec:") and p >= 3:
                        for g in res["recs"].get(u[4:], {}).get("segs", []):
                            self._mark(res, p, g, "running")
                    else:
                        self._mark(res, p, u, "running")
        ov = self.overlay(S)
        for r, d in (ov.get("recordings") or {}).items():
            for p, v in (d.get("phases") or {}).items():
                self._apply(res, int(p), r, v)
        for g, d in (ov.get("segments") or {}).items():
            for p, v in (d.get("phases") or {}).items():
                self._apply(res, int(p), g, v)
        res["runs"] = ov.get("runs") or []
        res["job"] = job
        res["last_job"] = self.jobs.latest_for(S) if not job else None
        self._chips(res)
        return res

    def _tbl(self, res, p, u):
        t = res["recs"] if p <= 2 else res["segs"]
        return t.get(u, {}).get("phases", {}) if u in t else None

    def _mark(self, res, p, u, s):
        ph = self._tbl(res, p, u)
        if ph is not None and ph.get(p, {}).get("s") != "done":
            ph[p] = {"s": s}

    def _apply(self, res, p, u, v):
        ph = self._tbl(res, p, u)
        if ph is None or p not in ph or ph[p]["s"] == "done":
            return
        s = v.get("status")
        if s in ("running", "failed"):
            ph[p] = {"s": s, **({"e": v["error"]} if v.get("error") else {})}

    def _chips(self, res):
        chips = {}
        for p in ALL:
            tbl = res["recs"] if p <= 2 else res["segs"]
            sts = [u["phases"][p]["s"] for u in tbl.values()]
            live = [x for x in sts if x != "blocked"]
            chips[p] = {"s": rollup(sts), "n": [sum(1 for x in live if x == "done"), len(live)]}
        res["chips"] = chips
