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
        # --- ✅ 动态 Schema：强制 focus_tags 只能从 available_tags 枚举中选择 ---
        if available_tags:
            FocusTag = Literal.__getitem__(tuple(available_tags))  # runtime build Literal["A","B",...]
            dyn_name = f"QueryPlanDyn_{abs(hash(tuple(available_tags))) % 100000000}"
            response_schema = create_model(
                dyn_name,
                __base__=response_schema,
                focus_tags=(
                    List[FocusTag],
                    Field(
                        default_factory=list,
                        description="Subset of observed ARXML tags to focus on (MUST be from provided available_tags)."
                    )
                )
            )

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
            parsed = completion.choices[0].message.parsed

            # ✅ 保存 Stage-1 LLM response
            if self.dump_prompts:
                try:
                    raw_content = completion.choices[0].message.content or ""
                    _dump_prompt(
                        stage="stage1_response",
                        system_prompt="",
                        user_payload={"raw_response": raw_content},
                        messages=[{"role": "assistant", "content": raw_content}],
                        enabled=True,
                        out_dir=self.dump_dir,
                        extra={"model": self.model, "parsed_profile": getattr(parsed, "profile", None)},
                    )
                except Exception as e:
                    print(f"   [ResponseDump] stage1 save failed: {e}")

            return parsed
        except Exception as e:
            print(f"[Warn] QueryPlanner structured parse failed: {e}. Falling back to JSON mode.")

        # ---------- Strategy B: JSON mode fallback ----------
        schema_json = response_schema.model_json_schema()
        for attempt in range(self.max_retries):
            try:
                fallback_system = system_prompt + "\n\nYou MUST follow this JSON Schema:\n" + json.dumps(
                    schema_json, ensure_ascii=False, indent=2
                )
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
                result = response_schema.model_validate(data)

                if self.dump_prompts:
                    try:
                        _dump_prompt(
                            stage=f"stage1_response_fallback{attempt + 1}",
                            system_prompt="",
                            user_payload={"raw_response": text, "parsed": data},
                            messages=[{"role": "assistant", "content": text}],
                            enabled=True,
                            out_dir=self.dump_dir,
                            extra={"model": self.model, "attempt": attempt + 1},
                        )
                    except Exception:
                        pass
                return result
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

    def _make_evidence_index_schema(self, evidence_n: int):
        """
        Single-channel schema:
          - claim.evidence_ref_idx constrained to [0..evidence_n-1]
        """
        from typing import List, Optional, Dict, Any, Literal
        from pydantic import BaseModel, Field, create_model, conint

        def _mk_int_literal(n: int):
            return Literal.__getitem__(tuple(range(max(1, n))))

        if evidence_n <= 2000:
            EvidenceIdx = _mk_int_literal(evidence_n)
        else:
            EvidenceIdx = conint(ge=0, le=max(0, evidence_n - 1))

        SingleClaim = create_model(
            "SingleClaim",
            claim=(str, ...),
            evidence_ref_idx=(List[EvidenceIdx], Field(default_factory=list)),
        )
        SingleBundle = create_model(
            "SingleBundle",
            answer=(str, ...),
            decision=(str, ...),
            claims=(List[SingleClaim], ...),
        )
        return SingleBundle

    def generate_single_channel(
            self,
            question: str,
            facts,
            norms,
            aligned_concepts=None,
            style: str = "direct_context",
    ):
        """
        Baseline generator (论文对齐版):
        - 不显式区分 FactBank vs NormBank（single EvidenceBank）
        - 模型只看到 idx + 扁平 text（不暴露 kind / id / 结构化字段）
        - idx→(kind,id) 仅在后处理映射中使用
        """
        if facts is None:
            facts = []
        if norms is None:
            norms = []

        # ── 构建内部映射表（模型看不到） ──
        _evidence_map = []  # idx -> {"kind": "fact"/"norm", "id": str}

        # ── 构建模型可见的 EvidenceBank（只有 idx + text） ──
        evidence_for_model = []
        for f in facts:
            idx = len(_evidence_map)
            _evidence_map.append({"kind": "fact", "id": f.fact_id})
            # 扁平化为纯文本：tag + xpath + text 拼接
            flat_text = f"[{f.tag}] {f.xpath}\n{f.text}"
            evidence_for_model.append({"idx": idx, "text": flat_text})

        for n in norms:
            idx = len(_evidence_map)
            _evidence_map.append({"kind": "norm", "id": n.norm_id})
            # 扁平化：title + requirement 拼接为普通文本（不暴露结构化字段名）
            parts = []
            t = getattr(n, "title", "") or ""
            r = getattr(n, "requirement", "") or ""
            s = getattr(n, "scope", "") or ""
            if t:
                parts.append(t)
            if s:
                parts.append(s)
            if r:
                parts.append(r)
            flat_text = " — ".join(parts) if parts else str(getattr(n, "raw", "") or "")
            evidence_for_model.append({"idx": idx, "text": flat_text})

        schema = self._make_evidence_index_schema(len(_evidence_map))

        system_prompt = f"""
        You are an auditor-grade assistant.
        This is BASELINE style: {style}.
        Evidence is provided as ONE combined EvidenceBank.
        Each evidence item has an index (idx) and text content.
        Cite evidence by indices only:
        - Each claim SHOULD include evidence_ref_idx (0-based).
        - Output ONLY valid JSON matching the provided schema.
        Decision labels: compliant / non_compliant / unknown
        - compliant: evidence confirms the queried elements exist and are correct.
        - non_compliant: evidence reveals a specific violation.
        - unknown: evidence is insufficient to determine.
        Keep your answer concise and focused on the question. Do not exhaustively list every detail
        from the evidence — summarize the key findings that answer the question.
        """.strip()

        user_payload = {
            "question": question,
            "EvidenceBank": evidence_for_model,
            "AlignedConcepts(optional)": aligned_concepts or [],
            "OutputSchema": schema.model_json_schema(),
        }

        try:
            completion = self.client.beta.chat.completions.parse(
                model=self.model,
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": json.dumps(user_payload, ensure_ascii=False)},
                ],
                response_format=schema,
                temperature=self.temperature,
            )
            parsed = completion.choices[0].message.parsed
        except Exception as e:
            print(f"[Warn] single-channel structured parse failed: {e}")
            return None

        # ── 后处理：idx → fact_refs / norm_refs（利用内部映射表） ──
        out_claims = []
        for i, c in enumerate(parsed.claims):
            idxs = list(getattr(c, "evidence_ref_idx", []) or [])
            fact_refs = []
            norm_refs = []
            for idx_val in idxs:
                try:
                    item = _evidence_map[int(idx_val)]
                except (IndexError, ValueError, TypeError):
                    continue
                if item["kind"] == "fact":
                    fact_refs.append(item["id"])
                elif item["kind"] == "norm":
                    norm_refs.append(item["id"])

            out_claims.append(Claim(
                claim_id=f"SC{i+1}",
                text=getattr(c, "claim", "") or "",
                kind="fact" if fact_refs else ("norm" if norm_refs else "reason"),
                fact_refs=fact_refs,
                norm_refs=norm_refs,
            ))

        return AnswerBundle(
            answer=parsed.answer,
            decision=parsed.decision,
            claims=out_claims,
            aligned_concepts=aligned_concepts or [],
        )

    def plan_sql(self, question: str, schema_hint: str) -> str:
        """
        生成单条 SELECT SQL（用于 B3 Text2SQL）。
        修复点：
        1) 不再固定 temperature=0.0（部分模型不接受 0.0）
        2) 清理 ```sql ``` 围栏、清理末尾分号
        3) 仍然只返回 SQL 字符串
        """
        system = (
            "You are a careful Text-to-SQL generator.\n"
            "Return ONLY ONE SQL SELECT statement in JSON: {\"sql\": \"...\"}.\n"
            "Do NOT include comments, code fences, or trailing semicolons.\n"
            "Do NOT use INSERT/UPDATE/DELETE/DROP/ALTER/CREATE/PRAGMA.\n"
        )
        user = f"Schema:\n{schema_hint}\n\nQuestion:\n{question}\n"

        # 保持 JSON 输出（你原来用 json_schema 也行；这里用 json_object 更兼容）
        params = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "response_format": {"type": "json_object"},
        }

        params["temperature"] = self.temperature

        completion = self.client.chat.completions.create(**params)
        content = completion.choices[0].message.content or "{}"

        try:
            data = json.loads(content)
        except Exception:
            data = {}

        sql = (data.get("sql") or "").strip()

        # 清理可能的代码围栏
        sql = re.sub(r"^\s*```(?:sql)?\s*", "", sql, flags=re.I)
        sql = re.sub(r"\s*```\s*$", "", sql).strip()

        # ✅ 清理末尾分号（允许 LLM 偶尔带一个）
        sql = re.sub(r";\s*$", "", sql).strip()
        return sql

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

                NormBank structure:
                - NormBank contains two types of norms:
                  1) Real constraints (id_type like TPS_SWCT/constr/additional_binding): authoritative rules from the AUTOSAR specification. These are the PREFERRED citation targets.
                  2) Meta definitions (id_type = meta_description): class descriptions from the meta-model, providing context only.
                - When a claim involves a rule or requirement, prefer citing real constraints over meta definitions.
                - Meta definitions should be cited for explaining what a concept means, not for compliance assertions.

                Decision guidance (IMPORTANT — follow these rules strictly):
                - compliant: The FactBank evidence confirms the queried elements exist and are
                  properly configured, AND NormBank evidence does not indicate any violation.
                  Use this when the facts positively answer the question (ports exist, values
                  match expectations, structures are correctly defined).
                - non_compliant: The FactBank evidence reveals a specific violation against a
                  norm in NormBank (missing required element, value out of allowed range,
                  incorrect configuration, violated constraint).
                - unknown: Only use when FactBank genuinely lacks the information needed to
                  answer, OR when no relevant norms exist in NormBank to assess compliance.
                  Do NOT default to unknown when facts are present and support a clear answer.

                FactBank completeness notice (CRITICAL):
                - The FactBank was constructed by EXHAUSTIVE entity-level parsing of the ARXML file.
                - For each entity type (e.g., P-PORT-PROTOTYPE, R-PORT-PROTOTYPE, RUNNABLE-ENTITY),
                  ALL instances within the component scope are included.
                - If the FactBank shows N instances of a given XML tag, that IS the complete set.
                  There are NO hidden or omitted instances.
                - Therefore: if the question asks "which/how many X exist" and the FactBank shows
                  3 instances of X, the correct count is 3. Do NOT hedge about potentially missing
                  instances — the FactBank is complete.

                Answer detail guidance:
                - Include specific entity names (SHORT-NAME values), interface paths, numeric values
                  (periods, timeouts), and structural details in your answer text.
                - Do not just summarize at a high level; ground each statement in concrete FactBank evidence.
                """.strip()

        user_prompt = {
            "question": question,
            "FactBank": fact_bank,
            "FactBank_metadata": {
                "construction_mode": "entity_exhaustive",
                "total_facts": len(facts),
                "tag_counts": {},  # 下面填充
            },
            "NormBank": norm_bank,
            "fact_index_range": [0, len(facts) - 1],
            "norm_index_range": [0, len(norms) - 1],
            "fact_index_values": list(range(len(facts))),
            "norm_index_values": list(range(len(norms))),
            "AlignedConcepts(optional)": aligned_concepts or [],
            "OutputSchema": idx_schema.model_json_schema(),
        }

        # ✅ 补充 tag 统计信息，让 LLM 看到完整性证据
        from collections import Counter
        tag_counts = Counter(f.tag for f in facts)
        user_prompt["FactBank_metadata"]["tag_counts"] = dict(tag_counts)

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

            # ✅ 保存 Stage-2 LLM response
            if self.dump_prompts:
                try:
                    raw_content = completion.choices[0].message.content or ""
                    _dump_prompt(
                        stage="stage2_response",
                        system_prompt="",
                        user_payload={"raw_response": raw_content},
                        messages=[{"role": "assistant", "content": raw_content}],
                        enabled=True,
                        out_dir=self.dump_dir,
                        extra={
                            "model": self.model,
                            "facts": len(facts),
                            "norms": len(norms),
                            "claims": len(parsed.claims) if hasattr(parsed, "claims") else "?",
                            "decision": getattr(parsed, "decision", None),
                        },
                    )
                except Exception as e:
                    print(f"   [ResponseDump] stage2 save failed: {e}")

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

                if self.dump_prompts:
                    try:
                        _dump_prompt(
                            stage=f"stage2_response_fallback{attempt + 1}",
                            system_prompt="",
                            user_payload={"raw_response": text, "parsed": data},
                            messages=[{"role": "assistant", "content": text}],
                            enabled=True,
                            out_dir=self.dump_dir,
                            extra={"model": self.model, "attempt": attempt + 1},
                        )
                    except Exception:
                        pass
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
            {
                "norm_id": n.norm_id,
                "title": n.title,
                "constraint_type": n.raw.get("constraint_type") if n.raw else None,
                "id_type": n.raw.get("id_type") if n.raw else None,
                "severity": n.severity,
                "scope": n.scope,
                "condition": n.condition,
                "requirement": n.requirement,
                "expression": n.raw.get("expression") if n.raw else None,  # ✅ 新增
                "value": n.raw.get("value") if n.raw else None,  # ✅ 新增
                "applies_to_class": n.raw.get("applies_to_class") if n.raw else None,  # ✅ 新增
                "check_hint": n.check_hint,
            }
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