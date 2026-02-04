from __future__ import annotations
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple
import re

from autovis.kg.neo4j_connector import KGConstraint, MetaModelConnector
from autovis.generation.models import QueryPlan


@dataclass
class CanonicalNorm:
    norm_id: str
    title: str
    severity: Optional[str]  # must/should/may (best-effort)
    scope: Optional[str]     # class or attribute tag (best-effort)
    condition: Optional[str]
    requirement: Optional[str]
    check_hint: Optional[str]
    raw: Dict[str, Any]


_SEVERITY_PATTERNS = [
    ("must", re.compile(r"\bmust\b", re.I)),
    ("should", re.compile(r"\bshould\b", re.I)),
    ("may", re.compile(r"\bmay\b", re.I)),
    ("shall", re.compile(r"\bshall\b", re.I)),
    ("forbidden", re.compile(r"\bshall\s+not\b|\bmust\s+not\b|\bforbidden\b", re.I)),
]


def _guess_severity(text: str) -> Optional[str]:
    if not text:
        return None
    for sev, pat in _SEVERITY_PATTERNS:
        if pat.search(text):
            return sev
    return None


def canonicalize(con: KGConstraint) -> CanonicalNorm:
    # Minimal, non-destructive canonicalization.
    title = (con.title or con.cid or con.norm_id).strip()

    raw_text = " ".join([str(con.title or ""), str(con.expression or ""), str(con.value or "")]).strip()
    severity = _guess_severity(raw_text)

    # scope best-effort: if constraint node constrains something, keep its IRI; else use applies_to_class tag
    scope = con.applies_to_class or con.constrains

    # heuristic split: treat expression as requirement; condition unknown
    requirement = None
    condition = None
    check_hint = None

    if con.expression:
        requirement = con.expression.strip()
        # hint: look for comparison
        if any(op in con.expression for op in ["<=", ">=", "<", ">", "=", "->size()", "size()", "notEmpty"]):
            check_hint = "expression"
    elif con.value is not None:
        requirement = f"value == {con.value}"

    if con.scope_path:
        condition = " / ".join(con.scope_path)

    raw = {
        "cid": con.cid,
        "constraint_type": con.constraint_type,
        "id_type": con.id_type,
        "is_active": con.is_active,
        "expression": con.expression,
        "value": con.value,
        "scope_path": con.scope_path,
        "targets": con.targets,
        "references": con.references,
        "section_iri": con.section_iri,
        "applies_to_class": con.applies_to_class,
        "constrains": con.constrains,
    }
    return CanonicalNorm(
        norm_id=con.norm_id,
        title=title,
        severity=severity,
        scope=scope,
        condition=condition,
        requirement=requirement,
        check_hint=check_hint,
        raw=raw
    )

# -------------------------
# NEW: selection + ranking
# -------------------------

def _safe_lower(x: Any) -> str:
    try:
        return str(x or "").lower()
    except Exception:
        return ""

def _score_constraint(con: KGConstraint, plan: QueryPlan) -> float:
    """
    Deterministic scoring for Top-K selection.
    - prefer id_type order
    - prefer constraint_type order
    - small bonus for term overlap
    """
    score = 0.0

    # active first
    if con.is_active is True:
        score += 1.5
    elif con.is_active is False:
        score -= 2.0

    # id_type preference
    id_type = (con.id_type or "other").strip()
    if id_type in plan.id_type_preference:
        # earlier is better
        score += 5.0 - float(plan.id_type_preference.index(id_type)) * 0.5
    else:
        score += 0.2  # still allow if relevant

    # constraint_type priority
    ctype = (con.constraint_type or "other").strip()
    if ctype in plan.constraint_type_priority:
        score += 6.0 - float(plan.constraint_type_priority.index(ctype)) * 0.6
    else:
        score += 0.1

    # text overlap
    blob = " ".join([_safe_lower(con.title), _safe_lower(con.expression), _safe_lower(con.value)])
    terms = [t.strip().lower() for t in (plan.terms or []) if t and len(t.strip()) >= 2]
    if terms:
        hit = sum(1 for t in terms[:12] if t in blob)
        score += min(2.0, 0.4 * hit)

    # slight boost if it has references (useful for TPS->constr closure)
    if con.references:
        score += 0.2

    return score


def select_constraints_for_question(
    kg: MetaModelConnector,
    class_tags: List[str],
    plan: QueryPlan,
) -> List[KGConstraint]:
    """
    Fetch constraints for the given class_tags (touched/selected),
    then filter+rank to Top-K based on plan.
    """
    all_cons: List[KGConstraint] = []
    seen: set[str] = set()

    # fetch
    for ct in class_tags:
        try:
            cons = kg.get_constraints_for_class(ct)
        except Exception:
            cons = []
        for c in cons:
            if not c or not c.norm_id:
                continue
            if c.norm_id in seen:
                continue
            seen.add(c.norm_id)
            all_cons.append(c)

    # rank
    ranked = sorted(all_cons, key=lambda c: _score_constraint(c, plan), reverse=True)
    top = ranked[: max(1, int(plan.topk_norms))]

    # expand references closure if requested
    if plan.expand_references:
        budget = int(plan.max_reference_expansions)
        extra: List[KGConstraint] = []
        for c in top:
            if budget <= 0:
                break
            refs = c.references or []
            for rid in refs:
                if budget <= 0:
                    break
                if not rid or rid in seen:
                    continue
                got = kg.get_constraint_by_id(rid)
                if got and got.norm_id and got.norm_id not in seen:
                    seen.add(got.norm_id)
                    extra.append(got)
                    budget -= 1
        top = top + extra

    return top


def select_and_canonicalize_norms(
    kg: MetaModelConnector,
    class_tags: List[str],
    plan: QueryPlan,
) -> List[CanonicalNorm]:
    cons = select_constraints_for_question(kg, class_tags, plan)
    # canonicalize + stable order
    out = [canonicalize(c) for c in cons]
    return out
