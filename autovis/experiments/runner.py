from __future__ import annotations
from dataclasses import asdict
from typing import Dict, Any, List, Optional
import json
import os
from datetime import datetime
from collections import defaultdict
import statistics

from autovis.abox.arxml_index import ARXMLFactIndex
from autovis.pipeline_audit import AuditPipeline
from autovis.experiments.dataset import Case, load_jsonl
from autovis.norms.perturb import PerturbationSpec, apply_perturbation
from autovis.experiments.metrics import (
    alignment_metric, alignment_prf, compliance_metric, citation_metric,
    psf_metric, exact_match, f1_score_qa,
    invalid_ref_rate, psf_hard_metric,
    keyword_coverage, psf_perturbation_applied,
    norm_citation_precision, fact_citation_precision,  # ✅ M3-FIX
)


def _collect_fact_refs(answer) -> List[str]:
    out = []
    for c in answer.claims:
        out.extend(c.fact_refs or [])
    return out


def _collect_norm_refs(answer) -> List[str]:
    out = []
    for c in answer.claims:
        out.extend(c.norm_refs or [])
    return out

def _build_full_text(answer) -> str:
    """将 answer + claims 拼接为完整文本，用于 keyword coverage 计算"""
    parts = [answer.answer or ""]
    for c in (answer.claims or []):
        t = getattr(c, "text", "") or ""
        if t:
            parts.append(t)
    return "\n".join(parts)
# ──────────────────────────────────────────────
# P1-FIX-4: 聚合工具 — 按 system / subset 汇总
# ──────────────────────────────────────────────
def _infer_subset(case: Case) -> str:
    """根据 case_id 前缀推断所属子集（论文三子集）"""
    cid = case.case_id.upper()
    if cid.startswith("AMB"):
        return "ambiguity"
    if cid.startswith("PSF") or case.perturbation:
        return "perturbed"
    return "compliance"


def _safe_mean(vals: List[Optional[float]]) -> Optional[float]:
    nums = [v for v in vals if v is not None]
    return statistics.mean(nums) if nums else None


def _safe_std(vals: List[Optional[float]]) -> Optional[float]:
    nums = [v for v in vals if v is not None]
    return statistics.stdev(nums) if len(nums) >= 2 else None


def aggregate_results(results: List[Dict[str, Any]]) -> Dict[str, Any]:
    """
    P1-FIX-4: 按 system 和 subset 聚合，生成论文 Table 1/2/3 所需的数据
    """
    by_sys: Dict[str, List[Dict]] = defaultdict(list)
    for r in results:
        by_sys[r["system"]].append(r)

    by_sys_sub: Dict[str, Dict[str, List[Dict]]] = defaultdict(lambda: defaultdict(list))
    for r in results:
        by_sys_sub[r["system"]][r.get("subset", "compliance")].append(r)

    tables = {}

    # ── Table 1: Overall task performance ──
    table1_rows = []
    for sys_name, recs in by_sys.items():
        ms = [r["metrics"] for r in recs]
        table1_rows.append({
            "system": sys_name,
            "n": len(recs),
            # M1
            "M1_Recall_mean":  _safe_mean([m.get("M1_alignment_recall") for m in ms]),
            "M1_F1_mean":      _safe_mean([m.get("M1_alignment_f1") for m in ms]),
            # M2（Decision Acc 为主指标，keyword coverage 为辅，token F1 降级）
            "M2_Acc_mean":     _safe_mean([m.get("M2_compliance_acc") for m in ms]),
            "M2_KWCov_mean":   _safe_mean([m.get("M2_keyword_coverage") for m in ms]),
            "M2_F1_mean":      _safe_mean([m.get("M2_f1_score") for m in ms]),
            # M4（仅统计 psf_applied=True 的 case）
            "M4_PSF_mean":     _safe_mean([m.get("M4_psf_hard") for m in ms]),
            "M4_PSF_soft_mean": _safe_mean([m.get("M4_psf") for m in ms]),
        })
    tables["table1_task_performance"] = table1_rows

    # ── Table 2: Citation quality ──
    table2_rows = []
    for sys_name, recs in by_sys.items():
        ms = [r["metrics"] for r in recs]
        table2_rows.append({
            "system": sys_name,
            "n": len(recs),
            # ✅ 主口径：support_precision（论文 M3）
            "M3_SupportPrec_Overall": _safe_mean([m.get("M3_support_precision_overall") for m in ms]),
            "M3_SupportPrec_Facts": _safe_mean([m.get("M3_support_precision_facts") for m in ms]),
            "M3_SupportPrec_Norms": _safe_mean([m.get("M3_support_precision_norms") for m in ms]),
            # ✅ 降级为 sanity check
            "M3_ExistPrec_Facts": _safe_mean([m.get("M3_exist_fact_precision") for m in ms]),
            "M3_ExistPrec_Norms": _safe_mean([m.get("M3_exist_norm_precision") for m in ms]),
            "InvalidRef_Facts_mean": _safe_mean([m.get("M3_invalid_fact_ref_rate") for m in ms]),
            "InvalidRef_Norms_mean": _safe_mean([m.get("M3_invalid_norm_ref_rate") for m in ms]),
        })
    tables["table2_citation_quality"] = table2_rows

    # ── Per-subset breakdown ──
    subset_rows = []
    for sys_name, sub_dict in by_sys_sub.items():
        for subset, recs in sub_dict.items():
            ms = [r["metrics"] for r in recs]
            subset_rows.append({
                "system": sys_name,
                "subset": subset,
                "n": len(recs),
                "M1_F1_mean": _safe_mean([m.get("M1_alignment_f1") for m in ms]),
                "M2_Acc_mean": _safe_mean([m.get("M2_compliance_acc") for m in ms]),
                "M3_CitPrec_Facts_mean": _safe_mean([m.get("M3_fact_citation_precision") for m in ms]),
                "M4_PSF_mean": _safe_mean([m.get("M4_psf_hard") for m in ms]),
            })
    tables["per_subset"] = subset_rows

    return tables


def run_suite(dataset_path: str, out_dir: str = "runs", support_mode: str = "llm_judge") -> str:
    os.makedirs(out_dir, exist_ok=True)
    cases = load_jsonl(dataset_path)

    pipe = AuditPipeline()
    pipe.validator.support_mode = support_mode

    results = []
    systems = ["hybrid", "b1_direct", "b2_naive_rag", "b3_text2sql"]

    try:
        for case in cases:
            subset = case.subset or _infer_subset(case)

            # ✅ 每个 case 只调一次 planner + linker，共享给所有 system
            # --- 共享 linking ---
            shared_concepts = pipe.linker.link(case.question, top_k=5)

            # --- 共享 FactBank（用于 planner 的 available_tags）---
            cfg_yaml = pipe._load_yaml_cfg()
            entity_cfg = cfg_yaml.get("entity")
            fb_mode = (cfg_yaml.get("run") or {}).get("factbank_mode")
            if not fb_mode:
                fb_mode = "entity" if entity_cfg else "full"
            _fact_index = ARXMLFactIndex.from_file(case.arxml_path)
            _fact_index.build(mode=fb_mode, entity_cfg=entity_cfg)
            available_tags = sorted(getattr(_fact_index, "by_tag", {}).keys())[:100]

            # --- 共享 planner ---
            shared_plan = None
            try:
                shared_plan = pipe.planner.plan(question=case.question, available_tags=available_tags)
            except Exception:
                pass

            for sys_name in systems:
                base = pipe.run(
                    question=case.question,
                    arxml_path=case.arxml_path,
                    root_type=case.root_type,
                    system=sys_name,
                    shared_plan=shared_plan,  # ✅ 传入共享 plan
                    shared_concepts=shared_concepts,  # ✅ 传入共享 concepts
                )
                base_answer = base.answer

                # ── M1：纯 linker 输出（论文口径：只衡量 meta-model linking） ──
                linker_concepts = getattr(base, "linker_concepts", None) or []
                linker_concepts_dicts = [
                    c.__dict__ if hasattr(c, "__dict__") else c
                    for c in linker_concepts
                ]

                # ── M1_aug（诊断用）：linker + planner + retrieval 的混合概念集 ──
                aug_concepts_dicts = list(linker_concepts_dicts)  # shallow copy
                plan_obj = getattr(base, "query_plan", None)
                if plan_obj:
                    plan_tags = list(getattr(plan_obj, "focus_tags", []) or [])
                    existing_tags = {
                        c.get("xml_tag") for c in aug_concepts_dicts if c.get("xml_tag")
                    }
                    for tag in plan_tags:
                        if tag and tag not in existing_tags:
                            aug_concepts_dicts.append({"kind": "Class", "xml_tag": tag})
                            existing_tags.add(tag)

                inferred = getattr(base, "inferred_class_tags", None) or []
                if inferred:
                    existing_tags = {
                        c.get("xml_tag") for c in aug_concepts_dicts if c.get("xml_tag")
                    }
                    for tag in inferred:
                        if tag and tag not in existing_tags:
                            aug_concepts_dicts.append({"kind": "Class", "xml_tag": tag})
                            existing_tags.add(tag)

                retrieved_fact_tags = set()
                for f in (base.facts or []):
                    tag = getattr(f, "tag", None)
                    if tag:
                        retrieved_fact_tags.add(tag)
                existing_tags = {
                    c.get("xml_tag") for c in aug_concepts_dicts if c.get("xml_tag")
                }
                for tag in retrieved_fact_tags:
                    if tag and tag not in existing_tags:
                        aug_concepts_dicts.append({"kind": "Attribute", "xml_tag": tag})
                        existing_tags.add(tag)

                # valid id sets for invalidref
                valid_fact_ids = set(getattr(base.fact_index, "by_id", {}).keys()) if base.fact_index else set()
                valid_norm_ids = set((base.norm_index or {}).keys())
                inv = invalid_ref_rate(base_answer, valid_fact_ids, valid_norm_ids)

                m1_prf = alignment_prf(linker_concepts_dicts, case.gold_alignment)
                m1_aug_prf = alignment_prf(aug_concepts_dicts, case.gold_alignment)

                rec = {
                    "system": sys_name,
                    "subset": subset,
                    "case_id": case.case_id,
                    "question": case.question,
                    "decision": base_answer.decision,
                    "answer": base_answer.answer,
                    "validation": {
                        "existence_precision": base.validation.existence_precision,
                        "support_precision": base.validation.support_precision,
                    },
                    "metrics": {
                        # ── M1: Meta-model Linking（纯 linker，论文主口径） ──
                        "M1_alignment_precision": m1_prf["precision"] if m1_prf else None,
                        "M1_alignment_recall": m1_prf["recall"] if m1_prf else None,
                        "M1_alignment_f1": m1_prf["f1"] if m1_prf else None,
                        # ── M1_aug: linker + planner + retrieval（诊断用，不参与论文排名） ──
                        "M1_aug_precision": m1_aug_prf["precision"] if m1_aug_prf else None,
                        "M1_aug_recall": m1_aug_prf["recall"] if m1_aug_prf else None,
                        "M1_aug_f1": m1_aug_prf["f1"] if m1_aug_prf else None,

                        # ── M2: Correctness ──
                        # ✅ M2-FIX: 仅对 compliance_check profile 计算 Acc
                        #    explain/open_search 类问题的 gold_decision 标注无意义
                        #    （hybrid 可能因规范推理说 compliant，b2 可能因证据不全说 unknown，
                        #     两者都可能"正确"但原因不同）
                        "M2_compliance_acc": (
                            compliance_metric(base_answer.decision, case.gold_decision)
                            if (plan_obj and getattr(plan_obj, "profile", "") == "compliance_check"
                                and case.gold_decision)
                            else (
                                compliance_metric(base_answer.decision, case.gold_decision)
                                if case.gold_decision and case.gold_decision != "unknown"
                                else None
                            )
                        ),
                        "M2_keyword_coverage": keyword_coverage(
                            _build_full_text(base_answer), case.gold_keywords),
                        "M2_f1_score": f1_score_qa(base_answer.answer, case.gold_answer) if case.gold_answer else None,
                        "M2_exact_match": exact_match(base_answer.answer,
                                                      case.gold_answer) if case.gold_answer else None,

                        # ── M3: Citation Quality ──
                        # ✅ 主口径：support_precision（引用是否支撑 claim）
                        "M3_support_precision_overall": (
                            base.validation.support_precision
                            if base.validation and base.validation.support_precision is not None
                            else None
                        ),
                        # 分通道 support_precision（如果可用）
                        "M3_support_precision_facts": (
                            base.validation_facts.support_precision
                            if (hasattr(base, "validation_facts") and base.validation_facts
                                and base.validation_facts.support_precision is not None)
                            else None
                        ),
                        "M3_support_precision_norms": (
                            base.validation_norms.support_precision
                            if (hasattr(base, "validation_norms") and base.validation_norms
                                and base.validation_norms.support_precision is not None)
                            else None
                        ),
                        # ✅ 降级为 sanity check（不参与主排名）
                        "M3_exist_fact_precision": fact_citation_precision(
                            base_answer, valid_fact_ids),
                        "M3_exist_norm_precision": norm_citation_precision(
                            base_answer, base.norm_index or {}),
                        "M3_invalid_fact_ref_rate": inv["invalid_fact_ref_rate"],
                        "M3_invalid_norm_ref_rate": inv["invalid_norm_ref_rate"],
                    }
                }

                # 仅对有 perturbation 且当前 system 有 norms 的情况计算 PSF
                if case.perturbation and base.norms:
                    spec = PerturbationSpec(
                        kind=case.perturbation["kind"],
                        norm_id=case.perturbation["norm_id"],
                        params=case.perturbation.get("params", {}),
                        expected_direction=case.perturbation.get("expected_direction", {}),
                    )

                    # ✅ 检查扰动是否能生效（norm_id 是否在检索到的 norms 中）
                    base_norm_ids = [n.norm_id for n in base.norms]
                    applied = psf_perturbation_applied(base_norm_ids, spec.norm_id)
                    rec["psf_applied"] = applied

                    if applied:
                        pert_norms = apply_perturbation(base.norms, spec)
                        pert = pipe.run(
                            question=case.question,
                            arxml_path=case.arxml_path,
                            root_type=case.root_type,
                            override_norms=pert_norms,
                            system=sys_name,
                        )

                        base_norm_refs = _collect_norm_refs(base_answer)
                        pert_norm_refs = _collect_norm_refs(pert.answer)
                        base_fact_refs = _collect_fact_refs(base_answer)
                        pert_fact_refs = _collect_fact_refs(pert.answer)

                        rec["metrics"]["M4_psf"] = psf_metric(
                            base_decision=base_answer.decision,
                            perturbed_decision=pert.answer.decision,
                            expected_direction=spec.expected_direction,
                            base_norm_refs=base_norm_refs,
                            pert_norm_refs=pert_norm_refs,
                            perturbed_norm_id=spec.norm_id,
                            base_fact_refs=base_fact_refs,
                            pert_fact_refs=pert_fact_refs,
                        )
                        rec["metrics"]["M4_psf_hard"] = psf_hard_metric(
                            base_decision=base_answer.decision,
                            perturbed_decision=pert.answer.decision,
                            expected_direction=spec.expected_direction,
                            base_norm_refs=base_norm_refs,
                            pert_norm_refs=pert_norm_refs,
                            perturbed_norm_id=spec.norm_id,
                            base_fact_refs=base_fact_refs,
                            pert_fact_refs=pert_fact_refs,
                        )
                        rec["psf_detail"] = {
                            "base_decision": base_answer.decision,
                            "pert_decision": pert.answer.decision,
                            "expected": spec.expected_direction,
                            "pert_norm_in_refs": spec.norm_id in set(pert_norm_refs),
                        }
                    else:
                        # norm_id 未命中检索结果 → PSF 不适用
                        # ✅ M4-DIAG: 增加诊断日志
                        print(f"  [PSF-SKIP] {case.case_id}/{sys_name}: "
                              f"norm '{spec.norm_id}' not in retrieved norms "
                              f"({len(base_norm_ids)} norms retrieved)")
                        rec["metrics"]["M4_psf"] = None
                        rec["metrics"]["M4_psf_hard"] = None
                        rec["psf_detail"] = {
                            "skipped": True,
                            "reason": f"norm_id '{spec.norm_id}' not in retrieved norms",
                            "retrieved_norm_ids": base_norm_ids,
                        }

                results.append(rec)
    finally:
        pipe.close()

    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    out_path = os.path.join(out_dir, f"results_{ts}.json")
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(results, f, ensure_ascii=False, indent=2)

    # ✅ 同步写出 Table 1/2/per-subset 聚合数据
    tables = aggregate_results(results)
    tables_path = os.path.join(out_dir, f"tables_{ts}.json")
    with open(tables_path, "w", encoding="utf-8") as f:
        json.dump(tables, f, ensure_ascii=False, indent=2)

    print(f"[OK] Saved case-level: {out_path}")
    print(f"[OK] Saved tables:     {tables_path}")
    return out_path

# ──────────────────────────────────────────────
# P1-FIX-5: Ablation 运行入口
# ──────────────────────────────────────────────
ABLATION_VARIANTS = {
    "full_hybrid":       {},                                          # 基准
    "abl_no_task0":      {"use_planner": False},                      # (a) 去 Task-0
    "abl_chunk_norms":   {"system": "b2_naive_rag"},                  # (b) chunked norms
    "abl_no_dual_cite":  {"system": "b1_direct"},                     # (c) 去 dual-citation
    "abl_baseline_rank": {"norm_strategy_override": "baseline"},      # (d) 纯结构排序
}


def run_ablation(
    dataset_path: str,
    out_dir: str = "runs/ablation",
    support_mode: str = "llm_judge",
) -> str:
    """
    P1-FIX-5: 对应论文 Table 3 的消融实验
    每个变体 vs hybrid baseline，只跑 hybrid system
    """
    os.makedirs(out_dir, exist_ok=True)
    cases = load_jsonl(dataset_path)
    pipe = AuditPipeline()
    pipe.validator.support_mode = support_mode

    all_results = []

    try:
        for variant_name, overrides in ABLATION_VARIANTS.items():
            sys_name = overrides.get("system", "hybrid")
            use_planner = overrides.get("use_planner", True)

            for case in cases:
                subset = case.subset or _infer_subset(case)

                norm_strategy_override = overrides.get("norm_strategy_override")
                if norm_strategy_override:
                    pipe._norm_strategy_override = norm_strategy_override
                else:
                    pipe._norm_strategy_override = None

                base = pipe.run(
                    question=case.question,
                    arxml_path=case.arxml_path,
                    root_type=case.root_type,
                    system=sys_name,
                    use_planner=use_planner,
                )

                pipe._norm_strategy_override = None
                base_answer = base.answer

                # ── M1：纯 linker 输出（与 run_suite 对齐）──
                linker_concepts = getattr(base, "linker_concepts", None) or []
                linker_concepts_dicts = [
                    c.__dict__ if hasattr(c, "__dict__") else c
                    for c in linker_concepts
                ]

                valid_fact_ids = set(getattr(base.fact_index, "by_id", {}).keys()) if base.fact_index else set()
                valid_norm_ids = set((base.norm_index or {}).keys())
                inv = invalid_ref_rate(base_answer, valid_fact_ids, valid_norm_ids)

                rec = {
                    "variant": variant_name,
                    "case_id": case.case_id,
                    "subset": subset,
                    "metrics": {
                        "M1_alignment_f1": alignment_metric(linker_concepts_dicts, case.gold_alignment),
                        "M2_compliance_acc": compliance_metric(base_answer.decision, case.gold_decision),
                        # ✅ M3-FIX: 同 run_suite
                        "M3_fact_citation_precision": (
                            citation_metric(base.validation_facts)
                            if (base.validation_facts
                                and base.validation_facts.support_precision is not None)
                            else fact_citation_precision(base_answer, valid_fact_ids)
                        ),
                        "M3_norm_citation_precision": norm_citation_precision(
                            base_answer, base.norm_index or {}),
                        "M3_invalid_fact_ref_rate": inv["invalid_fact_ref_rate"],
                        "M3_invalid_norm_ref_rate": inv["invalid_norm_ref_rate"],
                        "M3_invalid_fact_ref_idx_rate": inv.get("invalid_fact_ref_idx_rate"),
                        "M3_invalid_norm_ref_idx_rate": inv.get("invalid_norm_ref_idx_rate"),
                    }
                }

                # PSF
                if case.perturbation and base.norms:
                    spec = PerturbationSpec(
                        kind=case.perturbation["kind"],
                        norm_id=case.perturbation["norm_id"],
                        params=case.perturbation.get("params", {}),
                        expected_direction=case.perturbation.get("expected_direction", {}),
                    )
                    pert_norms = apply_perturbation(base.norms, spec)
                    pert = pipe.run(
                        question=case.question,
                        arxml_path=case.arxml_path,
                        root_type=case.root_type,
                        override_norms=pert_norms,
                        system=sys_name,
                        use_planner=use_planner,
                    )
                    rec["metrics"]["M4_psf_hard"] = psf_hard_metric(
                        base_decision=base_answer.decision,
                        perturbed_decision=pert.answer.decision,
                        expected_direction=spec.expected_direction,
                        base_norm_refs=_collect_norm_refs(base_answer),
                        pert_norm_refs=_collect_norm_refs(pert.answer),
                        perturbed_norm_id=spec.norm_id,
                        base_fact_refs=_collect_fact_refs(base_answer),
                        pert_fact_refs=_collect_fact_refs(pert.answer),
                    )

                all_results.append(rec)
    finally:
        pipe.close()

    # 聚合 Table 3
    by_var: Dict[str, List[Dict]] = defaultdict(list)
    for r in all_results:
        by_var[r["variant"]].append(r)

    table3 = []
    for vname, recs in by_var.items():
        ms = [r["metrics"] for r in recs]
        table3.append({
            "variant": vname,
            "n": len(recs),
            "M2_Acc_mean": _safe_mean([m.get("M2_compliance_acc") for m in ms]),
            # ✅ 修复 0.0 or x bug：用 if...is not None 代替 or
            "M3_CitPrec_Facts_mean": _safe_mean(
                [m.get("M3_fact_citation_precision") for m in ms
                 if m.get("M3_fact_citation_precision") is not None]),
            "M3_CitPrec_Norms_mean": _safe_mean(
                [m.get("M3_norm_citation_precision") for m in ms
                 if m.get("M3_norm_citation_precision") is not None]),
            "M4_PSF_mean": _safe_mean(
                [m.get("M4_psf_hard") for m in ms
                 if m.get("M4_psf_hard") is not None]),
        })

    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    out_path = os.path.join(out_dir, f"ablation_{ts}.json")
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump({"raw": all_results, "table3_ablation": table3}, f, ensure_ascii=False, indent=2)

    # 终端打印 Table 3 预览
    print("\n" + "=" * 52)
    print("Table 3 — Ablation Summary")
    print("-" * 52)
    print(f"{'Variant':<22} {'n':>3}  {'M3 CitPrec':>10}  {'M4 PSF':>7}")
    print("-" * 52)
    for row in table3:
        cp = row.get("M3_CitPrec_mean")
        psf = row.get("M4_PSF_mean")
        print(f"{row['variant']:<22} {row['n']:>3}  {cp if cp is not None else 'NA':>10}  {psf if psf is not None else 'NA':>7}")
    print("=" * 52 + "\n")

    return out_path


if __name__ == "__main__":
    import argparse
    import sys

    # ✅ 自动定位项目根目录（从脚本位置向上找 config/ 目录）
    #    解决 PyCharm 右键运行时 CWD 不在 KGSE/ 的问题
    def _find_project_root():
        anchor = os.path.abspath(os.path.dirname(__file__))
        cur = anchor
        for _ in range(6):
            if os.path.isdir(os.path.join(cur, "config")):
                return cur
            parent = os.path.dirname(cur)
            if parent == cur:
                break
            cur = parent
        return os.path.abspath(os.path.join(anchor, "..", ".."))

    project_root = _find_project_root()
    os.chdir(project_root)
    print(f"📂 Project root: {project_root}")

    if len(sys.argv) == 1:
        # ═══ PyCharm 右键直接运行 ═══
        print("=" * 72)
        print("🚀 PyCharm Direct Mode")
        print("=" * 72)

        # ↓↓↓ 默认参数，可直接改 ↓↓↓
        dataset_path = "datasets/minimal_test.jsonl"
        out_dir      = "runs"
        support_mode = "llm_judge"
        # ↑↑↑ 默认参数 ↑↑↑

        if not os.path.exists(dataset_path):
            print(f"❌ Dataset not found: {os.path.abspath(dataset_path)}")
            sys.exit(1)

        print(f"  Dataset: {os.path.abspath(dataset_path)}")
        print(f"  Output:  {os.path.abspath(out_dir)}/")
        print()
        out = run_suite(dataset_path, out_dir, support_mode)
        print(f"\n✅ Done! Results: {os.path.abspath(out)}")
    else:
        ap = argparse.ArgumentParser(description="AutoVis Experiment Runner")
        ap.add_argument("--dataset", required=True)
        ap.add_argument("--out_dir", default="runs")
        ap.add_argument("--support_mode", default="llm_judge",
                        choices=["llm_judge", "heuristic", "off"])
        ap.add_argument("--ablation", action="store_true", help="Run ablation only")
        ap.add_argument("--all", action="store_true", help="Run suite + tables + ablation")
        args = ap.parse_args()

        if args.all:
            out = run_suite(args.dataset, args.out_dir, args.support_mode)
            print(f"[OK] Saved suite: {out}")
            out2 = run_ablation(args.dataset, os.path.join(args.out_dir, "ablation"), args.support_mode)
            print(f"[OK] Saved ablation: {out2}")
        elif args.ablation:
            out = run_ablation(args.dataset, os.path.join(args.out_dir, "ablation"), args.support_mode)
            print(f"[OK] Saved ablation: {out}")
        else:
            out = run_suite(args.dataset, args.out_dir, args.support_mode)
            print(f"[OK] Saved: {out}")