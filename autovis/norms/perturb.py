from __future__ import annotations
from dataclasses import dataclass
from typing import Optional, Dict, Any, List
import copy
import re
from autovis.norms.canonicalize import CanonicalNorm


@dataclass
class PerturbationSpec:
    kind: str  # "D-Flip" | "C-Threshold" | "Scope-Swap"
    norm_id: str
    params: Dict[str, Any]
    expected_direction: Dict[str, Any]  # e.g. {"decision_flip": ["non_compliant","compliant"]}


def apply_perturbation(norms: List[CanonicalNorm], spec: PerturbationSpec) -> List[CanonicalNorm]:
    out = [copy.deepcopy(n) for n in norms]
    for n in out:
        if n.norm_id != spec.norm_id:
            continue

        if spec.kind == "D-Flip":
            # flip "must" <-> "must not" (best-effort string transformation)
            if n.requirement:
                req = n.requirement
                if re.search(r"\bmust\s+not\b", req, re.I):
                    req = re.sub(r"\bmust\s+not\b", "must", req, flags=re.I)
                elif re.search(r"\bshall\s+not\b", req, re.I):
                    req = re.sub(r"\bshall\s+not\b", "shall", req, flags=re.I)
                elif re.search(r"\bmust\b", req, re.I):
                    req = re.sub(r"\bmust\b", "must not", req, count=1, flags=re.I)
                n.requirement = req
                n.title = (n.title or "") + " [PERTURBED:D-Flip]"
            return out

        if spec.kind == "C-Threshold":
            # replace a numeric value inside requirement
            new_val = spec.params.get("new_value")
            old_val = spec.params.get("old_value")
            if n.requirement and new_val is not None:
                req = n.requirement
                if old_val is not None:
                    req = req.replace(str(old_val), str(new_val))
                else:
                    # fallback: replace first number
                    req = re.sub(r"(\d+(?:\.\d+)?)", str(new_val), req, count=1)
                n.requirement = req
                n.title = (n.title or "") + " [PERTURBED:C-Threshold]"
            return out

        if spec.kind == "Scope-Swap":
            # change scope to a new class/attr tag or IRI
            new_scope = spec.params.get("new_scope")
            if new_scope:
                n.scope = new_scope
                n.title = (n.title or "") + " [PERTURBED:Scope-Swap]"
            return out

    return out
