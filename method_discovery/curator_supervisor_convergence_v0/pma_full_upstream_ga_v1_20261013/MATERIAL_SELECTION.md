# 管理者选材实验

在 `pma_predictive_read_context_v1` 的管理者 profile 里设置 `observation`。三组共用同一份代码、文档格式和工具协议，只改 `select_material`。

```json
{
  "observation": {
    "source_view": true,
    "independent_role": true,
    "select_material": "quotes"
  }
}
```

| 候选 | `select_material` | 入库 | 提醒 |
| --- | --- | --- | --- |
| A | `quotes` | 纯引用 | 纯引用 |
| B | `mixed` | 允许混排 | 允许混排 |
| C | `brief` | 纯引用 | 每次提醒可补充最多 32 个非空白字符 |

每次写入至少引用一处非空正文。混排可以在引用前后或其间插入普通文本，系统将其单独标为 `Manager note`。C 的上限仅供本次实验，按一次调用的全部补充合计，含标点。超限会返回失败，整次写入不生效，允许重新选择。省略 `select_material` 或设为 `false` 保持原有自由正文模式。旧版 `true` 配置及其 `title`、`focus` 接口请固定到 `9c448d29` 复现，新版会拒绝该配置。

## 保存和提醒

假设原任务的第一行是 `Keep one row per item.`。管理者在单独调用 `think` 后，用 `memory_add` 保存原题要求。

```json
{"content":"{{file:task:1:1}}"}
```

后续唤醒时，`memory_read({"bank_id":"knowledge"})` 直接读取本次运行的 `knowledge.md`，显示时添加行号。

```text
[knowledge.md] Earlier notes (total_lines=3)
1: ### task Original assignment, lines 1-1
2: > Keep one row per item.
3:
```

若近期工具回执 `[r8s4]` 的第二行是 `Rows: 1`，管理者可以在 `think` 后用 `send_reminder` 将它和早先的要求并列。

```json
{"content":"{{file:knowledge.md:2:2}}\n{{file:r8s4:2:2}}"}
```

## 数据路径

- [选材工具](material_selection.py)使用 [GenericAgent 的文件引用语法](../../../GenericAgent-main/ga.py#L248)，行号从 1 起且包含两端。工具只在已展示的材料中定位，按 [Task 的 file_read](../../../GenericAgent-main/ga.py#L284) 使用 CR、LF 和 CRLF 分行，保留原有行尾。引用只展开一次，原文里的引用不会递归执行。来源和许可见[轨迹阅读视图](OBSERVER_INPUT.md)。
- 入库可引用原题和本次新轨迹。提醒还可引用本次唤醒最后一次读到的 `knowledge.md`，支持多个不连续区间。节选中间一行也会保留来源标题。行首 `> ` 是 Markdown 引用标识。
- [MarkdownBank](task_knowledge_file.py) 由管理者单写，按顺序追加，原子替换文件。Task 通过现有只读挂载访问 `/run/pma-bridge/responses/knowledge/knowledge.md`。运行中只记录写入边界和时间等元数据。收尾时归档同一份文件并按写入边界导出 `memory.json` 供旧审计工具读取。旧模式继续发布原 JSON。

## 运行保护

三组每次唤醒共用以下上限。

- 入库和提醒的展开正文合计最多 30,000 字符，计入来源、补充文字和段间分隔。超限调用整体拒绝，不会扣减剩余量。可以缩小范围后重试。此限制只计本次新增材料，不裁剪原任务、历史库或工具回执。
- 连续三轮写入失败会终止本次唤醒。只有写入成功才重置这个计数，读库和 `think` 不会重置。选材模式默认最多调用模型 32 轮，显式指定的 `max_wake_rounds` 优先。异常唤醒沿用原有失败处理，未送达的提醒不投递。

## 离线重放

每次重放使用独立目录。用 `bank = MarkdownBank(response_dir, initial=entries)` 恢复切点前按序保存的 Markdown `MemoryEntry`，构造管理者时传入 `memory=bank`。若输入来自旧自由文本库，改用 `initial=legacy_notes(entries)`，由 [legacy_notes](material_selection.py) 把每条旧判断标作 `Manager note`。仅使用切点前已写入的记录。

`bank.knowledge` 提供只读快照。不要再用 `.knowledge.extend(...)` 初始化。启动前逐字核对原生 Markdown 快照和首次读库结果，旧自由文本转入的场景单独注明格式转换。

## 比较口径

保持模型、题目、唤醒间隔、工具前 `think`、前后脱节判断、八轮预测和送达流程一致。先看 A 与 C 在相同入库规则下，补充文字能否帮助 Task 用上旧信息。B 同时放开入库和提醒，单独比较 B 与 C 无法区分两处变化各自的影响。

逐次记录有效选材、缺失的限定条件、补充文字中的无依据判断、Task 后续取证或被带偏的行为，以及无效引用、超限拒绝和重试。原生结果另列。纯引用仍可能选错、漏选或引用 Task 自己的错误判断。

C 还要按整次唤醒合并看，检查是否拆成多条发送、是否用很短的补充直接给出无依据的结论。如果限制主要增加了重试，或只是把相同结论压短，就没有达到降低误导风险的目的。
