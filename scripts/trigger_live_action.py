import urllib.request
import json
import time
import subprocess
import sys

# Get GitHub token from git credentials
p = subprocess.Popen(["git", "credential", "fill"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
stdout, _ = p.communicate("protocol=https\nhost=github.com\n")
token = ""
for line in stdout.splitlines():
    if line.startswith("password="):
        token = line.split("=", 1)[1].strip()

if not token:
    print("Could not retrieve GitHub token from git credentials.")
    sys.exit(1)

repo = "Ayyussh/aura-nse-pro"
workflow_id = "market_automation.yml"

headers = {
    "Authorization": f"Bearer {token}",
    "Accept": "application/vnd.github.v3+json",
    "User-Agent": "AURA-CLI",
}

# 1. Trigger workflow_dispatch
url = f"https://api.github.com/repos/{repo}/actions/workflows/{workflow_id}/dispatches"
payload = {
    "ref": "main",
    "inputs": {
        "mode": "premarket",
        "limit": "50",
        "force": "true",
    }
}

print(f"Triggering workflow dispatch on {repo} -> {workflow_id} (mode=premarket, limit=50, force=true)...")
req = urllib.request.Request(url, data=json.dumps(payload).encode(), headers=headers, method="POST")
try:
    with urllib.request.urlopen(req) as resp:
        if resp.status == 204:
            print("Successfully requested workflow run (HTTP 204 No Content).")
except Exception as e:
    print(f"Error triggering workflow: {e}")
    sys.exit(1)

# 2. Wait for the new run to appear
print("Polling for newly queued run...")
time.sleep(4)
run_id = None
for _ in range(12):
    runs_url = f"https://api.github.com/repos/{repo}/actions/runs?event=workflow_dispatch&per_page=5"
    runs_req = urllib.request.Request(runs_url, headers=headers)
    with urllib.request.urlopen(runs_req) as r_resp:
        runs_data = json.loads(r_resp.read().decode())
        for r in runs_data.get("workflow_runs", []):
            if r["status"] in ("queued", "in_progress") or (time.time() - time.mktime(time.strptime(r["created_at"], "%Y-%m-%dT%H:%M:%SZ")) < 120):
                run_id = r["id"]
                print(f"Found active run #{r['run_number']} (ID: {run_id})")
                print(f"URL: {r['html_url']}")
                break
    if run_id:
        break
    time.sleep(3)

if not run_id:
    print("Could not locate newly queued run within timeout.")
    sys.exit(1)

# 3. Monitor run until completion
print("\n--- Streaming Live GitHub Action Progress ---")
prev_status = None
for _ in range(80):  # up to ~6-8 minutes
    time.sleep(5)
    r_url = f"https://api.github.com/repos/{repo}/actions/runs/{run_id}"
    req = urllib.request.Request(r_url, headers=headers)
    with urllib.request.urlopen(req) as resp:
        run_info = json.loads(resp.read().decode())
        status = run_info["status"]
        conclusion = run_info.get("conclusion")
        
        # Also check jobs & steps
        j_url = f"https://api.github.com/repos/{repo}/actions/runs/{run_id}/jobs"
        j_req = urllib.request.Request(j_url, headers=headers)
        with urllib.request.urlopen(j_req) as j_resp:
            j_data = json.loads(j_resp.read().decode())
            for j in j_data.get("jobs", []):
                steps = j.get("steps", [])
                active_steps = [s["name"] for s in steps if s.get("status") == "in_progress"]
                done_steps = [s["name"] for s in steps if s.get("conclusion") == "success"]
                fail_steps = [s["name"] for s in steps if s.get("conclusion") == "failure"]
                cur_step_str = active_steps[0] if active_steps else (done_steps[-1] if done_steps else "Initializing")
                print(f"[{time.strftime('%H:%M:%S')}] Status: {status} | Job: {j['name']} | Current: {cur_step_str} | Completed: {len(done_steps)}/{len(steps)}")
                if fail_steps:
                    print(f"   FAILED STEPS: {fail_steps}")

        if status == "completed":
            print(f"\n🎉 Workflow Run #{run_info['run_number']} Finished!")
            print(f"Final Conclusion: {conclusion.upper() if conclusion else 'UNKNOWN'}")
            print(f"Run URL: {run_info['html_url']}")
            break
