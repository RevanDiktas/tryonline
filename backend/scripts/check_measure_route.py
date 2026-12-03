#!/usr/bin/env python3
"""Check /api/measure on both engines without RunPod, Supabase or a database.

Drives the real route through FastAPI's test client with a fake RunPod service and a fake
Supabase client.

  Flag off (RUNPOD_MEASURE_ENDPOINT_ID empty): the flow must be what it was. The same requests
    are also run against the route as it is at git HEAD and the answers and stored rows compared.
  Flag on: one job on the measurement worker; front + side with extra shots, side refused,
    front refused, missing weight, worker error, job failure, timeout, the switch flipped mid-request.

Run from backend/ (backend/venv is broken, so borrow its packages):
    PYTHONPATH=/Volumes/SanDisk/mvp_pipeline/backend/venv/lib/python3.13/site-packages \
        /usr/local/bin/python3.13 scripts/check_measure_route.py
"""
import base64
import copy
import json
import importlib.util
import os
import subprocess
import sys
import types
from datetime import datetime, timedelta, timezone
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))
# Nothing real may be reached from here: blank the credentials before the app modules load.
os.environ.update(RUNPOD_API_KEY="", RUNPOD_ENDPOINT_ID="", RUNPOD_MEASURE_ENDPOINT_ID="", MEASURE_API_KEYS="tester:key-1,other:key-2",
                  SUPABASE_URL="https://fake.supabase.invalid", SUPABASE_KEY="fake", SUPABASE_SERVICE_KEY="fake", SUPABASE_SERVICE_ROLE_KEY="fake")

from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

JPEG = b"\xff\xd8\xff\xe0" + b"0" * 64
KEY = {"X-API-Key": "key-1"}
OBJ = b"# SMPL-X, mm\nv 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 3\n"
passed = 0


def ok(condition, what):
    global passed
    if not condition:
        raise AssertionError(what)
    passed += 1
    print("  ok  ", what)


# ---------------------------------------------------------------- fakes
class FakeSupabase:
    """Just enough of the Supabase client: one table in a dict, one bucket in a dict."""
    def __init__(self):
        self.rows, self.files = {}, {}
        outer = self

        class Query:
            def __init__(self):
                self.op, self.payload, self.filters, self.n = None, None, [], None
            def insert(self, row): self.op, self.payload = "insert", row; return self
            def select(self, _): self.op = "select"; return self
            def update(self, changes): self.op, self.payload = "update", changes; return self
            def eq(self, k, v): self.filters.append((k, v)); return self
            def order(self, *a, **k): return self
            def limit(self, n): self.n = n; return self
            def execute(self):
                match = [r for r in outer.rows.values() if all(str(r.get(k)) == str(v) for k, v in self.filters)]
                if self.op == "insert":
                    row = copy.deepcopy(self.payload); row.setdefault("created_at", datetime.now(timezone.utc).isoformat())
                    for k in ("files", "measurements", "method", "actual", "actual_notes", "completed_at", "gpu_ms", "gpu_cost_usd"):
                        row.setdefault(k, {} if k == "files" else None)
                    outer.rows[row["id"]] = row; return types.SimpleNamespace(data=[row])
                if self.op == "update":
                    for r in match: r.update(copy.deepcopy(self.payload))
                    return types.SimpleNamespace(data=match)
                return types.SimpleNamespace(data=copy.deepcopy(match[: self.n] if self.n else match))

        class Bucket:
            def upload(self, path, data, options=None): outer.files[path] = bytes(data)
            def create_signed_url(self, path, seconds): return {"signedURL": f"https://signed.invalid/{path}?t={seconds}"}

        self.client = types.SimpleNamespace(table=lambda name: Query(), storage=types.SimpleNamespace(from_=lambda b: Bucket()))

    def get_photo_signed_url(self, path, seconds=3600):
        return f"https://signed.invalid/{path}?t={seconds}" if path in self.files else ""


class FakeRunPod:
    def __init__(self):
        self.avatar_jobs, self.measure_jobs, self.status, self.gpu_lookups = [], [], {}, []
    async def submit_avatar_job(self, **kw):
        # The route submits the views at the same time, so the order they arrive in varies from run
        # to run. Name the job after its view, and keep the list in a fixed order, so runs compare.
        self.avatar_jobs.append(kw); self.avatar_jobs.sort(key=lambda j: str(j.get("user_id")))
        return "avatar-2" if str(kw.get("user_id")).endswith("-side") else "avatar-1"
    async def get_job_status(self, job_id):
        return self.status.get(job_id, {"status": "IN_QUEUE", "output": None, "error": None, "timing": {}})
    async def submit_measure_job(self, endpoint_id, payload):
        self.measure_jobs.append((endpoint_id, payload)); return f"measure-{len(self.measure_jobs)}"
    async def get_measure_job(self, endpoint_id, job_id):
        return self.status.get(job_id, {"status": "IN_QUEUE", "output": {}, "error": None, "timing": {}})
    async def worker_gpu(self, worker_id, endpoint_id=None):
        self.gpu_lookups.append((worker_id, endpoint_id)); return "NVIDIA RTX A4000" if endpoint_id else "NVIDIA A40"


def load_route(source_path, name):
    spec = importlib.util.spec_from_file_location(name, source_path)
    module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
    return module


def client_for(module, endpoint_id=""):
    module.supabase_service, module.runpod_service = FakeSupabase(), FakeRunPod()
    module.settings.runpod_measure_endpoint_id = endpoint_id
    module.settings.measure_api_keys = "tester:key-1,other:key-2"
    module.limiter.enabled = False
    app = FastAPI(); app.state.limiter = module.limiter
    app.include_router(module.router, prefix="/api/measure")
    return TestClient(app), module.supabase_service, module.runpod_service


def photo(name="front.jpg"):
    return (name, JPEG, "image/jpeg")


TIMING = {"queue_ms": 1200, "gpu_ms": 4000, "worker_id": "w1"}
SIZES = {"chest": 101.74, "waist": 87.7, "hips": 102.3, "leg_length": 87.7, "thigh": 54.1, "height": 192.0}
PRIOR = {"chest": 102.6, "waist": 88.5, "hips": 102.2, "leg_length": 88.9, "thigh": 53.4, "height": 192.0}
GOOD = {"ok": True, "reason": "ok", "message": "Photo accepted.", "numbers": {"arms_clear_pct": 22.3}}
ARMS = {"ok": False, "reason": "arms_not_clear", "message": "Stand with your arms slightly away from your body and your legs slightly apart, facing the camera, hands empty.", "numbers": {}}
NOT_SIDE = {"ok": False, "reason": "not_side_view", "message": "This does not look like a side view. Turn 90 degrees so your side faces the camera, arms down by your sides.", "numbers": {}}


def worker_output(method="front_and_side", front=(GOOD,), side=(GOOD,), **more):
    out = {"measurements": dict(SIZES), "height_weight_only": dict(PRIOR), "method": method, "height_from_photo_cm": 191.2,
           "checks": {"front": list(front), "side": list(side)}, "body": {"tpose_obj_base64": base64.b64encode(OBJ).decode()},
           "model_version": "test@abc", "notes": ["A note for the tester."], "timings": {"total_s": 3.2}}
    out.update(more); return out


# ---------------------------------------------------------------- flag off
def old_flow(module, label):
    """The scenario both the working copy and git HEAD run with the switch off."""
    client, db, gpu = client_for(module, "")
    trace = []
    r = client.post("/api/measure", headers=KEY, files={"front": photo(), "side": photo("side.jpg"), "front_2": photo(), "side_3": photo()},
                    data={"height_cm": "180", "gender": "male", "label": "old flow", "front_pitch_deg": "3.5"})
    trace.append((r.status_code, sorted(r.json())))
    rid = r.json()["id"]
    trace.append(("stored", sorted(p.rsplit("/", 1)[-1] for p in db.files)))
    trace.append(("jobs", len(gpu.avatar_jobs), len(gpu.measure_jobs), [(j["height"], j["weight"], j["gender"], j["user_id"].replace(rid, "ID")) for j in gpu.avatar_jobs]))
    trace.append(("poll queued", {k: v for k, v in client.get(f"/api/measure/{rid}", headers=KEY).json().items() if k not in ("id", "created_at")}))
    done = lambda m, files=None: {"status": "COMPLETED", "error": None, "timing": TIMING,
                                  "output": {"measurements": m, "processing_time": 30.5, "files_bytes": files or {}}}
    gpu.status["avatar-1"] = done({"chest": 100.0, "waist": 80.0, "hips": 100.0}, {"tpose_mesh": OBJ})
    gpu.status["avatar-2"] = done({"chest": 104.0, "waist": 84.0})
    final = client.get(f"/api/measure/{rid}", headers=KEY).json()
    trace.append(("poll done", {k: v for k, v in final.items() if k not in ("id", "created_at", "completed_at")}))
    row = {k: v for k, v in db.rows[rid].items() if k not in ("id", "created_at", "completed_at", "updated_at")}
    row["views"] = {n: {k: (v if k != "photo_path" else v.replace(rid, "ID")) for k, v in view.items()} for n, view in row["views"].items()}
    row["files"] = {k: v.replace(rid, "ID") for k, v in row["files"].items()}
    trace.append(("row", row))
    trace.append(("no weight is fine", client.post("/api/measure", headers=KEY, files={"front": photo()}, data={"height_cm": "170", "gender": "female"}).status_code))
    trace.append(("bad key", client.get(f"/api/measure/{rid}", headers={"X-API-Key": "nope"}).status_code))
    trace.append(("other partner", client.get(f"/api/measure/{rid}", headers={"X-API-Key": "key-2"}).status_code))
    saved = client.post(f"/api/measure/{rid}/actual", headers=KEY, json={"actual": {"chest": 101.5}, "notes": "tape"}).json()
    trace.append(("actual", saved["actual"], saved["actual_notes"], sorted(saved)))
    trace.append(("list", [sorted(x) for x in client.get("/api/measure", headers=KEY).json()["requests"]][:1]))
    # Request ids are random: blank them (they also sit inside storage paths and signed links) so two runs compare.
    trace = json.loads(json.dumps(trace, default=str).replace(rid, "ID"))
    return trace, final


def main():
    import app.api.routes.measure as current

    print("\nFLAG OFF: the flow is what it was")
    trace, final = old_flow(current, "working copy")
    ok(final["status"] == "completed" and final["method"] == "mean_of_views", "two avatar jobs, combined as the mean of the views")
    ok(final["measurements"] == {"chest": 102.0, "waist": 82.0, "hips": 100.0, "height": 180.0}, "measurements are the old means, height as stated")
    ok("prior" not in final and "notes" not in final and "refused" not in final["views"]["front"], "no new fields in the answer")
    ok(trace[1] == ["stored", ["front.jpg", "side.jpg"]], "extra shots are not stored when the switch is off")
    ok(trace[2][1:3] == [2, 0], "nothing is sent to the measurement worker")
    ok(final["body"]["tpose_obj_url"] and "gpu_ms" not in final and "gpu_cost_usd" not in final, "body link present, cost not returned")
    head = subprocess.run(["git", "show", "HEAD:backend/app/api/routes/measure.py"], cwd=BACKEND, capture_output=True, text=True)
    if head.returncode == 0:
        tmp = BACKEND / "scripts" / "_measure_at_head.py"
        tmp.write_text(head.stdout)
        try:
            head_trace, _ = old_flow(load_route(tmp, "measure_at_head"), "git HEAD")
        finally:
            tmp.unlink()
        for mine, theirs in zip(trace, head_trace):
            if mine != theirs:
                print("  DIFFERS:", mine, "\n  AT HEAD:", theirs)
        ok(trace == head_trace, "answers, stored files, submitted jobs and the saved row are identical to the route at git HEAD")
    else:
        print("  skip  comparison with git HEAD (git not available)")

    print("\nFLAG ON: front + side with extra shots")
    client, db, gpu = client_for(current, "ep-measure")
    r = client.post("/api/measure", headers=KEY, data={"height_cm": "192", "weight_kg": "83", "gender": "male", "age": "34", "front_pitch_deg": "2.5", "side_pitch_deg": "-1"},
                    files={"front": photo(), "side": photo("side.jpg"), "front_2": photo("front_2.jpg"), "front_3": photo("front_3.jpg"), "side_2": photo("side_2.jpg")})
    ok(r.status_code == 200 and r.json()["status"] == "processing", "request accepted")
    rid = r.json()["id"]
    ok(sorted(p.rsplit("/", 1)[-1] for p in db.files) == ["front.jpg", "front_2.jpg", "front_3.jpg", "side.jpg", "side_2.jpg"]
       and all(p.startswith(f"partners/tester/{rid}/") for p in db.files), "every photo stored under partners/{partner}/{id}/")
    ok(len(gpu.measure_jobs) == 1 and not gpu.avatar_jobs, "one job on the measurement worker, none on the avatar endpoint")
    endpoint, payload = gpu.measure_jobs[0]
    ok(endpoint == "ep-measure" and payload["front_url"].endswith("front.jpg?t=3600") and payload["side_url"].endswith("side.jpg?t=3600")
       and len(payload["front_extra_urls"]) == 2 and len(payload["side_extra_urls"]) == 1, "payload has signed links for the main and extra shots")
    ok((payload["height_cm"], payload["weight_kg"], payload["gender"], payload["age"], payload["front_pitch_deg"], payload["side_pitch_deg"]) == (192.0, 83.0, "male", 34, 2.5, -1.0),
       "payload carries height, weight, gender, age and both tilts")
    queued = client.get(f"/api/measure/{rid}", headers=KEY).json()
    ok(queued["status"] == "processing" and queued["views"]["front"]["status"] == "queued" and queued["prior"] is None and queued["notes"] == [], "polling while queued")
    gpu.status["measure-1"] = {"status": "IN_PROGRESS", "output": {}, "error": None, "timing": {}}
    ok(client.get(f"/api/measure/{rid}", headers=KEY).json()["views"]["side"]["status"] == "processing", "polling while running")
    gpu.status["measure-1"] = {"status": "COMPLETED", "output": worker_output(), "error": None, "timing": TIMING}
    d = client.get(f"/api/measure/{rid}", headers=KEY).json()
    ok(d["status"] == "completed" and d["method"] == "front_and_side" and d["error"] is None, "completed, method front_and_side")
    ok(d["measurements"] == {"chest": 101.7, "waist": 87.7, "hips": 102.3, "leg_length": 87.7, "thigh": 54.1, "height": 192.0}, "combined measurements, one decimal, new key leg_length passed through")
    ok(d["prior"]["chest"] == 102.6 and d["notes"] == ["A note for the tester."], "prior and notes in the answer")
    ok(d["views"]["front"] == {"status": "completed", "measurements": None, "error": None, "refused": False} and d["views"]["side"]["status"] == "completed", "views completed; no per-view numbers when both were used")
    ok(d["body"]["tpose_obj_url"] and db.files[f"partners/tester/{rid}/body_tpose.obj"] == OBJ, "body mesh stored privately and linked")
    row = db.rows[rid]
    ok(row["gpu_ms"] == 4000 and row["views"]["front"]["gpu"] == "NVIDIA RTX A4000" and row["gpu_cost_usd"] == current.gpu_cost_usd(4000, "NVIDIA RTX A4000")
       and "cost_usd" not in row["views"]["side"], "GPU time and cost booked once, for one job")
    ok(gpu.gpu_lookups[-1] == ("w1", "ep-measure"), "GPU type looked up on the measurement endpoint")
    ok(not any(k in str(d) for k in ("gpu_ms", "cost_usd", "runpod_job_id", "photo_path", "endpoint")), "no cost, job id or storage path in the answer")
    ok(row["views"]["front"]["engine"] == "measure-v1" and row["views"]["front"]["pitch_deg"] == 2.5 and row["views"]["front"]["model_version"] == "test@abc", "engine, tilt and model version kept on the row")
    again = client.get(f"/api/measure/{rid}", headers=KEY).json()
    ok(again["measurements"] == d["measurements"] and len(gpu.gpu_lookups) == 1, "a later poll reads the saved row and asks RunPod nothing")
    saved = client.post(f"/api/measure/{rid}/actual", headers=KEY, json={"actual": {"chest": 110, "leg_length": 88}, "notes": "tape"}).json()
    ok(saved["actual"] == {"chest": 110.0, "leg_length": 88.0} and saved["prior"]["chest"] == 102.6, "tape measurements saved, answer keeps the new fields")

    def run(output=None, status="COMPLETED", files=None, error=None):
        client, db, gpu = client_for(current, "ep-measure")
        r = client.post("/api/measure", headers=KEY, data={"height_cm": "192", "weight_kg": "83", "gender": "male"}, files=files or {"front": photo(), "side": photo("side.jpg")})
        rid = r.json()["id"]
        gpu.status["measure-1"] = {"status": status, "output": output or {}, "error": error, "timing": TIMING}
        return client.get(f"/api/measure/{rid}", headers=KEY).json(), db.rows[rid], client, db, gpu, rid

    print("\nFLAG ON: side photo refused -> front only")
    d, row, *_ = run(worker_output(method="front_only", side=(NOT_SIDE,)))
    ok(d["status"] == "completed" and d["method"] == "front_only", "completed from the front photo")
    ok(d["views"]["side"] == {"status": "failed", "measurements": None, "error": NOT_SIDE["message"], "refused": True}, "side view failed with the worker's sentence for the tester")
    ok(d["views"]["front"]["measurements"] == d["measurements"], "front view carries the numbers when it was used alone")

    print("\nFLAG ON: front only, no side photo sent")
    d, row, *_ = run(worker_output(method="front_only", side=()), files={"front": photo()})
    ok(d["status"] == "completed" and list(d["views"]) == ["front"] and d["method"] == "front_only", "one view, completed")

    print("\nFLAG ON: front photo refused -> failed with the message")
    d, row, *_ = run({"error": ARMS["message"], "reason": "arms_not_clear", "checks": {"front": [ARMS]}, "model_version": "test@abc", "notes": [], "timings": {"total_s": 1.0}})
    ok(d["status"] == "failed" and d["error"] == ARMS["message"] and d["measurements"] is None, "request failed with the check's message, no measurements")
    ok(d["views"]["front"]["refused"] is True and d["views"]["front"]["error"] == ARMS["message"] and d["views"]["side"]["status"] == "skipped", "front marked refused, side skipped")
    ok(d["body"]["tpose_obj_url"] is None and row["gpu_ms"] == 4000 and row["gpu_cost_usd"] > 0, "no body; the GPU time is still booked")

    print("\nFLAG ON: front photo refused, in the shape RunPod really sends it (seen on the endpoint 2026-11-20)")
    # RunPod turns a worker answer that has "error" into status FAILED, with the sentence on the job and the rest in output.
    d, row, *_ = run({"reason": "arms_not_clear", "checks": {"front": [ARMS]}, "model_version": "test@abc", "notes": [], "timings": {"total_s": 1.0}, "build": "v0.1"},
                     status="FAILED", error=ARMS["message"])
    ok(d["status"] == "failed" and d["error"] == ARMS["message"] and d["measurements"] is None, "request failed with the check's message, not the generic one")
    ok(d["views"]["front"]["refused"] is True and d["views"]["front"]["error"] == ARMS["message"] and d["views"]["side"]["status"] == "skipped", "front marked refused, side skipped")
    d, row, *_ = run({"reason": "internal_error", "traceback": "Traceback ...", "build": "v0.1"}, status="FAILED", error="measure failed: RuntimeError('CUDA out of memory')")
    ok(d["status"] == "failed" and d["error"] == "The measurement could not be completed. Please try again." and "CUDA" in row["views"]["front"]["error"] and "Traceback" not in str(d),
       "a worker crash in that shape still gives the plain message")

    print("\nFLAG ON: head or feet cut off -> the worker asks for a new photo (handler STREET_CUT, build v0.3-street)")
    FEET = "Your feet are cut off at the bottom of the photo. Step back so your whole body is in the picture, head to feet."
    STAND = "Stand up straight, facing the camera."
    GOOD_F = {**GOOD, "failed": []}
    SIDE_CUT = {"ok": False, "reason": "cut_off_bottom", "message": FEET, "failed": ["cut_off_bottom"], "numbers": {}}
    FRONT_HARMLESS = {"ok": False, "reason": "not_standing", "message": STAND, "failed": ["not_standing"], "numbers": {}}
    for title, front_check in (("side cut off, front fine", GOOD_F), ("front fails a harmless check, side cut off", FRONT_HARMLESS)):
        d, row, *_ = run({"reason": "cut_off_bottom", "checks": {"front": [front_check], "side": [SIDE_CUT]}, "notes": [], "timings": {"total_s": 2.0}, "build": "v0.3-street"},
                         status="FAILED", error="Side photo: " + FEET)
        ok(d["status"] == "failed" and d["error"] == "Side photo: " + FEET and d["measurements"] is None, f"{title}: request failed with the worker's sentence, naming the side photo")
        ok(d["views"]["side"] == {"status": "failed", "measurements": None, "error": FEET, "refused": True}, f"{title}: side refused with the cut-off sentence")
        ok(d["views"]["front"]["status"] == "skipped" and not d["views"]["front"]["refused"] and d["views"]["front"]["error"] is None, f"{title}: front skipped, its harmless check not shown")
    d, row, *_ = run({"error": "Front photo: " + FEET, "reason": "cut_off_bottom", "checks": {"front": [SIDE_CUT], "side": [GOOD_F]}, "notes": [], "timings": {"total_s": 2.0}})
    ok(d["views"]["front"]["refused"] is True and d["views"]["front"]["error"] == FEET and d["views"]["side"]["status"] == "skipped", "front cut off: front refused, side skipped")

    print("\nFLAG ON: missing weight -> 400")
    client, db, gpu = client_for(current, "ep-measure")
    r = client.post("/api/measure", headers=KEY, data={"height_cm": "180", "gender": "male"}, files={"front": photo()})
    ok(r.status_code == 400 and "weight" in r.json()["detail"].lower() and not db.files and not gpu.measure_jobs and not db.rows, "400 with a plain message; nothing stored, nothing submitted")

    print("\nFLAG ON: the worker reports an error")
    d, row, *_ = run({"error": "measure failed: RuntimeError('CUDA out of memory')", "reason": "internal_error", "traceback": "Traceback ..."})
    ok(d["status"] == "failed" and d["error"] == "The measurement could not be completed. Please try again.", "request failed with a plain message")
    ok("CUDA" in row["views"]["front"]["error"] and "Traceback" not in str(d), "the worker's own error is kept on the row, the traceback is not passed on")

    print("\nFLAG ON: the job itself fails, or never finishes")
    d, row, *_ = run(status="FAILED", error="worker exited with exit code 1")
    ok(d["status"] == "failed" and d["views"]["front"]["status"] == "failed" and d["views"]["side"]["status"] == "failed", "RunPod FAILED -> request failed")
    d, row, client, db, gpu, rid = run(status="IN_QUEUE")
    ok(d["status"] == "processing", "still queued inside the time limit")
    db.rows[rid]["created_at"] = (datetime.now(timezone.utc) - timedelta(seconds=current.VIEW_TIMEOUT_SECONDS + 5)).isoformat()
    d = client.get(f"/api/measure/{rid}", headers=KEY).json()
    ok(d["status"] == "failed" and db.rows[rid]["views"]["front"]["error"] == "Timed out waiting for the GPU", "past the time limit -> failed, timeout recorded")

    print("\nFLAG ON: the worker cannot be reached, or returns nothing useful")
    client, db, gpu = client_for(current, "ep-measure")
    async def no_job(endpoint_id, payload): return None
    gpu.submit_measure_job = no_job
    r = client.post("/api/measure", headers=KEY, data={"height_cm": "180", "weight_kg": "80", "gender": "male"}, files={"front": photo()})
    ok(r.status_code == 502 and list(db.rows.values())[0]["status"] == "failed", "submit refused -> 502 and the row is saved as failed")
    d, row, *_ = run({"measurements": {}, "checks": {"front": [GOOD]}})
    ok(d["status"] == "failed", "completed job without measurements -> failed")

    print("\nSWITCH FLIPPED MID-REQUEST")
    client, db, gpu = client_for(current, "ep-measure")
    rid = client.post("/api/measure", headers=KEY, data={"height_cm": "192", "weight_kg": "83", "gender": "male"}, files={"front": photo()}).json()["id"]
    current.settings.runpod_measure_endpoint_id = ""                       # switched back while the job runs
    gpu.status["measure-1"] = {"status": "COMPLETED", "output": worker_output(method="front_only", side=()), "error": None, "timing": TIMING}
    d = client.get(f"/api/measure/{rid}", headers=KEY).json()
    ok(d["status"] == "completed" and gpu.gpu_lookups[-1] == ("w1", "ep-measure"), "a request started on the worker finishes on the worker after the switch is turned off")
    r = client.post("/api/measure", headers=KEY, data={"height_cm": "180", "gender": "male"}, files={"front": photo()})
    ok(r.status_code == 200 and len(gpu.avatar_jobs) == 1, "and the next request is back on the avatar endpoint, weight optional again")

    print(f"\nALL {passed} CHECKS PASSED")


if __name__ == "__main__":
    main()
