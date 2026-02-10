from __future__ import annotations
from dataclasses import dataclass
from typing import Dict, List, Optional
import os
import yaml
from openai import OpenAI

from autovis.generation.models import AnswerBundle, Claim
from autovis.abox.arxml_index import ARXMLFactIndex, Fact
from autovis.norms.canonicalize import CanonicalNorm


@dataclass
class ValidationReport:
    existence_precision: float
    support_precision: Optional[float]
    total_claims: int
    existence_pass: int
    support_pass: Optional[int]


class CitationValidator:
    def __init__(self, support_mode: str = "heuristic", config_path: str = "config/config.yaml"):
        self.support_mode = support_mode

        if support_mode == "llm_judge":
            # Load config for LLM
            if os.path.exists(config_path):
                with open(config_path, 'r', encoding='utf-8') as f:
                    cfg = yaml.safe_load(f) or {}
            else:
                cfg = {}

            api_key = os.getenv("LLM_API_KEY") or cfg.get('llm', {}).get('api_key')
            base_url = cfg.get('llm', {}).get('base_url', "https://api.openai.com/v1")
            self.client = OpenAI(api_key=api_key, base_url=base_url)
            self.model = cfg.get('llm', {}).get('model', "gpt-4o")
            # ✅ 修复 temperature
            temp = cfg.get('llm', {}).get('temperature', 0.2)
            self.temperature = max(0.01, temp) if temp == 0.0 else temp

    def validate(
            self,
            answer: AnswerBundle,
            fact_index: ARXMLFactIndex,
            norm_index: Dict[str, CanonicalNorm]
    ) -> ValidationReport:

        total = len(answer.claims)
        existence_pass = 0
        support_pass = 0 if self.support_mode != "off" else None

        for claim in answer.claims:
            # Stage 1: Existence check
            fact_exists = all(fact_index.exists(fid) for fid in claim.fact_refs)
            norm_exists = all(nid in norm_index for nid in claim.norm_refs)

            if fact_exists and norm_exists:
                existence_pass += 1

            # Stage 2: Support check
            if self.support_mode == "llm_judge" and support_pass is not None:
                facts = [fact_index.get(fid) for fid in claim.fact_refs if fact_index.exists(fid)]
                norms = [norm_index[nid] for nid in claim.norm_refs if nid in norm_index]

                if self._llm_judge_support(claim, facts, norms):
                    support_pass += 1
            elif self.support_mode == "heuristic" and support_pass is not None:
                if self._heuristic_support(claim, fact_index, norm_index):
                    support_pass += 1

        # ✅ 无 claims 时返回 None 而非 0.0（避免空通道被统计为 0 分）
        if total == 0:
            return ValidationReport(
                existence_precision=0.0,
                support_precision=None,
                total_claims=0,
                existence_pass=0,
                support_pass=None,
            )

        existence_precision = existence_pass / total
        support_precision = (support_pass / total) if support_pass is not None else None

        return ValidationReport(
            existence_precision=existence_precision,
            support_precision=support_precision,
            total_claims=total,
            existence_pass=existence_pass,
            support_pass=support_pass
        )

    def _heuristic_support(self, claim: Claim, fact_index: ARXMLFactIndex,
                           norm_index: Dict[str, CanonicalNorm]) -> bool:
        # Simple heuristic: check if claim text contains keywords from facts/norms
        claim_lower = claim.text.lower()

        # Check fact alignment
        for fid in claim.fact_refs:
            fact = fact_index.get(fid)
            if fact and fact.text and fact.text.lower() in claim_lower:
                return True

        # Check norm alignment
        for nid in claim.norm_refs:
            norm = norm_index.get(nid)
            if norm and norm.title and any(word in claim_lower for word in norm.title.lower().split()[:3]):
                return True

        return False

    def _llm_judge_support(self, claim: Claim, facts: List[Fact], norms: List[CanonicalNorm]) -> bool:
        if not facts and not norms:
            return False

        fact_texts = "\n".join([f"- [{f.tag}] {f.text} (xpath: {f.xpath})" for f in facts]) if facts else "None"
        norm_texts = "\n".join([f"- [{n.severity}] {n.title}: {n.requirement}" for n in norms]) if norms else "None"

        prompt = f"""
You are a citation validator. Determine if the evidence supports the claim.

Claim: {claim.text}

Facts:
{fact_texts}

Norms:
{norm_texts}

Does the evidence support the claim? Answer ONLY "yes" or "no".
""".strip()

        try:
            resp = self.client.chat.completions.create(
                model=self.model,
                messages=[{"role": "user", "content": prompt}],
                temperature=self.temperature,  # ✅ 使用修复后的 temperature
            )
            answer = resp.choices[0].message.content.strip().lower()
            return "yes" in answer
        except Exception as e:
            print(f"[Warn] LLM-judge support check failed: {e}")
            return False