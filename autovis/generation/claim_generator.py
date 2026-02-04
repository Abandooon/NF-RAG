from __future__ import annotations
import json
import time
import re
from typing import List, Dict, Any, Optional, Type, Literal
from openai import OpenAI
from pydantic import BaseModel, Field, create_model, conint, ConfigDict
import os
from datetime import datetime
from pathlib import Path



from autovis.config import load_config
from autovis.abox.arxml_index import Fact
from autovis.norms.canonicalize import CanonicalNorm
from autovis.generation.models import AnswerBundle, QueryPlan, Claim, Decision

def _dump_prompt(
    stage: str,
    system_prompt: str,
    user_payload: dict,
    messages: list,
    enabled: bool,
    out_dir: Path,
    extra: dict | None = None,
):
    if not enabled:
        return

    out_dir.mkdir(parents=True, exist_ok=True)

    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    path = out_dir / f"{ts}__{stage}.json"

    obj = {
        "stage": stage,
        "extra": extra or {},
        "system_prompt": system_prompt,
        "user_payload": user_payload,
        "messages": messages,
    }
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"   [PromptDump] saved: {path}")



class QueryPlanner:
    """Stage-1: constrained query planning (NO query language)."""

    def __init__(self, config_path: str = "config/config.yaml"):
        cfg = load_config(config_path)
        api_key = cfg.llm.api_key
        if not api_key:
            print("[Warning] API key not found. Set env LLM_API_KEY or config.")
        self.client = OpenAI(api_key=api_key, base_url=cfg.llm.base_url)
        self.model = cfg.llm.model
        # ✅ 修复：某些模型不支持 temperature=0.0，改为 0.01 或直接去掉
        self.temperature = max(0.01, cfg.llm.temperature) if cfg.llm.temperature == 0.0 else cfg.llm.temperature
        self.max_retries = 2
        self.rate_limit_sleep = 1.0
        self.dump_prompts = cfg.run.dump_prompts
        self.dump_include_fallback = cfg.run.dump_prompts_include_fallback
        base = Path(cfg.run.dump_prompts_dir) if cfg.run.dump_prompts_dir else (
                    Path(cfg.paths.output_json_dir) / "prompts")
        self.dump_dir = base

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

        # ---------- Strategy A: structured parse ----------
        try:
            messages = [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": json.dumps(payload, ensure_ascii=False)},
            ]
            _dump_prompt(
                stage="stage1_query_plan_structured",
                system_prompt=system_prompt,
                user_payload=payload,
                messages=messages,
                enabled=self.dump_prompts,
                out_dir=self.dump_dir,
                extra={"model": self.model, "temperature": self.temperature},
            )

            completion = self.client.beta.chat.completions.parse(
                model=self.model,
                messages=messages,
                response_format=response_schema,
                temperature=self.temperature,
            )
            return completion.choices[0].message.parsed
        except Exception as e:
            print(f"[Warn] QueryPlanner structured parse failed: {e}. Falling back to JSON mode.")

        # ---------- Strategy B: JSON mode fallback ----------
        schema_json = response_schema.model_json_schema()
        for attempt in range(self.max_retries):
            try:
                fallback_system = system_prompt + "\n\nYou MUST follow this JSON Schema:\n" + json.dumps(
                    schema_json, ensure_ascii=False, indent=2
                )

                # ✅ 关键修复：dump 的 messages 必须和实际请求的 messages 完全一致
                messages = [
                    {"role": "system", "content": fallback_system},
                    {"role": "user", "content": json.dumps(payload, ensure_ascii=False)},
                ]
                _dump_prompt(
                    stage=f"stage1_query_plan_fallback_attempt{attempt + 1}",
                    system_prompt=fallback_system,
                    user_payload=payload,
                    messages=messages,
                    enabled=self.dump_prompts and self.dump_include_fallback,
                    out_dir=self.dump_dir,
                    extra={"model": self.model, "temperature": self.temperature, "attempt": attempt + 1},
                )

                resp = self.client.chat.completions.create(
                    model=self.model,
                    messages=messages,
                    response_format={"type": "json_object"},
                    temperature=self.temperature,
                    seed=42,
                )
                text = resp.choices[0].message.content or ""
                data = self._repair_and_parse_json(text)
                return response_schema.model_validate(data)
            except Exception as e:
                print(f"[Error] QueryPlanner JSON mode attempt {attempt + 1} failed: {e}")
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
        self.dump_prompts = cfg.run.dump_prompts
        self.dump_include_fallback = cfg.run.dump_prompts_include_fallback
        base = Path(cfg.run.dump_prompts_dir) if cfg.run.dump_prompts_dir else (
                    Path(cfg.paths.output_json_dir) / "prompts")
        self.dump_dir = base

    def _make_index_schema(self, fact_n: int, norm_n: int) -> Type[BaseModel]:
        """
        Build a dynamic Pydantic schema so that:
          - fact_ref_idx items are constrained to 0..fact_n-1 (ENUM / Literal preferred)
          - norm_ref_idx items are constrained to 0..norm_n-1 (ENUM / Literal preferred)
        """
        # NOTE: The IDX schema is the *enforcement point*.
        # We use explicit enum-style Literals when sizes are small enough,
        # so the JSON Schema exposes an "enum" list (LLM sees concrete allowed indices).
        def _mk_int_literal(n: int):
            # Literal[0,1,2,...] created dynamically
            if n <= 0:
                # should not happen in IDX mode (facts/norms checked before)
                return Literal[0]
            # typing.Literal.__getitem__ accepts a tuple of literal values
            return Literal.__getitem__(tuple(range(n)))

        if fact_n <= 2000:
            FactIdx = _mk_int_literal(fact_n)
        else:
            # fallback to range constraint to avoid huge schemas
            FactIdx = conint(ge=0, le=max(0, fact_n - 1))

        if norm_n <= 2000:
            NormIdx = _mk_int_literal(norm_n)
        else:
            NormIdx = conint(ge=0, le=max(0, norm_n - 1))

        ClaimKind = Literal["fact", "norm", "reason", "conclusion"]

        from autovis.generation.models import CheckResult, AlignedConcept

        forbid_extra = ConfigDict(extra="forbid")  # ✅ Pydantic v2 正确配置方式

        ClaimIdx = create_model(
            "ClaimIdx",
            claim_id=(str, Field(..., description="Unique id like C1.")),
            text=(str, Field(..., description="Claim text.")),
            kind=(ClaimKind, Field(...)),
            fact_ref_idx=(List[FactIdx], Field(default_factory=list, description="Indices into FactBank.")),
            norm_ref_idx=(List[NormIdx], Field(default_factory=list, description="Indices into NormBank.")),
            check=(Optional[CheckResult], Field(default=None)),
            __config__=forbid_extra,
        )

        AnswerIdx = create_model(
            "AnswerBundleIdx",
            decision=(Decision, Field(...)),
            answer=(str, Field(...)),
            claims=(List[ClaimIdx], Field(...)),
            aligned_concepts=(Optional[List[AlignedConcept]], Field(default=None)),
            __config__=forbid_extra,
        )
        return AnswerIdx

    def _postprocess_to_ids(self, parsed: BaseModel, facts: List[Fact], norms: List[CanonicalNorm]) -> AnswerBundle:
        fact_ids = [f.fact_id for f in facts]
        norm_ids = [n.norm_id for n in norms]

        # ✅ 修复：导入正确的类型
        from autovis.generation.models import AlignedConcept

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

        # ✅ 转换 aligned_concepts
        aligned = getattr(parsed, "aligned_concepts", None)
        aligned_out = None
        if aligned:
            aligned_out = [
                AlignedConcept(
                    kind=a.kind,
                    xml_tag=getattr(a, "xml_tag", None),
                    name=getattr(a, "name", None),
                    score=getattr(a, "score", None),
                    evidence=getattr(a, "evidence", None),
                )
                for a in aligned
            ]

        return AnswerBundle(
            decision=parsed.decision,
            answer=parsed.answer,
            claims=out_claims,
            aligned_concepts=aligned_out,
        )

    def generate(
            self,
            question: str,
            facts: List[Fact],
            norms: List[CanonicalNorm],
            aligned_concepts: Optional[List[Dict[str, Any]]] = None,
            response_schema: Type[BaseModel] = AnswerBundle,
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

        # ✅ Dynamic schema with bounded indices (ENUM / Literal preferred)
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
   - Indices MUST be within range and MUST match the schema enum/range.
3) Evidence-grounded:
   - Claims must be supported by the cited evidence.
4) Output ONLY valid JSON matching the provided schema.
5) For the 'check' field, if you need to include structured verification results, use the CheckResult schema with fields: check_type, expected, actual, status, details.

Decision labels:
- compliant / non_compliant / unknown
""".strip()

        user_prompt = {
            "question": question,
            "FactBank": fact_bank,
            "NormBank": norm_bank,
            "fact_index_range": [0, len(facts) - 1],
            "norm_index_range": [0, len(norms) - 1],
            "fact_index_values": list(range(len(facts))),
            "norm_index_values": list(range(len(norms))),
            "AlignedConcepts(optional)": aligned_concepts or [],
            "OutputSchema": idx_schema.model_json_schema(),
        }

        # Strategy A: Structured parse (strict + bounded idx)
        try:
            messages = [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": json.dumps(user_prompt, ensure_ascii=False)},
            ]
            _dump_prompt(
                stage="stage2_explain_structured",
                system_prompt=system_prompt,
                user_payload=user_prompt,
                messages=messages,
                enabled=self.dump_prompts,
                out_dir=self.dump_dir,
                extra={"model": self.model, "temperature": self.temperature, "facts": len(facts), "norms": len(norms)},
            )

            completion = self.client.beta.chat.completions.parse(
                model=self.model,
                messages=messages,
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
                fallback_system = system_prompt + "\n\nYou MUST follow this JSON Schema:\n" + json.dumps(schema_json,
                                                                                                         ensure_ascii=False,
                                                                                                         indent=2)
                messages = [
                    {"role": "system", "content": fallback_system},
                    {"role": "user", "content": json.dumps(user_prompt, ensure_ascii=False)},
                ]
                _dump_prompt(
                    stage=f"stage2_explain_fallback_attempt{attempt + 1}",
                    system_prompt=fallback_system,
                    user_payload=user_prompt,
                    messages=messages,
                    enabled=self.dump_prompts and self.dump_include_fallback,
                    out_dir=self.dump_dir,
                    extra={"model": self.model, "temperature": self.temperature, "attempt": attempt + 1},
                )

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
                print(f"[Error] ClaimGenerator JSON mode attempt {attempt + 1} failed: {e}")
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
        # ✅ 修复：即使 FactBank/NormBank 为空，也要给合理的回答
        fact_bank = [
            {"fact_id": f.fact_id, "tag": f.tag, "xpath": f.xpath, "text": f.text, "xml": f.xml}
            for f in facts
        ] if facts else []

        norm_bank = [
            {"norm_id": n.norm_id, "title": n.title, "severity": n.severity, "scope": n.scope,
             "condition": n.condition, "requirement": n.requirement, "check_hint": n.check_hint}
            for n in norms
        ] if norms else []

        system_prompt = """
You are an auditor-grade assistant for regulated engineering models.

IMPORTANT: Even if FactBank or NormBank is empty, you should still provide a helpful answer based on available information.

If evidence is available:
1) Claim-level Dual-Citation:
   - Every claim SHOULD include fact_refs and norm_refs when possible.
   - fact_refs must be chosen ONLY from FactBank.fact_id.
   - norm_refs must be chosen ONLY from NormBank.norm_id.
2) No hallucinated IDs.

If evidence is missing:
- Acknowledge the limitation in your answer.
- Provide general information about what would typically be expected.
- Set decision to "unknown" if you cannot make a determination.

Output ONLY valid JSON that matches the provided schema.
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
            print(f"[Warn] ID-based structured parse failed: {e}. Trying JSON mode...")

        # Fallback to JSON mode
        schema_json = response_schema.model_json_schema()
        for attempt in range(self.max_retries):
            try:
                fallback_system = system_prompt + "\n\nYou MUST follow this JSON Schema:\n" + json.dumps(schema_json,
                                                                                                         ensure_ascii=False,
                                                                                                         indent=2)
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
                return response_schema.model_validate(data)
            except Exception as e:
                print(f"[Error] ID-based JSON mode attempt {attempt + 1} failed: {e}")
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

        text = text.replace(""", '"').replace(""", '"')
        text = re.sub(r",(?=\s*[}\]])", "", text)
        return json.loads(text)
