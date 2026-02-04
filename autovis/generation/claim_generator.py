from __future__ import annotations
import json
import time
import re
from typing import List, Dict, Any, Optional, Type, Literal
from openai import OpenAI
from pydantic import BaseModel, Field, create_model, conint

from autovis.config import load_config
from autovis.abox.arxml_index import Fact
from autovis.norms.canonicalize import CanonicalNorm
from autovis.generation.models import AnswerBundle, QueryPlan, Claim, Decision


class QueryPlanner:
    """Stage-1: constrained query planning (NO query language)."""

    def __init__(self, config_path: str = "config/config.yaml"):
        cfg = load_config(config_path)
        api_key = cfg.llm.api_key
        if not api_key:
            print("[Warning] API key not found. Set env LLM_API_KEY or config.")
        self.client = OpenAI(api_key=api_key, base_url=cfg.llm.base_url)
        self.model = cfg.llm.model
        self.temperature = 0.0
        self.max_retries = 2
        self.rate_limit_sleep = 1.0

    def plan(
        self,
        question: str,
        available_tags: List[str],
        response_schema: Type[BaseModel] = QueryPlan,
    ) -> Optional[QueryPlan]:
        system_prompt = """
You are a safe retrieval planner for regulated engineering QA.

You MUST output ONLY valid JSON matching the provided schema.

Rules:
- Do NOT write Cypher/SQL/XPath. Only output a constrained QueryPlan.
- focus_tags MUST be chosen ONLY from the provided available_tags.
- Choose a profile:
  - explain: user asks meaning/why/clarification.
  - compliance_check: user asks compliant/shall/must/violation/check.
  - format_naming: naming/format/regex/forbidden char.
  - open_search: when uncertain, broader retrieval.
- terms: short keywords (no query language).
""".strip()

        payload = {
            "question": question,
            "available_tags": available_tags,
            "OutputSchema": response_schema.model_json_schema(),
        }

        try:
            completion = self.client.beta.chat.completions.parse(
                model=self.model,
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": json.dumps(payload, ensure_ascii=False)},
                ],
                response_format=response_schema,
                temperature=self.temperature,
            )
            return completion.choices[0].message.parsed
        except Exception as e:
            print(f"[Warn] QueryPlanner structured parse failed: {e}. Falling back to JSON mode.")

        schema_json = response_schema.model_json_schema()
        for attempt in range(self.max_retries):
            try:
                fallback_system = system_prompt + "\n\nYou MUST follow this JSON Schema:\n" + json.dumps(schema_json, ensure_ascii=False, indent=2)
                resp = self.client.chat.completions.create(
                    model=self.model,
                    messages=[
                        {"role": "system", "content": fallback_system},
                        {"role": "user", "content": json.dumps(payload, ensure_ascii=False)},
                    ],
                    response_format={"type": "json_object"},
                    temperature=0.0,
                    seed=42,
                )
                text = resp.choices[0].message.content or ""
                data = self._repair_and_parse_json(text)
                return response_schema.model_validate(data)
            except Exception as e:
                print(f"[Error] QueryPlanner JSON mode attempt {attempt+1} failed: {e}")
                if attempt < self.max_retries - 1:
                    time.sleep(self.rate_limit_sleep)
        return None

    def _repair_and_parse_json(self, text: str) -> Dict[str, Any]:
        text = re.sub(r"```json\s*(.*?)\s*```", r"\1", text, flags=re.DOTALL)
        text = re.sub(r"```\s*(.*?)\s*```", r"\1", text, flags=re.DOTALL)
        try:
            return json.loads(text)
        except Exception:
            pass
        if "{" in text and "}" in text:
            text = text[text.find("{"): text.rfind("}") + 1]
        text = text.replace("“", '"').replace("”", '"')
        text = re.sub(r",(?=\s*[}\]])", "", text)
        return json.loads(text)


class ClaimGenerator:
    """Stage-2: claim-level citation constrained generation (IDX refs + schema bounds)."""

    def __init__(self, config_path: str = "config/config.yaml"):
        cfg = load_config(config_path)
        api_key = cfg.llm.api_key
        if not api_key:
            print("[Warning] API key not found. Set env LLM_API_KEY or config.")
        self.client = OpenAI(api_key=api_key, base_url=cfg.llm.base_url)
        self.model = cfg.llm.model
        self.temperature = cfg.llm.temperature
        self.max_retries = 3
        self.rate_limit_sleep = 1.0

    def _make_index_schema(self, fact_n: int, norm_n: int) -> Type[BaseModel]:
        """
        Build a dynamic Pydantic schema so that:
          - fact_ref_idx items are constrained to 0..fact_n-1
          - norm_ref_idx items are constrained to 0..norm_n-1
        This avoids huge enum lists while still being a HARD constraint.
        """
        # Edge-safe: if empty, allow only 0 (but in practice we expect non-empty)
        fact_max = max(0, fact_n - 1)
        norm_max = max(0, norm_n - 1)

        FactIdx = conint(ge=0, le=fact_max)
        NormIdx = conint(ge=0, le=norm_max)

        ClaimKind = Literal["fact", "norm", "reason", "conclusion"]

        ClaimIdx = create_model(
            "ClaimIdx",
            claim_id=(str, Field(..., description="Unique id like C1.")),
            text=(str, Field(..., description="Claim text.")),
            kind=(ClaimKind, Field(...)),
            fact_ref_idx=(List[FactIdx], Field(default_factory=list, description="Indices into FactBank.")),
            norm_ref_idx=(List[NormIdx], Field(default_factory=list, description="Indices into NormBank.")),
            check=(Optional[Dict[str, Any]], Field(default=None)),
        )

        AnswerIdx = create_model(
            "AnswerBundleIdx",
            decision=(Decision, Field(...)),
            answer=(str, Field(...)),
            claims=(List[ClaimIdx], Field(...)),
            aligned_concepts=(Optional[List[Dict[str, Any]]], Field(default=None)),
        )
        return AnswerIdx

    def _postprocess_to_ids(self, parsed: BaseModel, facts: List[Fact], norms: List[CanonicalNorm]) -> AnswerBundle:
        fact_ids = [f.fact_id for f in facts]
        norm_ids = [n.norm_id for n in norms]

        out_claims: List[Claim] = []
        for c in parsed.claims:
            fidx = list(getattr(c, "fact_ref_idx", []) or [])
            nidx = list(getattr(c, "norm_ref_idx", []) or [])

            # Safe mapping (should already be in-range due to schema)
            fact_refs = [fact_ids[i] for i in fidx if 0 <= i < len(fact_ids)]
            norm_refs = [norm_ids[i] for i in nidx if 0 <= i < len(norm_ids)]

            out_claims.append(Claim(
                claim_id=c.claim_id,
                text=c.text,
                kind=c.kind,
                fact_ref_idx=fidx,
                norm_ref_idx=nidx,
                fact_refs=fact_refs,
                norm_refs=norm_refs,
                check=getattr(c, "check", None),
            ))

        return AnswerBundle(
            decision=parsed.decision,
            answer=parsed.answer,
            claims=out_claims,
            aligned_concepts=getattr(parsed, "aligned_concepts", None),
        )

    def generate(
        self,
        question: str,
        facts: List[Fact],
        norms: List[CanonicalNorm],
        aligned_concepts: Optional[List[Dict[str, Any]]] = None,
        response_schema: Type[BaseModel] = AnswerBundle,  # kept for compatibility, but we will override with idx schema
    ) -> Optional[AnswerBundle]:

        # If we don't have evidence, idx-schema doesn't make sense; fall back
        if not facts or not norms:
            print("[Warn] FactBank/NormBank empty; fallback to id-based AnswerBundle schema.")
            return self._generate_id_based(question, facts, norms, aligned_concepts, response_schema)

        # Build FactBank / NormBank with explicit idx
        fact_bank = [
            {
                "idx": i,
                "fact_id": f.fact_id,
                "tag": f.tag,
                "xpath": f.xpath,
                "text": f.text,
                "xml": f.xml,
            }
            for i, f in enumerate(facts)
        ]
        norm_bank = [
            {
                "idx": i,
                "norm_id": n.norm_id,
                "title": n.title,
                "severity": n.severity,
                "scope": n.scope,
                "condition": n.condition,
                "requirement": n.requirement,
                "check_hint": n.check_hint,
                "raw": n.raw,
            }
            for i, n in enumerate(norms)
        ]

        # ✅ Dynamic schema with bounded indices
        idx_schema = self._make_index_schema(len(facts), len(norms))

        system_prompt = """
You are an auditor-grade assistant for regulated engineering models.
Your goal is NOT just to be correct, but to be auditable.

Hard constraints (STRICT):
1) Claim-level Dual-Citation (IDX version):
   - Every claim MUST include fact_ref_idx and norm_ref_idx.
   - fact_ref_idx must be indices into FactBank (0-based).
   - norm_ref_idx must be indices into NormBank (0-based).
   - If a claim genuinely needs only one side, still provide the other side as an empty list,
     AND explain briefly in the claim text why.
2) No hallucinated citations:
   - You MUST NOT output any ids. Only use indices.
   - Indices MUST be within range:
     - fact_ref_idx: 0..(FactBank length-1)
     - norm_ref_idx: 0..(NormBank length-1)
3) Evidence-grounded:
   - Claims must be supported by the cited evidence.
4) Output ONLY valid JSON matching the provided schema.

Decision labels:
- compliant / non_compliant / unknown
""".strip()

        user_prompt = {
            "question": question,
            "FactBank": fact_bank,
            "NormBank": norm_bank,
            "fact_index_range": [0, len(facts) - 1],
            "norm_index_range": [0, len(norms) - 1],
            "AlignedConcepts(optional)": aligned_concepts or [],
            "OutputSchema": idx_schema.model_json_schema(),
        }

        # Strategy A: Structured parse (strict + bounded idx)
        try:
            completion = self.client.beta.chat.completions.parse(
                model=self.model,
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": json.dumps(user_prompt, ensure_ascii=False)},
                ],
                response_format=idx_schema,
                temperature=self.temperature,
            )
            parsed = completion.choices[0].message.parsed
            return self._postprocess_to_ids(parsed, facts, norms)
        except Exception as e:
            print(f"[Warn] IDX structured parse failed: {e}. Falling back to JSON mode.")

        schema_json = idx_schema.model_json_schema()
        for attempt in range(self.max_retries):
            try:
                fallback_system = system_prompt + "\n\nYou MUST follow this JSON Schema:\n" + json.dumps(schema_json, ensure_ascii=False, indent=2)
                resp = self.client.chat.completions.create(
                    model=self.model,
                    messages=[
                        {"role": "system", "content": fallback_system},
                        {"role": "user", "content": json.dumps(user_prompt, ensure_ascii=False)},
                    ],
                    response_format={"type": "json_object"},
                    temperature=self.temperature,
                    seed=42,
                )
                text = resp.choices[0].message.content or ""
                data = self._repair_and_parse_json(text)
                parsed = idx_schema.model_validate(data)
                return self._postprocess_to_ids(parsed, facts, norms)
            except Exception as e:
                print(f"[Error] IDX JSON mode attempt {attempt+1} failed: {e}")
                if attempt < self.max_retries - 1:
                    time.sleep(self.rate_limit_sleep)
        return None

    # ---- Keep your original ID-based generator as fallback ----
    def _generate_id_based(
        self,
        question: str,
        facts: List[Fact],
        norms: List[CanonicalNorm],
        aligned_concepts: Optional[List[Dict[str, Any]]],
        response_schema: Type[BaseModel],
    ) -> Optional[AnswerBundle]:
        fact_bank = [
            {"fact_id": f.fact_id, "tag": f.tag, "xpath": f.xpath, "text": f.text, "xml": f.xml}
            for f in facts
        ]
        norm_bank = [
            {"norm_id": n.norm_id, "title": n.title, "severity": n.severity, "scope": n.scope,
             "condition": n.condition, "requirement": n.requirement, "check_hint": n.check_hint, "raw": n.raw}
            for n in norms
        ]

        system_prompt = """
You are an auditor-grade assistant for regulated engineering models.
Your goal is NOT just to be correct, but to be auditable.

Hard constraints:
1) Claim-level Dual-Citation:
   - Every claim MUST include fact_refs and norm_refs.
2) No hallucinated IDs:
   - fact_refs must be chosen ONLY from FactBank.fact_id.
   - norm_refs must be chosen ONLY from NormBank.norm_id.
3) Output ONLY valid JSON that matches the provided schema.
""".strip()

        user_prompt = {
            "question": question,
            "FactBank": fact_bank,
            "NormBank": norm_bank,
            "AlignedConcepts(optional)": aligned_concepts or [],
            "OutputSchema": response_schema.model_json_schema(),
        }

        try:
            completion = self.client.beta.chat.completions.parse(
                model=self.model,
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": json.dumps(user_prompt, ensure_ascii=False)},
                ],
                response_format=response_schema,
                temperature=self.temperature,
            )
            return completion.choices[0].message.parsed
        except Exception as e:
            print(f"[Warn] ID-based structured parse failed: {e}.")
            return None

    def _repair_and_parse_json(self, text: str) -> Dict[str, Any]:
        text = re.sub(r"```json\s*(.*?)\s*```", r"\1", text, flags=re.DOTALL)
        text = re.sub(r"```\s*(.*?)\s*```", r"\1", text, flags=re.DOTALL)

        try:
            return json.loads(text)
        except Exception:
            pass

        if "{" in text and "}" in text:
            text = text[text.find("{"): text.rfind("}") + 1]

        text = text.replace("“", '"').replace("”", '"')
        text = re.sub(r",(?=\s*[}\]])", "", text)
        return json.loads(text)
