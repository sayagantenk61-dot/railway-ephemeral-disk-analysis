#!/usr/bin/env python3
"""Re-measure the probe service AFTER a persistent volume was attached.

The probe image was quietened (the old one printed every lsblk device and hit
Railway's 500 logs/sec per-replica cap, which dropped the df lines we needed).

This script:
  1. triggers a fresh deploy of the probe service,
  2. waits for SUCCESS,
  3. pulls the deployment log and extracts the df / mount / stat lines,
  4. prints a side-by-side comparison against the pre-volume run.
"""
import importlib.util
import pathlib
import re
import sys
import time

spec = importlib.util.spec_from_file_location("d", "/home/container/work/artex-deploy/deploy.py")
D = importlib.util.module_from_spec(spec)
spec.loader.exec_module(D)

TOKEN = pathlib.Path("/home/container/work/artex-deploy/secrets/railway.token").read_text().strip()
PROJECT = "f34c5589-797c-4fd1-887a-532e3deb7788"
ENV = "788481fa-99d2-460c-8ec3-56f6ed6738c9"
SVC = "diskprobe-new"

DEPLOY_SVC = ("mutation($environmentId:String!,$serviceId:String!){ "
              "serviceInstanceDeploy(environmentId:$environmentId, serviceId:$serviceId) }")
DEPLOYMENTS_Q = ("query($p:String!,$e:String!,$s:String!){ "
                 "deployments(first: 3, input:{projectId:$p, environmentId:$e, serviceId:$s}){ "
                 "edges{ node{ id status createdAt meta } } } }")
LOGS_Q = "query($d:String!){ deploymentLogs(deploymentId:$d){ message timestamp severity } }"


def gql(q, v=None):
    return D.gql(q, v, TOKEN)


def find_service():
    r = gql("query { projects { edges { node { id services { edges { node { id name } } } } } } }")
    for pe in r["data"]["projects"]["edges"]:
        if pe["node"]["id"] != PROJECT:
            continue
        for se in pe["node"]["services"]["edges"]:
            if se["node"]["name"] == SVC:
                return se["node"]["id"]
    return None


sid = find_service()
print("service:", SVC, sid)
if not sid:
    sys.exit(1)

r = gql(DEPLOY_SVC, {"environmentId": ENV, "serviceId": sid})
if r.get("errors"):
    print("deploy ERR:", str(r["errors"])[:300]); sys.exit(1)
print("deploy triggered")

dep = None
for _ in range(120):
    time.sleep(5)
    rr = gql(DEPLOYMENTS_Q, {"p": PROJECT, "e": ENV, "s": sid})
    if rr.get("errors"):
        continue
    edges = rr["data"]["deployments"]["edges"]
    if not edges:
        continue
    dep = edges[0]["node"]
    if dep["status"] in ("SUCCESS", "FAILED", "CRASHED", "REMOVED"):
        break

if not dep:
    print("no deployment"); sys.exit(1)
meta = dep.get("meta") or {}
print(f"deployment={dep['id']} status={dep['status']}")
print(f"  deployRuntime   = {meta.get('deployRuntime')}")
print(f"  vmImageDeploy  = {meta.get('vmImageDeploy')}")
print(f"  volumeMounts   = {meta.get('volumeMounts')}")
print(f"  vmFlagRemoved  = {meta.get('vmFlagRemoved')}")

lg = gql(LOGS_Q, {"d": dep["id"]})
msgs = [e.get("message") or "" for e in (lg.get("data") or {}).get("deploymentLogs") or []]
text = "\n".join(msgs)
pathlib.Path("/home/container/work/artex-deploy/probe_logs_quiet_after_volume.txt").write_text(text)

KEEP = re.compile(r"Filesystem|/proc/self/fd|/dev/zd|overlay|ext4|vdc|zram|Booting|Blocks:|Mounted on|^overlay")
print("\n--- extracted lines ---")
for ln in msgs:
    if KEEP.search(ln):
        print("   ", ln[:200])

print("\n--- INTERPRETATION ---")
root_line = next((l for l in msgs if l.rstrip().endswith(" /")), "")
print("root fs line:", root_line or "(not found)")
if "25G" in text and "25G" in (root_line or ""):
    print("=> STILL 25 GB (VM runtime)")
elif "2.9T" in text or "T " in text:
    print("=> LARGE overlay (legacy stacker)")
