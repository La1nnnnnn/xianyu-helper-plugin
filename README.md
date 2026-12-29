# xianyu助手插件

给 **[xianyu-super-butler](https://github.com/23Star/xianyu-super-butler)**（闲鱼超级管家）的 AI 自动回复加一层 **议价方法论 + 确定性自检 + 失败兜底** 的 OpenAI 兼容旁路插件。

> **非官方、与上游无隶属或背书关系。** 本插件只通过 super-butler 自带的「OpenAI 兼容接口」接入（把它的 AI `base_url` 指到本服务），**不修改、不复制上游任何代码**，自身也不包含任何平台绕过、反检测、验证码相关代码。
> 仅供学习、研究用途；使用者应遵守法律法规及平台规则，账号与经营风险自担。

> 完整方案说明（背景、设计、流程、验收与限制）见 [方案介绍.md](方案介绍.md)。

---

## 它解决什么问题

super-butler 的 AI 回复链路是：关键词 → AI（price / tech / default 三套提示词）→ 默认回复，回复由它**自动发给买家**。
它的 AI 议价依赖「提示词 + 发后底价校验」，缺的是：

- **议价方法**：买家四类说法（直接砍价 / 比价 / 嫌贵犹豫 / 问价）× 让价开关策略矩阵，价值说明为主；
- **确定性自检**：金额、底线、数字来源、买家金额复述、禁用词、风险词、字数——全部代码校验，不采信模型自评；
- **兜底**：自检不过 / 资料缺失 / 模型超时 / 输出异常时，不发有风险的内容，改回安全话术；
- **需求分析与需求更改**（V1 附带，需求更改为近似版、默认关闭）。

## 工作原理

```text
买家消息
  │
  ▼
super-butler（账号监听 / 关键词 / 默认回复 / 议价轮次）
  │  AI 回复设置：base_url 指向本插件
  ▼
POST /v1/chat/completions（OpenAI 协议）
  │
  ▼
解析 system 文本（商品标题/价格/描述、议价设置、安全边界，容错解析）
  │
  ▼
能力路由：议价 / 需求更改（近似） / 需求分析 / 通用
  │
  ▼
DeepSeek 生成 JSON（只输出一条要发给买家的回复）
  │
  ▼
轻量自检（确定性代码）+ super-butler 兼容检查（≤300 字、避开它会丢弃的标记词）
  │
  ├─ 通过 ──▶ 返回文本 ──▶ super-butler 自动发给买家
  └─ 不通过 / 超时 / 无密钥 ──▶ 安全兜底话术
  │
  ▼
决策留痕（本地 SQLite，默认只记元数据）
```

## 快速开始（第一次使用看这里）

先准备好两样东西：

1. **Python 3.11 或更高版本**：到 https://www.python.org/downloads/ 下载安装，Windows 安装时记得勾选 **Add python.exe to PATH**。
2. **一个模型 API Key**：默认用 DeepSeek（`DEEPSEEK_API_KEY`）。

并且确认 super-butler 已经能正常登录和收发消息。

### 第 1 步：启动插件（Windows 推荐）

1. 下载本仓库：可以用 `git clone https://github.com/La1nnnnnn/xianyu-helper-plugin.git`，或在 GitHub 页面点 **Code → Download ZIP** 后解压。
2. 双击项目根目录的 **`start.bat`**。
   - 第一次会自动创建运行环境、安装依赖（需要 1–2 分钟）。
   - 然后弹出中文设置向导，按提示填写：
     - DeepSeek API Key
     - 当前报价、最低能接受的价格
     - 是否允许让价、最多让多少
     - 至少一条真实卖点（例如成色、配件、发货时间、售后）
   - 不知道的可以直接按回车使用默认值；卖点请写真实情况，插件只会按你写的内容回复。
3. 看到窗口显示 `http://127.0.0.1:8081` 后，**不要关闭这个窗口**（关闭窗口插件就停了）。

以后每次使用：直接双击 `start.bat`，不再需要重新配置。

要修改店铺资料、报价、卖点或 Key：

```powershell
python setup_wizard.py
```

或者直接编辑本机的 `config.json`。

> `config.json` 已加入 `.gitignore`，不会提交到仓库；向导填写的 API Key 也只保存在你本机。

### 第 1 步（其他系统 / 手动启动）

macOS、Linux 或想自己控制命令行的用户：

```powershell
cd xianyu助手插件
python -m pip install -r requirements.txt

# 模型密钥走环境变量（不要写进要提交的文件）
$env:DEEPSEEK_API_KEY = "sk-你的key"

python app.py
```

默认监听 `http://127.0.0.1:8081`。没有配置密钥也能启动，此时所有回复都会走兜底话术（日志 `reason=llm_unavailable`）。

- 健康检查：`GET /health`
- 决策查询：`GET /decisions?limit=20`
- OpenAI 兼容端点：`POST /v1/chat/completions`（仅非流式；传 `stream=true` 会返回 HTTP 400 并说明不支持）

### 第 2 步：在 super-butler 里接入

打开 super-butler 的「人工智能回复」（每个账号可单独设置），保存：

| 设置项 | 填什么 |
| --- | --- |
| `base_url` / 接口地址 | `http://127.0.0.1:8081/v1`（super-butler 跑在 Docker 里时，填 `http://host.docker.internal:8081/v1`） |
| `api_key` / API Key | 填 `xianyu-guard`；如果插件配置了 `server.auth_token`，填同一个 token |
| `model` / 模型名称 | 填 `xianyu-guard`（插件不校验这个名字，实际模型用 `config.json` 里的 `llm.model`） |

**必看的两个 super-butler 设置：**

- **最大议价轮数 `max_bargain_rounds`**：默认是 3，会在插件之前拦截价格类消息。买家多问几次“多少钱/便宜点”就会被上游直接固定拒绝，插件收不到请求；接入插件时请把它调高到足够大（例如 50）或关闭。
- **最大优惠百分比 / 最大优惠金额**：要和你填写的底线、让价幅度对齐；插件会把实际可让金额再压在上游上限以内，避免上游发后底价校验把回复整条替换掉。

保存后，用 super-butler 里的「回复测试」发一句 **“这个多少钱”** 或 **“能便宜点吗”**；收到正常回复就说明链路通了。

### 第 3 步：确认插件状态

浏览器打开或命令行访问：

```powershell
Invoke-RestMethod http://127.0.0.1:8081/health
```

重点看 `llm_configured`：`true` 表示模型 Key 已生效；`false` 表示 Key 没填对，此时所有回复都会走兜底。

### 常见问题

- **super-butler 报 502，插件日志里却没有请求**：Windows 系统代理把 `127.0.0.1` 也代理了。启动 super-butler 前在同一终端执行（或关闭系统代理）：

```powershell
$env:NO_PROXY = "127.0.0.1,localhost,::1"
```

- **页面能打开但回复总是固定拒绝话术**：检查 super-butler 的「最大议价轮数」是否太小，以及最大优惠金额/比例是否和插件配置冲突。
- **想改配置**：运行 `python setup_wizard.py` 重新填写，或直接编辑 `config.json` 后重启 `start.bat`。

---

## 高级配置（可选）

复制 `config.example.json` 为 `config.json`（已在 `.gitignore` 中，不会进仓库），按你的店填 `shop`：

| 字段 | 说明 |
| --- | --- |
| `reply_style` | 回复风格：`温和`（默认）/ `简洁` / `专业` |
| `max_chars` | 单条回复字数上限（默认 120；super-butler 另会截断到 300） |
| `forbidden_words` | 禁用词（示例：微信、加V、绝对、百分百） |
| `current_quote` / `bargain_floor` | 当前报价 / 议价底线（元）；多商品店铺可用 `price_list[].price / floor` |
| `concession.option` / `amount` | 让价开关 `on` / `off`（默认）/ `unknown`；让价幅度（元）。`on` 但 `amount` 为空 = 本次不让价 |
| `price_list` | 报价表：`name`（会与 super-butler 传来的商品标题做包含匹配）、`spec`、`price`、`includes`、可选 `floor` |
| `discount_tiers` | 优惠档：`name`、`condition`、`benefit` |
| `value_assets` | 价值说明素材 7 项：工艺 `craft` / 耗时 `time` / 流程步骤 `process` / 材料 `material` / 含修改次数 `revisions` / 案例 `cases` / 售后 `after_sale` |
| `revision_rules` | 需求更改（近似版）：`enabled`（默认 false）、`included_revisions`、`extra_revision_fee` |

其他配置段：

| 字段 | 说明 |
| --- | --- |
| `server.host` / `port` | 默认 `127.0.0.1:8081`（只绑本机，避免被公网白嫖模型 Key） |
| `server.auth_token` | 非空时要求 `Authorization: Bearer <token>`；super-butler 的 AI `api_key` 填同一个值即可 |
| `llm.*` | 模型：`base_url`（默认 `https://api.deepseek.com`）、`model`（默认 `deepseek-chat`）、`api_key_env`（默认 `DEEPSEEK_API_KEY`）、`api_key`（留空，走环境变量）、`temperature`（默认 0.9）、`timeout_seconds`（单次模型调用超时，默认 10）、`request_budget_seconds`（单次请求总时限，默认 22，含改写重试与审核 Agent；低于 super-butler 的 30 秒超时）、`max_tokens` |
| `capabilities.*` | `negotiation` / `requirement_analysis` / `requirement_change`（默认 false）/ `general` 开关 |
| `review_agent.enabled` | 审核 Agent（第二次模型复核），默认 false；`timeout_seconds` 默认 5 |
| `fallback.*` | 各能力的安全兜底话术 |
| `super_butler_compat.max_chars` | 默认 300（super-butler 会截断到 300 字） |
| `super_butler_compat.avoid_markers` | super-butler 会整条丢弃回复的标记词（与它 `ai_reply_engine._REASONING_MARKERS` 对齐） |
| `logging.db_path` / `store_text` | 决策日志 SQLite 路径；`store_text` 默认 false（不存买家消息与回复原文，开启后两者都只存脱敏版本） |

## 三项能力（+ 通用兜底）

| 能力 | 触发（规则关键词，见 `xianyu_helper/router.py`） | 行为 |
| --- | --- | --- |
| 议价 `negotiation` | 砍价 / 比价 / 嫌贵 / 问价 / 纯数字报价 | 四类买家说法识别 → 按让价开关 × 策略矩阵生成 → 轻量自检 → 回复或兜底 |
| 需求分析 `requirement_analysis` | 定制 / 尺寸 / 颜色 / 材质 / 参考图 / 要做某物 等 | 抽取需求要点，缺的用最多 2 个问题一次问清；不报价 |
| 需求更改 `requirement_change`（近似，默认关） | 改一下 / 改成 / 换成 / 加一个 等 | 基于「商品 + 首条买家消息」指纹记修改余量；余量内确认修改，超出按 `extra_revision_fee` 提示补差或转兜底 |
| 通用 `general` | 以上都不是 | 只依据商品与店铺资料回答；资料里没有的一律说"我确认一下再回复您" |

**议价核心口径（与 AI接单助手 议价方案 v1.3 一致，并叠加 super-butler 约束）**

- 实际可让金额 = `min(卖家设定幅度, 当前报价 − 议价底线)`；≤ 0 不让价。
- 再与 super-butler 侧上限取更小值：`价格 − min(价格×最大优惠百分比, 最大优惠金额)`，确保它的发后底价校验不会把回复换掉。
- 让价选项关（含幅度为空）= 正常设置：话术不得出现任何让价内容，也不提示补充；开但幅度为空 = 不让价 + missing 写"未设让价幅度"；状态不明 = 不让价（DS-16）。
- 未设底线 / 未配置价值素材 / 状态不明（DS-16）：只给不含数字的通用价值说明话术。
- 报价表、优惠档、底线、价值素材全缺（DS-08）：停止生成，直接走兜底话术。
- 不引用买家报出的金额数字；比价不贬低竞品；问价缺报价表对应项或缺优惠档时不报价格（DS-05）。

## 轻量自检与兜底

自检全部是确定性代码（`xianyu_helper/selfcheck.py`），**任何一项不过或触发兼容检查，这条就不发，改发兜底话术**（在副驾版里是"只提示不拦截"，自动模式下没有卖家看提示，所以语义变成"不过就兜底"）：

让价开关、缺依据让价、让价上限、底线校验、数字白名单（金额/次数/时长只能来自店铺资料）、买家金额复述、依据引用逐字核对、绝对化/承诺/竞品评价词、禁用词、字数、问价待定、问价报出价格（资料齐全时必须报出当前报价，避免“这个多少钱”只回商品名不报价）、不含会被上游底价硬校验替换的数字（上游底价口径：`价格 − min(价格×最大优惠百分比, 最大优惠金额)`，议价意图下回复不得出现任何 `[10, 上游底价)` 区间的数字）、不报价格数字（`元/块/¥`、`价格/报价/收费/只要 + 数字` 以及等于标价的裸数字）；另加 super-butler 兼容检查：≤300 字、不含它会丢弃的标记词（议价设置、最大优惠、安全边界、系统提示、对话历史等）、不含 `[已脱敏:...]` 占位符。优惠档里的让价金额（如“立减 10 元”）在让价关闭时**同样**被拦，不再豁免。

兜底触发条件（日志 `reason` 字段）：`llm_unavailable`、`llm_error:*`、`request_budget_exhausted`（超出 `request_budget_seconds` 总时限）、`self_check_failed:*`、`review_failed:*`、`empty_model_output`、`ds08_all_materials_missing`、`risk_stop:*`（辱骂/违规/站外引导）、`revision_rules_disabled`、`all_capabilities_disabled`、`internal_error:*`。任何异常都不会让请求失败——super-butler 永远拿到一条可发送的文本（要么是通过自检的话术，要么是兜底话术）。

可选审核 Agent（`review_agent.enabled=true`）：把候选回复交给模型二次复核；复核未过时只在修订稿通过同一套自检时采用，否则兜底；复核超时/出错不阻塞，按已通过自检的原稿发出。审核与改写重试共用同一个 `request_budget_seconds` 总时限。

## 隐私与密钥

- `config.json`、`.env`、`data/` 均在 `.gitignore`；仓库里只有 `config.example.json` 占位符。
- 密钥优先取环境变量 `DEEPSEEK_API_KEY`（或 `llm.api_key_env` 指定的变量），其次 `llm.api_key`。
- 服务默认只监听 `127.0.0.1`；需要暴露到局域网时可设 `server.auth_token`。若 `server.host` 不是回环地址且未设 `auth_token`，`python app.py` 启动时会打印告警（`/health` 本身不做鉴权，只返回状态与模型名）。
- 送模型前对买家消息与历史做脱敏（手机号、链接、微信号、QQ、邮箱、银行卡、身份证、账号/ID → `[已脱敏:类型]`）。
- 决策日志默认不存原文（`logging.store_text=false`）；开启后也只存脱敏后的买家消息与回复（各截断 500 字）；商品标题按原文记录（用于区分会话）。

## 已知限制

- super-butler 调模型时不传 `chat_id`，插件只能从文本解析商品信息 / 议价设置；**需求更改（修改余量）是近似实现**（指纹 = 商品标题 + 首条买家消息，本地状态没有记录时只按历史里卖家**明确确认计入**的消息回推已用次数，如“记一次修改 / 计入包含的修改次数 / 第 N 次修改 / 修改次数已用完”；“稍等，我确认一下修改范围”“这款不支持修改哦”这类普通提及不算），读余量、初始化与扣减在同一个 SQLite `BEGIN IMMEDIATE` 事务里完成；上下文窗口过期后仍可能重新计数，所以默认关闭。
- 插件输出的字数上限建议 ≤120（`shop.max_chars`），再长也会被 super-butler 截断到 300 字。
- 审核 Agent 默认关闭：多一次模型调用会占用 `request_budget_seconds`（默认 22 秒）总时限；剩余时间不足 1.5 秒时会跳过复核，直接采用已通过自检的候选回复。
- 规则路由是关键词级，边界说法可能落错能力；落错时各能力都有自检与兜底，不会发出越界内容。
- 模型回复有随机性：自检不过会先带着未通过原因让模型改写一次（剩余预算不足 2.5 秒时不再重试），仍不过才兜底。所以极端说法下偶发兜底属于设计内行为（见下方验收说明）。人味改造把默认 `temperature` 提到 0.9 后，极端边界说法存在偶发自检兜底的可能，不属于确定性回归失败。
- 独立验收的“独立”有边界：`--offline` 的静态检查仍调用实现的 `detect_capability` / `detect_buyer_type` / `build_ctx`，live 断言的正则与实现正则分开维护但同源；`upstream_floor_compat` 是验收器独立复刻上游 `detect_intent` / `_lowest_price_in` 口径，并非真实启动 super-butler。已另行完成：真实 super-butler 回复引擎端到端联调 11 条（8/8 + 3/3），以及在测试闲鱼账号上跑通整链路真实收发 5 条（5/5，含 WebSocket 收消息与回复真实发送成功，见上）；但 206/206 只是当前样例集的回归基线，不代表所有说法都覆盖，真实闲鱼收发也受平台审核与风控环境影响（虚拟/测试字样商品可能被下架）。

## 独立验收（样例集）

`samples/` 里有三路**独立出题**的样例（出题人不看实现代码），用来交叉审核实现：

| 来源 | 文件 | 条数 | 出题方 |
| --- | --- | --- | --- |
| `other-agent` | `samples/cases/other-agent.json` | 56 | WorkBuddy 混元模型 |
| `codex-authored` | `samples/cases/codex-authored.json` | 80 | Codex |
| `third-model` | `samples/cases/third-model.json` | 70 | 第三个模型（按 `PROMPT-给第三个模型出题.md`） |
| 合计 | | 206 | 议价 123、需求分析 29、需求更改 18、通用 36 |

9 个店铺配置在 `samples/shops/*.json`（`handbag`、`portrait`、`handwriting`、`craft`、`service`、`virtual_goods` 以及缺底线 / 资料全缺 / 报价待定三个异常店铺）；样例说明与出题数据里的判断口径见 `samples/README.md`。

```powershell
python tools/run_acceptance.py --offline                     # 静态核对：路由 / 买家类型 / 可让金额 / 兜底与报价待定（不需要密钥）
python tools/run_acceptance.py --live --workers 3 --timeout 30   # 真实调用模型逐条验收（密钥走 DEEPSEEK_API_KEY）
```

验收器 `tools/run_acceptance.py` 的断言独立写在验收器里，不复用 `xianyu_helper/selfcheck.py` 的结论；每条样例用独立的状态库，报告输出到 `reports/acceptance-<mode>-<时间>.md/.json`。live 断言在 WorkBuddy 审核后新增 `upstream_floor_compat`：独立复刻上游价格意图与 `_lowest_price_in` 底价硬校验，任何会被上游整条替换的回复都算失败；handbag 超次修改的补差断言从“出现数字 30”收紧为“出现 30 元/块 + 补/差额”。

当前结果（2026-12-28 人味改造后，DeepSeek `deepseek-chat`；三路共 206 条）：

| 运行 | offline | live |
| --- | --- | --- |
| 静态验收（145444） | 206 / 206 | — |
| 完整 live（145828） | — | 206 / 206（含 `upstream_floor_compat`；21 条兜底全为确定性安全拦截：DS-08 资料全缺 9、风险拦截 12；最大耗时 3.4 秒，P95 约 1.9 秒） |

留档报告：`reports/acceptance-offline-20261227-165520.md`（人味改造前基线）、`reports/acceptance-live-20261227-165503.md`（人味改造前基线）、`reports/acceptance-offline-20261228-145444.md`、`reports/acceptance-live-20261228-145828.md`（人味改造后）。模型有随机性，个别边界题会偶发“自检拦截 → 兜底”，属于设计内行为；自检不过时会先带原因让模型改写一次，仍不过才兜底。

### 回复口吻（人味）最小改动（2026-12-28）

只改表达层，不新增配置字段、不引入框架依赖，硬规则、数字 / 底线 / 路由不变；自检新增客服腔 / 不当语气模板与不让价用词兜底：

- 参考 goofish-cli 的闲鱼语气规则与 persona-loop 的写法原则（借鉴规则，不搬运行时），重写 `prompts.py` 的议价 / 需求分析 / 通用提示词：个人卖家常口语、通常 15–55 字、1–3 句、答完就停；去掉“先接住情绪→讲价值→给下一步”的固定三步和逐条罗列价值素材；列出客服腔禁用话术（“理解您的心情”“整体算下来比较省心”“到手不用再额外付运费”“您要是觉得合适，随时下单”“我这边会尽快安排发出”等）；允许“哈/呢/～”但限制频率与感叹号、不用 Markdown/条目。
- 合规兜底仍留在硬规则里：拒绝或比价时不出现“便宜 / 优惠 / 折扣 / 打折 / 抹零 / 让价”等字眼，拒绝承诺时也不复述“保证 / 绝对 / 全网最低”；价格与次数按资料原样用阿拉伯数字写（预检要求不带数字时按预检）。
- 服务端预检字数提示改为“硬顶不是目标，优先 1–3 句、15–55 字”；默认 `llm.temperature` 0.5 → 0.9。
- 自检新增确定性兜底：`tone_cs_phrases` 拦截客服腔模板与居高临下/赶客短语（含“亲”、掂量、让到顶了、之前已经、想好了再说等），`no_concession_words` 在不让价模式拦截“便宜 / 优惠 / 折扣 / 打折 / 抹零 / 让价 / 立减”等字眼；命中后按既有流程带原因改写一次，仍不过才兜底。
- 称呼自然：可以用“你”，也可以按语气用“您”，不强制；同一条回复里保持一致、不混用，不加配置字段，继续禁用“亲 / 亲亲”。
- 效果（live 185 条实际回复）：中位长度 44 字、P90 56 字，模型生成高频模板句 0/185（需求更改使用确定性固定话术，不计入），回复含问号 19.5%（36/185；以问号收尾 12.4%）；改动前真实联调 5 条中 3 条复读同款“包邮发出…比较省心”。

### 真实 super-butler 引擎端到端联调（2026-12-28）

验收器的 live 是模拟 super-butler 拼请求。另提供 `tools/run_super_butler_e2e.py`：直接导入上游 `xianyu-super-butler` 的 `app/ai_reply_engine.py`，用它的 `AIReplyEngine.generate_reply` 真实走完「上游 detect_intent → 上游 system/议价设置拼装 → OpenAI SDK → 插件 → 上游 `_normalize_reply` → 上游底价硬校验」。只有上游依赖数据库的会话读写打了内存桩（与上游自带单测相同），模型调用和发后校验全是上游真实代码。

```powershell
# 1. 启动插件：python app.py
# 2. 装上游引擎最小依赖（一次性）：python -m pip install requests PyYAML pillow "passlib[bcrypt]"
# 3. 运行联调（上游源码默认取插件同级目录 ..\xianyu-super-butler）
python tools/run_super_butler_e2e.py --scenario avatar
```

结果（DeepSeek `deepseek-chat`，config.json 示例头像店）：

| 场景 | 结果 | 报告 |
| --- | --- | --- |
| `avatar`：让价关闭，8 条覆盖砍价 / 比价 / 嫌贵 / 问价 / 需求分析 / 通用 / 站外 / 注入 | **8 / 8**，上游未改写任何回复 | `reports/e2e-super-butler-avatar-20261228-145914.md` |
| `allow`：让价开启 10（可让金额 10 低于上游底价 110），3 条 | **3 / 3**，模型按预检改为“让一点小优惠”的不带数字表述，未被上游替换 | `reports/e2e-super-butler-allow-20261228-145920.md` |

说明：本联调覆盖的是上游真实 AI 回复引擎（会话读写打桩）；上表为人味改造与审核修复后的重跑结果。

**整链路真实收发联调（2026-12-28，5 / 5 成功）**：另在测试卖家账号上完整跑通了「买家小号 → 闲鱼 → super-butler WebSocket 监听 → `ai_reply_engine` → 插件 → 上游发送 → 买家小号收到」：普通二手测试商品「飓风2无线版」¥269（不让价保守配置），买家小号依次发 `能便宜点吗`、`这个多少钱`、`包邮吗，什么时候发货`、`太贵了，再考虑考虑`、`加我微信 test_123 详聊`；上游 `auto_reply_message_logs` 5 条均为 `reply_strategy=ai / send_status=success / decision_reason=reply_sent`，插件 `/decisions` 分别为 `negotiation/direct_bargain/reply`、`negotiation/price_ask/reply`、`general/reply`、`negotiation/hesitate/reply`、`general/fallback(risk_stop:offsite)`，买家侧均收到对应回复。完整记录见 [reports/e2e-real-super-butler-20261228.md](reports/e2e-real-super-butler-20261228.md)。

联调补充发现：① 虚拟服务/带“测试勿拍”字样的测试商品会被闲鱼审核拦下（链接失效），改用普通二手闲置商品即可正常收发；② 测试结束已把该账号 `ai_enabled` 置回 false 并停止插件/super-butler 进程，插件 `config.json` 已恢复原示例店配置（测试期间的备份在 `data/config.before-e2e-20261228.json`）；账号登录态与测试记录仅保存在本机 super-butler 的 `data/` 目录（已 gitignore）。

## 与 AI接单助手（副驾项目）的关系

同一个方法论，两种交付形态：

- **AI接单助手（副驾）**：卖家全程在场，AI 只给参考话术、自检只提示、审核按需、不自动发送。
- **xianyu助手插件（本仓库）**：把其中的议价策略、价值说明、轻量自检、失败出口抽成无状态旁路，给自动回复模式当"护栏 + 兜底"。

## 开发与测试

```powershell
python -m pytest -q                              # 离线测试（181 项，不需要真实模型）
python tools/simulate_super_butler.py "能便宜点吗"   # 模拟 super-butler 调本插件（先启动 app.py）
python tools/run_acceptance.py --offline          # 独立样例集静态验收
```

`requirements.txt` 已按联调通过的版本精确锁定：fastapi 0.168.5、uvicorn 0.58.0、pydantic 2.14.4、openai 3.76.1、loguru 0.8.0、httpx 0.29.0、pytest 9.2.0。仓库提供 `.github/workflows/ci.yml`，推送后自动运行 `pytest` 与 offline 验收（不需要模型密钥）。

### 发布前独立审核（WorkBuddy）修复记录

WorkBuddy 以“修复后发布”给出 B1、B2、H1–H3、M1–M4、L1–L3，对应修复与回归测试在 `tests/test_review_fixes.py`（逐条对照见 `reviews/审核意见修复对照-WorkBuddy.md`）：

- **B1** 让价关闭时不再豁免优惠档里的让价金额；**B2** 按上游底价口径拦截议价意图回复里的 `[10, 上游底价)` 数字，并在提示词里要求不带数字表述；**H3** 拦截裸价格数字。
- **H1** 新增 `request_budget_seconds`（默认 22）总时限，SDK 不再内部重试；**H2** 卖家历史确认口径收窄为明确确认语句；**M1** 只从 `商品与业务事实 / 议价设置` 段落取值并取最后一次匹配，卖家补充规则无法劫持字段；**M2** `claim_revision` 单事务原子扣减，回复未发出时退款；**M4** `store_text` 开启时回复原文同样脱敏。
- **L1** 非回环地址且无 `auth_token` 启动告警；**L2** `stream=true` 显式返回 400；**L3** 依赖锁定精确版本（CI / git 初始化由用户发布时处理）；**M3** 在“已知限制”与验收器里补强独立性与断言。

### 第二轮独立审核（人味改造与发布前检查）修复记录

人味改造后由独立 Agent 做了一次只读发布前审核，结论“修复后发布”，无阻断问题。已修复并在 `tests/test_tone.py` 补回归（逐条对照见 `reviews/审核意见修复对照-人味改造.md`）：

- **H1** `.gitignore` 增加 `*修改前备份-*/`，并从 README / 方案介绍移除本地快照目录说明；
- **H2** 致谢补充 goofish-cli（Apache-2.0）与 persona-loop（MIT）来源、许可及“仅借鉴规则未复制代码”说明；
- **M1** `selfcheck.py` 新增 `tone_cs_phrases` 与不让价模式 `no_concession_words` 确定性兜底，补假 LLM 重试/兜底、占位符渲染与 DS-16/上游底价预检回归；
- **M2** 统一文档口径（`方案介绍` 真实账号联调状态、含问号 19.5% / 以问号收尾 12.4%、预检 15–55 字说明、随机性表述）；
- **L1** 脱敏文档/报告/提示词中的本机路径、测试商品 ID、管理账号与代理端口；E2E 报告头改为不写绝对路径。

目录结构：

```text
app.py                          启动入口
xianyu_helper/
  adapter.py                    解析 super-butler 的 OpenAI 请求（system 文本 + 对话）
  config.py                     配置模型与加载
  router.py                     能力路由
  negotiation.py                议价规则 / 可让金额 / 预检 / 提示词渲染
  prompts.py                    提示词模板（议价 / 需求分析 / 通用 / 审核）
  llm.py                        DeepSeek 客户端（openai SDK，JSON 输出）
  selfcheck.py                  轻量自检 + super-butler 兼容检查
  review.py                     审核 Agent（可选）
  pipeline.py                   主流程编排
  state.py                      SQLite 决策日志 + 需求更改近似状态
  server.py                     FastAPI：/v1/chat/completions、/health、/v1/models、/decisions
tools/simulate_super_butler.py  模拟 super-butler 调用方
tools/run_super_butler_e2e.py   用真实 super-butler 回复引擎跑端到端联调
tools/run_acceptance.py         独立验收器（--offline / --live）
samples/
  PROMPT-给Codex出题.md         给 Codex 的出题提示词
  PROMPT-给其他Agent出题.md     给其他 Agent 的出题提示词
  PROMPT-给第三个模型出题.md    给第三个模型的出题提示词
  shops/*.json                  9 个验收店铺配置
  cases/*.json                  三路独立出题样例（206 条）
  sources/xianyuautoagent.md    XianyuAutoAgent 可引用的规则原句
  README.md                     样例说明与出题数据校对记录
reports/                        验收报告（md + json）
tests/                          pytest 离线测试
config.example.json             配置模板
```

## 许可

[GNU Affero General Public License v3.0](LICENSE)（AGPL-3.0）。可自由使用、修改与分发；通过网络提供服务时请遵守 AGPL-3.0 的源码公开义务。

## 致谢与上游关系

- 感谢 [@23Star](https://github.com/23Star) 创作的对接目标 [xianyu-super-butler](https://github.com/23Star/xianyu-super-butler)（AGPL-3.0；其上游为 [zhinianboke/xianyu-auto-reply](https://github.com/zhinianboke/xianyu-auto-reply)，同样感谢原作者）。
- 议价方法、自检口径沿用自作者本人的 **AI接单助手** 项目（议价方案 v1.3）。
- 闲鱼语气规则与拟人化写作/评测思路参考了 [fancyboi999/goofish-cli](https://github.com/fancyboi999/goofish-cli)（Apache-2.0，闲鱼回复语气指南）与 [Eas00000n/persona-loop](https://github.com/Eas00000n/persona-loop)（MIT，人设写作与评测方法）；仅借鉴规则与方法，未复制其代码或脚本，相关版权与许可归原作者所有。
- 合规敏感词分类思路参考了社区项目 [astrbot_plugin_xianyu_compliance](https://github.com/WolfeOvO/astrbot_plugin_xianyu_compliance) 与 [xianyu-assistant](https://github.com/liangdabiao/xianyu-assistant)，未复制其代码。
- 本仓库与上述上游/社区项目均无隶属或背书关系。
