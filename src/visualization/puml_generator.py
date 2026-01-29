class PlantUMLGenerator:
    @staticmethod
    def generate(instance_model) -> str:
        """
        Instance Model (Pydantic) -> PlantUML Code
        """
        name = instance_model.short_name
        desc = instance_model.description

        # PlantUML 模板
        lines = [
            "@startuml",
            "skinparam componentStyle uml2",
            "skinparam component {\n  BackgroundColor<<Main>> LightYellow\n}",
            f"package \"{name}_Package\" {{",
            f"  component [{name}] <<Main>> as MainComp",
            "}"
        ]

        # 添加语义注释 (Insight Box)
        lines.append(f"note right of MainComp")
        lines.append(f"  **AI Semantic Analysis:**")
        # 简单的换行处理
        import textwrap
        wrapped_desc = textwrap.fill(desc, width=40)
        lines.append(f"  {wrapped_desc}")
        lines.append(f"end note")

        # 添加端口
        for port in instance_model.ports:
            p_name = port.short_name
            # 简单的 ID 清洗
            p_id = p_name.replace(" ", "_")

            if "Provided" in port.direction or "P-" in port.direction:
                # Provided 接口用圆圈/Lollipop
                lines.append(f"interface \"{p_name}\" as {p_id}_If")
                lines.append(f"MainComp -up- {p_id}_If")
            else:
                # Required 接口用半圆/Socket
                lines.append(f"interface \"{p_name}\" as {p_id}_If")
                lines.append(f"{p_id}_If )-- MainComp")

        lines.append("@enduml")
        return "\n".join(lines)