# AutoVis-KGSE: Neuro-Symbolic Reconstruction of Legacy Model Artifacts

**从序列化到洞察：面向复杂软件配置的元模型引导结构化提取框架**

## 📖 项目简介 (Introduction)

**AutoVis-KGSE** (Knowledge-Guided Structured Extraction) 是一个**神经-符号 (Neuro-Symbolic)** 逆向工程框架，旨在解决工业界遗留模型制品（如 AUTOSAR ARXML）难以理解与维护的痛点。

传统的解析器（Parser）受限于刚性语法，无法适应元模型演进；而端到端的大语言模型（LLM）生成往往伴随严重的结构幻觉。本项目通过引入**动态图式约束（Dynamic Schema Constraints）**，将存储在 Neo4j 中的**领域元模型（Meta-Model）** 实时转化为 LLM 的推理约束，实现了：

1. **100% 语法合规**：提取结果严格遵循 AUTOSAR XSD 定义。
2. **语义增强**：利用 LLM 推断变量命名背后的设计意图（如 `WhlSpd` -> `Wheel Speed`）。
3. **确定性可视化**：基于提取的结构化数据生成标准 PlantUML 架构图。

---

## 🏗️ 系统架构 (System Architecture)

数据流向遵循 **"Meta-Model -> Schema -> Instance -> Visualization"** 的路径：

1. **KG Query Engine**: 从 Neo4j 获取抽象元模型定义（Class, Attribute, Relation）。
2. **Schema Synthesizer**: 动态合成 Pydantic 模型（JSON Schema）。
3. **Neuro-Symbolic Decoder**: LLM (Gemini/GPT) 在 Schema 约束下解析 ARXML。
4. **Deterministic Renderer**: 将结构化实例映射为 PlantUML 代码。
---

## 📦 模块功能详解 (Module Details)

### 1. 知识图谱连接器 (`src/kg`)

负责与 Neo4j 交互，获取“上帝视角”的元模型约束。

* **核心文件**: `neo4j_connector.py`
* **输入**: 根节点类型名 (e.g., `"APPLICATION-SW-COMPONENT-TYPE"`)
* **处理**: 执行 Cypher 查询，递归查找属性、继承关系 (`SUBCLASS_OF`) 和引用类型 (`TYPE_OF`)。
* **输出**: `Dict` (包含属性列表、子节点结构、基数约束 `min/maxOccurs`)。

### 2. 动态图式构建器 (`src/extraction`)

核心算法模块，实现从静态图谱到动态 Python 类的转换。

* **核心文件**: `schema_builder.py`
* **输入**: 来自 KG 的元模型定义字典。
* **处理**: 使用 `pydantic.create_model` 动态生成类。
* 自动注入 `description` 字段，引导 LLM 进行语义推断。
* 将 KG 中的 `is_list` 映射为 `List[T]`。


* **输出**: `Type[BaseModel]` (即动态生成的 Pydantic 类)。

### 3. LLM 智能提取代理 (`src/extraction`)

基于 Structured Output 的神经符号解码器。

* **核心文件**: `llm_agent.py`
* **输入**:
* `arxml_content`: 原始遗留 ARXML 字符串。
* `schema_class`: 动态生成的 Pydantic 类（作为约束）。


* **处理**: 调用 OpenAI 兼容接口（支持 Gemini/DeepSeek 等），利用 `response_format` 强制模型填充 Schema。
* **输出**: `BaseModel Instance` (填充好的结构化数据对象)。

### 4. 可视化渲染器 (`src/visualization`)

实现确定性的模型到文本 (M2T) 转换。

* **核心文件**: `puml_generator.py`
* **输入**: `BaseModel Instance` (结构化数据)。
* **处理**: 遍历对象属性，按照 PlantUML 语法生成组件 (`component`)、接口 (`interface`) 和注释 (`note`)。
* **输出**: `.puml` 源代码字符串。

---

## 📂 项目结构 (Project Structure)

```text
AutoVis-KGSE/
├── config/
│   └── config.yaml          # 核心配置文件 (API Key, Neo4j Auth)
├── data/
│   ├── input_arxml/         # [Input] 放置待测试的 ARXML 文件
│   ├── output_json/         # [Output] 生成的中间结构化数据 (.json)
│   └── output_diagrams/     # [Output] 生成的架构图代码 (.puml)
├── src/
│   ├── kg/
│   │   └── neo4j_connector.py  # KG 交互模块
│   ├── extraction/
│   │   ├── schema_builder.py   # 动态 Schema 合成算法
│   │   └── llm_agent.py        # LLM 调用与结构化解析
│   ├── visualization/
│   │   └── puml_generator.py   # PlantUML 渲染逻辑
│   └── utils/
│       └── file_handler.py     # 文件读写工具
├── main.py                     # 程序入口
├── requirements.txt            # Python 依赖
└── README.md                   # 项目文档

```

---

## 🚀 快速开始 (Quick Start)

### 1. 环境准备

确保已安装 Python 3.9+ 和 Neo4j 数据库（需包含 AUTOSAR 元模型数据）。

```bash
# 安装依赖
pip install -r requirements.txt

```

### 2. 配置

修改 `config/config.yaml` 文件：

```yaml
llm:
  api_key: "your-api-key"      # 填入你的 API Key
  base_url: "your-proxy-url"   # 如果使用代理
  model: "gpt-5-mini"          # 或 gpt-4o

neo4j:
  uri: "neo4j://localhost:7687"
  password: "your-password"

```

### 3. 准备数据

将你的 ARXML 文件（例如 `complex_01_....arxml`）放入 `data/input_arxml/` 目录。

### 4. 运行

```bash
python main.py

```

### 5. 查看结果

* **JSON 数据**: 查看 `data/output_json/`，确认提取的结构化信息。
* **可视化图**: 查看 `data/output_diagrams/`，使用 PlantUML 插件或在线工具渲染生成的 `.puml` 文件。

---

## 📊 示例输出 (Example Output)

**输入 (ARXML 片段):**

```xml
<P-PORT-PROTOTYPE>
    <SHORT-NAME>P_Body_Comfort</SHORT-NAME>
    <PROVIDED-INTERFACE-TREF>...</PROVIDED-INTERFACE-TREF>
</P-PORT-PROTOTYPE>

```

**输出 (PlantUML):**

```plantuml
@startuml
component [BodyFunction_Manager] <<Main>> as MainComp
note right of MainComp
  **AI Semantic Analysis:**
  Manages body comfort functions based on provided ports.
end note
interface "P_Body_Comfort" as P_Body_Comfort_If
MainComp -up- P_Body_Comfort_If
@enduml

```
