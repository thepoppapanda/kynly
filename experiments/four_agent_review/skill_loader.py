"""Versioned trusted local skill and rubric loader for the review pilot."""
import hashlib
import json
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parent
SLUG = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
VERSION = re.compile(r"[0-9]+\.[0-9]+\.[0-9]+")
FOUNDATION_IDS = ("benchmark-standards","critical-analysis","scope-preservation",
                  "evidence-validation","structured-reporting")

def reference(value):
    if not isinstance(value, dict) or set(value) != {"id","version"}:
        raise ValueError("Invalid skill/rubric reference")
    if not isinstance(value["id"], str) or not SLUG.fullmatch(value["id"]):
        raise ValueError("Invalid reference ID")
    if not isinstance(value["version"], str) or not VERSION.fullmatch(value["version"]):
        raise ValueError("Invalid reference version")
    return dict(value)

def bounded_read(root, relative):
    root = root.resolve()
    path = (root / relative).resolve()
    if not path.is_relative_to(root):
        raise ValueError("Asset outside trusted library")
    with path.open("rb") as f:
        data = f.read(8193)
    if len(data) > 8192:
        raise ValueError("Skill or rubric exceeds 8 KiB")
    return data

def load_skill(ref, root=ROOT):
    data = bounded_read(root, Path("skills") / ref["id"] / "SKILL.md")
    # Git and Windows editors may write CRLF, LF, or an optional UTF-8 BOM.
    # Normalize line boundaries for parsing only; fingerprint the raw bytes.
    lines = data.decode("utf-8-sig").splitlines()
    if not lines or lines[0] != "---" or "---" not in lines[1:]:
        raise ValueError("Missing skill frontmatter")
    end = lines.index("---", 1)
    fields = {}
    for line in lines[1:end]:
        key, sep, value = line.partition(":")
        if not sep or key in fields or not value.strip():
            raise ValueError("Invalid skill frontmatter")
        fields[key] = value.strip()
    if set(fields) != {"name","version","description"} or fields["name"] != ref["id"] or fields["version"] != ref["version"]:
        raise ValueError("Skill identity/version mismatch")
    body = "\n".join(lines[end+1:]).strip()
    if not body:
        raise ValueError("Empty skill body")
    return f"Skill: {ref['id']} ({ref['version']})\n{body}", {**ref,"kind":"skill","sha256":hashlib.sha256(data).hexdigest()}

def load_foundation(config, root=ROOT):
    if not isinstance(config, dict) or set(config) != {"skills","rubric"}:
        raise ValueError("Invalid foundation configuration")
    refs = config["skills"]
    if not isinstance(refs, list):
        raise ValueError("Expected foundation skill list")
    refs = [reference(x) for x in refs]
    if tuple(r["id"] for r in refs) != FOUNDATION_IDS:
        raise ValueError("Expected five foundation skills in approved order")
    entries = []
    manifest = []
    for ref in refs:
        entry, asset = load_skill(ref, root)
        entries.append(entry)
        manifest.append(asset)
    ref = reference(config["rubric"])
    if ref["id"] != "terminal-bench-public-v1":
        raise ValueError("Unknown public rubric")
    data = bounded_read(root, Path("rubrics") / (ref["id"] + ".json"))
    rubric = json.loads(data.decode("utf-8-sig"))
    if not isinstance(rubric, dict) or rubric.get("id") != ref["id"] or rubric.get("version") != ref["version"] or rubric.get("status") != "public-reference-only":
        raise ValueError("Rubric identity/version/status mismatch")
    criteria = rubric.get("criteria")
    if not isinstance(criteria, list) or len(criteria) != 6 or any(not isinstance(c,dict) or set(c)!={"id","description"} or not all(isinstance(v,str) and v.strip() for v in c.values()) for c in criteria):
        raise ValueError("Invalid rubric criteria")
    if not isinstance(rubric.get("scope"),str) or not rubric["scope"].strip():
        raise ValueError("Invalid rubric scope")
    entries.append("Public-reference rubric: " + rubric["scope"] + "\n" +
                   "\n".join(c["id"]+": "+c["description"] for c in criteria))
    manifest.append({**ref,"kind":"rubric","sha256":hashlib.sha256(data).hexdigest()})
    combined = "\n\n".join(entries)
    if len(combined) > 12000:
        raise ValueError("Combined foundation exceeds 12000 characters")
    return combined, manifest


SPECIALIZATION_IDS = {
    "specification": ("requirements-analysis", "difficulty-assessment"),
    "implementation": (),
    "verification": (),
    "coordinator": (),
}

REVIEWER_SPECIALIZATION_IDS = {
    **SPECIALIZATION_IDS,
    "implementation": ("technical-feasibility", "environment-analysis"),
    "verification": ("acceptance-criteria", "test-analysis", "verification-integrity"),
}

FULL_SPECIALIZATION_IDS = {
    **REVIEWER_SPECIALIZATION_IDS,
    "coordinator": ("feedback-reconciliation", "revision-management", "issue-lifecycle-management"),
}

def load_specializations(config, root=ROOT, *, profile_version=3):
    approved_roles = {3: SPECIALIZATION_IDS, 4: REVIEWER_SPECIALIZATION_IDS,
                      5: FULL_SPECIALIZATION_IDS}.get(profile_version)
    if approved_roles is None:
        raise ValueError("Unknown specialization profile version")
    if not isinstance(config, dict) or set(config) != set(approved_roles):
        raise ValueError("Invalid specialization role mapping")
    texts, manifest = {}, []
    for role, approved in approved_roles.items():
        if not isinstance(config[role], list):
            raise ValueError("Expected specialization skill list")
        refs = [reference(r) for r in config[role]]
        if tuple(r["id"] for r in refs) != approved:
            raise ValueError("Invalid specialization skill assignment: " + role)
        entries = []
        for ref in refs:
            entry, asset = load_skill(ref, root)
            entries.append(entry)
            manifest.append({**asset, "role": role})
        texts[role] = "\n\n".join(entries)
        if len(texts[role]) > 6000:
            raise ValueError("Combined role skills exceed 6000 characters")
    return texts, manifest
