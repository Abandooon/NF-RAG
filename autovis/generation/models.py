from __future__ import annotations
from pydantic import BaseModel, Field
from typing import List, Literal, Optional

Decision = Literal["compliant", "non_compliant", "unknown"]

# --- NEW: Planner enums (tight control) ---
QueryProfile = Literal["explain", "compliance_check", "format_naming", "open_search"]

ConstraintType = Literal[
    "definition",
    "cardinality",
    "value_restriction",
    "format",
    "existence",
    "behavioral",
    "relationship",
    "ordering",
    "naming_convention",
    "xml_instantiation_example",
    "other",
]

ConstraintIdType = Literal[
    "TPS_SWCT",
    "constr",
    "additional_binding",
    "additional_not_binding",
    "other",
]


class QueryPlan(BaseModel):
    """
    Stage-1 output: a SAFE query plan.
    This is NOT cypher/sql; it is a constrained plan that our code executes deterministically.
    """
    profile: QueryProfile = Field(..., description="Retrieval intent profile.")
    id_type_preference: List[ConstraintIdType] = Field(
        default_factory=lambda: ["constr", "TPS_SWCT"],
        description="Preference order for constraint id_type."
    )
    constraint_type_priority: List[ConstraintType] = Field(
        default_factory=lambda: ["existence", "cardinality", "value_restriction", "relationship", "ordering",
                                 "definition", "behavioral", "other"],
        description="Priority order for constraint_type."
    )
    topk_norms: int = Field(8, ge=1, le=30, description="How many norms to keep after ranking.")
    expand_references: bool = Field(True, description="Whether to expand TPS->references (e.g., constr_*) closure.")
    max_reference_expansions: int = Field(8, ge=0, le=50, description="Budget for reference expansion.")
    focus_tags: List[str] = Field(
        default_factory=list,
        description="Subset of observed ARXML tags to focus on (must be from provided available_tags)."
    )
    top_k_facts_per_tag: int = Field(4, ge=1, le=20, description="How many facts to keep per focus tag.")
    terms: List[str] = Field(default_factory=list, description="Short keywords (no query language).")


# ✅ 修复：定义具体的 CheckResult 结构，避免 Dict[str, Any]
class CheckResult(BaseModel):
    """Optional structured check result for compliance verification."""
    check_type: Optional[str] = Field(None,
                                      description="Type of check performed (e.g., 'cardinality', 'naming', 'value')")
    expected: Optional[str] = Field(None, description="Expected value or condition")
    actual: Optional[str] = Field(None, description="Actual observed value")
    status: Optional[Literal["pass", "fail", "unknown"]] = Field(None, description="Check status")
    details: Optional[str] = Field(None, description="Additional details as JSON string if needed")

    class Config:
        extra = "forbid"  # ✅ 禁止额外字段


class Claim(BaseModel):
    claim_id: str = Field(..., description="Unique id within the answer, e.g., C1, C2.")
    text: str = Field(..., description="The claim text in natural language.")
    kind: Literal["fact", "norm", "reason", "conclusion"] = Field(..., description="Type of claim.")

    # ✅ 索引引用（IDX版本）
    fact_ref_idx: List[int] = Field(default_factory=list, description="0-based indices into FactBank list.")
    norm_ref_idx: List[int] = Field(default_factory=list, description="0-based indices into NormBank list.")

    # ✅ ID 引用（由程序从 idx 映射填充）
    fact_refs: List[str] = Field(default_factory=list, description="List of FactRef ids (filled by postprocess).")
    norm_refs: List[str] = Field(default_factory=list, description="List of NormRef ids (filled by postprocess).")

    # ✅ 修复：改为具体的结构化对象
    check: Optional[CheckResult] = Field(default=None, description="Optional structured check result.")

    class Config:
        extra = "forbid"  # ✅ 禁止额外字段


# ✅ 修复：定义具体的 AlignedConcept 结构
class AlignedConcept(BaseModel):
    """Meta-model concept aligned from the question."""
    kind: Literal["Class", "Attribute"] = Field(..., description="Type of concept")
    xml_tag: Optional[str] = Field(None, description="XML tag name")
    name: Optional[str] = Field(None, description="Concept name")
    score: Optional[float] = Field(None, description="Alignment confidence score")
    evidence: Optional[str] = Field(None, description="Why this concept was selected")

    class Config:
        extra = "forbid"  # ✅ 禁止额外字段


class AnswerBundle(BaseModel):
    decision: Decision = Field(..., description="Compliance decision.")
    answer: str = Field(..., description="Human-readable final answer (short).")
    claims: List[Claim] = Field(..., description="Claim-by-claim explanation with citations.")
    aligned_concepts: Optional[List[AlignedConcept]] = Field(default=None,
                                                             description="Optional debug: linked meta-model concepts.")

    class Config:
        extra = "forbid"  # ✅ 禁止额外字段