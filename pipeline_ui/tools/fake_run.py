"""MOCK pipeline process (stands in for run.py until the Recorder exists). Same CLI contract:
--survey N --phases 0,1 --only P=a,b (repeat) --force --param P.k=v (repeat)
Writes logs/survey<N>/survey.json (schema 1 overlay), events.jsonl and <job>/heartbeat."""
import argparse
import json
import os
import shutil
import time
from pathlib import Path


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--survey", required=True)
    ap.add_argument("--phases", required=True)
    ap.add_argument("--only", action="append", default=[])
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--param", action="append", default=[])
    ap.add_argument("--base", required=True)
    ap.add_argument("--root", required=True)
    a = ap.parse_args()
    S = f"survey{a.survey}"
    base, root = Path(a.base), Path(a.root)
    ld = root / "logs" / S
    ld.mkdir(parents=True, exist_ok=True)
    jd = Path(os.environ.get("PIPELINE_JOB_DIR", ld))
    P = [int(x) for x in a.phases.split(",")]
    only = {int(k): v.split(",") for k, v in (o.split("=", 1) for o in a.only)}
    ov_path = ld / "survey.json"
    ov = json.loads(ov_path.read_text()) if ov_path.exists() else {"schema": 1, "survey": S, "recordings": {}, "segments": {}, "runs": []}
    run = {"id": f"r{len(ov['runs']) + 1}", "phases": P, "started": time.time(), "result": "running"}
    ov["runs"].append(run)

    def save():
        tmp = ov_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(ov))
        os.replace(tmp, ov_path)
        (jd / "heartbeat").write_text(str(time.time()))

    def ev(t, **k):
        with open(ld / "events.jsonl", "a") as f:
            f.write(json.dumps({"ts": time.time(), "run": run["id"], "type": t, **k}) + "\n")

    def setst(kind, name, p, status, err=None):
        d = ov[kind].setdefault(name, {"phases": {}})
        d["phases"][str(p)] = {"status": status, **({"error": err} if err else {})}
        save()

    d = lambda k, *x: base.joinpath(k, S, *x)
    inbox = base / "insv"

    def segs_of(rec):
        s = base / "surveyed" / S
        return sorted(x.name for x in s.iterdir() if x.is_dir() and x.name.startswith(rec + "_")) if s.exists() else []

    failed = set()
    ev("run_start", phases=P, only=only)
    save()
    for p in P:
        ev("phase_start", phase=p)
        toks = only.get(p)
        if toks is None:
            toks = [x.stem for x in (inbox.glob("*.insv"))] if p == 0 else \
                   sorted(x.stem for x in d("videos").glob("*.mp4")) if p <= 2 else None
        units = []
        for t in toks or []:
            units += segs_of(t[4:]) if t.startswith("rec:") else [t]
        for u in units:
            if any(u == f or u.startswith(f + "_") for f in failed):
                ev("unit_skipped", phase=p, unit=u, msg="earlier phase failed")
                continue
            kind = "recordings" if p <= 2 else "segments"
            setst(kind, u, p, "running")
            ev("unit_start", phase=p, unit=u)
            time.sleep(0.4)
            try:
                if p == 0:
                    src = inbox / f"{u}.insv"
                    if not src.exists():
                        raise RuntimeError("insv missing in inbox")
                    if "BAD" in u:
                        d("ignored/insv").mkdir(parents=True, exist_ok=True)
                        shutil.move(src, d("ignored/insv", f"{u}.insv"))
                        raise RuntimeError("converter returned error")
                    d("videos").mkdir(parents=True, exist_ok=True)
                    d("videos", f"{u}.mp4").write_bytes(b"mp4")
                    d("done_insv").mkdir(parents=True, exist_ok=True)
                    shutil.move(src, d("done_insv", f"{u}.insv"))
                elif p == 1:
                    if "NOGPS" in u:
                        d("ignored/noGPS").mkdir(parents=True, exist_ok=True)
                        shutil.move(d("videos", f"{u}.mp4"), d("ignored/noGPS", f"{u}.mp4"))
                        raise RuntimeError("no GPS data for video")
                    d("gps_tracks").mkdir(parents=True, exist_ok=True)
                    d("gps_tracks", f"{u}.json").write_text("{}")
                elif p == 2:
                    d("cleaned_json").mkdir(parents=True, exist_ok=True)
                    d("cleaned_json", f"{u}.json").write_text("{}")
                    for i in (1, 2):
                        sd = d("surveyed", f"{u}_{i:03d}")
                        sd.mkdir(parents=True, exist_ok=True)
                        for n in range(6):
                            (sd / f"f{n:04d}.jpg").write_bytes(b"x")
                elif p == 3:
                    pd = d("processed", u)
                    (pd / "frames").mkdir(parents=True, exist_ok=True)
                    for n in range(6):
                        (pd / "frames" / f"f{n:04d}.jpg").write_bytes(b"x")
                    (pd / f"{u}.json").write_text(json.dumps({"frames": [f"f{n:04d}.jpg" for n in range(6)]}))
                elif p == 4:
                    for folder in (d("surveyed", u), d("processed", u, "frames")):
                        if folder.exists():
                            for f in folder.glob("*.jpg"):
                                f.rename(f.with_suffix(".webp"))
                    jp = d("processed", u, f"{u}.json")
                    if jp.exists():
                        jp.write_text(jp.read_text().replace(".jpg", ".webp"))
                setst(kind, u, p, "done")
                ev("unit_done", phase=p, unit=u)
            except Exception as e:
                failed.add(u)
                setst(kind, u, p, "failed", str(e))
                ev("unit_failed", phase=p, unit=u, level="error", msg=str(e))
                print(f"[FAIL] phase {p} {u}: {e}", flush=True)
                continue
            print(f"[ok] phase {p} {u}", flush=True)
        ev("phase_end", phase=p)
    run.update(ended=time.time(), result="ok")
    ev("run_end")
    save()


if __name__ == "__main__":
    main()
