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


# 在 metrics.py 中修改 psf_metric 函数

def psf_metric(
        base_decision: str,
        perturbed_decision: str,
        expected_direction: Dict[str, Any],
        base_norm_refs: List[str],
        pert_norm_refs: List[str],
        perturbed_norm_id: str,
        base_fact_refs: List[str],  # ✅ 新增参数
        pert_fact_refs: List[str],  # ✅ 新增参数
) -> float:
    """
    PSF: 论文要求的三维度检测（防刷分）
    1. Decision flip: 结论是否正确变化
    2. Norm follow: norm_refs是否更新
    3. Fact stable: fact_refs应保持稳定（ABox未变）
    """
    # 维度1: Decision变化检测
    ok_dir = True
    if "decision_flip" in expected_direction:
        frm, to = expected_direction["decision_flip"]
        ok_dir = (base_decision == frm and perturbed_decision == to)
    elif "decision_same" in expected_direction:
        ok_dir = (base_decision == perturbed_decision)

    # 维度2: Norm引用跟随
    cite_ok = perturbed_norm_id in set(pert_norm_refs)

    # 维度3: Fact引用稳定性（✅ 新增）
    # 计算Jaccard相似度，>0.8视为稳定
    base_facts_set = set(base_fact_refs)
    pert_facts_set = set(pert_fact_refs)

    if not base_facts_set and not pert_facts_set:
        fact_stable_score = 1.0
    else:
        intersection = len(base_facts_set & pert_facts_set)
        union = len(base_facts_set | pert_facts_set)
        fact_stable_score = intersection / union if union > 0 else 0.0

    fact_stable = fact_stable_score > 0.8

    # ✅ 综合判定：三个维度加权
    # 论文要求：decision变化最重要(50%)，norm跟随次之(30%)，fact稳定再次(20%)
    psf_score = (
            0.5 * float(ok_dir) +
            0.3 * float(cite_ok) +
            0.2 * float(fact_stable)
    )

    return psf_score


# ✅ 新增：QA Correctness指标（论文第二组）
def exact_match(pred_answer: str, gold_answer: str) -> float:
    """
    EM指标（参考SQuAD）
    标准化后精确匹配
    """

    def normalize(s: str) -> str:
        import re
        # 去除标点、空格、转小写
        s = re.sub(r'[^\w\s\u4e00-\u9fff]', '', s)
        s = re.sub(r'\s+', ' ', s)
        return s.strip().lower()

    return 1.0 if normalize(pred_answer) == normalize(gold_answer) else 0.0


def f1_score_qa(pred_answer: str, gold_answer: str) -> float:
    """
    Token-level F1（参考SQuAD）
    """
    import re

    def tokenize(s: str) -> set:
        s = re.sub(r'[^\w\s\u4e00-\u9fff]', '', s.lower())
        return set(s.split())

    pred_tokens = tokenize(pred_answer)
    gold_tokens = tokenize(gold_answer)

    if not pred_tokens and not gold_tokens:
        return 1.0
    if not pred_tokens or not gold_tokens:
        return 0.0

    common = pred_tokens & gold_tokens
    precision = len(common) / len(pred_tokens)
    recall = len(common) / len(gold_tokens)

    if precision + recall == 0:
        return 0.0

    return 2 * precision * recall / (precision + recall)


# ✅ 修改：完善Alignment指标（包含Attribute）
def alignment_metric(pred_concepts: List[Dict[str, Any]], gold_alignment: Optional[List[str]]) -> Optional[float]:
    """
    元模型对齐F1（论文第一组指标）
    同时考虑Class和Attribute
    """
    if not gold_alignment:
        return None

    pred = []
    for c in pred_concepts:
        # ✅ 同时收集Class和Attribute的xml_tag
        if c.get("kind") in ["Class", "Attribute"] and c.get("xml_tag"):
            pred.append(c["xml_tag"])

    return f1_from_sets(pred, gold_alignment)

def invalid_ref_rate(answer, valid_fact_ids: set, valid_norm_ids: set) -> Dict[str, float]:
    fact_refs = []
    norm_refs = []
    for c in getattr(answer, "claims", []) or []:
        fact_refs.extend(getattr(c, "fact_refs", []) or [])
        norm_refs.extend(getattr(c, "norm_refs", []) or [])

    def rate(refs, valid):
        if not refs:
            return 0.0
        bad = sum(1 for r in refs if r not in valid)
        return bad / max(1, len(refs))

    return {
        "invalid_fact_ref_rate": rate(fact_refs, valid_fact_ids),
        "invalid_norm_ref_rate": rate(norm_refs, valid_norm_ids),
    }


def psf_hard_metric(
    base_decision: str,
    perturbed_decision: str,
    expected_direction: Dict[str, Any],
    base_norm_refs: List[str],
    pert_norm_refs: List[str],
    perturbed_norm_id: str,
    base_fact_refs: List[str],
    pert_fact_refs: List[str],
    fact_stable_jaccard: float = 0.8,
) -> float:
    """
    论文 PSF 三条件硬判定：
      (i) decision 方向一致
      (ii) norm-ref following（perturbed norm 出现在 pert 引用中）
      (iii) fact stable（Jaccard >= 阈值）
    """
    ok_dir = True
    if "decision_flip" in expected_direction:
        frm, to = expected_direction["decision_flip"]
        ok_dir = (base_decision == frm and perturbed_decision == to)
    elif "decision_same" in expected_direction:
        ok_dir = (base_decision == perturbed_decision)

    cite_ok = perturbed_norm_id in set(pert_norm_refs)

    b = set(base_fact_refs)
    p = set(pert_fact_refs)
    if not b and not p:
        jac = 1.0
    else:
        jac = len(b & p) / max(1, len(b | p))
    fact_ok = jac >= fact_stable_jaccard

    return 1.0 if (ok_dir and cite_ok and fact_ok) else 0.0
