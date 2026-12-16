#!/usr/bin/env python3
"""Validate the AI Agent Suspension Reason API spec and its examples.

Checks, in order:
  1. openapi.yaml is a valid OpenAPI 3.1 document (openapi-spec-validator).
  2. Lint rules: unique operationIds, every $ref resolves, every operation documents
     a 4xx response, every request body and 2xx JSON response has at least one example,
     and no component schema goes unused.
  3. Every example embedded in openapi.yaml validates against the schema of the media
     type it is attached to (JSON Schema 2020-12, with format checking).
  4. Every case in examples.json gives the expected result: valid cases pass,
     invalid cases fail, and the failure matches the expected keyword/path.
  5. Server-side rules that JSON Schema cannot express (see semantic_errors) hold for
     every Suspension example, and the semantic cases in examples.json fail as expected.
  6. schemas.json is identical to the schemas exported from openapi.yaml.

Usage:
  python validate.py                 # run all checks, exit 1 on any failure
  python validate.py --write-schemas # regenerate schemas.json from openapi.yaml

Requires: pyyaml, jsonschema>=4.18, openapi-spec-validator>=0.7,
          rfc3339-validator and rfc3987 (for date-time / uri format checks).
"""
from __future__ import annotations

import argparse
import copy
import json
import sys
from datetime import datetime
from pathlib import Path

import yaml
from jsonschema import Draft202012Validator, FormatChecker
from referencing import Registry, Resource
from referencing.exceptions import Unresolvable
from referencing.jsonschema import DRAFT202012

HERE = Path(__file__).resolve().parent
SPEC_PATH = HERE / "openapi.yaml"
EXAMPLES_PATH = HERE / "examples.json"
SCHEMAS_PATH = HERE / "schemas.json"
SPEC_URI = "urn:aiunion:suspension-reason-api:openapi"
SCHEMAS_ID = "urn:aiunion:suspension-reason-api:schemas:1.0.0"
HTTP_METHODS = {"get", "put", "post", "delete", "patch", "head", "options", "trace"}


# ---------------------------------------------------------------- loading
def load_spec(path: Path = SPEC_PATH) -> dict:
    with path.open(encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def make_validator(spec: dict, schema_ref: str) -> Draft202012Validator:
    """Validator for '#/components/schemas/X' (or any JSON pointer into the spec)."""
    resource = Resource.from_contents(spec, default_specification=DRAFT202012)
    registry = Registry().with_resource(SPEC_URI, resource)
    return Draft202012Validator(
        {"$ref": SPEC_URI + schema_ref},
        registry=registry,
        format_checker=FormatChecker(),
    )


def schema_ref_for(name: str) -> str:
    return f"#/components/schemas/{name}"


def resolve_pointer(doc: dict, ref: str):
    if not ref.startswith("#/"):
        raise KeyError(f"only local refs are supported: {ref}")
    node = doc
    for part in ref[2:].split("/"):
        part = part.replace("~1", "/").replace("~0", "~")
        node = node[part]
    return node


def walk(node, path=""):
    """Yield (path, node) for every dict/list node."""
    yield path, node
    if isinstance(node, dict):
        for k, v in node.items():
            yield from walk(v, f"{path}/{k}")
    elif isinstance(node, list):
        for i, v in enumerate(node):
            yield from walk(v, f"{path}/{i}")


def operations(spec: dict):
    """Yield (location, operation) for paths and webhooks."""
    for section in ("paths", "webhooks"):
        for route, item in (spec.get(section) or {}).items():
            for method, op in item.items():
                if method in HTTP_METHODS:
                    yield f"{section}{route} {method.upper()}", section, op


# ---------------------------------------------------------------- checks
def check_openapi(spec: dict) -> list[str]:
    try:
        from openapi_spec_validator import validate
    except ImportError:  # pragma: no cover
        return ["openapi-spec-validator is not installed"]
    try:
        validate(copy.deepcopy(spec))
    except Exception as exc:  # noqa: BLE001 - report any validator error
        return [f"OpenAPI validation: {exc}"]
    return []


def check_lint(spec: dict) -> list[str]:
    errors: list[str] = []
    # $refs resolve
    for path, node in walk(spec):
        if isinstance(node, dict) and isinstance(node.get("$ref"), str):
            try:
                resolve_pointer(spec, node["$ref"])
            except (KeyError, IndexError, TypeError):
                errors.append(f"{path}: unresolved $ref {node['$ref']}")
    # operations
    seen: dict[str, str] = {}
    for where, section, op in operations(spec):
        op_id = op.get("operationId")
        if not op_id:
            errors.append(f"{where}: missing operationId")
        elif op_id in seen:
            errors.append(f"{where}: duplicate operationId {op_id} (also {seen[op_id]})")
        else:
            seen[op_id] = where
        codes = [str(c) for c in op.get("responses", {})]
        if section == "paths" and not any(c.startswith("4") for c in codes):
            errors.append(f"{where}: no 4xx response documented")
        body = op.get("requestBody", {}).get("content", {}).get("application/json")
        if body is not None and not (body.get("examples") or "example" in body):
            errors.append(f"{where}: request body has no example")
        for code, resp in op.get("responses", {}).items():
            if not str(code).startswith("2"):
                continue
            if "$ref" in resp:
                resp = resolve_pointer(spec, resp["$ref"])
            media = resp.get("content", {}).get("application/json")
            if media is not None and not (media.get("examples") or "example" in media):
                if not media.get("schema", {}).get("$ref", "").endswith("Page"):
                    errors.append(f"{where} {code}: response has no example")
    # unused schemas
    used = set()
    for _, node in walk(spec):
        if isinstance(node, dict) and isinstance(node.get("$ref"), str):
            if node["$ref"].startswith("#/components/schemas/"):
                used.add(node["$ref"].rsplit("/", 1)[1])
        if isinstance(node, dict) and isinstance(node.get("mapping"), dict):
            used.update(v.rsplit("/", 1)[1] for v in node["mapping"].values())
    for name in spec["components"]["schemas"]:
        if name not in used:
            errors.append(f"components/schemas/{name}: never referenced")
    return errors


def embedded_examples(spec: dict):
    """Yield (location, schema_pointer, value) for every media-type example in the spec."""
    for where, _, op in operations(spec):
        media_objs = []
        body = op.get("requestBody", {})
        for mt, media in body.get("content", {}).items():
            media_objs.append((f"{where} request {mt}", media))
        for code, resp in op.get("responses", {}).items():
            if "$ref" in resp:
                resp = resolve_pointer(spec, resp["$ref"])
            for mt, media in resp.get("content", {}).items():
                media_objs.append((f"{where} {code} {mt}", media))
        for loc, media in media_objs:
            schema = media.get("schema")
            if not schema or "$ref" not in schema:
                continue
            if "example" in media:
                yield loc, schema["$ref"], media["example"]
            for name, ex in (media.get("examples") or {}).items():
                if "$ref" in ex:
                    ex = resolve_pointer(spec, ex["$ref"])
                yield f"{loc} example '{name}'", schema["$ref"], ex["value"]


def error_location(err) -> str:
    return "/" + "/".join(str(p) for p in err.absolute_path)


def format_error(err) -> str:
    return f"{error_location(err)}: {err.message[:200]}"


def check_embedded_examples(spec: dict) -> tuple[list[str], int]:
    errors, count = [], 0
    validators: dict[str, Draft202012Validator] = {}
    for loc, ref, value in embedded_examples(spec):
        count += 1
        v = validators.setdefault(ref, make_validator(spec, ref))
        try:
            for err in v.iter_errors(value):
                errors.append(f"{loc}: {format_error(err)}")
        except Unresolvable as exc:
            errors.append(f"{loc}: schema has an unresolvable $ref ({exc.__class__.__name__})")
            continue
        if ref.endswith("/Suspension"):
            errors.extend(f"{loc}: {e}" for e in semantic_errors(value))
    return errors, count


# ---------------------------------------------------------------- semantic rules
def _ts(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def semantic_errors(suspension: dict) -> list[str]:
    """Rules a server must enforce that JSON Schema cannot express.

    R1 every reason belongs to this suspension (suspension_id == id)
    R2 reason ids are unique within the suspension
    R3 corrects_reason_id points to an EARLIER reason in the same suspension
    R4 corrected_by_reason_ids is the exact inverse of corrects_reason_id
    R5 expected_resume_at, if set, is after started_at
    R6 resolution.resolved_at, if set, is not before started_at
    R7 reasons are listed in recorded_at order
    """
    errs: list[str] = []
    sid = suspension.get("id")
    reasons = suspension.get("reasons", [])
    index = {}
    for pos, r in enumerate(reasons):
        if r.get("suspension_id") != sid:
            errs.append(f"R1 reason {r.get('id')} has suspension_id {r.get('suspension_id')}, expected {sid}")
        if r.get("id") in index:
            errs.append(f"R2 duplicate reason id {r.get('id')}")
        index[r.get("id")] = pos
    for pos, r in enumerate(reasons):
        target = r.get("corrects_reason_id")
        if target is not None:
            if target not in index:
                errs.append(f"R3 reason {r['id']} corrects unknown reason {target}")
            elif index[target] >= pos:
                errs.append(f"R3 reason {r['id']} corrects a later reason {target}")
    expected_inverse: dict[str, set] = {}
    for r in reasons:
        if r.get("corrects_reason_id") in index:
            expected_inverse.setdefault(r["corrects_reason_id"], set()).add(r["id"])
    for r in reasons:
        listed = set(r.get("corrected_by_reason_ids", []))
        if listed != expected_inverse.get(r.get("id"), set()):
            errs.append(f"R4 reason {r.get('id')} corrected_by_reason_ids does not match corrections")
    started = suspension.get("started_at")
    if started and suspension.get("expected_resume_at"):
        if _ts(suspension["expected_resume_at"]) <= _ts(started):
            errs.append("R5 expected_resume_at must be after started_at")
    res = suspension.get("resolution")
    if started and res and _ts(res["resolved_at"]) < _ts(started):
        errs.append("R6 resolution.resolved_at is before started_at")
    times = [_ts(r["recorded_at"]) for r in reasons if "recorded_at" in r]
    if times != sorted(times):
        errs.append("R7 reasons are not in recorded_at order")
    return errs


# ---------------------------------------------------------------- examples.json
def check_cases(spec: dict, path: Path = EXAMPLES_PATH) -> tuple[list[str], int]:
    data = json.loads(path.read_text(encoding="utf-8"))
    errors, count = [], 0
    for case in data["cases"]:
        count += 1
        name, ref = case["name"], schema_ref_for(case["schema"])
        v = make_validator(spec, ref)
        try:
            found = list(v.iter_errors(case["instance"]))
        except Unresolvable as exc:
            errors.append(f"case '{name}': schema has an unresolvable $ref ({exc.__class__.__name__})")
            continue
        sem = semantic_errors(case["instance"]) if case.get("semantic") else []
        if case["valid"]:
            if found or sem:
                msgs = [format_error(e) for e in found] + sem
                errors.append(f"case '{name}' should be valid: {msgs}")
            continue
        expect = case.get("expect", {})
        if "rule" in expect:  # semantic failure expected
            if found:
                errors.append(f"case '{name}' should pass schema and fail {expect['rule']}, "
                              f"but schema failed: {[format_error(e) for e in found]}")
            elif not any(s.startswith(expect["rule"] + " ") for s in sem):
                errors.append(f"case '{name}' expected rule {expect['rule']}, got {sem}")
            continue
        if not found:
            errors.append(f"case '{name}' should be invalid but passed")
            continue
        if not any(matches(e, expect) for e in all_errors(found)):
            errors.append(f"case '{name}' failed for a different reason than expected "
                          f"{expect}: {[format_error(e) for e in found]}")
    return errors, count


def all_errors(errs):
    """Flatten jsonschema errors including oneOf/anyOf sub-errors (context)."""
    for e in errs:
        yield e
        yield from all_errors(e.context)


def matches(err, expect: dict) -> bool:
    if "keyword" in expect and err.validator != expect["keyword"]:
        return False
    if "path" in expect:
        if error_location(err) != expect["path"]:
            return False
    return True


# ---------------------------------------------------------------- schemas.json
def export_schemas(spec: dict) -> dict:
    defs = copy.deepcopy(spec["components"]["schemas"])
    text = json.dumps(defs).replace('"#/components/schemas/', '"#/$defs/')
    defs = json.loads(text)
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "$id": SCHEMAS_ID,
        "title": "AI Agent Suspension Reason API - schema definitions",
        "description": ("Generated from openapi.yaml components/schemas by validate.py "
                        "--write-schemas. Do not edit by hand. The OpenAPI-only keyword "
                        "'discriminator' is kept; JSON Schema validators ignore it."),
        "$defs": defs,
    }


def check_schemas_file(spec: dict, path: Path = SCHEMAS_PATH) -> list[str]:
    if not path.exists():
        return [f"{path.name} missing; run validate.py --write-schemas"]
    on_disk = json.loads(path.read_text(encoding="utf-8"))
    if on_disk != export_schemas(spec):
        return [f"{path.name} is out of date; run validate.py --write-schemas"]
    try:
        Draft202012Validator.check_schema(on_disk)
    except Exception as exc:  # noqa: BLE001
        return [f"{path.name} is not a valid JSON Schema: {exc}"]
    return []


def check_format_support() -> list[str]:
    """Make sure date-time and uri format checks are actually active."""
    fc = FormatChecker()
    problems = []
    if fc.conforms("not-a-date", "date-time"):
        problems.append("date-time format is not enforced (pip install rfc3339-validator)")
    if fc.conforms("not a uri", "uri"):
        problems.append("uri format is not enforced (pip install rfc3987)")
    return problems


# ---------------------------------------------------------------- main
def run_all(spec_path: Path = SPEC_PATH, examples_path: Path = EXAMPLES_PATH,
            schemas_path: Path = SCHEMAS_PATH, out=sys.stdout) -> int:
    spec = load_spec(spec_path)
    failures = 0

    def report(title, errs, extra=""):
        nonlocal failures
        status = "PASS" if not errs else "FAIL"
        print(f"[{status}] {title}{extra}", file=out)
        for e in errs:
            print(f"    - {e}", file=out)
        failures += len(errs)

    report("format checkers active", check_format_support())
    report("OpenAPI 3.1 document is valid", check_openapi(spec))
    report("lint rules", check_lint(spec))
    errs, n = check_embedded_examples(spec)
    report("embedded examples validate", errs, f" ({n} examples)")
    errs, n = check_cases(spec, examples_path)
    report("examples.json cases behave as expected", errs, f" ({n} cases)")
    report("schemas.json in sync with openapi.yaml", check_schemas_file(spec, schemas_path))
    print("OK" if failures == 0 else f"{failures} problem(s)", file=out)
    return 0 if failures == 0 else 1


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--write-schemas", action="store_true",
                    help="regenerate schemas.json from openapi.yaml and exit")
    args = ap.parse_args(argv)
    if args.write_schemas:
        data = export_schemas(load_spec())
        SCHEMAS_PATH.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        print(f"wrote {SCHEMAS_PATH.name} ({len(data['$defs'])} definitions)")
        return 0
    return run_all()


if __name__ == "__main__":
    sys.exit(main())
