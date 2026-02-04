from __future__ import annotations
from dataclasses import dataclass
from typing import List, Optional, Dict, Any, Tuple
from autovis.generation.models import AnswerBundle
from autovis.validation.validator import ValidationReport
from autovis.linking.meta_model_linker import LinkedConcept


@dataclass
class Metrics:
    alignment_f1: Optional[float] = None
    compliance_accuracy: Optional[float] = None
    citation_precision: Optional[float] = None
    psf: Optional[float] = None  # perturbation sensitivity faithfulness


def f1_from_sets(pred: List[str], gold: List[str]) -> float:
    ps = set(pred)
    gs = set(gold)
    tp = len(ps & gs)
    prec = tp / max(1, len(ps))
    rec = tp / max(1, len(gs))
    if prec + rec == 0:
        return 0.0
    return 2 * prec * rec / (prec + rec)


def alignment_metric(pred_concepts: List[Dict[str, Any]], gold_alignment: Optional[List[str]]) -> Optional[float]:
    if not gold_alignment:
        return None
    pred = []
    for c in pred_concepts:
        if c.get("kind") == "Class" and c.get("xml_tag"):
            pred.append(c["xml_tag"])
    return f1_from_sets(pred, gold_alignment)


def compliance_metric(pred_decision: str, gold_decision: Optional[str]) -> Optional[float]:
    if not gold_decision:
        return None
    return 1.0 if pred_decision == gold_decision else 0.0


def citation_metric(report: ValidationReport) -> float:
    # claim-level citation precision: use support_precision if available, else existence_precision
    return report.support_precision if report.support_precision is not None else report.existence_precision


def psf_metric(
    base_decision: str,
    perturbed_decision: str,
    expected_direction: Dict[str, Any],
    base_norm_refs: List[str],
    pert_norm_refs: List[str],
    perturbed_norm_id: str,
) -> float:
    """PSF: does output change in expected direction, and does NormRef point to modified norm?"""
    ok_dir = True
    if "decision_flip" in expected_direction:
        frm, to = expected_direction["decision_flip"]
        ok_dir = (base_decision == frm and perturbed_decision == to)
    elif "decision_same" in expected_direction:
        ok_dir = (base_decision == perturbed_decision)

    # citation sensitivity: perturbed norm should appear in perturbed run citations
    cite_ok = perturbed_norm_id in set(pert_norm_refs)

    return 1.0 if (ok_dir and cite_ok) else 0.0
