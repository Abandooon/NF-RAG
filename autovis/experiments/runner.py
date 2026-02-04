from __future__ import annotations
from dataclasses import asdict
from typing import Dict, Any, List, Optional
import json
import os
from datetime import datetime

from autovis.pipeline_audit import AuditPipeline
from autovis.experiments.dataset import Case, load_jsonl
from autovis.experiments.metrics import alignment_metric, compliance_metric, citation_metric, psf_metric
from autovis.norms.perturb import PerturbationSpec, apply_perturbation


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
    try:
        for case in cases:
            base = pipe.run(question=case.question, arxml_path=case.arxml_path, root_type=case.root_type)
            base_answer = base.answer
            base_aligned = base_answer.aligned_concepts or []

            rec = {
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
                    "M2_compliance_acc": compliance_metric(base_answer.decision, case.gold_decision),
                    "M3_citation_precision": citation_metric(base.validation),
                }
            }

            # Perturbation run (optional)
            if case.perturbation:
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
                )

                base_norm_refs = _collect_norm_refs(base_answer)
                pert_norm_refs = _collect_norm_refs(pert.answer)
                psf = psf_metric(
                    base_decision=base_answer.decision,
                    perturbed_decision=pert.answer.decision,
                    expected_direction=spec.expected_direction,
                    base_norm_refs=base_norm_refs,
                    pert_norm_refs=pert_norm_refs,
                    perturbed_norm_id=spec.norm_id
                )
                rec["metrics"]["M4_psf"] = psf
                rec["perturbed"] = {
                    "decision": pert.answer.decision,
                    "validation": {
                        "existence_precision": pert.validation.existence_precision,
                        "support_precision": pert.validation.support_precision,
                    },
                }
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
    ap = argparse.ArgumentParser()
    ap.add_argument("--dataset", required=True, help="Path to jsonl dataset")
    ap.add_argument("--out_dir", default="runs")
    ap.add_argument("--support_mode", default="llm_judge", choices=["llm_judge", "heuristic", "off"])
    args = ap.parse_args()
    out = run_suite(args.dataset, args.out_dir, args.support_mode)
    print(f"[OK] Saved: {out}")
