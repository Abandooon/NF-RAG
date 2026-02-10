from __future__ import annotations
from dataclasses import dataclass
from typing import Any, Dict, List, Optional
import json

@dataclass
class Case:
    case_id: str
    question: str
    arxml_path: str
    root_type: str = "APPLICATION-SW-COMPONENT-TYPE"
    gold_alignment: Optional[List[str]] = None
    gold_decision: Optional[str] = None
    gold_answer: Optional[str] = None          # 保留（token F1 辅助）
    gold_keywords: Optional[List[str]] = None  # ✅ 新增：关键词覆盖率

    required_norm_ids: Optional[List[str]] = None
    required_fact_tags: Optional[List[str]] = None

    perturbation: Optional[Dict[str, Any]] = None
    subset: Optional[str] = None


def load_jsonl(path: str) -> List[Case]:
    out: List[Case] = []
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            obj = json.loads(line)
            out.append(Case(
                case_id=obj["case_id"],
                question=obj["question"],
                arxml_path=obj["arxml_path"],
                root_type=obj.get("root_type", "APPLICATION-SW-COMPONENT-TYPE"),
                gold_alignment=obj.get("gold_alignment"),
                gold_decision=obj.get("gold_decision"),
                gold_answer=obj.get("gold_answer"),
                gold_keywords=obj.get("gold_keywords"),          # ✅ 新增
                required_norm_ids=obj.get("required_norm_ids"),
                required_fact_tags=obj.get("required_fact_tags"),
                perturbation=obj.get("perturbation"),
                subset=obj.get("subset"),
            ))
    return out