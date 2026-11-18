"""API fuzzing (Phase 13, §81): every consumer endpoint, malformed input, never a server error.

Each operation in the API's own OpenAPI schema is called with generated path values, query
values and bodies (well-formed, wrongly typed, oversized, injection-shaped, control characters),
signed out and as a signed-in member. Every answer must be a deliberate one: below 500 and in the
error envelope. The generator is seeded, so a failure repeats exactly; the seed and the request
are printed with it.

Runs only against the test database and emulators (never a cloud environment).
"""

from __future__ import annotations

import json
import random
import re
from typing import Any
from urllib.parse import quote

import pytest

from tests.integration.auth_helpers import INTEGRITY, bearer
from tests.integration.conftest import DbUrls
from tests.integration.order_helpers import p6_env
from tests.integration.product_helpers import idem

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

SEED = 20261119
CASES_PER_OPERATION = 4
_METHODS = ("get", "post", "put", "patch", "delete")
_PARAM = re.compile(r"\{([^}]+)\}")

STRINGS = [
    "",
    "a",
    "A" * 5000,
    "ORD-0000000000000000",
    "USR-AAAAAAAAAAAA",
    "REF-ABCDEFGHJKMN",
    "PRD-ZZZZZZZZZZZZ",
    "../../etc/passwd",
    "' OR 1=1 --",
    "<script>alert(1)</script>",
    "\u0000nul",
    "line\r\nbreak",
    "😀🙂",
    "-1",
    "NaN",
    "1e309",
    "%00",
    "${jndi:ldap://x}",
]
INTEGERS = [-1, 0, 1, 7, 2**31, 2**63, -(2**63) - 1, 10**30]


def _resolve(schema: dict[str, Any], spec: dict[str, Any]) -> dict[str, Any]:
    while "$ref" in schema:
        name = schema["$ref"].rsplit("/", 1)[-1]
        schema = spec["components"]["schemas"][name]
    return schema


def _value(  # noqa: PLR0911 - one return per schema kind
    schema: dict[str, Any], spec: dict[str, Any], rng: random.Random, depth: int = 0
) -> Any:
    schema = _resolve(schema, spec)
    if rng.random() < 0.15 or depth > 4:  # a wrong type anywhere
        return rng.choice([None, True, rng.choice(INTEGERS), rng.choice(STRINGS), [], {}])
    for key in ("anyOf", "oneOf", "allOf"):
        if key in schema:
            return _value(rng.choice(schema[key]), spec, rng, depth + 1)
    if "enum" in schema:
        return rng.choice([*schema["enum"], rng.choice(STRINGS)])
    kind = schema.get("type")
    if kind == "object" or "properties" in schema:
        props = schema.get("properties", {})
        body = {
            name: _value(sub, spec, rng, depth + 1)
            for name, sub in props.items()
            if name in schema.get("required", []) or rng.random() < 0.5
        }
        if rng.random() < 0.2:
            body[rng.choice(STRINGS) or "extra"] = rng.choice(STRINGS)
        return body
    if kind == "array":
        items = schema.get("items", {})
        return [_value(items, spec, rng, depth + 1) for _ in range(rng.choice([0, 1, 3, 60]))]
    if kind == "integer":
        return rng.choice(INTEGERS)
    if kind == "number":
        return rng.choice([*INTEGERS, 0.5, -0.0, 1.7e308])
    if kind == "boolean":
        return rng.choice([True, False])
    if kind == "null":
        return None
    return rng.choice(STRINGS)


def _operations(spec: dict[str, Any]) -> list[tuple[str, str, dict[str, Any]]]:
    return [
        (method, path, operation)
        for path, item in sorted(spec["paths"].items())
        for method, operation in sorted(item.items())
        if method in _METHODS
    ]


def _case(
    path: str, operation: dict[str, Any], spec: dict[str, Any], rng: random.Random
) -> tuple[str, dict[str, Any], Any]:
    url = _PARAM.sub(lambda _: quote(rng.choice(STRINGS) or "x", safe=""), path)
    query = {
        param["name"]: rng.choice([*STRINGS, *map(str, INTEGERS)])
        for param in operation.get("parameters", [])
        if param.get("in") == "query" and rng.random() < 0.7
    }
    body: Any = None
    content = operation.get("requestBody", {}).get("content", {})
    if "application/json" in content:
        body = _value(content["application/json"].get("schema", {}), spec, rng)
        if rng.random() < 0.1:
            body = rng.choice([[], "text", 12, None])
    return url, query, body


async def test_no_endpoint_answers_a_server_error_to_malformed_input(db_urls: DbUrls) -> None:
    rng = random.Random(SEED)  # noqa: S311 - test data, not security
    async with p6_env(db_urls) as env:
        member = await env.member("fuzzmember")
        spec = env.app.openapi()
        operations = _operations(spec)
        assert len(operations) > 50  # the whole consumer API, not an empty schema
        failures: list[str] = []
        for method, path, operation in operations:
            for case in range(CASES_PER_OPERATION):
                url, query, body = _case(path, operation, spec, rng)
                signed_in = case % 2 == 1
                headers = (
                    {**bearer(member.access_token), **INTEGRITY, **idem()} if signed_in else {}
                )
                response = await env.api.client.request(
                    method.upper(),
                    url,
                    params=query,
                    content=None if body is None else json.dumps(body),
                    headers={**headers, "content-type": "application/json"},
                )
                if response.status_code >= 500:
                    failures.append(
                        f"{method.upper()} {url} signed_in={signed_in} query={query!r} "
                        f"body={json.dumps(body)[:300]} -> {response.status_code} "
                        f"{response.text[:200]}"
                    )
                elif response.status_code >= 400:
                    error = response.json().get("error", {})
                    if not isinstance(error, dict) or "code" not in error:
                        failures.append(f"{method.upper()} {url}: refusal outside the envelope")
        assert not failures, f"seed {SEED}:\n" + "\n".join(failures[:40])
