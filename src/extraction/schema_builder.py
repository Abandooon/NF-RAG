from pydantic import BaseModel, Field, create_model
from typing import List, Optional, Any


class SchemaSynthesizer:

    def synthesize_schema(self, root_xml_tag: str, kg_connector):
        """
        递归或分层构建 Schema。
        这里演示构建：SWC -> Ports -> InterfaceRef 的层级。
        """

        # 1. 获取 Root Class 定义 (如 APPLICATION-SW-COMPONENT-TYPE)
        root_def = kg_connector.get_class_definition(root_xml_tag)

        # 2. 动态构建子模型 (PortPrototype)
        # 实际项目中，这里应该根据 root_def['relations'] 自动递归。
        # 为了演示 AutoVis 效果，我们显式定义 Port 和 Connector 的 Schema 逻辑。

        # 定义 Port 模型
        class PortModel(BaseModel):
            short_name: str = Field(..., description="The SHORT-NAME of the Port")
            direction: str = Field(..., description="P-PORT (Provided) or R-PORT (Required), infer from tag")
            interface_ref: Optional[str] = Field(None, description="The path to the interface, e.g. /Interfaces/...")

        # 定义 Component 模型 (主模型)
        fields = {
            "short_name": (str, Field(..., description="The SHORT-NAME of the Component")),
            "description": (str, Field(...,
                                       description="INFER the functional responsibility of this component based on its name and ports. (e.g. 'Controls body comfort functions')")),
            "ports": (List[PortModel],
                      Field(default=[], description="List of provided and required ports extracted from ARXML"))
        }

        # 3. 如果 KG 中有更多关系，可以在此动态添加 fields
        # 例如，如果 KG 返回了 "connectors" 关系，我们也可以加进去

        DynamicModel = create_model(
            f'AutoSAR_{root_xml_tag.replace("-", "_")}',
            **fields
        )

        return DynamicModel