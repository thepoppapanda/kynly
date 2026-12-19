"""Validated, local-only four-agent team profiles."""
import json
import math
from pathlib import Path
from skill_loader import reference, SPECIALIZATION_IDS

ROLE_IDS = ("specification", "implementation", "verification")

def bounded_string(value, name, limit):
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise ValueError(f"Invalid {name}")
    return value.strip()

def load_team(path):
    raw = Path(path).read_bytes()
    if len(raw) > 32768:
        raise ValueError("Team profile exceeds 32 KiB")
    data = json.loads(raw.decode("utf-8-sig"))
    if not isinstance(data, dict) or type(data.get("version")) is not int or data["version"] not in (1,2,3,4,5):
        raise ValueError("Unsupported team profile version")
    expected = {"version","name","reviewers","coordinator","inference"}
    if data["version"] >= 2:
        expected.add("foundation")
    if data["version"] >= 3:
        expected.add("specializations")
    if set(data) != expected:
        raise ValueError("Unexpected team profile fields")
    name = bounded_string(data["name"], "team name", 100)
    reviewers = data["reviewers"]
    if not isinstance(reviewers, list) or len(reviewers) != 3:
        raise ValueError("Exactly three reviewers required")
    normalized = []
    for item, expected in zip(reviewers, ROLE_IDS):
        if not isinstance(item, dict) or set(item) != {"role","model","criteria"} or item["role"] != expected:
            raise ValueError(f"Expected reviewer role {expected}")
        normalized.append({"role":expected, "model":bounded_string(item["model"], "model", 200),
                           "criteria":bounded_string(item["criteria"], "criteria", 1500)})
    coordinator = data["coordinator"]
    if not isinstance(coordinator, dict) or set(coordinator) != {"model"}:
        raise ValueError("Expected coordinator model")
    inference = data["inference"]
    if not isinstance(inference, dict) or set(inference) != {"temperature","max_tokens"}:
        raise ValueError("Invalid inference configuration")
    temperature, maximum = inference["temperature"], inference["max_tokens"]
    if type(temperature) not in (int,float) or not math.isfinite(temperature) or not 0 <= temperature <= 1:
        raise ValueError("Temperature must be between 0 and 1")
    if type(maximum) is not int or not 512 <= maximum <= 4096:
        raise ValueError("max_tokens must be 512 to 4096")
    result = {"version":data["version"],"name":name,"reviewers":normalized,
            "coordinator":{"model":bounded_string(coordinator["model"],"coordinator model",200)},
            "inference":{"temperature":temperature,"max_tokens":maximum}}
    if data["version"] >= 2:
        f = data["foundation"]
        if not isinstance(f,dict) or set(f)!={"skills","rubric"} or not isinstance(f["skills"],list):
            raise ValueError("Invalid foundation")
        result["foundation"] = {"skills":[reference(r) for r in f["skills"]],"rubric":reference(f["rubric"])}
    if data["version"] >= 3:
        roles = data["specializations"]
        if not isinstance(roles, dict) or set(roles) != set(SPECIALIZATION_IDS) or any(not isinstance(v, list) for v in roles.values()):
            raise ValueError("Invalid specializations")
        result["specializations"] = {role: [reference(r) for r in refs] for role, refs in roles.items()}
    return result
