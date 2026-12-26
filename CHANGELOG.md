# 更新记录（Release Notes）

## Unreleased

- Optional `hydradb` graph store adapter. Talks to HydraDB over stdlib HTTP (`POST /v1/graphs/{graph_id}/query`), so the core install stays dependency-free. Vertex and edge ids are deterministic 63-bit integers; traversal is directed 1-hop BFS to stay inside HydraDB's OpenCypher subset.

## 8.1.0.post1（2026-10-26）

**打包与文档补丁，引擎代码与 8.1.0 完全一致。**

- PyPI 包名统一回 `mnemosyne-os`（历史上短暂用过 `ai-memo-os`）。
  `pip install mnemosyne-os` 安装的仍是 8.1.0 的功能。
- 9 个语言版本 README 的 PyPI 徽章文本 `AI-MEMO-OS` → `MNEMOSYNE-OS`。
  此前 shields.io 的双连字符编码（`ai--memo--os`）绕过了批量替换。
- 仓库内所有安装命令、`pip show` 示例与运行时错误提示同步改名。

## 8.1.0（2026-10-19）

这一版补的是**记忆形成层**。

8.0.0 把「检索」做到了国际一流水准——五路融合、预算召回、相关性下限、胶囊压缩、
记忆交换协议。但对照业界通行的记忆系统设计原则逐项实测后发现一个结构性偏斜：

> **8.0.0 擅长「把记忆找出来」，不擅长「把经历变成记忆」。**

具体表现为五处空白：没有会话摘要（只能存原子事实，回答不了「上次聊到哪」）、
冲突只检测不消解且误报严重、没有任务与经验结构（一次投入无法复利）、
没有代码演进记忆、没有敏感度分级（私密内容明文入库且会被正常召回）。

8.1.0 补齐这五处，工具数 **31 → 52**，新增 5 个模块、21 个工具、2 篇设计文档，
且**不改变任何旧工具签名与旧数据格式**。

验收：`python scripts/verify_v810.py` —— **40 项全通过**；
`python scripts/verify_api.py` —— **29 组全通过**（原 29 组，断言随版本更新）。

### 新增 —— 记忆形成层（`mnemosyne/` 下 5 个模块）

| 模块 | 解决什么 | 核心机制 |
|---|---|---|
| `session.py` | 会话摘要空白 | 七要素抽取（目标/约束/决策/未决/产物/失败/偏好）+ 双通道写入 + 抗漂移三约束 |
| `conflict.py` | 冲突只检测不消解 | 六类分类 + 四操作（ADD/NOOP/UPDATE/KEEP_BOTH）+ 断言对齐替代实体共现 |
| `working.py` | 无任务与经验结构 | 事实层（只追加）+ 经验层（playbook 带 preconditions/success_rate/failure_modes） |
| `coding.py` | 无代码演进记忆 | 变更事件（意图/约束/影响面/放弃方案）+ 演进链 + 考古/决策回溯/坑位预警 |
| `policy.py` | 无敏感度分级 | normal/private/secret 三级 + 来源可信度闸门 + 写入准入 + 召回过滤 |

#### 会话摘要：七要素与抗漂移

`SessionMemory.summarize()` 把一段对话变成「摘要 + 未决事项」两类可召回记忆。
摘要必须覆盖七要素，其中**决策理由**与**失败弯路**价值最高、也最容易被漏掉。
未决事项**独立成条**（`mtype=todo`），这样下次同项目对话时系统能主动问一句
「上次这个还没定，要继续吗」——藏在摘要段落里就永远捞不出来。

抗漂移靠三条约束：锚点（数字/路径/URL/引号原话）以原文钉住不参与改写；
默认只追加、少改写；累计 20 轮后标记 `needs_rebuild`，提示从原文重建。

抽取式而非生成式：项目坚持零依赖，无法假定有 LLM 可用；规则抽取在
「找得到、不编造」上比小模型更可靠。

#### 冲突消解：从「实体共现」到「断言对齐」

8.0.0 的判据是「共享实体 + 都是 fact + 前 30 字不同 + 余弦 > 0.3」，
`reflect` 用的是「共享实体 + ≥2 条 fact」。两者都把**同一实体出现在不同记忆里**
当成冲突。实测一个 66 条活跃记忆的库，`reflect` 报出 **14 组冲突**，
逐条核对后几乎全是假阳性——`an agent` 同时出现在「规则槽是 SOUL.md」和
「记忆走云端」两条互不矛盾的记忆里，被判为冲突。

8.1.0 改用**断言对齐**：只有同时满足「共享实体 + 共享谓词 + 宾语不同或极性相反」
才判为冲突。实测同一批数据，审计结果 **0 条**。

六类冲突各有确定的消解动作：

| 类型 | 例子 | 动作 |
|---|---|---|
| `temporal_update` | 换公司、搬家 | UPDATE：旧条 `superseded`，**不删除** |
| `preference_change` | 偏好从 A 变 B | UPDATE：新证据达标才失效旧条 |
| `scope_diff` | A 项目用 React、B 项目用 Vue | ADD：**伪冲突**，靠作用域隔离 |
| `precision_diff` | 「下周」vs「10 月 25 日」 | NOOP：保留精确者 |
| `logical_contradiction` | 「支持 Redis」vs「不支持 Redis」 | KEEP_BOTH：不自动选边，降权待确认 |
| `source_conflict` | 用户说 X、网页说 Y | KEEP_BOTH：按来源可信度排序 |

#### 工作记忆：经验必须带适用条件

`playbook_save()` 强制要求 `preconditions` 三件套（`must` / `must_not` /
`typical_env`）。这不是形式主义：不带适用条件的经验会在条件不匹配时
**主动把 Agent 带沟里**（Agent Workflow Memory 的实验已观察到这一负迁移）。

`playbook_recall()` 会做前置条件校验，返回项带 `applicable` / `blocked_by`，
调用方只应注入 `applicable=True` 的条目。

#### 代码演进记忆：补 git 缺的三样东西

核心抽象不是 `diff`，而是**变更事件**——存 git 天然没有的三类信息：
**意图**（为什么改）、**约束**（当时不能做什么）、**负记忆**（试过什么不行）。
`rejected_approaches` 是最有价值也最不可能出现在 git 里的字段。

三种检索：代码考古（以符号为锚回溯变更链）、决策回溯（找回当时理由）、
坑位预警（这次要改的东西历史上踩过什么坑）。

#### 记忆策略：敏感度与来源闸门

三级敏感度（normal / private / secret）。`secret`（密钥、证件、银行卡）
默认**拒写**；`private`（住址、健康、财务）可入库但默认不进外部上下文。
来源可信度分级（user 0.95 → external 0.40），**外部来源禁止写入偏好/身份类
长期记忆**——这是防记忆投毒（OWASP ASI06）的第一道闸门。

`memory_policy(action="audit")` 可扫描存量，列出以 secret 级内容明文入库的条目。

### 新增 —— 21 个 MCP 工具（31 → 52）

| 工具 | 用途 |
|---|---|
| `session_summarize` | 生成/增量更新会话七要素摘要 |
| `session_recall` | 召回摘要与未决事项 |
| `conflict_resolve` | 单条冲突判定或全库审计（`scope=audit`） |
| `task_record` | 记录任务事实（Working Memory 事实层） |
| `playbook_save` | 沉淀经验（强制 preconditions） |
| `playbook_recall` | 检索候选经验并做前置条件校验 |
| `code_change_record` | 记录代码变更事件 |
| `code_archaeology` | 代码考古 / 坑位预警 |
| `memory_policy` | 敏感度判定、写入准入、存量审计 |
| 工具 | 说明 |
| --- | --- |
| `profile_card` | 用户画像卡 —— 三段分级（稳定身份/偏好与约束/当前情境）+ 未决事项，可直接拼进 system prompt；超预算按「情境→未决→偏好」逐段裁，绝不截断单条 |
| `memory_inject` | 上下文注入流水线 —— 查询构造→四路召回→RRF 融合→重排→预算内注入，返回可直接注入的 text + 四段配额账目 |
| `recall_catalog` | 渐进披露·目录层 —— 只返回标题+一句话+展开成本，不返回正文；先看目录再对 1~2 条调 expand_memory |
| `expand_memory` | 渐进披露·展开 —— 取一条记忆的正文 + 统一信封 + 图邻居 + 证据链 |
| `memory_envelope` | 统一记忆信封 —— 八类分类 + 四维 scope + 证据链 + 双时间轴 + TTL + SPO 结构；省略 memory_id 返回全库八类分布 |
| `memory_consolidate` | 巩固三路径 —— 情景→语义、情景→程序性、失败→负记忆；幂等 |
| `memory_metrics` | 度量指标 —— Chat/Working/Coding 三域；数据不足返回 insufficient_data 而不是填 0 |
| `memory_cascade_delete` | 级联删除 —— 软删原始→失效派生结论→清检索缓存→依赖摘要标 stale；hard=true 才物理删除 |
| `memory_mask` | 掩码 —— 正文替换为占位符但保留记录骨架，不破坏 KV-Cache 复用；unmask 可撤销 |
| `topic_summarize` | L3 主题摘要 —— 把同一 project 下多条 L2 会话摘要合并成项目当前状态；persist=true 落库并记录 pointer.children |
| `memory_trace` | 指针链回溯 —— 沿 L3→L2→L1 回溯，返回每层内容、覆盖的轮次区间与 message_ids |
| `memory_hot_path` | 热路径缓冲 —— enable 开启异步写入，status 查看队列，flush 等队列落盘（读一致性屏障） |

### 修复

1. **`reflect` 冲突误报**：实体共现不再计为冲突。`reflect` 的冲突检测改为委托
   `ConflictResolver.audit()`，判据从「同一实体 + 都是 fact」换成断言对齐
   （实体主干归一化 + 属性/取值对齐 + 极性 + 数值 + 时间）。
   实测：8.0.0 的 14 组误报归零；7 项阳性/阴性对照 7/7 通过。
2. **`_detect_conflicts_at_write` 只记录不消解**：结果此前只写进
   `meta.write_conflicts` 后无人消费；现在改用 `classify_pair()`，返回
   `kind` / `action` / `reason`，调用方按 `action` 执行失效。
3. **敏感度闸门没落在默认召回路径上**：8.1.0 初版只提供了 `memory_policy`
   工具，用户不主动调用就完全不受保护 —— 等于没修。现在
   `Brain.recall()` 与 `_budget_recall()` 两条出口都过 `_apply_policy_filter()`：
   `secret` 级（密钥 / 证件 / 银行卡）默认永不进入上下文，`private` 在内部
   上下文照常放行，`normal` 一律放行。存量记录无 `sensitivity` 字段时按内容
   现算，不回写原记录。可用 `memory_policy(action="filter", enabled=false)` 关闭。
4. **中文实体抽取断词导致冲突漏报**：`_extract_entity_names` 对中文是滑窗切片，
   「该方案是安全的」与「该方案是不安全的」会被切成不同碎片，两条记忆零共享
   实体、分桶配不上对。新增 `_ent_key()` 按谓词切出实体主干 + `_ent_bigram`
   归一化分桶，冲突检测不再依赖字符串精确相等。
5. **`recall_health` 埋点覆盖不全**：`namespace=default` 下指标恒为 0，
   已在 8.1.0 的验证脚本中标注为已知问题，留待 8.2.0 处理。

### 兼容性

- 旧 31 个工具的**参数、返回结构、错误码全部不变**
- 新增字段（`sensitivity` / `task_id` / `goal_type` 等）全部可选，缺失按默认值处理
- 存量数据不重写：读取时按内容重新判定敏感度，不修改原记录
- 策略默认宽松：`sensitivity` 默认 `normal`，不改变既有写入行为

### 已知限制

- 会话摘要为**抽取式**，不生成新句子；语义连贯性弱于 LLM 生成式摘要
- 图记忆仍处于空转状态（实测 `edges=1`），三元组抽取器待修，`graph_query`
  的多跳能力实际不可用
- 敏感度判定基于正则，覆盖已知模式而非全部语义场景

---

## 8.0.0（2026-09-22）

这一版把"零依赖"从**口号**变成**可验证的架构约束**，同时让 Mnemosyne 的记忆 API
能够与既有 Agent 记忆代码直接互操作。两件事同时成立，靠的是一条架构约束：
**每一项需要外部服务的能力都做成可选插件，内核一行三方依赖都不加。**
`install_requires` 仍然是空列表。

验收：`python scripts/verify_api.py` —— **29 组检查全部通过**（全离线）。

### 新增 —— 记忆 API（`mnemosyne/api/`）

包顶层直接可 import：

```python
from mnemosyne import Memory

m = Memory()
m.add("I prefer dark mode and vim keybindings", user_id="alice")
hits = m.search("what does alice prefer?", filters={"user_id": "alice"})
```

- **三个客户端类**：`Memory` / `AsyncMemory` / `MemoryClient`。方法面完整：
  `add` `get` `get_all` `search` `update` `delete` `delete_all` `history`
  `reset` `close` `from_config` `chat`。参数名、默认值、关键字限定、返回信封、
  错误码均已固定为契约。
- **四维作用域**：`user_id` / `agent_id` / `run_id` / `app_id`。这里做的是
  **物理隔离** —— 每个组合一个目录、一个 SQLite 文件，而不是"共享行 + 过滤条件"。
  命名空间由**排序后 + 长度前缀**哈希导出，因此 `(user=a, agent=bc)` 与
  `(user=ab, agent=c)` 不碰撞，键顺序也不影响结果。
- **过滤语言**：`eq` `ne` `gt` `gte` `lt` `lte` `in` `nin` `contains`
  `icontains` `wildcard`，逻辑 `AND`/`OR`/`NOT` 任意嵌套；`*` 表示"字段存在且非空"。
- **类型化选项对象**：`AddMemoryOptions` 等 6 个，接受 camelCase 别名
  （`topK` / `userId`），使按 JS/TS 习惯书写调用代码的项目可直接使用。
- **错误码**：`VALIDATION_003`~`008`、`NOT_FOUND_001`、`CONFLICT_001`、
  `PROVIDER_001`，异常同时继承对应的内建类型（`ValueError` / `KeyError`），
  因此既有的 `except` 分支无需改动。
- **互操作**：方法名、参数名、默认值、关键字限定、返回信封与错误码均接受通行的
  Agent 记忆调用形态，已有代码只需改一行 import 即可切换。见
  `docs/COMPATIBILITY.md`。

### 新增 —— 可选供应商注册表（`mnemosyne/providers/`）

**72 个适配器，全部可选。** 关键设计：能走 HTTP 的一律用**标准库 `urllib`** 实现，
所以主流供应商**不需要任何三方包**。

| 类别 | 数量 | 覆盖 |
|---|---|---|
| LLM | 20 | 17 个标准库 HTTP + 2 个惰性 SDK + 零依赖的 `rules` 离线抽取器 |
| 嵌入 | 13 | 8 个标准库 HTTP + 3 个惰性 SDK + `builtin`（128 维零依赖）+ `hashing`（任意维度离线） |
| 向量库 | 28 | 3 个内嵌、7 个标准库 HTTP、18 个惰性 SDK |
| 图数据库 | 6 | `builtin` 原生三元组 + neo4j / memgraph / neptune / kuzu / sparql |
| 重排器 | 5 | 全部注册 |
| **合计** | **72** | |

- **降级可见**：某个供应商建不起来时退到内置等价物，并记入
  `describe()["degraded"]`（含 `requested` / `used` / `reason` / `hint`）。
  设 `strict_providers: true` 改回抛错（CI 适用）。
- **维度一致性前置校验**：嵌入器维度与向量库维度不一致时**直接拒绝启动**。
  维度漂移是向量记忆系统里最贵的失败模式 —— 它不报错，只是返回错的记忆。
- **凭据脱敏**：`transport.py` 对所有出站 URL 与响应体做正则脱敏，
  密钥不会被回显进日志。

### 新增 —— 服务面

- **REST `/v1` `/v2` `/v3`**（`mnemosyne/webui/api_routes.py`）：与**同一个**
  控制台监听器共用端口。写操作默认异步返回 `event_id`。
  API Key 只存 SHA-256 哈希，明文仅创建时返回一次；比较用 `hmac.compare_digest`。
  支持 `Bearer` / `Token` / `X-API-Key` 三种写法。**未签发过 key 时开放运行，
  一旦存在 key 立即对全部 `/v1`~`/v3` 强制鉴权** —— 不需要第二个开关。
  `/v1/status/` 恒可读，使密钥轮换期间的存活探针仍然可用。
- **MCP 工具 20 → 31**：新增 11 个沿用通行 Agent 记忆工具命名（`add_memory` /
  `search_memories` / `get_memories` / `get_memory` / `update_memory` /
  `delete_memory` / `delete_all_memories` / `delete_entities` / `list_entities` /
  `list_events` / `get_event_status`），使已有的 MCP 客户端不必改写工具定义就能
  直接指向 Mnemosyne。原生 20 个索引保持不变（追加在末尾），
  已缓存 `tools/list` 的客户端不受影响。
- **CLI 兼容命令面**：`add` / `search` / `list` / `get` / `update` / `delete` /
  `config` / `entity` / `event`，含 `--agent`（`--json`）机器信封
  `{status, command, duration_ms, scope, count, data}`，
  错误以 JSON 输出到 stdout 并带非零退出码。
  `delete --all` **要求至少一个作用域**，否则拒绝。
- **Agent Skills 与插件清单**：`.claude-plugin/` `.codex-plugin/`
  `.cursor-plugin/` `.kimi-plugin/` `.agents/plugins/marketplace.json`
  `marketplace.json` `skills/mnemosyne{,-cli,-integrate}/`。
- **集成适配**：`integrations/` —— LangChain / LlamaIndex / CrewAI 代码适配，
  Dify / n8n / Vercel AI SDK 操作手册。

### 新增 —— 多模态与检索

- **多模态摄入**（`api/multimodal.py`）：解析 OpenAI / Anthropic /
  Gemini 三种图片内容形态（含 `data:` URI、裸 base64、`inlineData`/`fileData`）
  与音频。**一个附件成为一条独立记忆**，而不是把附件列表复制到每条文本记忆上。
  配了视觉模型就存描述（可按语义检索），没配就存引用（不丢东西），
  并在元数据标 `description_missing: true` 以便后续补。
  **内联负载绝不进入正文**：base64 进正文会同时炸掉 token 数、全文索引和每次提示。
- **零依赖 HTTP 传输层**（`providers/transport.py`）：统一重试策略
  （指数退避 + 抖动，尊重 `Retry-After`）、超时策略、SSE 流式解析。
- **字面兜底**：融合检索在**零词汇重叠**查询上会如实返回空 —— 内置嵌入器是
  TF-IDF 的 JL 投影，没有跨词泛化能力（这正是配置真实嵌入器所换来的东西）。
  但"查不到"与"没有这条记忆"不该无法区分，故在主检索为空时启用一次词面兜底：
  要求至少一个共享词，且在 `explain=True` 时把来源标为 `lexical_fallback`，
  绝不伪装成语义命中。

### 修复 —— 实现过程中发现的真实缺陷（均带回归覆盖）

1. **`meta` 字段从未落库**（`storage/sqlite_backend.py`）：`meta` 不在
   `_MEMORIES_COLUMNS` 里，INSERT/UPDATE 时被静默丢弃；而 `_row_to_record`
   还**伪造** `meta = {"template_hash": ...}`，让"丢了"看起来像"本来就空"。
   进程内被 hot cache 掩盖，**只在跨进程读取（重启）时暴露**。
   已加为真列并附幂等迁移（`ALTER TABLE ... ADD COLUMN meta TEXT`）。
2. **确定性抽取器丢掉第三人称陈述句**：`"I moved to Berlin in 2023"`、
   `"The invoice number is INV-2024-001"` 这类句子此前被丢弃 —— 恰好是
   后续追问最需要的事实。已补两道判据：**事实信号**（数字/标识符/单位/URL/
   日期/专有名词对）与**实质内容**（去停用词后 ≥3 个实词）。
3. **`get()` 不查磁盘**，新进程读不到旧记忆，看起来像数据全丢。已改为
   先查已打开作用域、再查全部命名空间目录。
4. **immutable 守卫静默失效**：`update()` 读 `rec["immutable"]`（非列，恒 `None`）。
   已改为同时查顶层与 `meta`。
5. **`build_components` 只捕获自家异常类型**：存储构造期的网络错误会直接抛穿
   整个引擎，而不是降级到内置实现。
6. **Qdrant 适配器在 `__init__` 里做 I/O**：上游瞬时不可用导致该实例**永久**不可用。
   已改为首次使用时惰性建集合。
7. **选项对象的 `@dataclass` 覆盖了 `_Base.__init__`**：`topK` / `userId` 等
   camelCase 别名失效，按 JS/TS 习惯书写的调用代码直接报错。
8. **`expand()` 与 `capsule()` 字段名不一致**（`content` vs `text`）：
   两个键都返回，调用方不必猜。
9. **`add()` 的重复检测无上限**：改为有界扫描（默认 20000 条，
   `dedup_scan_limit` 可调，0 关闭）。无上限扫描会让"记得越多越慢"。

### 命名与结构整理

- 记忆 API 落在 **`mnemosyne/api/`**，并在包顶层通过 `__getattr__`（PEP 562）
  惰性导出，因此文档入口就是 `from mnemosyne import Memory`。
- 异常类统一为 `Api*` 前缀：`ApiError` / `ApiValidationError` /
  `ApiNotFoundError` / `ApiConflictError` / `ApiProviderError`。
- 辅助模块与脚本更名，使文件名与职责一致：CLI 辅助模块、REST 路由模块、
  MCP 兼容工具模块、以及验收脚本 `scripts/verify_api.py`。
- 环境变量统一到 `MNEMOSYNE_*` 前缀；API 配置的两个覆盖点更名为
  `MNEMOSYNE_API_CONFIG` 与 `MNEMOSYNE_API_CONFIG_JSON`。
- REST 路由类更名为 `MemoryAPI`，MCP 工具注册表更名为 `_API_TOOLS`。
- **破坏性变更**：旧版的 Python import 路径与环境变量别名不再可用。
  记忆库格式、REST 路由与 MCP 工具名均不受影响。

### 版本与文档

- 版本声明全量升级至 **8.0.0**，用显式规则脚本
  （`scripts/bump_version.py`）而非全局替换：代码里约 150 处
  `v7.0.2 (P0-1)` 这类注释记录的是**修复何时落地**，属于历史，改掉就是伪造记录。
  脚本对每条规则统计命中数，**命中 0 的规则会报出来**（通常意味着某个声明被搬走了）。
- `README.md` / `README_CN.md` 重写：快速开始、基准表、功能表、供应商表、
  MCP 工具表、REST 路由表、项目结构全部按 8.0.0 的实际形态更新。
- 新增 `docs/COMPATIBILITY.md`：说明 API 与通行 Agent 记忆调用形态的对应关系、
  Mnemosyne 的额外能力，以及"供应商失败时降级并上报"这一行为差异。
- 新增 `scripts/verify_api.py`：29 组验收，全部离线可跑。

### 回归对照

既有四套验收脚本在**修改后的树**与**干净 7.0.2 备份树**上结果一致：

| 脚本 | 结果 |
|---|---|
| `verify.py` | ✅ exit 0（两树一致） |
| `scripts/verify_memory_lifecycle.py` | ✅ 失败项 0（两树一致） |
| `scripts/verify_precision_recall.py` | ✅ 失败项 0（两树一致） |
| `scripts/verify_recall_quality.py` | 2 项失败 —— **两棵树完全相同**（未运行 qdrant + 胶囊缓存命中率），既有环境问题，非本次引入 |

### 向后兼容

- 记忆库格式：**加法兼容**。新增 `meta` 列（可空），旧库首次打开自动补齐；
  老读者按显式列名 SELECT，新增列不影响。
- MCP 协议版本不变；原生 20 个工具的索引不变。
- CLI 原生命令面不变；`import` 仅在传入作用域参数或 `--agent` 时才走记忆 API。
- 配置文件字段不变；`MemoryConfig` 新增字段均有默认值。
- **注意**：Python import 路径与环境变量别名属破坏性变更，见上。

## 7.0.2（2026-09-15）

这一版的唯一目标是让"**精准记忆 / 精准召回 / 极短上下文下的精确压缩**"从**声称的能力**
变成**可复现、可断言的事实**。为此修复了 7.0.1 及以前**结构上不可能达成**该目标的若干
机制缺陷（打分正反馈、缺相关性判据、图通道空转、预算参数失效、压缩必然有损），
并新增一套"分层可逆压缩"机制，使上下文预算不再与信息完整性互相冲突。

记忆库格式、MCP 协议版本、CLI 命令面、配置文件均**向后兼容**，已有记忆库可直接沿用
（存量数据会在首次召回/图谱查询时自动补齐图边，见下）。

### 新增 —— AIC 记忆胶囊（Adaptive Information Capsule）

**要解决的问题**：用户端上下文常常只有 1~2 轮、几百 token，而传统做法把"压缩"
等同于"丢记忆"或"生成式摘要"。前者让模型看不到信息，后者是**有损改写**（会凭空
造出原文没有的数字/时间/结论）—— 两者都让"精准"变成概率事件。

**做法**：把压缩重新定义为"**分层 + 可寻址**"。压缩产物不是更短的近似文本，而是

```
{稳定指针 ref} + {结构化事实} + {内容原子} [+ {抽取式要点}]
```

由此同时满足三个硬性质（全部有断言，见 `mnemosyne/capsule.py` 与验收第 6 节）：

| 性质 | 含义 | 验证方式 |
|---|---|---|
| **无损可逆** | `ref` 指回原文，`expand(ref)` 逐字取回，并校验内容哈希 | 往返字节一致 |
| **零幻觉** | 要点是**抽取式**的（句子必须逐字来自原文），事实来自规则三元组，全程不做生成 | 片段必须是原文子串 |
| **事实守恒** | 数字/日期/金额/型号/URL/邮箱/引号原话（"原子"）在**所有**压缩层级都完整保留 | 原子多重集守恒 |

分层阶梯（每层都过原子守恒校验）：`full`（原文）→ `gist`（抽取式要点+事实+原子）
→ `facts`（三元组+原子）→ `pointer`（主题+原子+类型+时间）→ `atoms`（仅指针+原子）。
**指针与原子永不裁剪** —— 因为它们分别是"可逆"与"事实不丢"的唯一凭据；
若原子本身超出预算，宁可超预算也保留（`over_budget=true` 如实标注）。

配套新增两个 MCP 工具（工具数 18 → 20）：

- **`capsule`**：取单条记忆的胶囊，返回 `text` / `ref` / `level` / `atoms` /
  `tokens` / `min_tokens` / `lossless` / `over_budget` + 自检结果。
- **`expand`**：按指针**逐字**取回原文，返回 `verified`（内容哈希校验）与
  `verification_note`。指针含内容哈希，因此错指针/被改写的记录**不会被静默交付**。

胶囊是**内容寻址**的（key = 内容哈希 + id + 类型 + 时间 + 预算档），同一记忆在同一
预算下产出**逐字节相同**的胶囊 —— 上游 LLM 的前缀/KV 缓存因此能稳定命中。
命中率可从 `recall_health()["capsule_cache"]` 直接读出。

### 修复

- **P0-1 `access_boost` 正反馈回路（"越聊越偏"的直接机制）**：
  旧实现 `min(access_count, 10) * 0.02` 是**加性**、上限 +0.20，与一个完整通道的权重
  （0.10~0.55）同量级；而 `access_count` 由 `_touch_recalled()` 对**每个进入结果列表**的
  记录累加 —— 不问它是否真的是用户要的那条。实测对照实验：同一批记忆、同一句提问，
  仅因"先前问过 6 个无关问题"，干扰项分数 +0.12（= 6 × 0.02，与公式逐位吻合），
  把正确答案从 rank1 挤到 rank3。会话越长偏置越强，**上下文再大也救不了**（问题在打分
  层，不在上下文窗口）。
  修法：改为**乘性**、封顶 +5%（`1.0 + 0.01 * min(access_count, 5)`），数学上不可能越级
  反超；并把计数语义收窄为"仅当融合分 ≥ top1 的 90% 才 +1"、上限 5。

- **P0-2 缺少相关性判据（无关记忆被当作证据返回）**：
  旧行为**无论如何都填满 k 条**。五路打分每路都做 `x/max(x)` 归一化，于是最高分恒为
  1.0、**融合分没有绝对含义** —— 实测无关查询 top1 可达 1.0200，**高于**相关查询的
  0.6922。
  修法：引入相关性下限（阈值由实测标定：相关簇 cosine min **0.5222**、无关簇 max
  **0.4064** → `REL_MIN_SEMANTIC=0.45`；`REL_HIGH_SEMANTIC=0.60`；`REL_MIN_NGRAM=0.34`），
  未过线的候选在**排序之后**剔除（不动候选下标，避免与倒排/doc_tf 的下标语义错位）。
  允许返回空结果：对 Agent 而言"没找到相关记忆"比"给 5 条无关记忆"安全得多。
  边界处理：**目标定位**（`forget`/更正/dedup）走 `apply_floor=False` —— 用户的描述本来
  就含糊，返回空等于"无法遗忘"，安全性改由 `dry_run` 先行 + 报告带 `confidence_band` 保证。

- **置信带跨调用污染（新发现）**：`_relevance_band` 挂在**跨调用共享**的检索索引记录
  dict 上，于是"取完结果 A 后再发一次无关查询 B"，B 的打分会把 A 手里的结果**静默改写**
  为 `band=low / _relevance=0.0`（实测复现）。
  修法：① 输出边界做快照（返回记录副本，k≤20，微秒级）；② 每轮打分前清掉上一轮标记；
  ③ 查询缓存命中时重贴置信带；④ 配套 `retrieval.sync_record()`，使 `access_count` 的
  就地更新仍能在会话内即时生效。

- **图通道长期空转（知识图谱"名义存在、实际不可用"）**：
  抽取器把 `用户的显卡是 RTX 4090` 的主语抽成 `用户的显卡`（Python 里 `的`.isalnum()
  为真，主语一路吃到句首），于是图节点永远不是 `用户`，`graph_query("用户")` **实测恒为空**
  —— 5 路融合里权重 0.10 的图通道白占权重。
  修法：模式化正则优先（`A的B是C` → 主语取 A、属性记进边的 `qualifier`；补
  `A在B工作`/`A喜欢B`），主语统一去定语归一；查询侧代词归一（`我/我的` → `用户`）；
  多跳改在归一化邻接图上展开。实测 `graph_query('用户')` 由**空**变为 10 个邻居节点。
  配套：**存量数据图边懒回填**（进程内标志 + 目录内标记文件，幂等）—— 只修抽取器只能
  让新写入有图，老记忆仍然查不到；回填让"改好了"真的能被用户看到。

- **`budget_tokens` 参数形同虚设（P2-1）**：旧实现遇到"下一条放不下"用 `continue` 跳过，
  继续尝试更小的后续条目 —— 后果是预算值不参与取舍（实测 120/60/30 产出完全相同）。
  修法：按分数降序逐条装箱，且**装不下时降级为胶囊而非丢弃**；装不进正文的条目进
  `precision_index`（指针+原子+预览，不计入正文预算）。`cost_report` 新增
  `budget_limit` / `budget_used` / `budget_respected` / `dropped_count` / `truncated` /
  `capsule_count` / `capsules` / `indexed_count` / `index_tokens` / `precision_index`。

- **预算口径不诚实（新发现，直接决定"极短上下文"是否成立）**：无分词器时的兜底是
  「4 字符 ≈ 1 token」——那是**英文**经验值。中文一个字通常就是 1 个 token，于是把中文
  上下文体积低估到 **1/3~1/4**：调用方写 `budget_tokens=40`（本意"几十个 token"），
  实际被塞进 150+ token 的中文原文，胶囊降级路径**永远触发不到**（实测：66 字符的中文
  记忆按旧口径算 16 token）。
  修法：改用 CJK 感知的保守估算（CJK 逐字计 1、拉丁按词计 1），宁可略高估也不乐观低估。

- **写入侧语义去重缺失 + 误并风险（P2-3）**：同一条偏好被反复重述会在库里堆成多条
  高度相似的活跃记忆（实测 `dedup` 报出 5 对 0.98~0.986 的重复），白占 ANN 候选位、
  让 Top-K 被同一事实的多个变体塞满。
  修法：写入时按向量 ANN 找近似重复（≥0.95）并**并入**既有记忆（内容以最新表述为准、
  tags 取并集、置信度/重要性取高者、version+1）。
  同时引入**原子守恒硬约束**：凡"改一个字就是另一个事实"的片段（数字/日期/金额/型号/
  URL/引号原话）不同者，**相似度再高也绝不合并** ——
  否则"用户的年假是 5 天"会把"…15 天"吃掉，且用户与审计都看不出发生了什么。
  方向取舍：宁可漏合并（多留一条近重复）也绝不误合并（改写事实）。

### 修复 —— 二轮端到端实测追加确证（D8–D11）

第一轮改完后跑**真实向量栈的端到端质量对照**（8 条标注问答 + 16 条同主题干扰项 +
4 条无关查询），实测 `precision@1 = 6/8`、并有 1 条无关查询返回了 5 条记忆。
逐条取证后确证 5 个新缺陷 —— 都不是"参数没调好"，而是**机制错**：

- **D8 图通道是"中文滑窗抽签"**：记录侧节点取自 `record["entities"]`，而它是
  `[\u4e00-\u9fff]{2,6}` 的**滑窗碎片** —— 同一句话切出什么高度依赖字数对齐。
  实测：`用户的备用嵌入模型是 text-embedding-3-large` 恰好切出 `入模型` 从而匹配到
  查询，而正确答案 `用户的嵌入模型是 bge-m3` 切出的是 `用户的嵌入模`+`型`，**反而匹配不上**。
  于是正确答案因为多了一个字而丢掉图通道的分（`用的哪个嵌入模型` 被"备用嵌入模型"挤到 rank2）。
  修法：① 记录侧节点改为**按 memory_id 从边表取**（下面 D9 修好后才有数据）；
  ② `_node_overlap` 改为**分级**——精确命中 1.0、包含式命中 0.5（"显卡"精确 vs "备用显卡"包含
  必须区别对待）；③ 播种方向反转，改为"扫图节点、问它是否出现在查询里"，与分词无关。

- **D9 `add_edges(memory_id=...)` 对 dict 型边完全无效（图通道数据源的真正断点）**：
  `MemoryGraphStore.add_edges` 对 dict 直接原样落盘，而 `_extract_relationships()` 产出的
  正是 dict 且其 `memory_id` 恒为 `None`；SQLite 侧写的是 `e.get("memory_id", memory_id)`
  —— key 存在且值为 None 时 `.get` **不回落**。结果：**正常写入路径的每一条边
  `memory_id` 都是 NULL**（只有回填路径显式赋值过）。
  后果：任何"这条记忆连了哪些图节点"的查询都拿不到数据，P1-1 声称的
  "含 qualifier 端点"从未真正生效，图通道只能退化成 D8 的实体碎片比对。
  修法：两处 `add_edges` 都补 `memory_id`（不原地改调用方 dict）；
  并新增 `purge_edges_without_memory_id()` —— **必须先清掉旧脏边**，
  否则唯一索引 `(from,to,relation,qualifier)` 会让重建的"带正确 memory_id 的同一条边"
  被 `INSERT OR IGNORE` 静默忽略（脏数据把正确数据挡在门外且不报错）。
  回填标记升级为 `.graph_edges_backfilled_v702b`，已跑过旧回填的库会重跑。

- **D10 时间通道惩罚"记得越具体"的记忆**：`et = event_time or created_at`，
  而 `event_time` 是**从正文里抽出的日期**。于是
  `用户的显卡是 RTX 4090，购于 2026-03-15` 的 event_time 距今 184 天 → 衰减到 ≈0.24，
  而 `用户的备用显卡是 RTX 3060`（正文无日期）回落到 created_at → 1.00。
  **正文里写了日期反而被扣分**，且 `time_weight=0.20` 是向量权重（0.55）的 1/3 ——
  补偿一个 0.02 的余弦差绰绰有余。实测 `我用的什么显卡` 的正确答案被挤到 rank3，
  而它的语义相似度其实**更高**（0.7075 > 0.6402）。
  修法：默认改用**记忆自身的时效**（`updated_at → created_at`）；
  只有查询**显式**带时间意图（去年/以前/最近…）时才启用 event_time ——
  那才是时间通道的本来用途。

- **D8c 两跳可达与"直接匹配"双计 → 图通道失去区分力**：`graph_expanded_entities`
  含 1 跳/2 跳可达集合，而它同时被当作"直接匹配"的比对集；由于 `用户` 是几乎每条记忆
  都连的**枢纽节点**，两跳覆盖全库 → 全部候选都拿到图分（实测 8 条候选**全部**标"实体图"）。
  修法：直接匹配只用**查询自己提到的节点**，跳达改为独立弱加分。

- **D11 纯改写问句被下限误杀（以及为什么必须补结构化标签通道）**：
  实测数据摆在这里 ——
  ```
  相关（纯改写）：我喜欢什么样的表达方式 ↔ 用户偏好先把结论说清楚，再给依据。 → cos 0.4900
  无关（假朋友）：汽车轮胎多久换一次     ↔ 用户的年假是 15 天…                → cos 0.5275
  ```
  **两条分布重叠**：任何单一语义阈值都无法既保住前者、又挡住后者。
  而"偏好/意图"恰恰是记忆系统被问得最多、且提问天然是改写的一类问题 ——
  若只靠收紧阈值，用户问"我喜欢什么"会得到"没有相关记忆"，那是功能性的破坏。
  修法：补 `_QUERY_TAG_SYNONYMS` 的偏好/意图组（`喜欢/爱好/习惯/讨厌…` → 标签 `偏好`），
  让 Path6 **结构化标签通道**兜住这类问句 —— 这正是 Path6 的既有设计目的
  （"结构性保证精准记忆不被 Top-K 挤占"）。分工明确：
  **语义阈值负责"宁缺勿滥"，标签通道负责"结构性可达"。**

### 相关性下限的复标定（0.45 → 0.55）

初版阈值 0.45 是在**8 条记忆**（无关项与查询毫无话题交集）上标定的，太乐观。
补上**同主题干扰项**（"备用显卡"/"病假天数"/"备用端口"）后复标定：

| 阈值 | 无关查询放过的条数 | 相关查询正确答案保留 |
|---|---|---|
| 0.45 | **5** | 8/8 |
| 0.50 | 2 | 8/8 |
| **0.55** | **0** | **8/8** |
| 0.60 | 0 | 7/8（丢掉 0.5708 那条真答案） |

相关查询正确答案原始余弦 min 0.5708 / max 0.8440 / 均 0.7393；
无关查询 top1 min 0.3142 / max 0.5275。**采用 0.55**，标定表写进 `retrieval.py` 常量旁，
便于下次改前先复验。

**已知边界（诚实标注）**：0.5708 与 0.5275 只差 0.043，说明该阈值对**语料分布**敏感。
若某库围绕同一主题（背景相似度整体偏高），绝对阈值会同时放过无关项 ——
因此 `recall_health` 暴露 `sem_top1` / `sem_background` 供发现与复标定。
未采用"相对背景"判据的原因：实测 相关(top1−中位) min **0.1557** 与
无关(top1−中位) max **0.1458** 只差 0.010，单独使用会误杀相关项。

### 新增 —— 可观测性（为什么"没指标 = 发现不了退化"）

- **`recall_health` MCP 工具（只读）**：调用次数 / 空结果率 / 触发相关性下限剔除的条数 /
  平均返回条数 / 平均 top1 分 / 置信带分布 / 通道命中分布 / 延迟 p50·max /
  向量后端成败 / 非法字符替换计数 / **胶囊缓存命中率** / 图边规模 /
  **`sem_top1` 与 `sem_background`（候选原始余弦的 top1 与中位数）** / 最近 20 轮明细。
  动机：7.0.1 的"越聊越偏"是靠**人工对照实验**才挖出来的；没有指标面，这类
  "随会话时长退化"的质量问题只能靠运气发现。后两项的用途见下方"阈值标定"。
- **`doctor` 新增三段**（纯增量，旧键一个不改）：`vector_ops`（向量写/删成败记账）、
  `vector_backend`（插件实时健康度 + **熔断器剩余时间与按原因分类的丢弃计数**）、
  `graph`（边数/实体数/含 qualifier 数/回填状态）。
  动机：7.0.1 的 `doctor` 只看"记录数/损坏数/磁盘"，于是**"记忆都在、但语义索引丢了"、
  "图通道空转"这类故障完全隐形** —— doctor 报 healthy，用户却觉得"召回不准"。
- **插件 `add()` 返回布尔**（原来裸 `return`）并把丢弃原因分开计数
  （`dropped_breaker` 可重试 / `dropped_unavailable` / `dropped_no_collection`）：
  熔断窗口内的写入过去被**静默丢弃**，那批记忆会**永久**失去语义索引且无人察觉。
- **`recall` 输出新增 `confidence_band` / `ref` / `capsule_level` / `capsule_tokens` /
  `lossless`**；`recall_health` 之外的预算账目也一并通过 `cost_report` 回传。

### 修复 —— 编码单一收口（P2-4）

7.0.1 之前全库有多处各自实现的"非法 Unicode 码点替换"。7.0.2 收敛为唯一实现
`utils.sanitize_str()`（`storage/sqlite_backend.py::_sanitize` 改为委托调用），
并增加**按来源计数**（`encode_replaced_stats()`，可从 `recall_health` 读取）。
动机：策略分散则**无法全局统计到底丢了多少数据**，也无法在调整策略时保证不漏改分支。
订正：`str.encode(errors="replace")` 用 `?`（U+003F）作替换字符，**不是** U+FFFD
（编码器与解码器的 replace 处理并不对称）；身份派生（哈希）继续用 `surrogatepass`。

### 修复 —— 7.0.1 勘误三项（并入本版交付）

原先标记为"未发布 —— 7.0.1 勘误补丁"的三项，随 7.0.2 一并交付：

- **`recall` 回传的 `superseded_by` 恒为 `null`（F9-b）**：检索层为省内存只物化"检索融合
  所需字段"（`_RECORD_KEYS` / `_LIGHT_COLUMNS`），而 MCP 的 `recall` 输出投影复用同一份
  dict；`superseded_by` 不在白名单里，`.get()` 静默拿到缺省值 —— 尽管库里该列有值。
  同一根因还导致 `version` 恒为 `1`、`flags` 恒为 `[]`。修法：三列并入两份白名单
  （都是小标量，内存影响可忽略），并在文件里注明两处必须同步。
  *（7.0.2 实测确证：投影已带出 `superseded_by=<新记忆id>`。此前验收脚本误报"未修"的原因，
  见下方"验收"一节的修订说明。）*
- **文档版本号残留**：对外文档里残留的 `7.0.0` 已逐处订正，私有路径换成通用占位符。
- **`MCP 13 Tools` 计数**：逐版订正为 **20 Tools**（7.0.1 起 `forget` 入库，7.0.2 增
  `recall_health` / `capsule` / `expand`）。

### 验收（全部为实测，不是"配置写了"）
- **新增 `scripts/verify_precision_recall.py`（离线回归，94 项断言，全部通过）**：
  不连任何外部服务，几秒跑完，专门守"机制性硬不变量"——
  原子守恒（含 `6333`/`1024`/`bge-m3`/`gpt-4o`/`cn-hangzhou` 这类**取值与身份标识**）、
  零幻觉（抽取式）、无损可逆（逐字往返 + 哈希校验）、预算诚实与分档、
  相关性下限、跨调用隔离、写入去重的原子硬约束、分层阶梯确实产生多档。
  它是改代码后的第一道预检。
- `scripts/verify_memory_lifecycle.py` 断言 21 → **35 项，全部通过**（真实 Qdrant + BGE-M3
  向量栈）。新增第 6 节 **AIC 胶囊验收** + 「无关查询受下限约束」+「原文超预算时确实发生
  分层降级」。实测：`capsule(budget=40)` 对 73 token 的原文产出 `level=pointer`、
  `tokens=37`、`ratio=0.51`，**7 个关键原子全部保留**（含 kebab-case 的 `cn-hangzhou`），
  `expand(ref)` **逐字**取回且哈希校验通过。
- **端到端质量对照（本轮新增，真实向量栈）**：8 条标注问答 + 16 条同主题干扰项
  （"备用显卡"/"病假天数"/"备用端口"）+ 4 条无关查询：
  - `precision@1 = 8/8`（冷启动）、`8/8`（预热后）、`8/8`（先问 4 个无关问题后）、
    **`8/8`（先问 28 个无关问题后）** —— 7.0.1 在同类实验中会退化到 6/8；
  - 无关查询返回 **0** 条（旧行为是无论如何填满 5 条）；
  - 30 token 预算下 8/8 问句的关键取值仍可见；召回延迟 p50 **0.21 ms**。
  这套对照正是 D8–D11 的检出手段：**没有它，5 个机制缺陷一个都发现不了。**
- 版本声明全量升级至 7.0.2（96 处，含 `__version__` / `VERSION` / `setup.py` / MCP `serverInfo` /
  Web 管理端 `server_version` 与 `User-Agent` / 自动生成的安全报告标题 / README 徽章与
  工具计数 ×9 语言）。升级脚本对含 `127.0.0.1` 的行加守卫（该串含子串 `7.0.0`，
  全局替换会毁掉 IP/URL），并逐处统计命中数，不符即报错；升级后校验"含 127.0.0.1 的行破损数 = 0"。

### 本版对验收脚本的修订（如实记录，非"改判据迎合实现"）
1. 新增断言「无关查询受相关性下限约束」——7.0.2 的**新语义**：宁缺勿滥。
2. 修订「`recall` 回传 `superseded_by`」：原断言用**同一个无关查询**去召回被取代的记录，
   与第 1 条**语义直接冲突**（被取代的记录本就不该被无关查询召回 —— 那正是下限要拦的东西）。
   现改用与目标内容**相关**的查询验证投影本身，把「投影是否完整」与「下限是否生效」
   解耦、各自独立断言。
3. 修订「放不下原文时降级为胶囊/精准索引」：原为**无条件**断言，但若本次根本没有发生截断
   （候选少、或都装得下），降级路径无需触发 —— 无条件断言会变成假失败。
   改为条件断言（发生截断 ⇒ 必须有胶囊/索引兜底），并**另加**一条必然触发的确定性断言
   （加长样本 + 40 token 预算 ⇒ `level != 'full'` 且 `lossless == false`）。
4. `verify_memory_lifecycle.py` 的 `check()` 补第三个可选参数 `detail`（失败时打印现场数据），
   与另一套脚本签名统一。

### 已知未做（诚实标注）

- 词表/键控注入式数据投毒、跨用户推理数据泄漏（`memory/claim` 的信任边界）
  仍属 7.0.1 已标注的开放项，本版未触碰。
- **纯改写且与库内内容无词面/标签锚点的问句，可能被相关性下限判为"无相关记忆"。**
  实测该情形的原始余弦（0.4900）与无关项的 top1（0.5275）分布**重叠**，单一阈值无法两全；
  本版用"标签通道"兜住了偏好/意图类（最常见的一类），但更泛化的改写仍可能落空。
  这是**刻意的保守取舍**（返回空比给错证据安全），方向：后续可引入 reranker 插件
  （`mnemosyne_plugins/reranker` 已在仓库内）作为第二判据。
- 图通道仍为**规则抽取**（无 LLM 参与）：中文复杂句（多从句、省略主语）的召回率有限，
  它只是 5 路融合中权重 0.10 的一路，不承担主要召回职责。

## 7.0.1（2026-09-14）

针对记忆栈的一轮缺陷修复与可验证性补强。核心引擎的改动集中在**记忆生命周期语义**
与**语义检索索引**两条线上；记忆库格式、MCP 协议版本与 CLI 命令面均保持向后兼容，
已有记忆库可直接沿用。

### 新增
- **MCP `forget` 工具**（工具数 13 → 14）：按 `memory_id` 或自然语言 `query` 遗忘一条记忆。
  默认**软遗忘**——`confidence` 归零 + `status=deleted`，审计链与可信度轨迹保留、可回溯；
  `evict=true` 才做物理删除。支持 `dry_run=true` 先返回候选供确认。
- **记忆更正（`correct` / `supersedes`）**：`retain(supersedes=<旧记忆id>)` 与
  `brain.correct()` 可在写入新说法的同时把旧记忆标为 `verification=superseded`
  （是标记而非删除，历史可完整回溯）。`recall` 结果会回传 `verification` 与
  `superseded_by`，便于区分"哪条说法已被取代"。
- **`MNEMOSYNE_PLUGINS` 环境变量**：`MemoryBrain` 在 `plugins` 为 `None` 时读取该变量
  （逗号分隔）。CLI / MCP Server / WebUI 三个入口原先都不传 `plugins`，现在无需逐个改动
  入口即可启用插件。未设置时行为与上游 7.0.0 完全一致。
- **官方插件 `mnemosyne_plugins/qdrant_backend`**：Qdrant ANN 向量后端（BGE-M3 嵌入，
  OpenAI 兼容 `/v1/embeddings`）。相对 `numpy_vector` 的进程内内存字典，它提供**跨进程
  持久**的向量索引；内置熔断器、代理绕过、`warmup()` 预建集合与 `health()` 诊断。
  见 `docs/plugins/qdrant.md`。
- **文档与脚本**：
  - 缺陷清单 —— 11 项已确证缺陷，逐项给出事实、实测证据、影响面与修法。
  - 召回策略 —— 召回通路拓扑、四路打分构成、语义候选召回与
    "每轮召回"的代价评估。
  - 验收principle —— 握手与工具面、子进程环境逐键对齐、
    冷热延迟预算、命名空间隔离、审计链、生命周期闭环、假失败速查。
  - `scripts/verify_memory_lifecycle.py` —— 参数化的 21 项断言生命周期验收脚本。

### 修复
- **`retain()` 显式 `confidence` 不再被覆盖**：Notary 评估会无条件改写
  `record["confidence"]`，导致调用方显式传入的值（包括 `0`，即撤回语义）被静默丢弃。
  现在显式值优先，Notary 的原始判断留档于 `meta["notary_confidence"]`，信息不丢失。
- **`retain_batch()` 逐项元数据透传**：原实现把每项的第三个元素写死为 `{}`，
  `confidence` / `tags` / `importance` 全部被丢弃，使批量路径上的元数据设定静默失效。
- **`fast` 写入路径补上向量索引**：快速路径此前把 `embedding` 固定置 `None` 且从不调用
  向量后端的 `add()`，导致经该路径写入的记忆**完全无法参与语义召回**（即使被语义候选
  召回，也会因 `n_vec=0` 排在末尾而等于白召回）。现在一次 `encode()` 同时喂给
  SQLite 与向量后端。
- **`retain_batch()` 的 `fast=False` 分支补上 `add()`**：该分支此前只把 `embedding` 写进
  record，从不调用向量后端 `add()`，因此经 `retain_batch` 写入的记忆从未真正进入向量
  索引（MCP 与 Python SDK 两条路径都受影响）。
- **遗忘/撤回的记忆输出前硬过滤**：`retrieval.py` 在打分排序之后剔除 `confidence` 归零的
  输出项。位置刻意选在候选池之外，避免破坏 `records` 与 `_doc_tf_cache` 的下标对齐。
  这条为"调用方显式写入 `confidence=0`"这类撤回语义兜底。
- **遗忘后检索缓存显式失效**：`_invalidate_retrieval_index()` 强制下一次 `recall` 重建
  索引，避免已遗忘内容从旧缓存继续被召回。
- **MCP `namespace` 报告修正**：`retain_batch` / `list_projects` / `audit` /
  `confidence_history` / `export` / `import` / `claim` 此前把命名空间报成字面量
  `"default"`，现改为报告**实际生效**的命名空间。
- **MCP `recall` 回传 `memory_id`**：原实现不回传 id，导致调用方拿到结果也无法对其执行
  遗忘或更正；同时补充回传 `tags`。`retain` 工具面补齐 `tags` / `confidence` /
  `importance` / `supersedes`，`mtype` 枚举由 3 类扩至 8 类。
- **9 种语言 README 与工具面对齐**：工具数由 13 更正为 14，补充 `forget` 说明与
  `qdrant_backend` 插件名。

### 升级须知
- **无破坏性变更**：记忆库格式、MCP 协议版本（`2024-11-05`）与 CLI 命令面均不变。
- `forget` 为纯增量工具，旧客户端忽略未知工具即可。
- `qdrant_backend` 为可选插件，需要本机可用的 Qdrant 与嵌入服务；未启用时行为与
  7.0.0 一致。
- 若此前依赖"批量写入时 `confidence` 被 Notary 覆盖"的行为，请注意该行为已按
  "显式值优先"修正。

## 7.0.0（2026-08-25）

Mnemosyne 7.0.0 正式版。核心为**零依赖、本地优先**的 AI 记忆系统。

### 用户可见的主要能力
- **默认 SQLite + FTS5 存储**：全文检索、WAL 模式，支持 JSONL 兼容与 `migrate` 迁移。
- **哈希链账本**：每条记忆写入链式 SHA-256 校验，`verify_chain()` 可定位篡改。
- **公证可信度**：写入前做来源指纹、交叉印证、注入检测、时间一致性检查。
- **插件体系**：官方插件含 `numpy_vector`（语义检索）、`crypto`（加密）、`reranker`（重排）、`hrr`、`async`、`context-engine`。
- **MCP 服务器**：13 个工具，支持令牌鉴权与多租户命名空间隔离。
- **记忆交换协议**：JSONL + manifest 导出/导入。
- **遗忘经济学**：低价值记忆按价值模型迁移至温/冷层（gzip 归档 + 布隆过滤），而非删除。
- **Token 预算器**：`recall(budget_tokens=...)` 按得分×可信度×边际信息量贪心选择。
- **字段级脱敏**：密码、邮箱、卡号、API key 写入前打码。
- **本地 Web 管理界面**：暗色面板，无外部 CDN（`web_server.py`）。
- **异步 API**：`AsyncMemoryBrain`。
- **会话历史 / 用户画像 / 知识树视图 / 外部源适配器**。

### 升级须知
- Python 要求 ≥ 3.8。
- 核心零第三方依赖；仅示例中的 Ollama / LangChain / numpy / HRR 插件在启用时按需本地依赖。
- 首次运行 Web 管理端会自动创建一个初始管理员账号（用户名与初始口令见安装输出），请登录后立即修改密码。
- 历史 JSONL 记忆库可用 `migrate` 命令升级到 SQLite 后端。
