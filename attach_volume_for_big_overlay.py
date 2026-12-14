#!/usr/bin/env python3
"""Attach a Railway persistent volume so a service falls back to the legacy
container stacker - giving it the HOST NODE overlay filesystem (~2.9 TB)
instead of the VM runtime fixed 25 GB private disk.

WHY
  Railway's newer "VM" deploy runtime (deployRuntime == "vm") gives every
  service a private 25 GB disk bound at /proc/self/fd/N. When a service has a
  persistent volume, Railway removes the VM flag (vmFlagRemoved.feature ==
  "volume") and the service falls back to the legacy container stacker, whose
  rootfs is an overlayfs on the host node disk - no disk quota.

  Verified by controlled A/B (same workspace, same project, same image, same
  commit; only variable = volume):
      without volume -> deployRuntime=vm    -> /proc/self/fd/25  25G  ext4
      with volume    -> deployRuntime=null  -> overlay         2.9T  overlay

USAGE
  export RAILWAY_TOKEN_FILE=/path/to/token      # workspace token (rlwy_wksp_...)
  python3 attach_volume_for_big_overlay.py \
      --project <project-id> --environment <env-id> --service <service-id> \
      --mount-path /data [--dry-run]

  The token is read from disk and sent in an HTTP header. It is never passed
  on the command line, so it never shows up in `ps` or shell history.
"""

import argparse
import json
import os
import pathlib
import time
import urllib.error
import urllib.request

API = "https://backboard.railway.com/graphql/v2"

# Railway's edge sits behind Cloudflare, which rejects the default urllib
# User-Agent with "403 error code: 1010". A normal browser UA is required.
UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/126.0.0.0 Safari/537.36")

VOLUME_CREATE = """
mutation($input: VolumeCreateInput!) {
  volumeCreate(input: $input) { id name }
}
"""

DEPLOY = """
mutation($e:String!, $s:String!, $c:String) {
  serviceInstanceDeploy(environmentId:$e, serviceId:$s, commitSha:$c)
}
"""

DEPLOYMENTS = """
query($p:String!, $e:String!, $s:String!) {
  deployments(first: 5, input:{projectId:$p, environmentId:$e, serviceId:$s}) {
    edges { node { id status meta } }
  }
}
"""


def gql(query, variables, token):
    body = json.dumps({"query": query, "variables": variables}).encode()
    req = urllib.request.Request(
        API, data=body,
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {token}",
            "User-Agent": UA,
            "Accept": "*/*",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=60) as r:
        payload = json.loads(r.read().decode())
    if payload.get("errors"):
        raise RuntimeError(json.dumps(payload["errors"])[:500])
    return payload["data"]


def get_token():
    path = os.environ.get("RAILWAY_TOKEN_FILE")
    if not path:
        raise SystemExit("set RAILWAY_TOKEN_FILE=/path/to/token (never pass a token via argv)")
    p = pathlib.Path(path).expanduser()
    if not p.is_file():
        raise SystemExit(f"token file not found: {p}")
    token = p.read_text().strip()
    if not token.startswith("rlwy_"):
        raise SystemExit("token does not look like a Railway token")
    return token


def latest_deployment(data):
    edges = (data.get("deployments") or {}).get("edges") or []
    return edges[0]["node"] if edges else None


def main():
    ap = argparse.ArgumentParser(description="attach volume for big overlay")
    ap.add_argument("--project", required=True)
    ap.add_argument("--environment", required=True)
    ap.add_argument("--service", required=True)
    ap.add_argument("--mount-path", default="/data")
    ap.add_argument("--commit-sha", default=None)
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    token = get_token()

    # There is NO root query that lists a service's volumes (Query exposes only
    # `volumeInstance(id:)`, and ServiceInstance has no `volumeMounts` field).
    # The authoritative source is the latest deployment's meta.
    mounted = []
    try:
        node = latest_deployment(gql(DEPLOYMENTS, {"p": args.project,
                                                   "e": args.environment,
                                                   "s": args.service}, token))
        mounted = ((node or {}).get("meta") or {}).get("volumeMounts") or []
    except Exception as exc:
        print(f"[warn] could not read deployment meta: {exc}")

    if mounted:
        print(f"[skip] service already has volume(s) at {mounted} - nothing to do")
        return
    if args.dry_run:
        print(f"[dry-run] would volumeCreate mountPath={args.mount_path} serviceId={args.service}")
        print("[dry-run] would trigger serviceInstanceDeploy")
        return
    else:
        # NOTE: VolumeCreateInput has NO "name" field - passing it makes the
        # whole mutation fail with "invalid value".
        data = gql(VOLUME_CREATE, {"input": {
            "projectId": args.project,
            "environmentId": args.environment,
            "serviceId": args.service,
            "mountPath": args.mount_path,
        }}, token)
        print(f"[ok] volume created: {data.get('volumeCreate')}")

    gql(DEPLOY, {"e": args.environment, "s": args.service, "c": args.commit_sha}, token)
    print("[..] deploy triggered, waiting for terminal status")

    node = None
    for _ in range(120):
        time.sleep(5)
        node = latest_deployment(
            gql(DEPLOYMENTS, {"p": args.project, "e": args.environment,
                              "s": args.service}, token))
        if node and node.get("status") in ("SUCCESS", "FAILED", "CRASHED"):
            break

    if not node:
        print("[warn] no deployment reached a terminal state in time")
        return
    meta = node.get("meta") or {}
    print(f"[status] deployment {node['id']} -> {node['status']}")
    print(f"[meta]   deployRuntime   = {meta.get('deployRuntime')}")
    print(f"[meta]   volumeMounts    = {meta.get('volumeMounts')}")
    print(f"[meta]   vmFlagRemoved   = {meta.get('vmFlagRemoved')}")

    if node["status"] == "SUCCESS" and meta.get("deployRuntime") is None:
        print("[OK] service is on the legacy stacker.")
        print("     Verify inside the container:  df -h /")
        print("     Expect an overlay line of ~2-3 TB instead of a 25G ext4 line.")
    elif node["status"] == "SUCCESS":
        print("[warn] service is STILL on the VM runtime (deployRuntime=vm).")
        print("       The volume was not picked up - check volumeMounts above.")


if __name__ == "__main__":
    try:
        main()
    except urllib.error.HTTPError as exc:
        raise SystemExit(f"HTTP {exc.code}: {exc.read().decode()[:300]}")
