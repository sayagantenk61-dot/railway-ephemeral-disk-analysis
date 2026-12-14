#!/usr/bin/env python3
"""CONTROLLED A/B EXPERIMENT — the final, clean proof.

Two brand-new services, SAME workspace, SAME project, SAME image, SAME commit:
  A) diskprobe-ctl-a  -> NO persistent volume
  B) diskprobe-ctl-b  -> WITH a persistent volume (mountPath /root)

Everything else identical. If A reports 25G and B reports ~2T overlay, then the
persistent volume is the single variable that decides which Railway stacker
(runtime) the service runs on.

Evidence path: each service gets a public Railway domain and serves /df.txt
over HTTP, so the result stays re-verifiable by anyone with the URL.
"""

import importlib.util
import json
import pathlib
import sys
import time
import urllib.request

W = pathlib.Path("/home/container/work/artex-deploy")
spec = importlib.util.spec_from_file_location("d", W / "deploy.py")
D = importlib.util.module_from_spec(spec)
spec.loader.exec_module(D)

TOKEN = (W / "secrets/railway.token").read_text().strip()
PROJECT = "f34c5589-797c-4fd1-887a-532e3deb7788"
ENV = "788481fa-99d2-460c-8ec3-56f6ed6738c9"
REPO = "sayagantenk61-dot/railway-diskprobe"
SHA = "6ae8997c2d96b501d15a58f09e702f07482ce120"

CREATE_SVC = "mutation($input: ServiceCreateInput!){ serviceCreate(input:$input){ id name } }"
CREATE_VOL = ("mutation($input: VolumeCreateInput!){ volumeCreate(input:$input){ id name } }")
CREATE_DOM = ("mutation($input: ServiceDomainCreateInput!){"
              " serviceDomainCreate(input:$input){ id domain targetPort } }")
DEPLOY = ("mutation($e:String!,$s:String!,$c:String!)"
          "{ serviceInstanceDeploy(environmentId:$e, serviceId:$s, commitSha:$c) }")
DEPLOYMENTS_Q = ("query($p:String!,$e:String!,$s:String!)"
                  "{ deployments(first:1, input:{projectId:$p,environmentId:$e,serviceId:$s})"
                  "{ edges{ node{ id status meta } } } }")
INSTANCE_Q = ("query($e:String!,$s:String!){ serviceInstance(environmentId:$e, serviceId:$s){"
              " serviceName domains{ serviceDomains{ domain targetPort } } } }")


def gql(q, v):
    return D.gql(q, v, TOKEN)


def wait_deploy(svc_id, label, tries=110):
    for _ in range(tries):
        time.sleep(5)
        r = gql(DEPLOYMENTS_Q, {"p": PROJECT, "e": ENV, "s": svc_id})
        if r.get("errors"):
            continue
        edges = r["data"]["deployments"]["edges"]
        if not edges:
            continue
        node = edges[0]["node"]
        if node["status"] in ("SUCCESS", "FAILED", "CRASHED"):
            return node
    return None


def make(name, with_volume):
    print(f"\n{'=' * 62}\n### {name}")
    r = gql(CREATE_SVC, {"input": {
        "projectId": PROJECT, "environmentId": ENV, "name": name,
        "source": {"repo": REPO}, "branch": "main"}})
    if r.get("errors"):
        print("  serviceCreate ERROR:", str(r["errors"])[:300])
        return None
    sid = r["data"]["serviceCreate"]["id"]
    print("  service id:", sid)

    if with_volume:
        v = gql(CREATE_VOL, {"input": {
            "name": name + "-vol", "projectId": PROJECT, "environmentId": ENV,
            "serviceId": sid, "mountPath": "/root"}})
        print("  volumeCreate:", json.dumps(v.get("data") or v.get("errors"))[:200])

    d = gql(CREATE_DOM, {"input": {"environmentId": ENV, "serviceId": sid, "targetPort": 8080}})
    dom = ((d.get("data") or {}).get("serviceDomainCreate") or {}).get("domain")
    print("  domain:", dom)

    print("  deploy:", gql(DEPLOY, {"e": ENV, "s": sid, "c": SHA}).get("data"))
    dep = wait_deploy(sid, name)
    if not dep:
        print("  deploy TIMEOUT")
        return None
    m = dep.get("meta") or {}
    print(f"  deployment: {dep['status']}  deployRuntime={m.get('deployRuntime')} "
          f"volumeMounts={m.get('volumeMounts')} vmFlagRemoved={m.get('vmFlagRemoved')}")
    return {"id": sid, "domain": dom, "dep": dep["id"], "meta": m}


def fetch(domain, tries=20):
    url = f"https://{domain}/df.txt"
    for _ in range(tries):
        try:
            body = urllib.request.urlopen(url, timeout=20).read().decode()
            if "PROBE" in body:
                return body
        except Exception:
            pass
        time.sleep(8)
    return None


def main():
    a = make("diskprobe-ctl-a", with_volume=False)
    b = make("diskprobe-ctl-b", with_volume=True)

    results = {}
    for label, svc in (("A (NO volume)", a), ("B (WITH volume)", b)):
        if not svc or not svc.get("domain"):
            continue
        print(f"\n--- fetching {label} from https://{svc['domain']}/df.txt ---")
        body = fetch(svc["domain"])
        if not body:
            print("  (no response)")
            continue
        (W / f"ctl_{label.split()[0]}_df.txt").write_text(body)
        results[label] = body
        print(body)

    print("\n" + "=" * 62)
    print("VERDICT")
    for label, body in results.items():
        line = next((l for l in body.splitlines() if l.strip().endswith(" /")), "")
        print(f"  {label}: {line.strip()}")
    print("\nSUMMARY_JSON")
    print(json.dumps({
        k: {"root_df": next((l.strip() for l in v.splitlines()
                             if l.strip().endswith(" /")), None),
            "domain": None}
        for k, v in results.items()}, indent=2))


if __name__ == "__main__":
    main()
