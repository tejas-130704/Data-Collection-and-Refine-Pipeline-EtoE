"""Disk -> per-unit per-phase status. Disk is the truth. scandir only, cached by folder mtimes."""
import os
import threading
from concurrent.futures import ThreadPoolExecutor

from .names import hidden_dir, rec_of
from ..settings import PER_SURVEY

LEGACY = {".jpg", ".jpeg", ".png"}


def _mt(p):
    try:
        return os.stat(p).st_mtime_ns
    except OSError:
        return 0


def _entries(p):
    try:
        with os.scandir(p) as it:
            return list(it)
    except OSError:
        return []


def _stems(p, ext=None):
    out = set()
    for e in _entries(p):
        if e.is_file():
            stem, x = os.path.splitext(e.name)
            if ext is None or x.lower() == ext:
                out.add(stem)
    return out


def _frames(path):
    w = l = o = 0
    for e in _entries(path):
        if not e.is_file():
            continue
        x = os.path.splitext(e.name)[1].lower()
        if x == ".webp":
            w += 1
        elif x in LEGACY:
            l += 1
        else:
            o += 1
    return w, l, o


def st(s, e=None, inferred=False):
    d = {"s": s}
    if e:
        d["e"] = e
    if inferred:
        d["inf"] = True
    return d


class Scanner:
    def __init__(self, settings):
        self.cfg = settings
        self.cache = {}
        self.memo = {}
        self.lock = threading.Lock()
        self.pool = ThreadPoolExecutor(8, thread_name_prefix="scan")

    # ---- survey discovery
    def survey_names(self):
        names = set()
        for kind in PER_SURVEY:
            base = self.cfg.sdir(kind, "x").parent
            for e in _entries(base):
                if e.is_dir() and e.name.startswith("survey") and e.name[6:].isdigit():
                    names.add(e.name)
        for e in _entries(self.cfg.logs):
            if e.is_dir() and e.name.startswith("survey") and e.name[6:].isdigit():
                names.add(e.name)
        return sorted(names, key=lambda n: -int(n[6:]))

    # ---- scanning
    def _seg_dirs(self, kind, S):
        return {e.name: e for e in _entries(self.cfg.sdir(kind, S)) if e.is_dir()}

    def _sig(self, S, sv, pr):
        c = self.cfg
        sig = [_mt(c.sdir(k, S)) for k in PER_SURVEY] + [_mt(c.sdir("insv")), _mt(c.base / "Clean_processed" / S)]
        for n, e in sv.items():
            sig.append((n, e.stat().st_mtime_ns))
        for n, e in pr.items():
            sig.append((n, e.stat().st_mtime_ns, _mt(os.path.join(e.path, "frames"))))
        return tuple(sig)

    def scan(self, S):
        sv, pr = self._seg_dirs("surveyed", S), self._seg_dirs("processed", S)
        sig = self._sig(S, sv, pr)
        with self.lock:
            c = self.cache.get(S)
            if c and c[0] == sig:
                return c[1]
        res = self._scan(S, sv, pr)
        with self.lock:
            self.cache[S] = (sig, res)
        return res

    def _seg_info(self, S, name, sv, pr):
        key = (S, name)
        s_e, p_e = sv.get(name), pr.get(name)
        clean_json = self.cfg.base / "Clean_processed" / S / name / f"{name}.json"
        task_log = self.cfg.base / "Clean_processed" / ".workspace" / S / name / "task.log"
        sig = (s_e.stat().st_mtime_ns if s_e else 0, p_e.stat().st_mtime_ns if p_e else 0,
               _mt(os.path.join(p_e.path, "frames")) if p_e else 0,
               _mt(clean_json), _mt(task_log))
        m = self.memo.get(key)
        if m and m[0] == sig:
            return m[1]
        info = {"s": _frames(s_e.path) if s_e else (0, 0, 0), "p": (0, 0, 0), "json": False, "pdir": bool(p_e), "left": False}
        if p_e:
            info["p"] = _frames(os.path.join(p_e.path, "frames"))
            info["json"] = os.path.isfile(os.path.join(p_e.path, name + ".json"))
            info["left"] = any(hidden_dir(x.name) for x in _entries(p_e.path) if x.is_dir())
        if task_log.is_file():
            try:
                content = task_log.read_text(encoding="utf-8", errors="ignore")
                opened = "[OPEN]" in content
                num_frames = None
                edited_positions = set()
                for line in content.splitlines():
                    if line.startswith("[OPEN]"):
                        for token in line.split():
                            if token.startswith("num_frames="):
                                try:
                                    num_frames = int(token.split("=")[1])
                                except ValueError:
                                    pass
                    elif line.startswith("[EDIT]"):
                        for token in line.split():
                            if token.startswith("frame_position="):
                                try:
                                    edited_positions.add(int(token.split("=")[1]))
                                except ValueError:
                                    pass
                if opened and num_frames is not None:
                    window_start = max(0, num_frames - 20)
                    if any(p >= window_start for p in edited_positions):
                        info["ann"] = "Complete"
                    else:
                        info["ann"] = "Incomplete"
                elif clean_json.is_file():
                    info["ann"] = "Complete"
                else:
                    info["ann"] = "Incomplete"
            except Exception:
                info["ann"] = "Incomplete"
        elif clean_json.is_file():
            info["ann"] = "Complete"
        else:
            info["ann"] = "Not touched"
        self.memo[key] = (sig, info)
        return info

    def _scan(self, S, sv, pr):
        c = self.cfg
        videos = _stems(c.sdir("videos", S), ".mp4")
        gps = _stems(c.sdir("gps", S), ".json")
        clean = _stems(c.sdir("clean", S), ".json")
        done_i = _stems(c.sdir("done_insv", S), ".insv")
        ign_i = _stems(c.sdir("ignored_insv", S), ".insv")
        nogps = _stems(c.sdir("ignored_nogps", S))
        inbox = _stems(c.sdir("insv"), ".insv")

        seg_names = sorted(n for n in set(sv) | set(pr) if not hidden_dir(n))
        warnings = []
        for kind, d in (("surveyed", sv), ("processed", pr)):
            for n in d:
                if hidden_dir(n) and not n.startswith("."):
                    warnings.append(f"Leftover folder {kind}/{S}/{n} (interrupted webp conversion?)")

        known_recs = videos | gps | done_i | ign_i | nogps
        by_len = sorted(known_recs, key=len, reverse=True)

        def rec_for(name):
            for r in by_len:
                if name == r or name.startswith(r + "_"):
                    return r
            if "_segment_" in name:
                return name.split("_segment_")[0]
            return rec_of(name, by_len)

        clean_rec_map = {c_stem: rec_for(c_stem) for c_stem in clean}
        clean_segs = {c_stem for c_stem, r in clean_rec_map.items() if c_stem != r}

        all_seg_names = sorted(set(sv) | set(pr) | clean_segs)
        seg_names = [n for n in all_seg_names if not hidden_dir(n)]

        seg_rec = {g: rec_for(g) for g in seg_names}
        recs = sorted(known_recs | set(seg_rec.values()) | set(clean_rec_map.values()))
        by_len = sorted(recs, key=len, reverse=True)
        seg_rec = {g: rec_for(g) for g in seg_names}

        rec_segs = {r: [] for r in recs}
        for g, r in seg_rec.items():
            rec_segs.setdefault(r, []).append(g)

        rec_clean = {r: (r in clean or any(c_r == r for c_r in clean_rec_map.values())) for r in recs}

        infos = dict(zip(seg_names, self.pool.map(lambda g: self._seg_info(S, g, sv, pr), seg_names)))

        R = {}
        for r in recs:
            has_segs = bool(rec_segs[r])
            loc = "inbox" if r in inbox else "ignored" if r in ign_i else "done" if r in done_i else None
            # phase 0
            if r in videos or r in done_i:
                p0 = st("done")
            elif r in ign_i:
                p0 = st("failed", "Conversion failed: insv moved to ignored/insv")
            elif r in inbox:
                p0 = st("pending")
            elif r in gps or rec_clean[r] or has_segs:
                p0 = st("done", inferred=True)
            else:
                p0 = st("pending")
            # phase 1
            if r in gps:
                p1 = st("done")
            elif r in nogps:
                p1 = st("failed", "No GPS data: video moved to ignored/noGPS")
            elif rec_clean[r] or has_segs:
                p1 = st("done", inferred=True)
            else:
                p1 = st("pending")
            # phase 2
            if rec_clean[r] and has_segs:
                p2 = st("done")
            elif rec_clean[r] or has_segs:
                p2 = st("incomplete", "Cleaned json or segment folders missing")
            else:
                p2 = st("pending")
            if p0["s"] == "failed":
                p1, p2 = st("blocked"), st("blocked")
            elif p1["s"] == "failed":
                p2 = st("blocked")
            R[r] = {"insv": loc, "phases": {0: p0, 1: p1, 2: p2}, "segs": rec_segs[r]}

        G = {}
        for g in seg_names:
            i = infos[g]
            sw, sl, _ = i["s"]
            pw, pl, _ = i["p"]
            if i["json"]:
                p3 = st("done") if pw + pl > 0 else st("incomplete", "Detection json present but no frames")
            elif i["pdir"]:
                p3 = st("incomplete", "Detection output incomplete (no json)")
            else:
                p3 = st("pending")
            legacy, web = sl + pl, sw + pw
            if legacy == 0 and web > 0:
                p4 = st("done")
            elif i["left"] or (g + ".__webp_tmp") in sv or (g + ".__webp_tmp") in pr:
                p4 = st("incomplete", "Leftover old_/tmp folder")
            elif web > 0:
                p4 = st("incomplete", f"{legacy} frames not yet converted")
            else:
                p4 = st("pending")
            ann_status = i.get("ann", "Not touched")
            if ann_status == "Complete":
                p5 = st("done")
            elif ann_status == "Incomplete":
                p5 = st("incomplete", "Annotation review pending completion")
            else:
                p5 = st("pending")
            G[g] = {"rec": seg_rec[g], "phases": {3: p3, 4: p4, 5: p5}, "frames": [sw + sl, pw + pl], "ann": ann_status}
        return {"survey": S, "recs": R, "segs": G, "warnings": warnings}
