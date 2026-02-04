from __future__ import annotations
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple, Any
import json
import time
import re

from openai import OpenAI

from autovis.config import load_config
from autovis.abox.arxml_index import ARXMLFactIndex
from autovis.norms.canonicalize import CanonicalNorm
from autovis.generation.models import AnswerBundle, Claim


@dataclass
class ClaimValidation:
    claim_id: str
    existence_ok: bool
    support_ok: Optional[bool]  # None if not checked
    problems: List[str]


@dataclass
class ValidationReport:
    existence_precision: float
    support_precision: Optional[float]
    per_claim: List[ClaimValidation]


class CitationValidator:
    """Task-4: Citation validator (existence + support).

    - Existence: deterministic.
    - Support: heuristic or LLM-judge.
    """

    def __init__(
        self,
        config_path: str = "config/config.yaml",
        support_mode: str = "llm_judge",  # or "heuristic" or "off"
        support_threshold: float = 0.65,
    ):
        self.support_mode = support_mode
        self.support_threshold = support_threshold

        cfg = load_config(config_path)
        api_key = cfg.llm.api_key
        self.client = OpenAI(api_key=api_key, base_url=cfg.llm.base_url) if api_key else None
        self.model = cfg.llm.model

    def validate(
        self,
        answer: AnswerBundle,
        fact_index: ARXMLFactIndex,
        norm_index: Dict[str, CanonicalNorm],
    ) -> ValidationReport:
        per: List[ClaimValidation] = []
        existence_ok_cnt = 0
        support_ok_cnt = 0
        support_checked = 0

        for c in answer.claims:
            problems: List[str] = []

            # existence
            f_ok, n_ok = True, True
            for fid in c.fact_refs:
                if not fact_index.exists(fid):
                    f_ok = False
                    problems.append(f"Missing FactRef: {fid}")
            for nid in c.norm_refs:
                if nid not in norm_index:
                    n_ok = False
                    problems.append(f"Missing NormRef: {nid}")

            existence_ok = f_ok and n_ok
            if existence_ok:
                existence_ok_cnt += 1

            support_ok: Optional[bool] = None
            if self.support_mode != "off" and existence_ok:
                support_ok = self._support_check(c, fact_index, norm_index)
                support_checked += 1
                if support_ok:
                    support_ok_cnt += 1

            per.append(ClaimValidation(
                claim_id=c.claim_id,
                existence_ok=existence_ok,
                support_ok=support_ok,
                problems=problems
            ))

        existence_precision = existence_ok_cnt / max(1, len(answer.claims))
        support_precision = None
        if self.support_mode != "off":
            support_precision = support_ok_cnt / max(1, support_checked)

        return ValidationReport(
            existence_precision=existence_precision,
            support_precision=support_precision,
            per_claim=per
        )

    def _support_check(self, claim: Claim, fact_index: ARXMLFactIndex, norm_index: Dict[str, CanonicalNorm]) -> bool:
        if self.support_mode == "heuristic":
            return self._heuristic_support(claim, fact_index, norm_index)
        if self.support_mode == "llm_judge":
            return self._llm_judge_support(claim, fact_index, norm_index)
        return True

    def _heuristic_support(self, claim: Claim, fact_index: ARXMLFactIndex, norm_index: Dict[str, CanonicalNorm]) -> bool:
        # Very conservative heuristic: require at least one overlapping keyword between claim and evidence texts.
        text = (claim.text or "").lower()
        evidence = []
        for fid in claim.fact_refs:
            f = fact_index.get(fid)
            if f:
                evidence.append(f.xml.lower())
        for nid in claim.norm_refs:
            n = norm_index.get(nid)
            if n:
                evidence.append((n.title + " " + (n.requirement or "")).lower())

        joined = " ".join(evidence)
        # pick tokens length>=4
        toks = [t for t in re.findall(r"[a-z0-9_]{4,}", text)][:10]
        hit = any(t in joined for t in toks)
        return bool(hit)

    def _llm_judge_support(self, claim: Claim, fact_index: ARXMLFactIndex, norm_index: Dict[str, CanonicalNorm]) -> bool:
        if self.client is None:
            return False

        fact_evi = []
        for fid in claim.fact_refs[:4]:
            f = fact_index.get(fid)
            if f:
                fact_evi.append({"fact_id": fid, "xpath": f.xpath, "xml": f.xml})

        norm_evi = []
        for nid in claim.norm_refs[:4]:
            n = norm_index.get(nid)
            if n:
                norm_evi.append({"norm_id": nid, "title": n.title, "requirement": n.requirement, "condition": n.condition})

        system = """You are a strict evidence checker.
Given a claim and its cited evidence, decide whether the evidence SUPPORTS the claim.

Return ONLY JSON:
{"label":"supported|unsupported|unclear","confidence":0.0-1.0}

Guidelines:
- supported: claim is entailed or strongly justified by evidence
- unsupported: evidence contradicts or does not contain required info
- unclear: evidence is insufficient/ambiguous
"""

        payload = {
            "claim_id": claim.claim_id,
            "claim_text": claim.text,
            "cited_facts": fact_evi,
            "cited_norms": norm_evi,
        }

        try:
            resp = self.client.chat.completions.create(
                model=self.model,
                messages=[
                    {"role": "system", "content": system},
                    {"role": "user", "content": json.dumps(payload, ensure_ascii=False)},
                ],
                response_format={"type": "json_object"},
                temperature=0.0,
                seed=42,
            )
            txt = resp.choices[0].message.content or "{}"
            data = json.loads(txt)
            label = (data.get("label") or "").strip().lower()
            conf = float(data.get("confidence") or 0.0)
            return label == "supported" and conf >= self.support_threshold
        except Exception as e:
            print(f"[Warn] LLM-judge support check failed: {e}")
            return False
