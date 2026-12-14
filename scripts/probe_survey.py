#!/usr/bin/env python3
"""Survey deployRuntime / vmFlagRemoved / volumeMounts across EVERY service in
EVERY Railway workspace we hold a token for.

NOTE: `meta` on Deployment is a JSON SCALAR, so it cannot be selected with a
sub-selection. It must be fetched whole and parsed in Python.

Hypothesis under test:
  Railway's newer "VM" deploy runtime (deployRuntime:"vm", vmImageDeploy:true)
  gives the container a private 25 GB disk. A service that has a PERSISTENT
  VOLUME mounted cannot run in VM mode, so Railway strips the vm flag
  (vmFlagRemoved:{feature:"volume"}) and falls back to the legacy container
  stack, where the rootfs is an overlay on the HOST node's disk (2.9 TB).

If true -> attaching a volume to a NEW service restores the 2.9 TB overlay.
"""
import importlib.util
import json
import pathlib

spec = importlib.util.spec_from_file_location("d", "/home/container/work/artex-deploy/deploy.py")
D = importlib.util.module_from_spec(spec)
spec.loader.exec_module(D)

TOKENS = [
    ("OLD-ubuntu-vps", pathlib.Path("/home/container/work/.railway_token").read_text().strip()),
    ("rairu-kun", pathlib.Path("/home/container/work/rairu-kun/hardened/secrets/railway.token").read_text().strip()),
    ("NEW-artex-lab", pathlib.Path("/home/container/work/artex-deploy/secrets/railway.token").read_text().strip()),
    ("OWNER-vps-ubuntu", pathlib.Path("/home/container/work/artex-deploy/secrets/vps_owner.token").read_text().strip()),
]

PROJ_Q = """
query {
  projects { edges { node { id name environments { edges { node { id name } } } services { edges { node { id name } } } } } }
}
"""

SI_Q = ("query($e:String!,$s:String!){ serviceInstance(environmentId:$e,serviceId:$s){ "
        "serviceName region builder "
        "latestDeployment{ id status meta } } }")

rows = []
for label, tok in TOKENS:
    print(f"\n================ {label} ================")
    r = D.gql(PROJ_Q, None, tok)
    if r.get("errors"):
        print("  GQL ERR:", str(r["errors"])[:300]); continue
    for pe in r["data"]["projects"]["edges"]:
        p = pe["node"]
        envs = [e["node"]["id"] for e in (p.get("environments") or {}).get("edges", [])]
        for se in p["services"]["edges"]:
            s = se["node"]
            for env in envs:
                rr = D.gql(SI_Q, {"e": env, "s": s["id"]}, tok)
                si = ((rr.get("data") or {}).get("serviceInstance")) or {}
                dep = si.get("latestDeployment") or {}
                meta = dep.get("meta") or {}
                if not isinstance(meta, dict):
                    meta = {}
                row = {
                    "ws": label,
                    "project": p["name"],
                    "service": s["name"],
                    "region": si.get("region"),
                    "status": dep.get("status"),
                    "deployRuntime": meta.get("deployRuntime"),
                    "vmImageDeploy": meta.get("vmImageDeploy"),
                    "volumeMounts": meta.get("volumeMounts"),
                    "vmFlagRemoved": meta.get("vmFlagRemoved"),
                    "imageDigest": (meta.get("imageDigest") or "")[:20],
                    "commit": (meta.get("commitHash") or "")[:10],
                }
                rows.append(row)
                print("  " + json.dumps(row, default=str))

path = pathlib.Path("/home/container/work/artex-deploy/deploy_runtime_survey.json")
path.write_text(json.dumps(rows, indent=2, default=str))
print("\nsaved ->", path)
