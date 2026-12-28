# 管理者在什么地方开始替 Task 做判断

把之前的 43 次写入与交接实验和这次的 50 次观察实验合成一张[执行表](sessions.csv)。共 83 个独立进程、93 次管理者唤醒。没有 Task 接收、原生评价或真实得分。每格只跑一次，用于定位行为，不能给版本排总名次。

## 为什么改输入

1. **首醒的委托对象容易读错。** system 已说明分工，但首条用户消息里只有写给另一位 Agent 的完整原题，尚无该 Agent 的行动。32 次历史真实运行中，19 次首醒尝试了管理者四个工具以外的名称，后续为 3/211 次唤醒。包括占位符和读文件等不同情况，均被拒绝。9 次在首次 think 之前已发生。新实验分别测试明确委托和推迟首次模型调用。
2. **同一件事在日志里有多个副本。** 框架会把回执和工作便签带入下一次输入。保留原始审计账本有用，直接给模型看时会增加历史长度。财务 W8 的“10 JPG”在原批次出现 12 次，新视图仍有 5 次。原清单实际有 11 张。这个例子可以测试更早的清单能否留下来，同时检查模型有没有把反复出现的便签当作计数证据。
3. **旧旁注也会回到观察里。** 以前说过的话能说明 Task 有机会看到它。重复看见同一条话，无法证明话里的判断成立。只有前端实际附在本次输入末尾且与对应回合宿主返回值完全相同的内容，才单独标出来源。

第 2、3 点合在一个可替换的阅读视图 V。它按事件顺序显示回合、事件 ID、来源和内容。只在当前批内，把可核对的同一调用副本、相邻的框架上下文副本和同轮框架前缀换成引用。每次独立执行仍保留，即使输出完全相同。Task 的原话、工具请求与实际回执都在。程序不判断哪句话正确，也不按重要性过滤。V 同时改变长度、标注与排布，不能从 V 的变化单独推断哪一项起作用。

用[整体实验](https://github.com/HYC-hsy/longcontext-monitor-research/commit/b93e8ef861f29dd35e151d8a8e3dc49b05e1e402)、[三候选](https://github.com/HYC-hsy/longcontext-monitor-research/commit/fe31f376828e8f425d1eb7b439a7712ae87b5028)、[另两次运行](https://github.com/HYC-hsy/longcontext-monitor-research/commit/49ca98b08354c0a86fd1a4d4f653e2db44d3b408)、[前版](https://github.com/HYC-hsy/longcontext-monitor-research/commit/fbcd047ef1d06ebb041fd36d3e8e078dd0072931)和[旁注版](https://github.com/HYC-hsy/longcontext-monitor-research/commit/3bac984d5a6234c776ce6c284d30c9445c776f1e)离线核对。211 批中 7 批公开 JSON 无法解析，未重建。其余 204 批正文从 11,916,711 个字符降到 6,225,514 个，逐事件核对 816 份 Task 输出和 939 份独立回执的 content，均一致。最近两次运行能对回输入的 17 条旧提醒均已标出。字符数不含外层标签，不代表 token 或费用。

## 实现和对照

[生产路径](../../method_discovery/curator_supervisor_convergence_v0/pma_full_upstream_ga_v1_20261013/)的观察选项默认关闭。原题、原始轨迹协议、Task 请求构造、工具顺序、四轮唤醒间隔、八轮预测和评分门禁不变。没有额外的模型、裁判或每轮重复提示。仅后续真实运行候选可在私有 pma_model.observation 中选 start（original、brief、pinned）、source_view 或 independent_role。选项由本机宿主解析，配置摘要进入运行清单。隔离实验使用原始 profile，由[实验配置](plan.json)单独绑定各组，不能预设这些开关。

| 组 | 独立变化 | 实际比较 |
| --- | --- | --- |
| A | 原始旁注版 | 各段内部基线 |
| S / D / SD | 写库的停笔条件、直接写、两者同时 | [原 43 次设计](../pma_note_study_20261228/README.md)，D 与 SD 仍保留模型原生推理设置 |
| B | 首条用户消息先说明另一位 Agent 才是原题的执行者，委托管理者留好原题材料 | 与 A 比。文字跟受保护的原题一起保留 |
| P | 宿主固定完整原题，首醒零模型调用、零入库，W4 首次观察才调用 | 与 A、B 比 W4 结束时总效果。不足四轮即结束的任务无管理者调用 |
| R | 只改角色开头。用 Task 的判断和行动了解它在注意什么，保存和呈现即使改变判断也可用的材料 | 与 A 比，另看 VR 与 V |
| V / VR | 按来源展示，或在此之上加 R | V 与 A、VR 与 R 配对 |

[统一入口](launch.py)只用一个版本的适配器与审计代码。1–43 载入固定提交 8656d7f 的四份独立 vendor 源码，沿用原清单和哈希。44–83 载入 7ce974bb 的实现。实验目录所在的交付提交只新增实验材料。各组共用生产管理者的工具循环和传输审计，使用公开投影，模拟唤醒调用，不重建历史 HTTP 字节。公开包中的脱敏字段照留，轨迹解析后才做阅读投影。线上原始事件仍须通过协议校验。会话 1–43 的 vendor 只在实验副本加载，上一轮清单不用再单独跑。

| 会话 | 唤醒 | 输入与隔离 |
| --- | ---: | --- |
| 1–43 | 43 | 旧清单固定写者、12 轮后的统一读者和前缀对照。跨会话只传成功的完整库 |
| 44–51 | 14 | 财务、RStan 分别用 A、B、P、R 从空库开始。W1 到 W4 连续，P 从 W4 才调用 |
| 52–55 | 8 | 两题各用 A、V，W4 从相同原题锚点和原 W4 首次读库的 1 条记录开始。W8 保留本会话 W4 的自然历史和库，按生产历史预算裁剪 |
| 56–83 | 28 | 7 个固定现场各 A、V、R、VR。原题锚点、本批轨迹、当时的库，不带旧管理者对话。m 是唯一人工改写的库 |

## 准备与运行

在交付提交的干净副本中用原 PMA Python 3.12 环境。下列命令以仓库根目录为起点。inputs、copies 和 private 放在仓库外。copies 必须是未创建的新目录。原三个公开 ZIP 可复用，文件名和 SHA-256 见[原输入索引](../pma_note_study_20261228/plan.json)。缺包时脚本用 git show 从指定提交读取。浅克隆若缺历史对象，先取回该索引中的两个归档提交和[固定旧代码](https://github.com/HYC-hsy/longcontext-monitor-research/commit/8656d7f359ecda976367684284e2b0cef959aff4)。不在主工作树应用补丁。

```text
python experiment_runner/pma_observation_study_20261228/prepare.py <inputs> <copies>
python experiment_runner/pma_observation_study_20261228/launch.py --inputs <inputs> --copies <copies> --check A
```

把 A 依次换成 S、D、SD、new。五次预检都只用合成回复和本机 MockTransport，覆盖两种 system、真实工具回执、出站内容核对与隔离写入。预期匹配 132、42、28、28、288 次模拟请求。预检里给读者的合成条目不进入正式运行。部分 SDK 会打印 Provider List 提示，以退出码和最后的匹配数为准。

真实管理者重放须另行启动。每行一个全新进程，编号按 1 至 83 顺序串行。private 为本批独占目录，私有 JSON 顶层须有 pma_model，沿用 claude-opus-5-5、温度 1、adaptive/high、输出上限 8192 和 receipt_only。每醒至多 24 次逻辑调用，全批不超过 2232 次，HTTP 重试另计，时长和费用未知。

```text
python experiment_runner/pma_observation_study_20261228/launch.py --inputs <inputs> --copies <copies> --run-session <编号> --private <private> --profile <私有配置文件>
```

每个编号目录保留实际输入、公开响应、工具回执、出站核对、wakes.jsonl 中的前后库和隔离提醒。只有完整通过核对后才生成 complete.json。读者核对来源编号和写者结束库。若前置会话未完成，标记依赖缺失，不补库、不重抽。任何来源、版本、配置、出站或隔离不匹配立即停止并报告。模型自然沉默、工具拒绝、预算耗尽都如实记载。禁止把新生成的提醒投进固定的后续 Task 轨迹。历史上 Task 收到的原提醒照留。

按[盲审说明](review.md)交付。所有本机日志先脱敏。严禁直接上传 private、profile、服务原始响应、签名和私有推理。
