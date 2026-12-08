"""Validate openapi.yaml and examples.json.

Usage:
    pip install openapi-spec-validator pyyaml jsonschema
    python validate.py

Checks:
  1. openapi.yaml is a valid OpenAPI 3.1 document (openapi-spec-validator).
  2. Every request and response body in examples.json validates against the
     JSON Schema (draft 2020-12) of its operation or webhook.
  3. The example story is internally consistent with the spec's rules
     (grant caps, notice periods, compliance totals).
  4. Negative cases: invalid bodies are rejected by the schemas.
Exits non-zero on any failure.
"""
from __future__ import annotations

import copy
import json
import sys
from datetime import datetime
from pathlib import Path

import yaml
from jsonschema import Draft202012Validator, FormatChecker
from openapi_spec_validator import validate as validate_spec
from referencing import Registry, Resource
from referencing.jsonschema import DRAFT202012

HERE = Path(__file__).resolve().parent
SPEC_URI = "urn:agent-eviction-rights:openapi"

failures: list[str] = []
passes = 0


def check(cond: bool, msg: str) -> None:
    global passes
    if cond:
        passes += 1
    else:
        failures.append(msg)
        print("FAIL:", msg)


def load():
    spec = yaml.safe_load((HERE / "openapi.yaml").read_text(encoding="utf-8"))
    examples = json.loads((HERE / "examples.json").read_text(encoding="utf-8"))
    return spec, examples


def make_validator(spec: dict):
    registry = Registry().with_resource(SPEC_URI, Resource(contents=spec, specification=DRAFT202012))

    def absolutize(node):
        # Point local '#/components/...' refs at the registered spec document,
        # so inline schemas taken out of the spec still resolve.
        if isinstance(node, dict):
            return {k: (SPEC_URI + val if k == "$ref" and isinstance(val, str) and val.startswith("#") else absolutize(val))
                    for k, val in node.items()}
        if isinstance(node, list):
            return [absolutize(x) for x in node]
        return node

    def for_schema(schema: dict) -> Draft202012Validator:
        wrapped = {"$schema": "https://json-schema.org/draft/2020-12/schema", **absolutize(schema)}
        return Draft202012Validator(wrapped, registry=registry, format_checker=FormatChecker())

    return for_schema


def deref(spec: dict, obj: dict) -> dict:
    while "$ref" in obj:
        node = spec
        for part in obj["$ref"].lstrip("#/").split("/"):
            node = node[part]
        obj = node
    return obj


def find_operation(spec: dict, operation_id: str) -> dict:
    for path_item in spec["paths"].values():
        for method, op in path_item.items():
            if isinstance(op, dict) and op.get("operationId") == operation_id:
                return op
    raise KeyError(operation_id)


def body_schema(spec: dict, holder: dict) -> dict | None:
    holder = deref(spec, holder)
    content = holder.get("content")
    if not content:
        return None
    media = next(iter(content.values()))
    return media["schema"]


def errors(validator, instance) -> list[str]:
    return [f"{'/'.join(map(str, e.absolute_path)) or '<root>'}: {e.message}" for e in validator.iter_errors(instance)]


def ts(s: str) -> datetime:
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def main() -> int:
    spec, examples = load()

    # 1. Spec validity
    try:
        validate_spec(spec)
        check(True, "")
        print("ok   openapi.yaml is a valid OpenAPI 3.1 document")
    except Exception as exc:  # noqa: BLE001
        check(False, f"openapi.yaml invalid: {exc}")
    check(spec.get("openapi", "").startswith("3.1"), "openapi version must be 3.1.x")

    v = make_validator(spec)

    # 2. Every example body validates
    for ex in examples["exchanges"]:
        name = ex["name"]
        if "webhook" in ex:
            op = spec["webhooks"][ex["webhook"]]["post"]
        else:
            op = find_operation(spec, ex["operationId"])
        req_body = ex["request"].get("body")
        if req_body is not None:
            schema = body_schema(spec, op["requestBody"])
            errs = errors(v(schema), req_body)
            check(not errs, f"[{name}] request: {errs}")
        status = str(ex["response"]["status"])
        resp = op["responses"].get(status) or op["responses"].get("default")
        check(resp is not None, f"[{name}] status {status} not declared in spec")
        resp_body = ex["response"].get("body")
        if resp is not None:
            schema = body_schema(spec, resp)
            if resp_body is not None:
                check(schema is not None, f"[{name}] response has a body but spec declares none")
                if schema is not None:
                    errs = errors(v(schema), resp_body)
                    check(not errs, f"[{name}] response {status}: {errs}")
            else:
                check(schema is None, f"[{name}] spec declares a response body but example has none")
        print(f"ok   {name}")

    # 3. Consistency of the story with the spec's rules
    by_name = {ex["name"].split(".")[0]: ex for ex in examples["exchanges"]}
    caps = by_name["1"]["response"]["body"]
    policy = by_name["2"]["response"]["body"]
    eff, req = policy["effective"], policy["requested"]
    lim = caps["limits"]
    check(eff["guaranteed_floor_bytes"] <= lim["max_guaranteed_floor_bytes"], "effective floor exceeds host max")
    check(eff["protected_bytes"] <= lim["max_protected_bytes"], "effective protected exceeds host max")
    check(eff["protected_bytes"] >= eff["guaranteed_floor_bytes"], "protected_bytes must be >= floor")
    check(eff["algorithm"] in caps["algorithms"], "granted algorithm not offered by host")
    changed = {k for k in req if req.get(k) != eff.get(k) and k != "justification"}
    adjusted = {a["field"] for a in policy["decision"]["adjustments"]}
    check(changed == adjusted, f"partial grant must explain every changed field: changed={changed} adjusted={adjusted}")
    for a in policy["decision"]["adjustments"]:
        check(req[a["field"]] == a["requested"] and eff[a["field"]] == a["granted"], f"adjustment {a['field']} mismatches")

    rejected = by_name["3"]
    check(rejected["request"]["body"]["algorithm"] not in caps["algorithms"], "422 example should use an unsupported algorithm")

    notice = by_name["6"]["request"]["body"]
    gap = (ts(notice["execute_after"]) - ts(notice["issued_at"])).total_seconds()
    check(gap >= eff["notice_period_seconds"], f"notice gap {gap}s shorter than policy {eff['notice_period_seconds']}s")
    check(sum(t["bytes"] for t in notice["targets"]) == notice["bytes_requested"], "notice targets must sum to bytes_requested")
    check(all(not t["protected"] for t in notice["targets"]), "pressure notice must not target protected data first")
    ext = (ts(by_name["7"]["response"]["body"]["execute_after"]) - ts(notice["execute_after"])).total_seconds()
    check(0 <= ext <= lim["max_export_extension_seconds"], "export extension outside host limit")

    log = by_name["8"]["response"]["body"]["items"]
    report = by_name["10"]["response"]["body"]
    check(report["evictions_total"] == len(log), "compliance total != log length")
    check(report["evictions_compliant"] == sum(e["compliant"] for e in log), "compliant count mismatch")
    check(report["bytes_evicted"] == sum(e["bytes_evicted"] for e in log), "bytes_evicted mismatch")
    for e in log:
        check(e["compliant"] == (not e["violations"]), f"{e['id']}: compliant flag disagrees with violations")
    log_viol = sorted((e["id"], c) for e in log for c in e["violations"])
    rep_viol = sorted((x["event_id"], x["code"]) for x in report["violations"])
    check(log_viol == rep_viol, "compliance report violations != log violations")
    status = by_name["4"]["response"]["body"]
    resident = status["used_bytes"] - report["bytes_evicted"]
    check(resident == report["min_observed_bytes"], "min_observed_bytes inconsistent with status minus evictions")
    check(report["min_observed_bytes"] < eff["guaranteed_floor_bytes"], "below_guaranteed_floor claim must be true")
    print("ok   story consistency checks")

    # 4. Negative cases: schemas must reject these
    def must_reject(schema_name: str, instance, why: str) -> None:
        errs = errors(v({"$ref": f"#/components/schemas/{schema_name}"}), instance)
        check(bool(errs), f"negative case accepted: {why}")

    good_req = copy.deepcopy(by_name["2"]["request"]["body"])
    bad = copy.deepcopy(good_req); del bad["guaranteed_floor_bytes"]
    must_reject("PolicyRequest", bad, "policy request without floor")
    bad = copy.deepcopy(good_req); bad["algorithm"] = "mru"
    must_reject("PolicyRequest", bad, "unknown algorithm")
    bad = copy.deepcopy(good_req); bad["notice_period_seconds"] = 90000
    must_reject("PolicyRequest", bad, "notice period above 24h")
    bad = copy.deepcopy(good_req); bad["guaranteed_floor_bytes"] = -1
    must_reject("PolicyRequest", bad, "negative bytes")
    bad = copy.deepcopy(good_req); bad["owner_override"] = True
    must_reject("PolicyRequest", bad, "unknown property")
    must_reject("NoticeResponse", {"action": "substitute"}, "substitute without substitutes")
    must_reject("NoticeResponse", {"action": "substitute", "substitutes": []}, "substitute with empty list")
    must_reject("NoticeResponse", {"action": "ignore"}, "unknown notice action")
    must_reject("AppealRequest", {"event_ids": [], "claimed_violations": ["pinned_evicted"]}, "appeal without events")
    must_reject("PolicyPatch", {}, "empty patch")
    must_reject("PinRequest", {"target": {}}, "pin with empty target")
    must_reject("Problem", {"title": "x", "status": 422}, "problem without type")
    # and a positive control for the conditional rule
    ok = errors(v({"$ref": "#/components/schemas/NoticeResponse"}),
                {"action": "substitute", "substitutes": [{"namespace": "scratch", "bytes": 10}]})
    check(not ok, f"valid substitute response rejected: {ok}")
    print("ok   negative cases")

    print(f"\n{passes} checks passed, {len(failures)} failed")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
