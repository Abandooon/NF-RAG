from __future__ import annotations
from typing import Any
from pydantic import BaseModel


class PlantUMLGenerator:
    """Minimal PlantUML generator for extracted Pydantic instances.

    This is NOT required for the audit pipeline, but kept for backward compatibility
    with the original extraction demo.
    """

    def generate_puml(self, instance: BaseModel) -> str:
        # extremely simple: one class with fields
        cls = instance.__class__.__name__
        lines = ["@startuml", f"class {cls} {{"]

        data = instance.model_dump() if hasattr(instance, "model_dump") else instance.dict()
        for k, v in data.items():
            if isinstance(v, (dict, list)):
                lines.append(f"  {k} : {type(v).__name__}")
            else:
                lines.append(f"  {k} : {type(v).__name__}")
        lines.append("}")
        lines.append("@enduml")
        return "\n".join(lines)
