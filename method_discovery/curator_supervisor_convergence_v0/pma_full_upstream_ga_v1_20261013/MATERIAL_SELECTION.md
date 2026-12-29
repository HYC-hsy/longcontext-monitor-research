# 管理者选材实验

在 `pma_predictive_read_context_v1` 的管理者 profile 中设置下列选项。与 VR 对照时只切换 `select_material`，省略时仍按原方式写正文。这个选项需要 `source_view` 提供公开事件的来源。

```json
{
  "observation": {
    "source_view": true,
    "independent_role": true,
    "select_material": true
  }
}
```

保留原有唤醒频率、前后脱节判断、八轮预测和每次写入前的 `think`。管理者选择关联、顺序和范围。两种写入共用同一段展开逻辑，沿用原有的知识库和提醒队列。

## 保存和提醒

假设原任务的第一行是 `Keep one row per item.`，本次工具回执 `[r8s4]` 的第二行是 `Rows: 1`。首次可保存原题要求。

```json
{"title":"Row granularity","selections":[{"source_handle":"task","start_line":1,"end_line":1}]}
```

后来若 `memory_read` 在本次唤醒返回该条目 `[Abc12345]`，管理者可在一次 `send_reminder` 中把它与回执并列。

```json
{"focus":"What does each output row represent?","selections":["Abc12345",{"source_handle":"r8s4","start_line":2,"end_line":2}]}
```

- 原题和最新公开轨迹中标有编号的段落可以按行引用。行号从 1 起，包含两端。连续多行保留原有内部换行，不包含最后一行的换行符。结构化值标注为 JSON。框架信息和旧提醒留在观察上下文中。
- 保存只接受编号段落。提醒还可以按本次读库返回的 ID 带回整条记忆。已结束的观察窗口不能直接引用。任一选区无效，整个写入请求失败，可以按回执重新选择。
- 标题和问题由管理者撰写，分别限单行 80 和 160 个字符。来源保证可追溯，无法证明原记录中的说法正确，也不能保证标题、提问和选区公允。评估时仍需检查遗漏、错误前提和额外的上下文开销。
