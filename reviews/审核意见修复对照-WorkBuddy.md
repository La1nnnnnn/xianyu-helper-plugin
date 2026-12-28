# WorkBuddy 独立审核意见 → 修复对照（2026-12-27）

审核结论：**修复后发布**。以下逐条记录修复方式、涉及文件与回归测试（`tests/test_review_fixes.py` / `tests/test_openai_api.py`）。

| 编号 | 审核意见 | 修复 | 回归测试 |
| --- | --- | --- | --- |
| B1 | 让价关闭时，`discount_phrases` 豁免让“优惠档里的让价金额”绕过自检 | `selfcheck.py` 不再用优惠档短语做豁免，`strip_negated_concession` 后直接识别让价金额/措辞 | `test_b1_off_mode_tier_phrase_with_amount_fails`、`test_b1_off_mode_tier_without_amount_still_ok` |
| B2 | 上游 `_lowest_price_in` 底价硬校验会整条替换含 `[10, 上游底价)` 数字的回复（如“已交付 60 多张”） | `textutil.py` 复刻上游 `detect_intent` / `_lowest_price_in`；`negotiation.py` 预检/提示词要求在议价意图下 `text` 不写任何阿拉伯数字，让价金额过小时改为不带数字的让价表述；`selfcheck.py` 议价/通用检查新增 `sb_floor_numbers`；`pipeline.py` 需求分析/通用/需求更改同样传入 `sb_floor`/`sb_price_intent` 并在提示词附提醒；改写重试提示明确“0-9 全部去掉”；`tools/run_acceptance.py` 新增独立断言 `upstream_floor_compat` | `test_b2_sb_floor_number_below_floor_fails`、`test_b2_sb_floor_check_only_for_price_intent`、`test_b2_precheck_allowance_unsafe_switches_to_no_digit_wording`、`test_b2_precheck_small_allowance_keeps_numeric_example`、`test_b2_generic_checks_sb_floor` |
| H1 | 超时最坏情况可叠加到 40 秒以上，超过上游 30 秒 | 新增 `llm.request_budget_seconds`（默认 22）；`pipeline.py` 在 `handle_chat` 建立统一 `deadline` 传给议价 / 需求分析 / 通用（含改写重试与审核 Agent），每次模型调用超时按剩余时间收敛，剩余不足 1 秒直接兜底 `request_budget_exhausted`，剩余不足 2.5 秒不再重试；`llm.py` 设置 `max_retries=0` 并接受 `deadline`，JSON 重试同样受总时限约束 | `test_h1_budget_exhausted_before_call_falls_back`、`test_h1_call_timeout_capped_by_budget`、`test_h1_no_retry_when_budget_too_low` |
| H2 | 历史回推正则以 `修改\|计入\|记入` 匹配过宽 | `pipeline.py` `_SELLER_USED_RE` 收紧为明确确认语义（记一次修改 / 计入包含的修改次数 / 第二次修改 / 修改次数已用完 等） | `test_h2_seller_used_regex_matches_confirmations`、`test_h2_seller_used_regex_ignores_non_confirmations`、`test_h2_history_fallback_counts_only_confirmations` |
| H3 | `forbid_price_numbers` / DS-05 漏掉裸价格数字（“价格 120”） | `selfcheck.py` 新增 `_PRICE_LIKE_RE` 并让通用检查同时拦截“与标价相同的裸数字”；DS-05 问价待定同样按此拦截 | `test_h3_price_like_phrase_blocked`、`test_h3_bare_price_number_blocked`、`test_h3_ds05_quote_pending_blocks_price_like` |
| M1 | 适配器正则整段 system 取首个匹配，卖家补充规则可劫持商品价格 / 优惠设置 | `adapter.py` 只从 `商品与业务事实` / `议价设置` 段落取值，并在段内取最后一次匹配；卖家补充规则单独提取 | `test_m1_seller_rules_cannot_hijack_facts` |
| M2 | 需求更改读-改-写非原子，并发会重复使用最后一次包含次数 | `state.py` 新增 `claim_revision`（单连接 `BEGIN IMMEDIATE` 事务内读余量、首次初始化并按历史扣减、扣 1）与 `refund_revision`（回复未发出时退回）；`pipeline.py` 改用 `claim_revision` | `test_m2_claim_revision_atomic_across_stores`、`test_m2_claim_revision_history_and_refund` |
| M3 | 验收独立性有限（静态调用实现函数、正则同源、extra_fee 只查 “30”），206/206 只是回归基线 | 验收器新增独立 `upstream_floor_compat` 断言；handbag 补差断言收紧为 `30 元/块` + `补/差额`；README“已知限制”明确写出独立性边界与“发布前建议真实 super-butler 端到端联调” | live 验收 206/206（0 条被上游底价校验替换） |
| M4 | README 说 `store_text` 回复也脱敏，实际 `reply_text` 存原文 | `pipeline.py` `_log` 中 `reply_text` 改为 `_mask(dec.text)`；README 同步写明商品标题按原文记录 | `test_m4_reply_text_masked_when_store_text_enabled`、`test_m4_reply_text_still_stored_when_no_pii` |
| L1 | 默认无 `auth_token` 且 `/health` 不鉴权 | `app.py` 在 `server.host` 非回环且未设 `auth_token` 时启动告警；README 说明 `/health` 无鉴权及暴露风险 | 人工检查（启动日志） |
| L2 | `stream=true` 被静默忽略 | `server.py` 对 `stream=true` 返回 HTTP 400 并说明只支持非流式 | `test_stream_true_rejected` |
| L3 | 依赖未锁版本、无 CI、未初始化 git | `requirements.txt` 按联调通过版本精确锁定（fastapi 0.168.5、uvicorn 0.58.0、pydantic 2.14.4、openai 3.76.1、loguru 0.8.0、httpx 0.29.0、pytest 9.2.0）；CI 与 `git init` 由用户发布时处理（未擅自初始化/提交） | — |

## 验证

- `python -m pytest -q`：**170 passed**（审核修复前 137，新增 33 项）。
- `python tools/run_acceptance.py --offline`：**206 / 206**（报告 `reports/acceptance-offline-20261227-165520.md`）。
- `python tools/run_acceptance.py --live --workers 4 --timeout 30`：**206 / 206**（报告 `reports/acceptance-live-20261227-165503.md`；21 条兜底均为确定性安全拦截：DS-08 9、辱骂 5、站外 4、违规 3；`upstream_floor_compat` 0 失败；最大耗时 3.5 秒）。
