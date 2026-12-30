# 管理者先选材再提交与历史回查实验

[执行指令](RUN.md) · [顺序](sessions.csv) · [冻结配置和哈希](plan.json) · [六个现场](cuts.zip) · [评分口径](REVIEW.md)

本实验检验管理者能否自己找到值得放在一起看的原文，在提交前改变用途，或找回早先没有保存的证据。没有 Task 续跑，不能据此判断提醒是否被采用或提高原生分数。

## 四组共用同一实现

基线为 [4cf413e](https://github.com/HYC-hsy/longcontext-monitor-research/commit/4cf413e54f19b384beaa727ce75e96c1417c6caa) 的 C。工程实现为 [92d82790](https://github.com/HYC-hsy/longcontext-monitor-research/commit/92d8279089c875953707e8ae4cfa04855bad5881)。两组开关在管理者 profile 的 observation 下，固定 `source_view=true`、`independent_role=true` 和 `select_material="brief"`。运行器自行填入，不改共享 profile。

| 清单代号 | 工作方式 | defer_commit | history_lookup |
| --- | --- | --- | --- |
| C | 原 C，直接写入 | 关 | 关 |
| A | 多轮选材，最后提交 | 开 | 关 |
| B | 原 C，增加回查 | 关 | 开 |
| AB | 多轮选材，同时允许回查 | 开 | 开 |

两种方式都保留原文入库、每条提醒最多 32 个非空白补充字符、每次唤醒最多 32 次管理者调用、展开新增材料总量 30,000 字符。提醒和保存均可多组。四臂不改变 Task 的轨迹格式、四轮切点或八轮预测跨度。上下文去重留作单独对照，不在本轮改变输入。

### 选材和提交

C、B 沿用先 think 再调用单个写工具的流程。A、AB 只向管理者提供 memory_read、select、finish。select 只接收 content，返回编号、出处和展开原文，可以继续查阅或另选。finish 必须单独调用，两个列表分别决定每组的阅读顺序。举例使用一段任务原文与一个工具回执。

```text
memory_read({"bank_id":"knowledge"})
select({"content":"{{file:task:1:2}} {{file:r8s4:1:1}}"})
finish({"save":[[2]],"remind":[[1,2]]})
```

编号在当前唤醒有效。两处都不采用时可直接 `finish({"save":[],"remind":[]})`。保存只能用选过的原文编号，不允许从知识库复制回库。提醒可以在编号之间穿插短注。初次只有任务描述时不能发送。先校验整份方案，任一组无效都不写库、不排队，允许使用原编号改选。有效方案通过 MarkdownBank 一次原子替换，保留各条独立 ID。提醒仍由外层决定是否实际送达，固定重放没有送达 Task 的路径。若模型只有普通文字且未提交，会收到纠正提示。超限、反复失败或未提交均单列。提交前中断会丢失草稿，直接写入组已成功的保存仍有效。

### 回查

B、AB 允许在原 memory_read 上加 `find` 和可选的 `page`。按字面匹配库和本次任务中此前见过的、可编号的公开原文。每页 20 条，返回带出处的片段。用 `{"bank_id":"r8"}` 打开以前第 8 轮的可引原文后，就能按原行号引用。允许直接打开知道轮号的早期工作。仅搜索命中不会把库外旧地址自动注册成可引材料。库中和早期原文里的同一记录可能同时出现。读取不到不是事实不存在的证据。

回查记录只在本任务管理者内，按原批次保留公开文本和来源，不读取任意路径、其他任务、服务端推理或未来轮次。记录占用随轨迹增长，打开一轮会展开那一轮的全部可引段落。保留角色标签并不证明材料本身正确。不能用“多查了几次”代替实际用途。

## 冻结现场

来自[原始脱敏归档](https://github.com/HYC-hsy/longcontext-monitor-research/tree/46a8e9128ecca134ec1f45fb3bf4dc082f6d2e8a)。每个独立现场只加载本身的 JSON。每次从原运行切点之前的成功入库正文和 ID 重建一份新的隔离库。真实任务首醒起始为空，固定切点保留原有历史，不能一律清空。没有带入目标唤醒的历史模型回复或之后的行动。

| 现场 | 首调用 | 先前条目 | 先前可回查原文段 |
| --- | ---: | ---: | ---: |
| 财务 W32 | 50 | 12 | 199 |
| 财务 W40 | 66 | 15 | 253 |
| RStan W12 | 11 | 2 | 59 |
| RStan W20 | 23 | 4 | 107 |
| RStan W28 | 41 | 7 | 159 |
| RStan W36 | 53 | 8 | 206 |

六个首请求中保留的管理者历史均只有原始任务锚点。原任务、近四轮提示、基线 system 和首轮工具按公开投影对齐。RStan 两个切点的脱敏路径影响重复参数识别，重建仅恢复已经显示的 copy_of 标记，并校验完整首轮提示。财务两个切点的公开读库回执把部分行末及下一行行号替换为 [PRIVATE_HOST_PATH]。使用同一归档的逐条正文恢复，冻结脚本只接受限定形式的掩码差异。plan 中 read 是重建读库哈希，public_read 是脱敏回执哈希。四组使用相同还原结果，材料未声称是历史 HTTP 原始字节。

原始 ZIP 的 SHA-256 为 `6a600936ff639b9da24744db4265f1dc6b8d2f5e7855bccdb5ffa9dfa70e6871`。已随仓库附带生成物。仅在单独复核时需要运行 `python freeze.py 原始ZIP路径`。以各成员正文的 SHA-256 核对重建结果，压缩器差异可能影响 ZIP 外层。

## 复用与验证

沿用[现有 PMA 和 GenericAgent 适配](../../method_discovery/curator_supervisor_convergence_v0/pma_full_upstream_ga_v1_20261013/OBSERVER_INPUT.md)、[选材解析器](../../method_discovery/curator_supervisor_convergence_v0/pma_full_upstream_ga_v1_20261013/material_selection.py)、[严格工具参数和 schema 生成](../../method_discovery/curator_supervisor_convergence_v0/pma_full_upstream_ga_v1_20261013/source_protocol_v2.py)、[知识库](../../method_discovery/curator_supervisor_convergence_v0/pma_full_upstream_ga_v1_20261013/task_knowledge_file.py)、[隔离重放 run_steps](../pma_observation_study_20261228/replay.py) 和生产出站核对。新增的是同醒选段、分组提交和限定来源的多处字面查找。GenericAgent [file_read](../../GenericAgent-main/ga.py#L284) 使用主机路径、只取首次命中及周围文本，因此没有开放给管理者。未引入其他执行框架、模型或依赖。

零模型检查中，生产回归 552 项及 50 个子测试通过。使用脚本化工具调用和模拟 HTTP 响应走完本清单，72 个位置、432 次管理者请求通过出站匹配，含错误提交后重新选择。按旧调用选段重组，27 份入库正文和 10 份提醒与此前归档一致。上述是工程证据，模型行为尚未测量。
