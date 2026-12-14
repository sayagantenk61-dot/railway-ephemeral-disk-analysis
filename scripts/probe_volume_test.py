#!/usr/bin/env python3
"""DECISIVE TEST: does attaching a PERSISTENT VOLUME restore the large overlay?

Hypothesis (derived from the field survey):
  Railway's newer "VM" deploy runtime (deployRuntime:"vm", vmImageDeploy:true)
  hands the container a private 25 GB disk. A service with a persistent volume
  cannot run in VM mode -> Railway strips the vm flag
  (vmFlagRemoved:{feature:"volume"}) -> falls back to the legacy container
  stack -> rootfs is an overlay on the HOST node disk (2.9 TB).

Test: take the throwaway probe service in the NEW workspace, attach a volume
at /root, redeploy, and re-read `df -h /` from the container's own boot log.
If the overlay jumps from 25G back to ~2.9T, the hypothesis is confirmed and
we have the recipe for the operator's "new VPS with 2 TB overlay".
"""
import importlib.util
import json
import pathlib
import sys
import time

spec = importlib.util.spec_from_file_location("d", "/home/container/work/artex-deploy/deploy.py")
D = importlib.util.module_from_spec(spec)
spec.loader.exec_module(D)

TOKEN = pathlib.Path("/home/container/work/artex-deploy/secrets/railway.token").read_text().strip()
PROJECT = "f34c5589-797c-4fd1-887a-532e3deb7788"   # artex-lab (NEW workspace)
ENV = "788481fa-99d2-460c-8ec3-56f6ed6738c9"        # production
SVC_NAME = "diskprobe-new"
MOUNT = "/root"

CREATE_SVC = """
mutation($input: ServiceCreateInput!) { serviceCreate(input: $input) { id name } }
"""
VOLUME_CREATE = """
mutation($input: VolumeCreateInput!) { volumeCreate(input: $input) { id name } }
"""
DEPLOY_SVC = """
mutation($environmentId:String!,$serviceId:String!) {
  serviceInstanceDeploy(environmentId:$environmentId, serviceId:$serviceId)
}
"""
DEPLOYMENTS_Q = """
query($p:String!,$e:String!,$s:String!) {
  deployments(first: 3, input: {projectId:$p, environmentId:$e, serviceId:$s}) {
    edges { node { id status createdAt meta } }
  }
}
"""
LOGS_Q = """
query($d:String!) { deploymentLogs(deploymentId: $d) { message timestamp severity } }
"""
VOLUMES_Q = """
query($p:String!) { project(id:$p) { volumes { id name } } }
"""


def gql(q, v=None):
    return D.gql(q, v, TOKEN)


def find_service():
    r = gql("query { projects { edges { node { id services { edges { node { id name } } } } } } }")
    for pe in r["data"]["projects"]["edges"]:
        if pe["node"]["id"] != PROJECT:
            continue
        for se in pe["node"]["services"]["edges"]:
            if se["node"]["name"] == SVC_NAME:
                return se["node"]["id"]
    return None


def volumes():
    r = gql(VOLUMES_Q, {"p": PROJECT})
    if r.get("errors"):
        return []
    return (r["data"]["project"] or {}).get("volumes") or []


def deploy_and_read(sid, tag):
    dr = gql(DEPLOY_SVC, {"environmentId": ENV, "serviceId": sid})
    if dr.get("errors"):
        print("  deploy ERR:", str(dr["errors"])[:300]); return None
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
        print("  no deployment")
        return None
    print(f"  [{tag}] deployment={dep['id']} status={dep['status']}")
    meta = dep.get("meta") or {}
    print(f"  [{tag}] deployRuntime={meta.get('deployRuntime')} "
          f"vmImageDeploy={meta.get('vmImageDeploy')} "
          f"volumeMounts={meta.get('volumeMounts')} "
          f"vmFlagRemoved={meta.get('vmFlagRemoved')}")
    lg = gql(LOGS_Q, {"d": dep["id"]})
    lines = []
    for e in (lg.get("data") or {}).get("deploymentLogs") or []:
        lines.append(e.get("message") or "")
    text = "\n".join(lines)
    for ln in lines:
        if any(k in ln for k in ("overlay", "/proc/self/fd", "Filesystem", "vdc", "zram", "Booting", "MARKER")):
            print(f"    | {ln}")
    return text


sid = find_service()
print("service:", SVC_NAME, sid)
if not sid:
    print("FATAL: service not found"); sys.exit(1)

print("\n### STEP 1 — BASELINE (volume attached already?)")
print("  existing volumes:", json.dumps(volumes()))
text0 = deploy_and_read(sid, "before-volume")
if text0:
    pathlib.Path("/home/container/work/artex-deploy/probe_logs_before_volume.txt").write_text(text0)

if not volumes():
    print("\n### STEP 2 — ATTACH VOLUME at", MOUNT)
    r = gql(VOLUME_CREATE, {"input": {
        "projectId": PROJECT, "environmentId": ENV, "serviceId": sid, "mountPath": MOUNT}})
    if r.get("errors"):
        print("  volumeCreate ERR:", str(r["errors"])[:400]); sys.exit(1)
    print("  volume created:", json.dumps(r["data"]["volumeCreate"], default=str))
else:
    print("\n### STEP 2 — volume already present, skip create")

print("\n### STEP 3 — REDEPLOY with volume and re-read df")
time.sleep(5)
text1 = deploy_and_read(sid, "after-volume")
if text1:
    pathlib.Path("/home/container/work/artex-deploy/probe_logs_after_volume.txt").write_text(text1)

print("\n### VOLUMES NOW:", json.dumps(volumes(), default=str))
