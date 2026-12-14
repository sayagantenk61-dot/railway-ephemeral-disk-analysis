#!/usr/bin/env python3
"""Deploy the SAME probe container into two Railway workspaces and compare
the ephemeral disk each one gets.

Why this matters: the old VPS (workspace vps-ubuntu, project 77a0c628) shows a
2.9 TB overlay, while a freshly created service elsewhere shows 25 GB. GraphQL
proves there is no disk limit set on either (deploy.limits == null), so the
difference must come from something else. Deploying an identical container
into BOTH workspaces separates:
  - "old service vs new service"  (service age)
  - "old workspace vs new workspace" (account/plan age)

Usage: python3 probe_deploy.py <old|new>
"""
import importlib.util
import json
import pathlib
import subprocess
import sys
import time

spec = importlib.util.spec_from_file_location("d", "/home/container/work/artex-deploy/deploy.py")
D = importlib.util.module_from_spec(spec)
spec.loader.exec_module(D)

REPO = "sayagantenk61-dot/railway-diskprobe"
SEC = pathlib.Path("/home/container/work/artex-deploy/secrets")

TARGETS = {
    "old": {
        "token": SEC / "vps_owner.token",
        "project": "77a0c628-569e-471d-a251-0f765665f28d",
        "env": "47e30854-6cb0-4e7b-ba13-52426079b373",
        "svc": "diskprobe-old",
    },
    "new": {
        "token": SEC / "railway.token",
        "project": "f34c5589-797c-4fd1-887a-532e3deb7788",
        "env": "788481fa-99d2-460c-8ec3-56f6ed6738c9",
        "svc": "diskprobe-new",
    },
}

CREATE_SVC = """
mutation($input: ServiceCreateInput!) {
  serviceCreate(input: $input) { id name }
}
"""

DEPLOY_SVC = """
mutation($environmentId: String!, $serviceId: String!) {
  serviceInstanceDeploy(environmentId: $environmentId, serviceId: $serviceId)
}
"""

DEPLOYMENTS_Q = """
query($p:String!, $e:String!, $s:String!) {
  deployments(first: 3, input: {projectId:$p, environmentId:$e, serviceId:$s}) {
    edges { node { id status createdAt } }
  }
}
"""

LOGS_Q = """
query($d:String!) {
  deploymentLogs(deploymentId: $d) { message timestamp severity }
}
"""


def gql(q, v, tok):
    return D.gql(q, v, tok)


def main():
    which = sys.argv[1]
    t = TARGETS[which]
    token = t["token"].read_text().strip()

    # 1) create the service from the probe repo (public repo -> no GitHub App needed)
    r = gql(CREATE_SVC, {"input": {
        "projectId": t["project"], "environmentId": t["env"], "name": t["svc"],
        "source": {"repo": REPO}, "branch": "main",
    }}, token)
    if r.get("errors"):
        msg = str(r["errors"])
        if "already exists" in msg:
            print("service exists already -> reuse")
            sid = None
            for pe in gql("""query { projects { edges { node { services { edges { node { id name } } } } } } }""",
                          None, token)["data"]["projects"]["edges"]:
                for s in pe["node"]["services"]["edges"]:
                    if s["node"]["name"] == t["svc"]:
                        sid = s["node"]["id"]
            if not sid:
                print("FATAL: service exists but id not found:", msg[:200])
                return 1
        else:
            print("serviceCreate ERR:", msg[:300])
            return 1
    else:
        sid = r["data"]["serviceCreate"]["id"]
    print(f"[{which}] serviceId={sid}")

    # 2) trigger deploy
    dr = gql(DEPLOY_SVC, {"environmentId": t["env"], "serviceId": sid}, token)
    if dr.get("errors"):
        print("deploy ERR:", str(dr["errors"])[:300])
        return 1
    print(f"[{which}] deploy triggered")

    # 3) wait for the deployment to finish
    dep = None
    for _ in range(90):
        time.sleep(5)
        rr = gql(DEPLOYMENTS_Q, {"p": t["project"], "e": t["env"], "s": sid}, token)
        if rr.get("errors"):
            continue
        edges = rr["data"]["deployments"]["edges"]
        if not edges:
            continue
        dep = edges[0]["node"]
        if dep["status"] in ("SUCCESS", "FAILED", "CRASHED", "REMOVED"):
            break
    print(f"[{which}] status={dep['status'] if dep else '?'}")
    if not dep:
        return 1

    # 4) pull logs — the probe prints df and friends
    lr = gql(LOGS_Q, {"d": dep["id"]}, token)
    if lr.get("errors"):
        print("logs ERR:", str(lr["errors"])[:200])
        return 1
    logs = lr["data"]["deploymentLogs"]
    out = []
    for entry in logs:
        msg = entry.get("message") or ""
        out.append(msg.rstrip())
    out.reverse()  # Railway logs are reversed
    text = "\n".join(out)
    path = pathlib.Path(f"/home/container/work/artex-deploy/probe_{which}_logs.txt")
    path.write_text(text)
    print(f"[{which}] logs -> {path} ({len(out)} lines)")
    print("----- tail -----")
    print("\n".join(out[-60:]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
