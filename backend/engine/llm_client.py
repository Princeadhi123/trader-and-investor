"""Snowflake Cortex: open-weight LLMs (AI_COMPLETE) and the text encoder (AI_EMBED).

Settings come from the environment, or from the file SNOWFLAKE_ENV_FILE points to, so the access
token never has to be copied into this project.
"""
import json
import os
import re
import time
from pathlib import Path
from typing import Optional

import httpx
import numpy as np

import engine.config  # noqa: F401  loads .env
from engine import web

KEYS = ("SNOWFLAKE_ACCOUNT_HOST", "SNOWFLAKE_PAT", "SNOWFLAKE_WAREHOUSE", "SNOWFLAKE_ROLE")
ENCODER = "snowflake-arctic-embed-l-v2.0-8k"        # 1,024 numbers per text, reads up to 8,192 tokens


class LLMError(RuntimeError):
    pass


_problem = ""


def problem() -> str:
    """What was wrong with the last request, or nothing. The engine works on without the LLM, so somebody has to say it."""
    return _problem


def _settings() -> dict[str, str]:
    values: dict[str, str] = {}
    env_file = os.getenv("SNOWFLAKE_ENV_FILE", "")
    if env_file and Path(env_file).is_file():
        for line in Path(env_file).read_text(encoding="utf-8-sig", errors="replace").splitlines():
            key, sep, value = line.partition("=")
            if sep and key.strip() in KEYS:
                values[key.strip()] = value.strip().strip("\"'")
    values.update({k: os.environ[k] for k in KEYS if os.getenv(k)})
    return values


def is_configured() -> bool:
    values = _settings()
    return bool(values.get("SNOWFLAKE_PAT")) and bool(re.fullmatch(
        r"[A-Za-z0-9.-]+\.snowflakecomputing\.com", values.get("SNOWFLAKE_ACCOUNT_HOST", ""), re.I))


def _run(statement: str, bindings: list[str], timeout: float) -> list[list]:
    global _problem
    if not is_configured():
        raise LLMError("Snowflake is not configured (set SNOWFLAKE_ENV_FILE in backend/.env)")
    try:
        rows = _ask(statement, bindings, timeout)
        _problem = ""
        return rows
    except LLMError as exc:
        _problem = str(exc)
        raise


def _ask(statement: str, bindings: list[str], timeout: float) -> list[list]:
    """Run one SQL statement and return all its rows."""
    values = _settings()
    url = f"https://{values['SNOWFLAKE_ACCOUNT_HOST']}/api/v2/statements"
    headers = {"Authorization": f"Bearer {values['SNOWFLAKE_PAT']}", "Accept": "application/json",
               "X-Snowflake-Authorization-Token-Type": "PROGRAMMATIC_ACCESS_TOKEN", "User-Agent": "trading-engine/1.0"}
    payload = {"statement": statement, "timeout": int(timeout), "warehouse": values.get("SNOWFLAKE_WAREHOUSE", "COMPUTE_WH"),
               "bindings": {str(i + 1): {"type": "TEXT", "value": v} for i, v in enumerate(bindings)}}
    if values.get("SNOWFLAKE_ROLE"):
        payload["role"] = values["SNOWFLAKE_ROLE"]
    deadline = time.monotonic() + timeout
    try:
        with httpx.Client(headers=headers, timeout=min(timeout, 90), verify=web.trusted()) as client:
            response = client.post(url, json=payload)
            while response.status_code == 202:
                if time.monotonic() > deadline:
                    raise LLMError("Snowflake request timed out")
                time.sleep(1)
                response = client.get(f"{url}/{response.json()['statementHandle']}")
            if response.status_code in (401, 403):
                raise LLMError(f"Snowflake refused the access token (HTTP {response.status_code}). It may have expired")
            if response.status_code != 200:
                raise LLMError(f"Snowflake returned HTTP {response.status_code}")
            body = response.json()
            rows = body.get("data") or []
            for part in range(1, len(body.get("resultSetMetaData", {}).get("partitionInfo") or [])):
                more = client.get(f"{url}/{body['statementHandle']}", params={"partition": part})
                more.raise_for_status()
                rows += more.json()["data"]
    except (httpx.HTTPError, ValueError, KeyError) as exc:
        raise LLMError(f"Snowflake request failed: {type(exc).__name__}") from None
    if not rows:
        raise LLMError("Snowflake returned nothing")
    return rows


def _checked(model: str) -> str:
    if not re.fullmatch(r"[A-Za-z0-9._-]+", model):
        raise LLMError("Invalid model name")
    return model


def _text(value: Optional[str]) -> str:
    try:
        return json.loads(value) if value.startswith('"') else value
    except (AttributeError, ValueError):
        raise LLMError("Snowflake returned no completion") from None


def complete(prompt: str, model: str, max_tokens: int = 1500, timeout: float = 90) -> str:
    """One completion at temperature 0. Models that think first need many more tokens than they answer with."""
    rows = _run(f"SELECT AI_COMPLETE(model => '{_checked(model)}', prompt => ?, "
                "model_parameters => PARSE_JSON(?)::OBJECT)",
                [prompt, json.dumps({"temperature": 0, "max_tokens": max_tokens})], timeout)
    return _text(rows[0][0])


def complete_many(prompts: list[str], model: str, max_tokens: int = 1500, timeout: float = 560) -> list[str]:
    """The same for many prompts in one request. If one prompt fails, the whole request does."""
    rows = _run(f"SELECT p.index, AI_COMPLETE(model => '{_checked(model)}', prompt => p.value::STRING, "
                "model_parameters => PARSE_JSON(?)::OBJECT) FROM TABLE(FLATTEN(PARSE_JSON(?))) p",
                [json.dumps({"temperature": 0, "max_tokens": max_tokens}), json.dumps(prompts)], timeout)
    answers = {int(index): value for index, value in rows}
    return [_text(answers.get(i)) for i in range(len(prompts))]


def embed(texts: list[str], model: str = ENCODER, timeout: float = 180) -> np.ndarray:
    """[texts, 1024] unit vectors. Texts about similar things point in similar directions."""
    if not texts:
        return np.zeros((0, 1024), np.float32)
    rows = _run(f"SELECT p.index, AI_EMBED('{_checked(model)}', p.value::STRING)::ARRAY "
                "FROM TABLE(FLATTEN(PARSE_JSON(?))) p", [json.dumps(texts)], timeout)
    vectors = {int(index): json.loads(value) for index, value in rows if value}
    if len(vectors) != len(texts):
        raise LLMError("Snowflake did not encode every text")
    out = np.array([vectors[i] for i in range(len(texts))], np.float32)
    return out / np.linalg.norm(out, axis=1, keepdims=True)
