#!/usr/bin/env python3
"""Full field diff between the OLD 2.9T service and the NEW 25G probe service.

Both live in the SAME Railway workspace and the SAME project
(vps-ubuntu / 77a0c628-569e-471d-a251-0f765665f28d), so account age, plan and
workspace are all controlled variables. Whatever differs here is the cause.

Root query fields (verified via introspection):
    service(id: String!)            -> Service
    serviceInstance(environmentId: String!, serviceId: String!) -> ServiceInstance
"""
import importlib.util
import json
import pathlib

spec = importlib.util.spec_from_file_location("d", "/home/container/work/artex-deploy/deploy.py")
D = importlib.util.module_from_spec(spec)
spec.loader.exec_module(D)

tok = pathlib.Path("/home/container/work/artex-deploy/secrets/vps_owner.token").read_text().strip()
PROJECT = "77a0c628-569e-471d-a251-0f765665f28d"
ENV = "47e30854-6cb0-4e7b-ba13-52426079b373"


def type_meta(tname):
    r = D.gql(
        'query { __type(name:"%s"){ fields{ name type{ kind name ofType{ kind name ofType{ kind name ofType{ kind name } } } } } } }' % tname,
        None, tok,
    )
    t = (r.get("data") or {}).get("__type")
    return t or {}


def split_fields(tname):
    t = type_meta(tname)
    simple, complex_ = [], []
    for f in (t.get("fields") or []):
        k = f["type"]
        leaf = k.get("name")
        for _ in range(3):
            if leaf:
                break
            k = k.get("ofType") or {}
            leaf = k.get("name")
        if leaf in ("String", "Int", "Float", "Boolean", "DateTime", "ID", "UUID"):
            simple.append(f["name"])
        else:
            complex_.append((f["name"], leaf))
    return simple, complex_


def fetch_service(sid):
    simple, complex_ = split_fields("Service")
    q = "query($id:String!){ service(id:$id){ %s } }" % " ".join(simple)
    r = D.gql(q, {"id": sid}, tok)
    if r.get("errors"):
        return {"__err__": str(r["errors"])[:300]}, complex_
    return (r.get("data") or {}).get("service") or {}, complex_


def fetch_instance(sid):
    simple, complex_ = split_fields("ServiceInstance")
    q = "query($e:String!, $s:String!){ serviceInstance(environmentId:$e, serviceId:$s){ %s } }" % " ".join(simple)
    r = D.gql(q, {"e": ENV, "s": sid}, tok)
    if r.get("errors"):
        return {"__err__": str(r["errors"])[:300]}, complex_
    return (r.get("data") or {}).get("serviceInstance") or {}, complex_


r = D.gql('query { projects { edges { node { id services { edges { node { id name } } } } } } }', None, tok)
svcs = {}
for pe in r["data"]["projects"]["edges"]:
    if pe["node"]["id"] != PROJECT:
        continue
    for se in pe["node"]["services"]["edges"]:
        svcs[se["node"]["name"]] = se["node"]["id"]

OLD = svcs.get("vps")
NEW = svcs.get("diskprobe-old")
print("services in project:", svcs)
print(f"old(vps)={OLD}\nnew(diskprobe-old)={NEW}")
assert OLD and NEW, "service id not found"

out = {}
for label, sid in (("OLD-2.9T", OLD), ("NEW-25G", NEW)):
    sd, sc = fetch_service(sid)
    idd, ic = fetch_instance(sid)
    out[label] = {"Service": sd, "ServiceInstance": idd}
    print(f"\n### {label} (serviceId={sid})")
    print("   Service scalars:", len(sd), "| complex:", [c[0] for c in sc])
    print("   Inst   scalars:", len(idd), "| complex:", [c[0] for c in ic])

def diff(section):
    print(f"\n===== DIFF {section} =====")
    a_all, b_all = out["OLD-2.9T"][section], out["NEW-25G"][section]
    keys = sorted(set(a_all) | set(b_all))
    ndiff = 0
    for k in keys:
        a = a_all.get(k, "<absent>")
        b = b_all.get(k, "<absent>")
        if json.dumps(a, default=str) != json.dumps(b, default=str):
            ndiff += 1
            print(f"  {k}:\n     OLD = {json.dumps(a, default=str)[:400]}\n     NEW = {json.dumps(b, default=str)[:400]}")
    if not ndiff:
        print("  (tidak ada perbedaan)")
    return ndiff

n1 = diff("Service")
n2 = diff("ServiceInstance")

# complex fields worth a targeted look
print("\n===== COMPLEX FIELD SPOT-CHECK =====")
for label, sid in (("OLD-2.9T", OLD), ("NEW-25G", NEW)):
    q = ("query($e:String!, $s:String!){ serviceInstance(environmentId:$e, serviceId:$s){ "
         "id builder region rootDirectory source { __typename } "
         "resolvedFileConfig { __typename } service { id name } "
         "latestDeployment { id status meta } } }")
    r = D.gql(q, {"e": ENV, "s": sid}, tok)
    si = ((r.get("data") or {}).get("serviceInstance")) or {}
    print(f"\n### {label}")
    print(json.dumps(si, indent=2, default=str)[:2500])

path = pathlib.Path("/home/container/work/artex-deploy/service_field_diff.txt")
path.write_text(json.dumps(out, indent=2, default=str))
print("\nsaved ->", path, "| diffs: Service=%d ServiceInstance=%d" % (n1, n2))
