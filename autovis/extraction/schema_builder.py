# schema_builder.py

import os
from pydantic import BaseModel, Field, create_model
from typing import List, Optional, Type, Any, Dict, Set, Tuple
from enum import Enum


class SchemaSynthesizer:
    def __init__(self):
        self.model_cache: Dict[str, Type[BaseModel]] = {}
        self.type_mapping = {
            "String": str, "Integer": int, "Boolean": bool,
            "Float": float, "UnlimitedInteger": int, "Identifier": str
        }

        # ✅ 最小调试开关：默认关闭
        self.debug_schema = os.getenv("AUTOVIS_DEBUG_SCHEMA", "").lower() in ("1", "true", "yes")

    # ✅ 最小调试打印（仅在 AUTOVIS_DEBUG_SCHEMA=1 时输出）
    def _dbg(self, msg: str):
        if self.debug_schema:
            print(msg)

    def _type_name(self, t: Any) -> str:
        try:
            return getattr(t, "__name__", str(t))
        except Exception:
            return str(t)

    # ✅ 增加 observed_pairs / present_tags（与 main.py 对齐）
    def synthesize_schema(
        self,
        root_xml_tag: str,
        kg_connector,
        observed_pairs: Dict[str, Set[Tuple[str, Optional[str]]]] = None,
        present_tags: Set[str] = None
    ) -> Type[BaseModel]:
        return self._build_recursive(
            root_xml_tag,
            kg_connector,
            depth=0,
            observed_pairs=observed_pairs,
            present_tags=present_tags
        )

    # ✅ 递归函数支持裁剪参数
    def _build_recursive(
        self,
        xml_tag: str,
        kg_connector,
        depth: int,
        observed_pairs: Dict[str, Set[Tuple[str, Optional[str]]]] = None,
        present_tags: Set[str] = None
    ) -> Type[BaseModel]:

        # 缓存 & 深度限制
        if xml_tag in self.model_cache:
            self._dbg(f"[SchemaDebug] Cache hit: class={xml_tag}")
            return self.model_cache[xml_tag]
        if depth > 5:
            self._dbg(f"[SchemaDebug] Depth limit reached: class={xml_tag} depth={depth}")
            return self._create_dummy_model(xml_tag)

        # KG 定义
        class_def = kg_connector.get_class_definition(xml_tag)
        if not class_def:
            self._dbg(f"[SchemaDebug] KG miss: class={xml_tag} -> Dummy")
            return self._create_dummy_model(xml_tag)

        attrs = class_def.get("attributes") or []

        # ✅ 类级别 debug（过滤前）
        self._dbg(f"[SchemaDebug] Build class={xml_tag} depth={depth} attrs_before={len(attrs)}")

        # ✅ 核心：ARXML 驱动过滤（不硬编码白名单）
        # observed_pairs[parent_tag] 里包含 (child_tag, None) 或 (child_tag, wrapper_tag)
        if observed_pairs is not None:
            allowed = observed_pairs.get(xml_tag, set())
            if allowed:
                filtered = []
                for a in attrs:
                    child = a.get("xml_tag")
                    wrap = a.get("xml_wrapper_tag")
                    if (child, None) in allowed or (child, wrap) in allowed:
                        filtered.append(a)
                attrs = filtered

        # ✅ 类级别 debug（过滤后）
        self._dbg(f"[SchemaDebug] Build class={xml_tag} depth={depth} attrs_after={len(attrs)}")

        fields = {}

        for attr in attrs:
            # ✅ 属性级别 debug（构建前）
            self._dbg(
                "  [Attr] "
                f"class={xml_tag} "
                f"xml_tag={attr.get('xml_tag')} "
                f"name={attr.get('name')} "
                f"wrapper={attr.get('xml_wrapper_tag')} "
                f"target={attr.get('target_type_label')}:{attr.get('target_name') or attr.get('target_xml_tag')} "
                f"min={attr.get('min_occurs')} max={attr.get('max_occurs')}"
            )

            # 字段名：优先 name，没有就用 xml_tag（避免 KG 缺 name 导致崩）
            raw_name = attr.get("name") or attr.get("xml_tag") or "unknown"
            field_name = self._sanitize_name(raw_name)

            # A: 引用类型终止
            if self._is_reference(attr):
                field_type = self._create_reference_model(attr.get('target_name') or raw_name)

            # B: 枚举类型
            elif attr.get('target_is_enum') and attr.get('enum_values'):
                enum_name = f"{(attr.get('target_name') or raw_name)}Enum"
                try:
                    safe_enums = {f"E_{v}": v for v in attr['enum_values'] if v}
                    EnumClass = Enum(enum_name, safe_enums)
                    field_type = EnumClass
                except Exception:
                    field_type = str

            # C: 复杂嵌套对象 (Class) —— 用“元素 tag”递归（与 observed_pairs 的 key 一致）
            elif attr.get('target_type_label') == 'Class':
                target_tag = attr.get('xml_tag') or attr.get('target_xml_tag') or attr.get('target_name')
                self._dbg(f"    [Recurse] {xml_tag} -> {target_tag}")
                field_type = self._build_recursive(
                    target_tag,
                    kg_connector,
                    depth + 1,
                    observed_pairs=observed_pairs,
                    present_tags=present_tags
                )

            # D: 基础类型
            else:
                field_type = self.type_mapping.get(attr.get('target_name'), str)

            # list 判断（保留原逻辑）
            is_list = False
            try:
                mo = attr.get('max_occurs')
                if mo == 'unbounded' or (isinstance(mo, int) and mo > 1):
                    is_list = True
            except Exception:
                pass

            # ✅ 属性级别 debug（构建后）
            self._dbg(
                f"    [Field] -> field={field_name} "
                f"type={self._type_name(field_type)} "
                f"list={is_list} ref={self._is_reference(attr)}"
            )

            desc = attr.get('description') or f"Extracted from {attr.get('xml_tag')}"
            if attr.get('xml_wrapper_tag'):
                desc += f" (Wrapped in <{attr['xml_wrapper_tag']}>)"

            if is_list:
                fields[field_name] = (List[field_type], Field(default=[], description=desc))
            else:
                if attr.get('min_occurs') == 0:
                    fields[field_name] = (Optional[field_type], Field(None, description=desc))
                else:
                    fields[field_name] = (field_type, Field(..., description=desc))

        if "description" not in fields:
            fields["description"] = (str, Field(..., description="Infer functional meaning from name."))

        model_name = f"AutoSAR_{self._sanitize_name(xml_tag)}"
        model = create_model(model_name, **fields)
        self.model_cache[xml_tag] = model

        self._dbg(f"[SchemaDebug] Done class={xml_tag} -> model={model_name} fields={len(fields)}")
        return model

    # ✅ 最小修复：只按 tag 后缀判断引用，不用 `"REF" in type_name`（误伤风险很高）
    def _is_reference(self, attr) -> bool:
        tag = (attr.get('xml_tag') or "").upper()
        return tag.endswith("TREF") or tag.endswith("IREF")

    def _create_reference_model(self, name) -> Type[BaseModel]:
        ref_name = f"Ref_{name}"
        if ref_name in self.model_cache:
            return self.model_cache[ref_name]
        fields = {
            "dest": (str, Field(..., alias="@DEST")),
            "path": (str, Field(..., alias="#text"))
        }
        model = create_model(ref_name, **fields)
        self.model_cache[ref_name] = model
        return model

    def _create_dummy_model(self, name) -> Type[BaseModel]:
        return create_model(f"Dummy_{name}", raw_content=(str, Field(...)))

    def _sanitize_name(self, name: str) -> str:
        if not name:
            return "unknown"
        return name.replace("-", "_").replace(" ", "")
