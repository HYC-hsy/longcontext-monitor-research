# PMA 生产路径验证、出站核对与用量记录修复

基线：`528be2d493d4c559cfa55aec5bbf275a73ad6a66`。本轮只修工程审计的前三项，没有修改核心提示词、模型选择、温度、think 门控、续接文字、四轮唤醒、八轮预测、历史裁剪、提醒消费或结束策略。

## 改动

1. **当前生产路径的离线验证。** 宿主 `--fake-memory` 分支在每次提醒/写库前产生独立 think，沿用正式管理者的工具回执。温度测试的工具集合断言适配当前动态工具可用性。新增 worker + EventClient 回归，实际经过文件事件通道、初始化、四轮唤醒、提醒一次性消费、只读知识投影和最终落盘；不运行真实 Task。
2. **最终出站请求核对。** 在已有 HTTP 审计边界，将最终 Anthropic 请求与本次上层调用比较。核对完整 system 文本摘要、规范化可见消息摘要、角色序列、工具定义和原生调用/回执 ID。仅规范化 API 格式差异、相邻同角色消息与缓存元数据，不修改请求。正常请求原样转发；不一致或不可核对时记录原因并在 HTTP 发送前抛出审计错误，不生成修复提示或重试模型。
3. **响应元数据及公开归档。** 保留 Harbor 返回的响应 ID 和响应模型标识；审计兼容 Harbor `usage` 与 Responses 路径的 `provider_usage`，并标明来源。`estimated_cost_usd` 只表示适配器估算，`billed_cost_usd` 保持未知。没有用量时记录 null。公开归档新增这些字段与出站核对摘要，不增加请求正文、凭据或推理原文的公开范围。

出站比较使用当前管理者调用的上下文作用域，旁路 HTTP 和其他调用不会被套用这次请求的预期值。provider-private thinking 块不参与可见消息摘要，不声称核验了服务端内部推理或 opaque state。响应模型标识是提供商返回值，不是独立验证的服务端模型身份。

## 一条命令运行当前回归

在已有开发环境中执行，使用与实验 worker 相同的 Python 环境：

```text
python -B scripts/check_pma_harness.py
```

入口设置 LiteLLM 使用本地模型元数据表，运行 `pytest.pma.ini` 中的当前生产路径及共享协议测试。不会启动真实模型、Docker 或原生评价。历史研究候选的全仓测试不在该入口中；没有宣称全仓全绿。

## 验证

- 当前回归集合：281 passed，0 failed，0 skipped。三项现有 Pydantic TypedDict ReadOnly 警告不影响结果。
- 出站核对的负例涵盖 system 缺失/变化、回执缺失/变化、调用 ID 和参数变化、多加续接文本、工具定义变化；全部在发送前拒绝。
- 两题旧归档的 97 次上层请求重新经过当前构造器、Harbor 与真实 Anthropic SDK 转换；97/97 可见请求摘要匹配，其中 62 次是只传回执续接。只做离线转换，没有生成新模型回复，不是效果实验。
- 原来的五项温度断言失败已消除；生产 worker 的假模型完整完成两种保存模式的生命周期。
- 有用量、缺用量、Responses 既有用量格式及公开归档保留/脱敏均有回归覆盖。
- `episode.py`、模型配置、两个当前管理者实现、历史策略及 Task 提醒消费实现与基线逐字节一致。

详细机器可读摘要见 `pma_evidence_review/harness_top3_repair_20261210/validation.json`。

## 实验交接

拉取本次提交后重新 prepare，生成绑定新源码身份的运行；模型和实验参数沿用已选配置。新的 `memory_http_wire.jsonl` 应检查 `request_check_status` 与 `request_sent`：正常管理者出站应为 `matched` / true；blocked 请求没有 HTTP 响应，不算成功模型调用。其摘要也进入 `pma_http_wire_public.json`。

`memory_response.jsonl` 及 `pma_responses_public.json` 增加 `usage_source`、`estimated_cost_usd`、`billed_cost_usd`。不能把估算成本当账单，也不能把正常回归验证当作机制效果提升。本轮没有重跑任何真实任务。
