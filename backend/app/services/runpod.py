"""
RunPod service for GPU processing
"""
import httpx
import base64
from typing import Optional, Dict, Any
from app.config import get_settings

settings = get_settings()


class RunPodService:
    """Service for RunPod serverless GPU operations"""
    
    def __init__(self):
        self.api_key = settings.runpod_api_key
        self.endpoint_id = settings.runpod_endpoint_id
        self.base_url = f"https://api.runpod.ai/v2/{self.endpoint_id}"
        self._worker_gpus: Dict[str, str] = {}
        
    def _get_headers(self) -> Dict[str, str]:
        return {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json"
        }
    
    async def submit_avatar_job(
        self,
        photo_url: str,
        height: int,
        weight: Optional[int],
        gender: str,
        user_id: str
    ) -> Optional[str]:
        """
        Submit avatar creation job to RunPod
        Returns job_id if successful
        """
        payload = {
            "input": {
                "photo_url": photo_url,
                "height": height,
                "weight": weight,
                "gender": gender,
                "user_id": user_id,
            }
        }
        
        url = f"{self.base_url}/run"
        print(f"[RunPod] Submitting job to: {url}")
        print(f"[RunPod] Payload: {payload}")
        print(f"[RunPod] Headers: Authorization={'SET' if self.api_key else 'NOT SET'}")
        
        try:
            async with httpx.AsyncClient() as client:
                response = await client.post(
                    url,
                    json=payload,
                    headers=self._get_headers(),
                    timeout=30.0
                )
                
                print(f"[RunPod] Response status: {response.status_code}")
                print(f"[RunPod] Response body: {response.text[:500]}")
                
                if response.status_code == 200:
                    data = response.json()
                    job_id = data.get("id")
                    if job_id:
                        print(f"[RunPod] ✅ Job submitted successfully: {job_id}")
                        return job_id
                    else:
                        print(f"[RunPod] ⚠️  Response missing 'id' field: {data}")
                        return None
                else:
                    print(f"[RunPod] ❌ Submit error: {response.status_code}")
                    print(f"[RunPod] Response: {response.text}")
                    return None
        except Exception as e:
            print(f"[RunPod] ❌ Exception submitting job: {e}")
            import traceback
            traceback.print_exc()
            return None
    
    async def get_job_status(self, job_id: str) -> Dict[str, Any]:
        """
        Get status of a RunPod job
        Returns: {status, output, error}
        """
        try:
            async with httpx.AsyncClient() as client:
                response = await client.get(
                    f"{self.base_url}/status/{job_id}",
                    headers=self._get_headers(),
                    timeout=120.0  # large timeout — RunPod returns ~12MB of base64 files
                )
                
                if response.status_code != 200:
                    print(f"[RunPod] Status check failed: HTTP {response.status_code}")
                    return {"status": "ERROR", "error": f"HTTP {response.status_code}"}
                
                data = response.json()
                status = data.get("status", "UNKNOWN")
                output = data.get("output") or {}
                error = data.get("error")
                
                print(f"[RunPod] Job {job_id} status: {status}")
                if error:
                    print(f"[RunPod] Job {job_id} error: {error}")
                
                # RunPod's own clock: time waiting for a worker, and time the worker ran (ms).
                timing = {"queue_ms": data.get("delayTime"), "gpu_ms": data.get("executionTime"), "worker_id": data.get("workerId")}

                if status != "COMPLETED" or not output:
                    return {"status": status, "output": output, "error": error, "timing": timing}
                
                # Pipeline error (handler returned {"error": "..."})
                if output.get("error"):
                    return {"status": "COMPLETED", "output": output, "error": output["error"], "timing": timing}
                
                # Decode base64 files into bytes
                processed_output = {
                    "measurements": output.get("measurements", {}),
                    # Girths read from the photo by the avatar worker, next to the mesh set above
                    # (None from a worker that does not have the step). See avatar.choose_measurements.
                    "measurements_photo": output.get("measurements_photo"),
                    "measurements_photo_error": output.get("measurements_photo_error"),
                    "processing_time": output.get("processing_time_seconds"),
                    "timings": output.get("timings"),   # seconds per stage, from the GPU worker
                    "files_bytes": {},
                    "file_sizes": output.get("file_sizes", {}),
                }
                
                files_base64 = output.get("files_base64", {})
                if not files_base64 and output.get("avatar_glb_base64"):
                    files_base64 = {"avatar_glb": output["avatar_glb_base64"]}
                
                print(f"[RunPod] Decoding {len(files_base64)} files from base64...")
                for file_key, file_b64 in files_base64.items():
                    try:
                        processed_output["files_bytes"][file_key] = base64.b64decode(file_b64)
                    except Exception as e:
                        print(f"[RunPod] Failed to decode {file_key}: {e}")
                
                print(f"[RunPod] Decoded {len(processed_output['files_bytes'])} files, measurements: {len(processed_output['measurements'])} values")
                
                return {"status": "COMPLETED", "output": processed_output, "error": None, "timing": timing}
        except Exception as e:
            print(f"[RunPod] get_job_status exception: {e}")
            import traceback
            traceback.print_exc()
            return {"status": "IN_PROGRESS", "output": None, "error": None}
    
    async def submit_measure_job(self, endpoint_id: str, payload: Dict[str, Any]) -> Optional[str]:
        """Start one job on the measurement endpoint. Returns the job id, or None.

        The payload holds signed links to private photos, so it is never logged.
        """
        try:
            async with httpx.AsyncClient() as client:
                response = await client.post(
                    f"https://api.runpod.ai/v2/{endpoint_id}/run",
                    json={"input": payload},
                    headers=self._get_headers(),
                    timeout=30.0,
                )
            job_id = response.json().get("id") if response.status_code == 200 else None
            if not job_id:
                print(f"[RunPod] Measure submit failed: HTTP {response.status_code} {response.text[:200]}")
            return job_id
        except Exception as e:
            print(f"[RunPod] Measure submit exception: {e}")
            return None

    async def get_measure_job(self, endpoint_id: str, job_id: str) -> Dict[str, Any]:
        """Where a measurement job is: {status, output (the worker's dict, as sent), error, timing}."""
        try:
            async with httpx.AsyncClient() as client:
                response = await client.get(
                    f"https://api.runpod.ai/v2/{endpoint_id}/status/{job_id}",
                    headers=self._get_headers(),
                    timeout=60.0,
                )
            if response.status_code != 200:
                print(f"[RunPod] Measure status check failed: HTTP {response.status_code}")
                return {"status": "ERROR", "error": f"HTTP {response.status_code}"}
            data = response.json()
            return {
                "status": data.get("status", "UNKNOWN"),
                "output": data.get("output") or {},
                "error": data.get("error"),
                "timing": {"queue_ms": data.get("delayTime"), "gpu_ms": data.get("executionTime"), "worker_id": data.get("workerId")},
            }
        except Exception as e:
            # Same as get_job_status: a failed status call is "not known yet", never "failed".
            print(f"[RunPod] get_measure_job exception: {e}")
            return {"status": "IN_PROGRESS", "output": None, "error": None}

    async def worker_gpu(self, worker_id: Optional[str], endpoint_id: Optional[str] = None) -> Optional[str]:
        """Which GPU a worker of an endpoint runs on (e.g. "NVIDIA A40"), or None.
        `endpoint_id` defaults to the avatar endpoint.

        The endpoint draws from several GPU pools at very different prices, and a job's
        status only names the worker, so the cost of a job needs this lookup. A worker's
        GPU never changes, so answers are kept for the life of the process.
        """
        if not worker_id:
            return None
        if worker_id in self._worker_gpus:
            return self._worker_gpus[worker_id]
        query = "query{myself{endpoints{id pods{id machine{gpuTypeId}}}}}"
        try:
            async with httpx.AsyncClient() as client:
                response = await client.post(
                    "https://api.runpod.io/graphql",
                    json={"query": query},
                    headers=self._get_headers(),
                    timeout=20.0,
                )
            endpoints = (((response.json().get("data") or {}).get("myself") or {}).get("endpoints")) or []
            for endpoint in endpoints:
                if endpoint.get("id") != (endpoint_id or self.endpoint_id):
                    continue
                for pod in endpoint.get("pods") or []:
                    gpu = (pod.get("machine") or {}).get("gpuTypeId")
                    if pod.get("id") and gpu:
                        self._worker_gpus[pod["id"]] = gpu
        except Exception as e:
            print(f"[RunPod] Worker GPU lookup failed: {e}")
        return self._worker_gpus.get(worker_id)

    async def cancel_job(self, job_id: str) -> bool:
        """Cancel a running job"""
        async with httpx.AsyncClient() as client:
            response = await client.post(
                f"{self.base_url}/cancel/{job_id}",
                headers=self._get_headers(),
                timeout=30.0
            )
            return response.status_code == 200


# Mock service for development without RunPod
class MockRunPodService:
    """Mock RunPod service for local development"""
    
    async def submit_avatar_job(
        self,
        photo_url: str,
        height: int,
        weight: Optional[int],
        gender: str,
        user_id: str
    ) -> str:
        """Mock job submission - returns fake job ID"""
        import uuid
        return f"mock-{uuid.uuid4().hex[:8]}"
    
    async def get_job_status(self, job_id: str) -> Dict[str, Any]:
        """Mock job status - always returns completed with fake data"""
        return {
            "status": "COMPLETED",
            "output": {
                "avatar_url": "/models/avatar_with_tshirt_m.glb",
                "measurements": {
                    "chest": 102,
                    "waist": 83,
                    "hips": 96,
                    "inseam": 86,
                    "shoulder_width": 46,
                    "arm_length": 61,
                    "neck": 40,
                    "thigh": 61,
                    "torso_length": 58,
                }
            },
            "error": None
        }
    
    async def submit_measure_job(self, endpoint_id: str, payload: Dict[str, Any]) -> Optional[str]:
        import uuid
        return f"mock-{uuid.uuid4().hex[:8]}"

    async def get_measure_job(self, endpoint_id: str, job_id: str) -> Dict[str, Any]:
        """Mock measurement job: always finished, front photo only."""
        sizes = {"chest": 102.0, "waist": 83.0, "hips": 96.0, "thigh": 55.0, "bicep": 31.0, "leg_length": 80.0}
        return {
            "status": "COMPLETED",
            "output": {"measurements": sizes, "height_weight_only": sizes, "method": "front_only",
                       "checks": {"front": [{"ok": True, "reason": "ok", "message": "Photo accepted.", "numbers": {}}], "side": []},
                       "body": {"tpose_obj_base64": None}, "model_version": "mock", "notes": []},
            "error": None,
            "timing": {"queue_ms": 0, "gpu_ms": 0, "worker_id": None},
        }

    async def worker_gpu(self, worker_id: Optional[str], endpoint_id: Optional[str] = None) -> Optional[str]:
        return None

    async def cancel_job(self, job_id: str) -> bool:
        return True


# Use mock service if RunPod not configured
def get_runpod_service():
    api_key = settings.runpod_api_key
    endpoint_id = settings.runpod_endpoint_id
    
    print(f"[RunPod Service] Initializing...")
    print(f"[RunPod Service] API Key: {'SET' if api_key else 'NOT SET (using mock)'}")
    print(f"[RunPod Service] Endpoint ID: {endpoint_id if endpoint_id else 'NOT SET (using mock)'}")
    
    if api_key and endpoint_id:
        service = RunPodService()
        print(f"[RunPod Service] ✅ Using real RunPod service")
        print(f"[RunPod Service] Base URL: {service.base_url}")
        return service
    else:
        print("[RunPod Service] ⚠️  RunPod not configured - using MOCK service")
        print("[RunPod Service] ⚠️  Jobs will NOT be submitted to RunPod!")
        print("[RunPod Service] ⚠️  Set RUNPOD_API_KEY and RUNPOD_ENDPOINT_ID environment variables")
        return MockRunPodService()


runpod_service = get_runpod_service()
