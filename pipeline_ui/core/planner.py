"""Pure planning: selection + action -> (public preview, internal ops). Server re-plans on execute."""
import hashlib
import json
import os

from . import phases as PH
from .names import valid_name, valid_survey

ALL = [0, 1, 2, 3, 4, 5]
LABEL = {p.id: p.label for p in PH.PHASES}
ACTIONS = ("reprocess", "delete", "resume_start", "resume_stopped", "create", "single")


class Blocked(Exception):
    pass


def _norm(P, suffix=False):
    try:
        P = sorted({int(p) for p in P if int(p) in ALL})
    except (TypeError, ValueError):
        raise Blocked("Invalid phase list")
    if not P:
        raise Blocked("No phase selected")
    return list(range(P[0], 6)) if suffix else list(range(P[0], P[-1] + 1))


def _ustat(st, p, u):
    return (st["recs"][u] if p <= 2 else st["segs"][u])["phases"][p]


def _resolve(st, item):
    recs, segs = st["recs"], st["segs"]
    if item.get("segments") is None and item.get("recordings") is None:
        return set(recs), set(segs)
    sr, ss = set(), set(item.get("segments") or [])
    for g in ss:
        if g not in segs:
            raise Blocked(f"Unknown segment {g}")
        sr.add(segs[g]["rec"])
    for r in item.get("recordings") or []:
        if r not in recs:
            raise Blocked(f"Unknown recording {r}")
        sr.add(r)
        ss |= set(recs[r]["segs"])
    return sr, ss


def _units(P, sr, ss):
    lo, u = P[0], {}
    for p in P:
        u[p] = sorted(sr) if p <= 2 else ([f"rec:{r}" for r in sorted(sr)] if lo <= 2 else sorted(ss))
    return u


def _segs(tokens, st):
    out = []
    for t in tokens:
        out += st["recs"][t[4:]]["segs"] if t.startswith("rec:") else [t]
    return out


def _missing_back(P, sr, ss, st):
    miss = None
    for j in range(P[0] - 1, -1, -1):
        units = sorted(sr) if j <= 2 else sorted(ss)
        if any(_ustat(st, j, u)["s"] != "done" for u in units):
            miss = j
    return miss


def _forward(P, sr, ss, st):
    out = {}
    segs_all = {g for r in sr for g in st["recs"][r]["segs"]}
    for p in range(P[-1] + 1, 6):
        units = sorted(sr) if p <= 2 else sorted(ss if P[0] > 2 else segs_all)
        n = sum(1 for u in units if _ustat(st, p, u)["s"] in ("done", "incomplete"))
        if n:
            out[p] = n
    return out


def _find_insv(cfg, S, r):
    inbox = cfg.sdir("insv") / f"{r}.insv"
    if inbox.exists():
        return None, "inbox"
    for k in ("ignored_insv", "done_insv"):
        p = cfg.sdir(k, S) / f"{r}.insv"
        if p.exists():
            return (p, inbox), {"ignored_insv": f"ignored/insv/{S}", "done_insv": f"done_insv/{S}"}[k]
    raise Blocked(f"insv for {r} not found in insv/, ignored/insv/{S} or done_insv/{S}")


def _ops(cfg, S, P, units, st, opts, restore=True):
    clear, moves, notes = [], [], []
    for p in P:
        toks = units.get(p, [])
        if p == 0:
            for r in toks:
                clear.append(cfg.sdir("videos", S) / f"{r}.mp4")
                if restore:
                    mv, where = _find_insv(cfg, S, r)
                    if mv:
                        moves.append(mv)
                        notes.append(f"{r}.insv taken from {where}")
        elif p == 1:
            for r in toks:
                clear.append(cfg.sdir("gps", S) / f"{r}.json")
                ng = cfg.sdir("ignored_nogps", S) / f"{r}.mp4"
                if restore and ng.exists():
                    moves.append((ng, cfg.sdir("videos", S) / f"{r}.mp4"))
        elif p == 2:
            for r in toks:
                cd = cfg.sdir("clean", S)
                clear.append(cd / f"{r}.json")
                for g in st["recs"].get(r, {}).get("segs", []):
                    clear.append(cd / f"{g}.json")
                if cd.exists():
                    clear += list(cd.glob(f"{r}_*.json"))
                clear += [cfg.sdir("surveyed", S) / g for g in st["recs"].get(r, {}).get("segs", [])]
        elif p == 3:
            clear += [cfg.sdir("processed", S) / g for g in _segs(toks, st)]
        elif p == 5:
            clear += [cfg.base / "Clean_processed" / S / g for g in _segs(toks, st)]
    if opts.get("delete_insv") and 0 in P:
        for r in units.get(0, []):
            for k in ("done_insv", "ignored_insv"):
                clear.append(cfg.sdir(k, S) / f"{r}.insv")
            clear.append(cfg.sdir("insv") / f"{r}.insv")
    clear = [p for p in dict.fromkeys(clear) if os.path.lexists(p)]
    moves = [(a, b) for a, b in dict.fromkeys(moves)]
    return clear, moves, notes


def _count(p):
    if os.path.isfile(p):
        return 1
    n = 0
    for _, _, fs in os.walk(p):
        n += len(fs)
    return n


def _params(P, raw):
    out = {}
    for p in P:
        v = (raw or {}).get(str(p)) or (raw or {}).get(p)
        if v:
            try:
                c = PH.validate_params(p, v)
            except ValueError as e:
                raise Blocked(str(e))
            if c:
                out[str(p)] = c
    return out


def _step(p, units, st, clear_by_phase):
    n = len(units)
    prev = units[:6]
    return {"phase": p, "label": LABEL[p], "unit_kind": "recording" if p <= 2 else "segment",
            "units": n, "preview": prev, "clears": clear_by_phase.get(p, 0)}


def _resume_todo(st, sr, ss):
    todo = {p: [] for p in ALL}
    for r in sorted(sr):
        ph = st["recs"][r]["phases"]
        for p in (0, 1, 2):
            if ph[p]["s"] != "done" and (p == 0 or ph[p - 1]["s"] == "done" or r in todo[p - 1]):
                todo[p].append(r)
    for r in sorted(sr):
        if r in todo[2]:
            todo[3].append(f"rec:{r}")
            todo[4].append(f"rec:{r}")
    for g in sorted(ss):
        if f"rec:{st['segs'][g]['rec']}" in todo[3]:
            continue
        for p in (3, 4):
            if st["segs"][g]["phases"][p]["s"] != "done":
                todo[p].append(g)
    return {p: u for p, u in todo.items() if u}


def build_one(cx, item, action, phases, params, opts):
    S = item.get("survey")
    if not valid_survey(S):
        raise Blocked("Invalid survey")
    for k in ("segments", "recordings"):
        if item.get(k) is not None and not all(valid_name(x) for x in item[k]):
            raise Blocked("Invalid name in selection")
    job = cx.jobs.active_for(S)
    if job:
        raise Blocked(f"{S} has a {job['status']} job ({job['id'][-4:]}); wait or cancel it first")
    st = cx.state.status(S)
    if not st["recs"] and not st["segs"]:
        raise Blocked(f"{S} has no data")
    cfg = cx.cfg
    auto, warn, notes = {}, [], []

    if action == "resume_start":
        sr, ss = set(st["recs"]), set(st["segs"])
        P = ALL[:]
        units = _units(P, sr, ss)
    elif action == "resume_stopped":
        sr, ss = _resolve(st, item)
        units = _resume_todo(st, sr, ss)
        if not units:
            raise Blocked("Nothing to resume: everything selected is complete")
        P = sorted(units)
    else:
        suffix = action == "delete"
        P = _norm(phases, suffix)
        sr, ss = _resolve(st, item)
        if not sr and not ss:
            raise Blocked("Nothing selected")
        if action != "delete":
            miss = _missing_back(P, sr, ss, st)
            if miss is not None:
                for j in range(miss, P[0]):
                    auto[j] = "inputs missing"
                P = list(range(miss, P[-1] + 1))
            if 2 in P and P[-1] < 4:
                recsegs = [g for r in sr for g in st["recs"][r]["segs"]]
                if any(st["segs"][g]["phases"][p]["s"] != "pending" for g in recsegs for p in (3, 4)):
                    for j in range(P[-1] + 1, 5):
                        auto[j] = "re-cleaning replaces segments"
                    P = list(range(P[0], 5))
            fw = _forward(P, sr, ss, st)
            if fw:
                warn.append({"code": "outdated", "phases": sorted(fw), "count": sum(fw.values()),
                             "msg": f"{sum(fw.values())} units in later phases {sorted(fw)} will become outdated"})
        units = _units(P, sr, ss)
        if P[0] <= 2 and item.get("segments") is not None:
            notes.append("A phase before detection redoes the whole recording; selection upgraded.")

    clear, moves, mnotes = _ops(cfg, S, P, units, st, opts, restore=(action != "delete"))
    notes += mnotes
    by = {}
    for p in P:
        paths = _ops(cfg, S, [p], units, st, opts, restore=False)[0]
        by[p] = sum(_count(x) for x in paths)
    if 4 in P and action == "delete":
        notes.append("Phase 4 converts in place; it has no separate output to delete.")
    if 4 in P and action != "delete" and not by.get(4):
        notes.append("Phase 4 rewrites frames in place (old_<name> is removed after verification).")
    prm = {} if action in ("delete",) else _params(P, params)
    core = {"survey": S, "action": action, "phases": P, "units": {str(p): u for p, u in units.items()},
            "clear": sorted(str(cfg.rel(c)) for c in clear), "moves": sorted([str(cfg.rel(a)), str(cfg.rel(b))] for a, b in moves),
            "params": prm}
    pub = {"survey": S, "phases": P, "auto_added": {str(k): v for k, v in auto.items()},
           "steps": [_step(p, units[p], st, by) for p in P], "warnings": warn, "notes": notes,
           "clear_total": len(clear), "files_total": sum(by.values()), "moves": len(moves)}
    return pub, core


def build_create(cx, req):
    opts = req.get("options") or {}
    no = str(opts.get("survey_no", "")).strip()
    if not no.isdigit() or int(no) < 1:
        raise Blocked("Survey number must be digits only")
    S = f"survey{int(no)}"
    if S in cx.survey_names():
        raise Blocked(f"{S} already exists; open it from the list")
    P = _norm(req.get("phases") or [])
    if P[0] > 0:
        raise Blocked("A new survey has no outputs yet; it must start from phase 0")
    names = opts.get("insv") or []
    if not names:
        raise Blocked("Select at least one insv file")
    inbox = cx.cfg.sdir("insv")
    stems = []
    for n in names:
        if not valid_name(n) or not n.lower().endswith(".insv") or not (inbox / n).is_file():
            raise Blocked(f"insv not found in inbox: {n}")
        if cx.insv_growing(inbox / n):
            raise Blocked(f"{n} is still being copied")
        stems.append(n[:-5])
    stems = sorted(set(stems))
    units = {p: (stems if p <= 2 else [f"rec:{r}" for r in stems]) for p in P}
    prm = _params(P, req.get("params"))
    core = {"survey": S, "action": "create", "phases": P, "units": {str(p): u for p, u in units.items()},
            "clear": [], "moves": [], "params": prm, "insv": names}
    pub = {"survey": S, "phases": P, "auto_added": {}, "warnings": [], "moves": 0, "clear_total": 0, "files_total": 0,
           "notes": [f"{len(stems)} insv files will be processed"],
           "steps": [{"phase": p, "label": LABEL[p], "unit_kind": "recording" if p <= 2 else "segment",
                      "units": len(stems) if p <= 2 else len(stems), "preview": stems[:6], "clears": 0} for p in P]}
    return pub, core


def build(cx, req):
    action = req.get("action")
    if action not in ACTIONS:
        raise Blocked("Unknown action")
    items, cores, blocked = [], [], False
    if action == "create":
        sel = [None]
    else:
        sel = req.get("selection") or []
        if not sel:
            raise Blocked("Nothing selected")
    for it in sel:
        try:
            if action == "create":
                pub, core = build_create(cx, req)
            else:
                pub, core = build_one(cx, it, action, req.get("phases") or [], req.get("params"), req.get("options") or {})
            items.append(pub)
            cores.append(core)
        except Blocked as e:
            blocked = True
            items.append({"survey": (it or {}).get("survey"), "blocked": str(e)})
    h = hashlib.sha1(json.dumps(cores, sort_keys=True).encode()).hexdigest()[:16]
    return {"hash": h, "items": items, "blocked": blocked, "action": action}, cores
