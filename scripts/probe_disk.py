#!/usr/bin/env python3
"""Compare ephemeral-disk provisioning between Railway workspaces.

Question: why does the old VPS (vps-production-d6f3a078, workspace token in
/home/container/work/.railway_token) see a ~2 TB ephemeral overlay while a
fresh service in a new workspace sees only 25 GB?

Tokens are read from disk (never argv). GraphQL goes out through the same
600-mode curl config used by deploy.py.
"""
import importlib.util
import json
import pathlib

spec = importlib.util.spec_from_file_location("d", "/home/container/work/artex-deploy/deploy.py")
D = importlib.util.module_from_spec(spec)
spec.loader.exec_module(D)

TOKENS = {
    "OLD(work/.railway_token)": pathlib.Path("/home/container/work/.railway_token"),
    "rairu-kun": pathlib.Path("/home/container/work/rairu-kun/hardened/secrets/railway.token"),
    "NEW(artex-lab)": pathlib.Path("/home/container/work/artex-deploy/secrets/railway.token"),
}

PROJECTS_Q = """
query {
  projects {
    edges {
      node {
        id
        name
        subscriptionType
        services {
          edges {
            node {
              id
              name
              serviceInstances {
                edges {
                  node {
                    id
                    environmentId
                    sleepApplication
                    rootDirectory
                    numReplicas
                  }
                }
              }
            }
          }
        }
      }
    }
  }
}
"""


def q(label, query, variables=None, token=None):
    if not token:
        return None
    r = D.gql(query, variables, token)
    if r.get("errors"):
        print(f"  [{label}] ERR {str(r['errors'])[:170]}")
    return r


def tok_of(path):
    return path.read_text().strip() if path.exists() else None


all_tokens = {label: tok_of(p) for label, p in TOKENS.items()}
all_tokens = {k: v for k, v in all_tokens.items() if v}

print("=== A. VolumeInstance fields ===")
r = q("intro", 'query { __type(name:"VolumeInstance"){ fields{ name type{ kind name ofType{ name kind } } } } }', None, all_tokens.get("OLD(work/.railway_token)"))
if r and r.get("data") and r["data"].get("__type"):
    for f in r["data"]["__type"]["fields"]:
        ty = f["type"].get("name") or (f["type"].get("ofType") or {}).get("name")
        print(f"    {f['name']}: {ty}")

print("\n=== B. projects per workspace ===")
for label, token in all_tokens.items():
    r = q(label, PROJECTS_Q, None, token)
    if not r or not r.get("data"):
        print(f"  [{label}] no data")
        continue
    for pr in r["data"]["projects"]["edges"]:
        p = pr["node"]
        print(f"  [{label}] project {p['name']} ({p['id']}) sub={p.get('subscriptionType')}")
        for sv in p["services"]["edges"]:
            s = sv["node"]
            for si in s["serviceInstances"]["edges"]:
                n = si["node"]
                print(f"      svc {s['name']} sid={s['id']} env={n['environmentId']} "
                      f"sleep={n.get('sleepApplication')} rootDir={n.get('rootDirectory')} repl={n.get('numReplicas')}")

print("\n=== C. serviceInstanceLimits (JSON scalar) per service ===")
for label, token in all_tokens.items():
    r = q(label, PROJECTS_Q, None, token)
    if not r or not r.get("data"):
        continue
    for pr in r["data"]["projects"]["edges"]:
        p = pr["node"]
        for sv in p["services"]["edges"]:
            s = sv["node"]
            for si in s["serviceInstances"]["edges"]:
                n = si["node"]
                lr = q(label, 'query($e:String!,$s:String!){ serviceInstanceLimits(environmentId:$e, serviceId:$s) }',
                       {"e": n["environmentId"], "s": s["id"]}, token)
                if lr and lr.get("errors"):
                    print(f"  [{label}] {p['name']}/{s['name']}: ERR {str(lr['errors'])[:110]}")
                    continue
                lim = (lr or {}).get("data", {}).get("serviceInstanceLimits")
                print(f"  [{label}] {p['name']}/{s['name']}: {json.dumps(lim)[:400]}")

print("\n=== D. serviceInstanceLimitOverride (JSON scalar) ===")
for label, token in all_tokens.items():
    r = q(label, PROJECTS_Q, None, token)
    if not r or not r.get("data"):
        continue
    for pr in r["data"]["projects"]["edges"]:
        p = pr["node"]
        for sv in p["services"]["edges"]:
            s = sv["node"]
            for si in s["serviceInstances"]["edges"]:
                n = si["node"]
                lr = q(label, 'query($e:String!,$s:String!){ serviceInstanceLimitOverride(environmentId:$e, serviceId:$s) }',
                       {"e": n["environmentId"], "s": s["id"]}, token)
                if lr and lr.get("errors"):
                    continue
                ov = (lr or {}).get("data", {}).get("serviceInstanceLimitOverride")
                if ov:
                    print(f"  [{label}] {p['name']}/{s['name']}: {json.dumps(ov)[:300]}")

print("\n=== E. workspaceUsageTotals (JSON scalar) ===")
for label, token in all_tokens.items():
    r = q(label, 'query { workspaceUsageTotals }', None, token)
    if r and r.get("errors"):
        print(f"  [{label}] ERR {str(r['errors'])[:120]}")
        continue
    print(f"  [{label}] {json.dumps((r or {}).get('data'))[:500]}")
