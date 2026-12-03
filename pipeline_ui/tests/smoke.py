import json, sys, time
from pipeline_ui.app import make_app

app = make_app("/tmp/pui_demo/data", "/tmp/pui_demo/root", mock=True)
c = app.test_client()
J = lambda r: r.get_json()

def plan(**k):
    r = J(c.post("/pipeline/api/plan", json=k)); return r

s = J(c.get("/pipeline/api/surveys"))
for x in s: print(x["survey"], {k: v["s"] for k, v in x["chips"].items()}, x["recs"], x["segs"], "failed", x["failed"])
d = J(c.get("/pipeline/api/surveys/survey2"))
for g in d["segments"]: print(" ", g["name"], {k: v["s"] for k, v in g["phases"].items()})
for r in d["recordings"]: print(" R", r["name"], {k: v["s"] for k, v in r["phases"].items()})

# range rule: ask phase 3 + 4 on a seg of survey2 ; ask 4 only on seg lacking detection -> backward extension
p = plan(action="reprocess", selection=[{"survey": "survey2", "segments": ["VID_20260503_0000_00_001_002"]}], phases=[4])
print("P4 on seg w/o json:", p["items"][0].get("phases"), p["items"][0].get("auto_added"), p["items"][0].get("blocked"))
p = plan(action="reprocess", selection=[{"survey": "survey2", "segments": ["VID_20260503_0000_00_001_001"]}], phases=[1])
it = p["items"][0]; print("P1 on seg:", it["phases"], it["auto_added"], [w["msg"] for w in it["warnings"]], it["notes"])
p = plan(action="reprocess", selection=[{"survey": "survey2"}], phases=[0, 2])
print("gap fill 0,2 ->", p["items"][0].get("phases"), p["items"][0].get("blocked"))
p = plan(action="resume_stopped", selection=[{"survey": "survey2"}])
it = p["items"][0]; print("resume stopped:", it.get("phases"), [(s["phase"], s["units"]) for s in it.get("steps", [])], it.get("blocked"))
p = plan(action="delete", selection=[{"survey": "survey3"}], phases=[2])
it = p["items"][0]; print("delete from 2:", it["phases"], it["clear_total"], it["files_total"], it["notes"])
p = plan(action="create", phases=[0,1,2,3,4], options={"survey_no": "4", "insv": ["VID_20260601_0800_00_001.insv","VID_20260601_0800_00_002.insv"]})
print("create:", p["items"][0].get("phases"), p["items"][0].get("blocked"))
p = plan(action="create", phases=[1], options={"survey_no": "4", "insv": ["VID_20260601_0800_00_001.insv"]}); print("create@1:", p["items"][0].get("blocked"))
p = plan(action="create", phases=[0], options={"survey_no": "2", "insv": ["VID_20260601_0800_00_001.insv"]}); print("create dup:", p["items"][0].get("blocked"))
p = plan(action="create", phases=[0], options={"survey_no": "9", "insv": ["VID_20260601_1000_00_COPYING.insv"]}); print("create growing:", p["items"][0].get("blocked"))
print("insv:", [(x["name"][-14:], x["growing"]) for x in J(c.get("/pipeline/api/insv"))])

# execute create end-to-end with the mock runner
p = plan(action="create", phases=[0,1,2,3,4], options={"survey_no": "4", "insv": ["VID_20260601_0800_00_001.insv","VID_20260601_0830_00_BAD.insv","VID_20260601_0900_00_NOGPS.insv"]})
e = J(c.post("/pipeline/api/execute", json={"plan_id": p["plan_id"], "hash": p["hash"]})); print("exec:", e)
jid = e["jobs"][0]["id"]
for _ in range(60):
    time.sleep(1); j = J(c.get(f"/pipeline/api/jobs/{jid}"))
    st = J(c.get("/pipeline/api/surveys/survey4"))
    print(" ", j["status"], {k: v["s"] for k, v in st["chips"].items()})
    if j["status"] not in ("queued", "running"): break
print(J(c.get(f"/pipeline/api/jobs/{jid}/log"))["text"][-400:])
# stale / dup
print("stale:", c.post("/pipeline/api/execute", json={"plan_id": p["plan_id"], "hash": "x"}).status_code)
# resume where it stopped on survey4 (BAD and NOGPS failed)
p = plan(action="resume_stopped", selection=[{"survey": "survey4"}]); it = p["items"][0]
print("resume s4:", it.get("phases"), [(s["phase"], s["units"]) for s in it.get("steps", [])], it.get("notes"), it.get("blocked"))
# ETag
r = c.get("/pipeline/api/surveys"); r2 = c.get("/pipeline/api/surveys", headers={"If-None-Match": r.headers["ETag"]}); print("etag:", r2.status_code)
# traversal
print("trav:", c.get("/pipeline/api/surveys/..%2Fx").status_code, J(c.post("/pipeline/api/plan", json={"action":"reprocess","phases":[3],"selection":[{"survey":"survey2","segments":["../../x"]}]}))["items"])
