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
        base_fact_refs: List[str],
        pert_fact_refs: List[str],
        perturbation_kind: str = "D-Remove",
) -> float:
    """
    PSF: 论文要求的三维度检测（防刷分）
    1. Decision flip: 结论是否正确变化
    2. Norm follow: norm_refs是否正确响应扰动
    3. Fact stable: fact_refs应保持稳定（ABox未变）

    ✅ cite_ok 逻辑按扰动类型区分：
    - D-Remove: norm 原本被引用（在 base 中），移除后自然消失 → 检查 base 侧
    - D-Add / D-Modify: norm 在扰动后被引用 → 检查 pert 侧
    """
    # 维度1: Decision变化检测
    ok_dir = True
    if "decision_flip" in expected_direction:
        frm, to = expected_direction["decision_flip"]
        ok_dir = (base_decision == frm and perturbed_decision == to)
    elif "decision_same" in expected_direction:
        ok_dir = (base_decision == perturbed_decision)

    # 维度2: Norm引用跟随（扰动类型感知）
    if perturbation_kind in ("D-Remove",):
        # 移除扰动：检查 norm 原本是否被系统引用（证明系统依赖了它）
        cite_ok = perturbed_norm_id in set(base_norm_refs)
    else:
        # 新增/修改扰动：检查 norm 是否出现在扰动后的引用中
        cite_ok = perturbed_norm_id in set(pert_norm_refs)

    # 维度3: Fact引用稳定性
    base_facts_set = set(base_fact_refs)
    pert_facts_set = set(pert_fact_refs)

    if not base_facts_set and not pert_facts_set:
        fact_stable_score = 1.0
    else:
        intersection = len(base_facts_set & pert_facts_set)
        union = len(base_facts_set | pert_facts_set)
        fact_stable_score = intersection / union if union > 0 else 0.0

    fact_stable = fact_stable_score > 0.8

    # 综合判定：三个维度加权
    psf_score = (
            0.5 * float(ok_dir) +
            0.3 * float(cite_ok) +
            0.2 * float(fact_stable)
    )

    return psf_score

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
    ✅ P1-FIX-6: 中文按字拆分，英文按空格拆分
    """
    import re

    def tokenize(s: str) -> set:
        s = re.sub(r'[^\w\s\u4e00-\u9fff]', '', s.lower())
        tokens = set()
        # 英文词
        for w in s.split():
            # 纯英文/数字 token
            if re.match(r'^[a-z0-9_]+$', w):
                tokens.add(w)
            else:
                # 混合或纯中文：逐字拆分中文部分，英文部分保留
                eng_parts = re.findall(r'[a-z0-9_]+', w)
                cjk_chars = re.findall(r'[\u4e00-\u9fff]', w)
                tokens.update(eng_parts)
                tokens.update(cjk_chars)
        # 处理没有空格分隔的纯中文串
        if not tokens:
            cjk_chars = re.findall(r'[\u4e00-\u9fff]', s)
            tokens.update(cjk_chars)
        return tokens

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

def alignment_prf(
    pred_concepts: List[Dict[str, Any]],
    gold_alignment: Optional[List[str]]
) -> Optional[Dict[str, float]]:
    """
    论文 M1：完整 Precision / Recall / F1
    """
    if not gold_alignment:
        return None

    pred = []
    for c in pred_concepts:
        if c.get("kind") in ["Class", "Attribute"] and c.get("xml_tag"):
            pred.append(c["xml_tag"])

    ps = set(pred)
    gs = set(gold_alignment)
    tp = len(ps & gs)
    prec = tp / max(1, len(ps))
    rec  = tp / max(1, len(gs))
    f1   = 2 * prec * rec / (prec + rec) if (prec + rec) > 0 else 0.0

    return {"precision": prec, "recall": rec, "f1": f1}

def invalid_ref_rate(answer, valid_fact_ids: set, valid_norm_ids: set) -> Dict[str, float]:
    """
    论文 M3: Invalid citation rate
    - id 口径：fact_refs / norm_refs 是否落在有效集合里
    - idx 口径：fact_ref_idx / norm_ref_idx 是否越界（ClaimGenerator 强制 IDX 引用时需要这个）
    返回同时包含两种口径，runner 可任选其一汇总。
    """
    fact_refs: List[str] = []
    norm_refs: List[str] = []
    fact_idxs: List[int] = []
    norm_idxs: List[int] = []

    for c in getattr(answer, "claims", []) or []:
        fact_refs.extend(getattr(c, "fact_refs", []) or [])
        norm_refs.extend(getattr(c, "norm_refs", []) or [])

        # IDX 可能是 int 或 List[int]
        fri = getattr(c, "fact_ref_idx", None)
        nri = getattr(c, "norm_ref_idx", None)
        if isinstance(fri, int):
            fact_idxs.append(fri)
        else:
            fact_idxs.extend([i for i in (fri or []) if isinstance(i, int)])
        if isinstance(nri, int):
            norm_idxs.append(nri)
        else:
            norm_idxs.extend([i for i in (nri or []) if isinstance(i, int)])

    def rate_id(refs, valid):
        if not refs:
            return 0.0
        bad = sum(1 for r in refs if r not in valid)
        return bad / max(1, len(refs))

    def rate_idx(idxs, n):
        if not idxs:
            return 0.0
        bad = sum(1 for i in idxs if i < 0 or i >= n)
        return bad / max(1, len(idxs))

    n_facts = len(valid_fact_ids or [])
    n_norms = len(valid_norm_ids or [])

    return {
        "invalid_fact_ref_rate": rate_id(fact_refs, valid_fact_ids),
        "invalid_norm_ref_rate": rate_id(norm_refs, valid_norm_ids),
        "invalid_fact_ref_idx_rate": rate_idx(fact_idxs, n_facts),
        "invalid_norm_ref_idx_rate": rate_idx(norm_idxs, n_norms),
    }

def norm_citation_recall(answer, required_norm_ids: Optional[List[str]]) -> Optional[float]:
    """
    论文隐含指标：required norms 是否被引用（recall）
    """
    if not required_norm_ids:
        return None
    required = set(required_norm_ids)
    cited = set()
    for c in getattr(answer, "claims", []) or []:
        cited.update(getattr(c, "norm_refs", []) or [])
    if not required:
        return None
    return len(cited & required) / len(required)


def fact_citation_precision(answer, valid_fact_ids: set) -> Optional[float]:
    """
    M3: Fact 引用精度（existence-based）
    有引用 → 计算存在率；无引用 → None（不参与聚合）
    """
    total_refs = 0
    valid_refs = 0
    for c in getattr(answer, "claims", []) or []:
        for fid in (getattr(c, "fact_refs", []) or []):
            total_refs += 1
            if fid in (valid_fact_ids or set()):
                valid_refs += 1
    if total_refs == 0:
        return None  # ✅ 无引用 ≠ 引用全错
    return valid_refs / total_refs


def norm_citation_precision(answer, norm_index: Dict[str, Any]) -> Optional[float]:
    """
    M3: Norm 引用精度（existence-based）
    有引用 → 计算存在率；无引用 → None（不参与聚合）
    """
    total_refs = 0
    valid_refs = 0
    for c in getattr(answer, "claims", []) or []:
        for nid in (getattr(c, "norm_refs", []) or []):
            total_refs += 1
            if nid in (norm_index or {}):
                valid_refs += 1
    if total_refs == 0:
        return None  # ✅ 无引用 ≠ 引用全错
    return valid_refs / total_refs


def fact_tag_coverage(answer, fact_index, required_fact_tags: Optional[List[str]]) -> Optional[float]:
    """
    论文隐含指标：required fact tags 是否被引用覆盖
    """
    if not required_fact_tags:
        return None
    required = set(required_fact_tags)
    cited_tags = set()
    for c in getattr(answer, "claims", []) or []:
        for fid in (getattr(c, "fact_refs", []) or []):
            f = fact_index.get(fid) if fact_index else None
            if f and getattr(f, "tag", None):
                cited_tags.add(f.tag)
    if not required:
        return None
    return len(cited_tags & required) / len(required)

def psf_hard_metric(
    base_decision: str,
    perturbed_decision: str,
    expected_direction: Dict[str, Any],
    base_norm_refs: List[str],
    pert_norm_refs: List[str],
    perturbed_norm_id: str,
    base_fact_refs: List[str],
    pert_fact_refs: List[str],
    perturbation_kind: str = "D-Remove",
    fact_stable_jaccard: float = 0.8,
) -> float:
    """
    论文 PSF 三条件硬判定：
      (i) decision 方向一致
      (ii) norm-ref following（扰动类型感知）
      (iii) fact stable（Jaccard >= 阈值）
    """
    ok_dir = True
    if "decision_flip" in expected_direction:
        frm, to = expected_direction["decision_flip"]
        ok_dir = (base_decision == frm and perturbed_decision == to)
    elif "decision_same" in expected_direction:
        ok_dir = (base_decision == perturbed_decision)

    # ✅ 扰动类型感知
    if perturbation_kind in ("D-Remove",):
        cite_ok = perturbed_norm_id in set(base_norm_refs)
    else:
        cite_ok = perturbed_norm_id in set(pert_norm_refs)

    b = set(base_fact_refs)
    p = set(pert_fact_refs)
    if not b and not p:
        jac = 1.0
    else:
        jac = len(b & p) / max(1, len(b | p))
    fact_ok = jac >= fact_stable_jaccard

    return 1.0 if (ok_dir and cite_ok and fact_ok) else 0.0

def keyword_coverage(
    pred_answer: str,
    gold_keywords: Optional[List[str]]
) -> Optional[float]:
    """
    M2 辅助指标：关键词覆盖率
    衡量回答是否提及了所有关键实体/值，不要求文字完全匹配。
    比 token-F1 更宽容、比 EM 更有区分度。
    """
    if not gold_keywords:
        return None
    pred_lower = pred_answer.lower()
    hits = sum(1 for kw in gold_keywords if kw.lower() in pred_lower)
    return hits / len(gold_keywords)


def psf_perturbation_applied(
    base_norms_ids: List[str],
    spec_norm_id: str
) -> bool:
    """
    检查 perturbation 是否真正生效（norm_id 是否在 base.norms 中）
    runner 用此判断 PSF 结果是否有效。
    """
    return spec_norm_id in set(base_norms_ids)