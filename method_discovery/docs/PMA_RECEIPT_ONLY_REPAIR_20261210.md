# 只传回执续接修复（2026-12-10）

基于执行提交 `1ed6945c19e7b876b32291d165c9a0620ee52285`，对应只回执归档 `b25d8739ab370513e97e1126fe5c1b82a2459592`。本轮只做请求构造和工具拒绝回执修复，没有调用模型、重跑任务或运行原生评价。

## 运行改动

1. `episode.py`：`prompt=None` 时仍以工具回执结束历史、不附加 user 续接句，但覆盖 Harbor 的 messages 时先加入本次完整 system（包括当次软提示），再带入全部历史。缺失或空白 system 会在进入 SDK 前报错。
2. `read_context_predictive_memory_agent.py`：合法 `send_reminder` / `memory_add` 缺少新 think 时，回执明确说明本次未执行、需要在最近一次读库或其他工具操作之后单独 think，再在另一条响应中重试仍需要的调用。不存在的工具报告 unsupported，不再把它描述为阶段限制。

工具许可、失败次数限制、提醒送达时点、成功操作不重放、唤醒频率、八轮预测及 soft guidance 触发条件都未修改。成功工具后仍只传回执；既有失败恢复文本保留。

`reminder_tool_memory_agent.py` 与基线逐字节一致；共享 read-context 模块中的全部提示词和工具 schema 常量也一致。实际提示词哈希：

- 基础 system：`6e6b806d9e777371a6eb540a022ed4b915f682b8284f14025c10e6193aee013c`
- 含软提示 system：`3151e36dcb7bb451aa9175d9fa1de572b9ee1add67e11832566d33af4455ce55`

## 验证

**223 项相关离线回归通过，无失败或跳过。** 覆盖正常续接、两个唤醒、保存后软提示、读库后许可失效、按回执恢复、单次执行/送达、失败唤醒不误投递、传输重试、历史与工具回执身份保持，以及 legacy 非 think 循环。

新增传输测试通过实际 `construct_upstream → profiled_call → Harbor → AnthropicConfig.transform_request`，逐次对照完整 system、工具定义和回执 ID/内容，而非只检查末条消息。SDK 响应由本地夹具提供，socket 网络被禁止。

扩大回归初次发现 5 个旧夹具失败，使用未修复的基线源码复现了同样的 5 处失败：3 个重试夹具仍把 send/add 同批发送且没有 think；2 个 HTTP 审计夹具没有初始化后来新增的 capture ContextVar。本轮同步更新夹具，保留原来的重试次数、只执行一次、不误送达与凭据不入日志等断言；没有为测试通过修改相关运行逻辑。

另将上一批实际归档的 **97 条宿主请求**逐条代入修复后的实际适配与 Anthropic 转换：

| 运行 | 请求数 | 只回执请求 | system 完整保留 | 历史回执与工具定义保留 |
| --- | ---: | ---: | ---: | ---: |
| 财务 `pma-4c48c0fbfe1046c1` | 47 | 29 | 47/47 | 47/47 |
| RStan `pma-36a8112caffa4e5d` | 50 | 33 | 50/50 | 50/50 |
| 合计 | 97 | 62 | 97/97 | 97/97 |

62 条只回执续接在转换后仍以 tool_result 结束，没有额外文本或空 user 消息。其余 35 条初始/错误恢复请求也完整保留当次 system。此项是离线请求构造复验，不是重新调用模型，也不把它称为历史服务端真实接收记录。

本机验证使用 Python 3.12、仓库内 Harbor 0.1.42 与 LiteLLM 1.113.1；没有改运行依赖声明。结构结果与源码摘要见 [验证摘要](../../pma_evidence_review/receipt_only_repair_20261210/validation_summary.json)。

## 复验方式

在已有 PMA/Harbor 测试环境中，将仓库根目录和 `method_discovery/curator_supervisor_convergence_v0/pma_full_upstream_ga_v1_20261013` 加入 PYTHONPATH，设置 `LITELLM_LOCAL_MODEL_COST_MAP=True`，运行：

```sh
python -m pytest -q \
  tests/test_receipt_only_transport.py tests/test_think_buffer.py \
  tests/test_think_buffer_host.py tests/test_predictive_tool_recovery.py \
  tests/test_reminder_tool_loop.py tests/test_claude_memory_retry.py \
  tests/test_predictive_native_history.py tests/test_manager_http_wire_audit.py \
  tests/test_observer_history_retention.py
```

对已经解压的只回执归档，可执行零模型请求检查：

```sh
python scripts/verify_receipt_only_requests.py /path/to/extracted/archive \
  --output /path/to/request_validation.json
```

实验线程直接使用本分支的修复提交，沿用原候选与配置即可，无需新增开关或修改提示词。真实模型是否按新拒绝回执恢复、提醒与整理质量是否改善，留给下一轮实验验证；本轮不作效果声明。
