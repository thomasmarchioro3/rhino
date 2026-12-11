"""Local copy of the MITRE ATT&CK Enterprise taxonomy, tactic partitions and the
code-level validation routine used before the refinement step (paper Sec. IV-D)."""

import json
import random
import re
import urllib.request
from pathlib import Path

ATTACK_VERSION = "17.1"
STIX_URL = ("https://raw.githubusercontent.com/mitre-attack/attack-stix-data/master/"
            "enterprise-attack/enterprise-attack-{v}.json")
KB_DIR = Path("data/attack")

# The 14 Enterprise tactics in kill-chain order.
TACTICS = [
    "Reconnaissance", "Resource Development", "Initial Access", "Execution", "Persistence",
    "Privilege Escalation", "Defense Evasion", "Credential Access", "Discovery",
    "Lateral Movement", "Collection", "Command and Control", "Exfiltration", "Impact",
]

# Default 5-group kill-chain partition (paper Sec. IV-C).
_G1 = ["Reconnaissance", "Resource Development", "Initial Access"]
_G2 = ["Execution", "Persistence", "Privilege Escalation", "Defense Evasion"]
_G3 = ["Credential Access", "Discovery"]
_G4 = ["Lateral Movement", "Collection"]
_G5 = ["Command and Control", "Exfiltration", "Impact"]


def _random5(seed=42):
    """V3: same group sizes as the default partition, tactics assigned at random."""
    tactics = TACTICS[:]
    random.Random(seed).shuffle(tactics)
    groups, i = [], 0
    for size in (3, 4, 2, 2, 3):
        groups.append(tactics[i:i + size])
        i += size
    return groups


PARTITIONS = {
    "kc5": [_G1, _G2, _G3, _G4, _G5],                       # default
    "kc3": [_G1, _G2 + _G3, _G4 + _G5],                     # V1
    "kc7": [TACTICS[i:i + 2] for i in range(0, 14, 2)],     # V2
    "random5": _random5(),                                  # V3
    "none": [TACTICS],                                      # V4
}


def _clean(text):
    text = re.sub(r"\(Citation:[^)]*\)", "", text or "")
    text = re.sub(r"<code>|</code>", "", text)
    text = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", text)  # markdown links -> label
    return re.sub(r"\s+", " ", text).strip()


def download(version=ATTACK_VERSION):
    """Download the STIX bundle once and store a compact {id: technique} JSON."""
    KB_DIR.mkdir(parents=True, exist_ok=True)
    out = KB_DIR / f"enterprise-attack-{version}.json"
    if out.exists():
        return out
    print(f"Downloading MITRE ATT&CK Enterprise v{version} ...")
    with urllib.request.urlopen(STIX_URL.format(v=version)) as r:
        bundle = json.load(r)
    shortname = {o["x_mitre_shortname"]: o["name"] for o in bundle["objects"]
                 if o["type"] == "x-mitre-tactic"}
    techniques = {}
    for o in bundle["objects"]:
        if o["type"] != "attack-pattern" or o.get("revoked") or o.get("x_mitre_deprecated"):
            continue
        ext = next(r for r in o["external_references"] if r["source_name"] == "mitre-attack")
        techniques[ext["external_id"]] = {
            "name": o["name"],
            "tactics": [shortname[p["phase_name"]] for p in o.get("kill_chain_phases", [])
                        if p["kill_chain_name"] == "mitre-attack"],
            "description": _clean(o.get("description", "")),
        }
    out.write_text(json.dumps(dict(sorted(techniques.items())), indent=1))
    return out


class AttackKB:
    def __init__(self, version=ATTACK_VERSION):
        self.techniques = json.loads(download(version).read_text())
        self._tactic_by_key = {self._key(t): t for t in TACTICS}

    @staticmethod
    def _key(tactic):
        return re.sub(r"[^a-z]", "", (tactic or "").lower())

    def tactic(self, name):
        """Normalize 'credential-access' / 'Credential Access' / 'TA0006'-less names."""
        return self._tactic_by_key.get(self._key(name))

    def techniques_for_tactic(self, tactic):
        return [(tid, t["name"]) for tid, t in self.techniques.items()
                if tactic in t["tactics"] and "." not in tid]

    def group_catalog(self, group):
        """Text listing of the (parent) techniques of each tactic in a tactic group."""
        lines = []
        for tactic in group:
            items = "; ".join(f"{tid} {name}" for tid, name in self.techniques_for_tactic(tactic))
            lines.append(f"[{tactic}] {items}")
        return "\n".join(lines)

    def validate(self, technique_id, tactic):
        """Return an error string, or None if the (technique, tactic) pair is valid."""
        tid = (technique_id or "").strip().upper()
        if tid not in self.techniques:
            return f"technique ID '{technique_id}' does not exist in MITRE ATT&CK v{ATTACK_VERSION}"
        valid = self.techniques[tid]["tactics"]
        if self.tactic(tactic) not in valid:
            return f"tactic '{tactic}' is not a valid tactic for {tid}; valid tactics: {', '.join(valid)}"
        return None

    def annotate(self, candidates, max_desc_chars=700):
        """Attach the official definition and any detected error to each candidate."""
        out = []
        for c in candidates:
            tid = (c.get("technique_id") or "").strip().upper()
            t = self.techniques.get(tid)
            out.append({
                **c,
                "official_name": t["name"] if t else None,
                "official_tactics": t["tactics"] if t else None,
                "official_description": t["description"][:max_desc_chars] if t else None,
                "error": self.validate(tid, c.get("tactic")),
            })
        return out
