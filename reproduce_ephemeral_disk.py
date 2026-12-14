#!/usr/bin/env python3
"""Reproduce the Railway ephemeral-disk investigation.

WHAT THIS DOES
  1. Dumps `deployRuntime` / `volumeMounts` / `vmFlagRemoved` for every service
     in every Railway workspace you can reach, so you can see the pattern:
     services WITH a persistent volume run on the legacy container stacker
     (rootfs = overlay on the host node's disk -> ~2.9 TB, no quota),
     services WITHOUT one run on the newer "vm" deploy runtime
     (private 25 GB disk).
  2. Prints the GraphQL fields that are commonly misread as the disk limit
     (subscriptionPlanLimit.containers.diskBytes) next to the ones that
     actually matter (deploy.limits, serviceInstanceLimits).

REQUIREMENTS
  pip install requests
  Railway workspace token(s) in a file, one per line, or via env RAILWAY_TOKEN.

USAGE
  python3 reproduce_ephemeral_disk.py --token-file ~/.railway_tokens.txt
"""
import argparse
import json
import os
import sys

import requests

API = "https://backboard.railway.com/graphql/v2"

PROJECTS_Q = """
query {
  projects {
    edges {
      node {
        id name
        environments { edges { node { id name } } }
        services { edges { node { id name } } }
      }
    }
  }
}
"""

INSTANCE_Q = """
query($e:String!, $s:String!) {
  serviceInstance(environmentId:$e, serviceId:$s) {
    serviceName region builder
    latestDeployment { id status meta }
  }
}
"""

LIMITS_Q = """
query {
  subscriptionPlanLimit {
    subscriptionType
    containers { cpu memoryBytes diskBytes diskDescription }
    volumes { cpu memoryBytes diskBytes diskDescription }
  }
}
"""


def gql(query, variables, token):
    r = requests.post(
        API,
        json={"query": query, "variables": variables},
        headers={"Authorization": "Bearer " + token},
        timeout=45,
    )
    r.raise_for_status()
    body = r.json()
    if body.get("errors"):
        raise RuntimeError(str(body["errors"])[:300])
    return body["data"]


def survey(token, label):
    data = gql(PROJECTS_Q, None, token)
    out = []
    for pe in data["projects"]["edges"]:
        p = pe["node"]
        envs = [e["node"]["id"] for e in (p.get("environments") or {}).get("edges", [])]
        for se in p["services"]["edges"]:
            s = se["node"]
            for env in envs:
                si = gql(INSTANCE_Q, {"e": env, "s": s["id"]}, token)["serviceInstance"] or {}
                dep = si.get("latestDeployment") or {}
                meta = dep.get("meta") or {}
                if not isinstance(meta, dict):
                    meta = {}
                out.append({
                    "workspace": label,
                    "project": p["name"],
                    "service": s["name"],
                    "status": dep.get("status"),
                    "deployRuntime": meta.get("deployRuntime"),
                    "vmImageDeploy": meta.get("vmImageDeploy"),
                    "volumeMounts": meta.get("volumeMounts"),
                    "vmFlagRemoved": meta.get("vmFlagRemoved"),
                    "deployLimits": (meta.get("serviceManifest") or {}).get("deploy", {}).get("limitOverride"),
                })
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--token-file", help="file with one Railway workspace token per line")
    ap.add_argument("--token", help="single Railway workspace token")
    args = ap.parse_args()

    tokens = []
    if args.token_file:
        for line in open(args.token_file):
            line = line.strip()
            if line and not line.startswith("#"):
                tokens.append((f"ws{len(tokens)+1}", line))
    if args.token:
        tokens.append(("cli", args.token))
    if not tokens and os.environ.get("RAILWAY_TOKEN"):
        tokens.append(("env", os.environ["RAILWAY_TOKEN"]))
    if not tokens:
        print("no token given", file=sys.stderr)
        return 2

    rows = []
    for label, tok in tokens:
        try:
            rows.extend(survey(tok, label))
        except Exception as e:
            print(f"[{label}] ERROR {e}", file=sys.stderr)

    print(f"{'workspace':<10} {'project':<16} {'service':<16} "
          f"{'deployRuntime':<14} {'volumeMounts':<16} {'vmFlagRemoved'}")
    print("-" * 104)
    for r in rows:
        print(f"{r['workspace']:<10} {r['project']:<16} {r['service']:<16} "
              f"{str(r['deployRuntime']):<14} {str(r['volumeMounts']):<16} {r['vmFlagRemoved']}")

    print("\nRULE: volumeMounts non-empty  =>  deployRuntime null  =>  legacy overlay (host disk, ~2.9 TB, no quota)")
    print("      volumeMounts empty       =>  deployRuntime 'vm'   =>  private 25 GB disk")

    with open("deploy_runtime_survey.json", "w") as f:
        json.dump(rows, f, indent=2)
    print("\nwrote deploy_runtime_survey.json")

    tok = tokens[0][1]
    lim = gql(LIMITS_Q, None, tok)
    print("\nsubscriptionPlanLimit (first workspace):")
    print(json.dumps(lim, indent=2))
    print("NOTE: containers.diskBytes governs PERSISTENT VOLUME size, not the ephemeral overlay.")


if __name__ == "__main__":
    raise SystemExit(main())
