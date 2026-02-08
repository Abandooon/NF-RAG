from __future__ import annotations
from dataclasses import asdict
from typing import Dict, Any, List, Optional
import json
import os
from datetime import datetime

from autovis.pipeline_audit import AuditPipeline
from autovis.experiments.dataset import Case, load_jsonl
from autovis.norms.perturb import PerturbationSpec, apply_perturbation
from autovis.experiments.metrics import (
    alignment_metric, compliance_metric, citation_metric, psf_metric,
    exact_match, f1_score_qa,
    invalid_ref_rate, psf_hard_metric,   # ✅ 新增
)

def _collect_fact_refs(answer) -> List[str]:
    """✅ 新增：收集所有fact引用"""
    out = []
    for c in answer.claims:
        out.extend(c.fact_refs or [])
    return out

def _collect_norm_refs(answer) -> List[str]:
    out = []
    for c in answer.claims:
        out.extend(c.norm_refs or [])
    return out


def run_suite(dataset_path: str, out_dir: str = "runs", support_mode: str = "llm_judge") -> str:
    os.makedirs(out_dir, exist_ok=True)
    cases = load_jsonl(dataset_path)

    pipe = AuditPipeline()
    pipe.validator.support_mode = support_mode

    results = []
    systems = ["hybrid", "b1_direct", "b2_naive_rag", "b3_text2sql"]

    try:
        for case in cases:
            for sys_name in systems:
                base = pipe.run(
                    question=case.question,
                    arxml_path=case.arxml_path,
                    root_type=case.root_type,
                    system=sys_name,
                )
                base_answer = base.answer
                base_aligned = getattr(base_answer, "aligned_concepts", None) or []

                # valid id sets for invalidref
                valid_fact_ids = set(getattr(base.fact_index, "by_id", {}).keys()) if base.fact_index else set()
                valid_norm_ids = set((base.norm_index or {}).keys())

                inv = invalid_ref_rate(base_answer, valid_fact_ids, valid_norm_ids)

                rec = {
                    "system": sys_name,
                    "case_id": case.case_id,
                    "question": case.question,
                    "decision": base_answer.decision,
                    "answer": base_answer.answer,
                    "validation": {
                        "existence_precision": base.validation.existence_precision,
                        "support_precision": base.validation.support_precision,
                    },
                    "metrics": {
                        "M1_alignment_f1": alignment_metric(base_aligned, case.gold_alignment),

                        "M2_exact_match": exact_match(base_answer.answer,
                                                      case.gold_answer) if case.gold_answer else None,
                        "M2_f1_score": f1_score_qa(base_answer.answer, case.gold_answer) if case.gold_answer else None,
                        "M2_compliance_acc": compliance_metric(base_answer.decision, case.gold_decision),

                        # ✅ M3 split（facts / norms）
                        "M3_fact_citation_precision": citation_metric(
                            base.validation_facts) if base.validation_facts else None,
                        "M3_norm_citation_precision": citation_metric(
                            base.validation_norms) if base.validation_norms else None,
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

                results.append(rec)
    finally:
        pipe.close()

    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    out_path = os.path.join(out_dir, f"results_{ts}.json")
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(results, f, ensure_ascii=False, indent=2)
    return out_path


if __name__ == "__main__":
    import argparse
    import sys

    # ✅ PyCharm右键运行支持：如果没有命令行参数，使用默认配置
    if len(sys.argv) == 1:
        print("=" * 80)
        print("🚀 Running in PyCharm Direct Mode (No Arguments)")
        print("=" * 80)
        print("Using default configuration:")
        print("  - Dataset: datasets/minimal_test.jsonl")
        print("  - Output: runs/")
        print("  - Support Mode: llm_judge")
        print()

        # 默认参数（可根据需要修改这里）
        dataset_path = "datasets/minimal_test.jsonl"
        out_dir = "runs"
        support_mode = "llm_judge"

        # 检查数据集文件是否存在
        import os

        if not os.path.exists(dataset_path):
            print(f"❌ Error: Dataset not found at {dataset_path}")
            print(f"💡 Tip: Please create the dataset file first")
            print(f"    Expected location: {os.path.abspath(dataset_path)}")
            sys.exit(1)

        out = run_suite(dataset_path, out_dir, support_mode)
        print(f"\n✅ [OK] Saved: {out}")
        print(f"💡 You can view results at: {os.path.abspath(out)}")
    else:
        # 命令行模式（保持原有功能）
        ap = argparse.ArgumentParser(
            description="Run AutoVis experiment suite",
            epilog="Example: python runner.py --dataset datasets/minimal_test.jsonl"
        )
        ap.add_argument("--dataset", required=True, help="Path to jsonl dataset")
        ap.add_argument("--out_dir", default="runs", help="Output directory for results")
        ap.add_argument("--support_mode", default="llm_judge",
                        choices=["llm_judge", "heuristic", "off"],
                        help="Citation support validation mode")
        args = ap.parse_args()
        out = run_suite(args.dataset, args.out_dir, args.support_mode)
        print(f"[OK] Saved: {out}")
