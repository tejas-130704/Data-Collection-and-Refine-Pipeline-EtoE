import hashlib
import json
import os
import re
import time

from flask import Blueprint, Response, jsonify, request

from ..core import phases as PH
from ..core import planner, trash
from ..core.fsutil import tail
from ..core.names import valid_survey


def _api_status(st):
    def ph(d):
        return {str(k): v for k, v in d.items()}
    return {
        "survey": st["survey"], "chips": {str(k): v for k, v in st["chips"].items()},
        "recordings": [{"name": n, "insv": r["insv"], "phases": ph(r["phases"]), "segs": r["segs"]}
                       for n, r in sorted(st["recs"].items())],
        "segments": [{"name": n, "rec": g["rec"], "phases": ph(g["phases"]), "frames": g["frames"]}
                     for n, g in sorted(st["segs"].items())],
        "runs": st["runs"][-50:], "warnings": st["warnings"], "job": _job_pub(st.get("job")),
        "last_job": _job_pub(st.get("last_job")),
    }


def _job_pub(j):
    if not j:
        return None
    return {k: j.get(k) for k in ("id", "survey", "status", "phases", "units", "created", "started", "ended",
                                  "error", "exit_code", "params", "kind")}


def create_blueprint(cx, url_prefix, auth_hook):
    bp = Blueprint("pipeline_ui", __name__, static_folder=str(os.path.join(os.path.dirname(__file__), "..", "static")),
                   static_url_path="/static", url_prefix=url_prefix)
    cfg = cx.cfg

    @bp.before_request
    def _auth():
        return auth_hook()

    def etag(obj):
        body = json.dumps(obj, sort_keys=True, separators=(",", ":"))
        tag = '"' + hashlib.sha1(body.encode()).hexdigest()[:20] + '"'
        if request.headers.get("If-None-Match") == tag:
            return Response(status=304, headers={"ETag": tag})
        return Response(body, mimetype="application/json", headers={"ETag": tag, "Cache-Control": "no-cache"})

    def err(msg, code=400, **kw):
        return jsonify({"error": msg, **kw}), code

    def need_survey(s):
        if not valid_survey(s):
            raise ValueError("bad survey")
        return s

    @bp.errorhandler(ValueError)
    def _bad(e):
        return err(str(e), 400)

    @bp.route("/")
    def index():
        with open(os.path.join(bp.static_folder, "index.html"), encoding="utf-8") as f:
            html = f.read().replace("__PREFIX__", url_prefix.rstrip("/"))
        return Response(html, mimetype="text/html")

    # ---------------- surveys
    @bp.get("/api/surveys")
    def surveys():
        out = []
        for S in cx.survey_names():
            st = cx.state.status(S)
            out.append({"survey": S, "chips": {str(k): v for k, v in st["chips"].items()},
                        "recs": len(st["recs"]), "segs": len(st["segs"]), "job": _job_pub(st["job"]),
                        "failed": sum(1 for r in st["recs"].values() for p in r["phases"].values() if p["s"] == "failed")
                        + sum(1 for g in st["segs"].values() for p in g["phases"].values() if p["s"] == "failed"),
                        "last_run": (st["runs"][-1] if st["runs"] else None)})
        return etag(out)

    @bp.get("/api/surveys/next-number")
    def next_number():
        names = cx.survey_names()
        return jsonify({"next": (max([int(n[6:]) for n in names]) + 1) if names else 1})

    @bp.get("/api/surveys/<S>")
    def survey(S):
        need_survey(S)
        if S not in cx.survey_names():
            return err("Survey not found", 404)
        return etag(_api_status(cx.state.status(S)))

    @bp.get("/api/surveys/<S>/events")
    def events(S):
        need_survey(S)
        text, off = tail(cfg.log_dir(S) / "events.jsonl", int(request.args.get("offset", 0)))
        ev = []
        for line in text.splitlines():
            try:
                ev.append(json.loads(line))
            except ValueError:
                pass
        return jsonify({"events": ev[-300:], "offset": off})

    @bp.post("/api/surveys/<S>/rescan")
    def rescan(S):
        need_survey(S)
        cx.scanner.cache.pop(S, None)
        cx.scanner.memo = {k: v for k, v in cx.scanner.memo.items() if k[0] != S}
        return jsonify({"ok": True})

    @bp.get("/api/phases")
    def phases():
        return jsonify(PH.public(cfg))

    @bp.get("/api/insv")
    def insv():
        inbox = cfg.sdir("insv")
        used = {}
        for kind in ("done_insv", "ignored_insv"):
            parent = cfg.sdir(kind, "x").parent
            try:
                for d in os.scandir(parent):
                    if d.is_dir():
                        for f in os.scandir(d.path):
                            used.setdefault(f.name, []).append(d.name)
            except OSError:
                pass
        out = []
        try:
            for e in os.scandir(inbox):
                if e.is_file() and e.name.lower().endswith(".insv"):
                    s = e.stat()
                    out.append({"name": e.name, "size": s.st_size, "mtime": s.st_mtime,
                                "growing": time.time() - s.st_mtime < 15, "used_in": sorted(set(used.get(e.name, [])))})
        except OSError:
            pass
        return jsonify(sorted(out, key=lambda x: x["name"]))

    # ---------------- plan / execute
    @bp.post("/api/plan")
    def plan():
        req = request.get_json(force=True, silent=True) or {}
        try:
            pub, cores = planner.build(cx, req)
        except planner.Blocked as e:
            return jsonify({"blocked": True, "items": [{"blocked": str(e)}], "plan_id": None, "hash": None})
        pub["plan_id"] = cx.remember(req, pub, cores)
        return jsonify(pub)

    @bp.post("/api/execute")
    def execute():
        b = request.get_json(force=True, silent=True) or {}
        rec = cx.recall(b.get("plan_id"))
        if not rec or rec["hash"] != b.get("hash"):
            return err("Plan expired or stale; review again", 409)
        req = rec["req"]
        try:
            pub, cores = planner.build(cx, req)
        except planner.Blocked as e:
            return err(str(e), 409)
        if pub["hash"] != rec["hash"]:
            return err("State changed since preview; review again", 409)
        if pub["blocked"]:
            return err("Plan is blocked", 409)
        action = req["action"]

        if action == "delete":
            want = cores[0]["survey"] if len(cores) == 1 else "DELETE"
            if (b.get("confirm") or "").strip() != want:
                return err(f"Type {want} to confirm", 400)
            res = []
            for c in cores:
                paths = [cfg.base / p for p in c["clear"]]
                tid = trash.move_many(cfg, paths, label=f"delete {c['survey']} phases {c['phases']}")
                cx.scanner.cache.pop(c["survey"], None)
                res.append({"survey": c["survey"], "trash": tid, "paths": len(paths)})
            return jsonify({"deleted": res})

        jobs = []
        for c in cores:
            j, new = cx.jobs.create(
                key=cx.jobs.key({k: c[k] for k in ("survey", "phases", "units", "params")} | {"a": action}),
                survey=c["survey"], kind=action, phases=c["phases"], units=c["units"], params=c["params"],
                force=action != "create", prep={"clear": c["clear"], "moves": c["moves"]})
            jobs.append({"id": j["id"], "survey": j["survey"], "new": new})
        return jsonify({"jobs": jobs})

    # ---------------- jobs
    @bp.get("/api/jobs")
    def jobs():
        return etag([_job_pub(j) for j in cx.jobs.list(40)])

    @bp.get("/api/jobs/<jid>")
    def job(jid):
        if not re.match(r"^[\w\-]+$", jid):
            return err("bad id")
        j = cx.jobs.get(jid)
        return jsonify(_job_pub(j)) if j else err("not found", 404)

    @bp.get("/api/jobs/<jid>/log")
    def job_log(jid):
        if not re.match(r"^[\w\-]+$", jid):
            return err("bad id")
        d = cx.jobs.dir(jid)
        pre = ""
        off = int(request.args.get("offset", 0))
        if off == 0 and (d / "prep.log").exists():
            pre = (d / "prep.log").read_text(encoding="utf-8", errors="replace")
        text, off = tail(d / "stdout.log", off)
        return jsonify({"text": pre + text, "offset": off})

    @bp.post("/api/jobs/<jid>/cancel")
    def cancel(jid):
        if not re.match(r"^[\w\-]+$", jid):
            return err("bad id")
        try:
            return jsonify(_job_pub(cx.scheduler.cancel(jid)))
        except KeyError:
            return err("not found", 404)

    # ---------------- trash
    @bp.get("/api/trash")
    def trash_list():
        return jsonify(trash.listing(cfg))

    @bp.post("/api/trash/<tid>/restore")
    def trash_restore(tid):
        if not re.match(r"^[\w\-]+$", tid):
            return err("bad id")
        try:
            r = trash.restore(cfg, tid)
        except FileNotFoundError as e:
            return err(str(e), 404)
        cx.scanner.cache.clear()
        return jsonify(r)

    @bp.delete("/api/trash/<tid>")
    def trash_purge(tid):
        if not re.match(r"^[\w\-]+$", tid):
            return err("bad id")
        trash.purge(cfg, tid)
        return jsonify({"ok": True})

    return bp
