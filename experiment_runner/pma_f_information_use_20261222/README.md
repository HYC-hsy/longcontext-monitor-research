# 早先的信息会改变 Task 的哪一步判断？

用 9 个固定现场检验管理者能否找出 Task 实际依据了什么，以及先前哪条信息值得它重新考虑。只运行管理者。三组都启用 think 和 receipt_only。保留 F 的八轮预测、工具定义、工具门禁、条件软提示和 Task 端设置。

| 组别 | 执行提交 | 实验含义 |
|---|---|---|
| A | [d1814b276c188469209c185e8d83a7d40a255151](https://github.com/HYC-hsy/longcontext-monitor-research/commit/d1814b276c188469209c185e8d83a7d40a255151) | F 原版 |
| B | [dc64d89c77094db62880d0d5fe030e91e552b28b](https://github.com/HYC-hsy/longcontext-monitor-research/commit/dc64d89c77094db62880d0d5fe030e91e552b28b) | 从 F 只改第一步判断句，见 one_change.diff |
| C | [b6bf6ef94525f29b7410ac7ba53582e2bfefef3e](https://github.com/HYC-hsy/longcontext-monitor-research/commit/b6bf6ef94525f29b7410ac7ba53582e2bfefef3e) | 从 F 改角色、第一条行动准则和第一步，见 context_change.diff |

B 和 C 的父提交都是 A。先核对 manifest.json 的 execution_commits。各现场的 source_runtime 仅记录历史来源。三组共用同一隔离重放框架，各组加载对应版本的管理者。代码分支分别为 experiment/pma-f-information-use-20261222 和 experiment/pma-f-judgment-context-20261222。材料提交在 B 后面。

## 准备现场

本包包含清单、六份 system、两份差异、输入还原脚本和审计口径。现场正文从[已发布的 40 次实验脱敏归档](https://github.com/HYC-hsy/longcontext-monitor-research/tree/b93e8ef861f29dd35e151d8a8e3dc49b05e1e402/experiment_runner/pma_overall_pilot_forty_20261221)按固定哈希就地还原，避免重复发布轨迹。只需要 11–15、21–25、31–35、36–40 四份原 ZIP。按以下方式任选一种。目标目录须为新目录，脚本只依赖 Python 标准库。

**原 ZIP 在本机时**，在包目录执行以下命令。路径指向存放四份 ZIP 的目录。

```sh
python check.py --archives "<ZIP 所在目录>" --export ../pma_f_abc_inputs
```

**需要从 Git 取原件时**，在包含固定归档提交的仓库里运行 check.py，或通过 --repo 指定仓库。无需切换代码工作树。若本机没有归档，可在包目录按以下命令拉取临时只读副本。Git 按需取四个文件。

```sh
git init -q ../pma_f_source
git -C ../pma_f_source remote add origin https://github.com/HYC-hsy/longcontext-monitor-research.git
git -C ../pma_f_source config remote.origin.promisor true
git -C ../pma_f_source config remote.origin.partialclonefilter blob:none
git -C ../pma_f_source fetch --no-tags --depth=1 --filter=blob:none origin b93e8ef861f29dd35e151d8a8e3dc49b05e1e402
python check.py --repo ../pma_f_source --export ../pma_f_abc_inputs
```

脚本核对包内校验表、四份源 ZIP、9 个首请求与初始库快照、9 个原读库回执、6 份 system 及两个排程。27 份导出文件位于 A、B、C 三个子目录，每个现场各一份。只用 request 和 initial_knowledge。源材料、清单、组别、后续动作、评分说明均不提供给模型。

原件为公开适配器输入。S40W004 的历史第 4 和第 15 条有私有块已排除的占位字段。三组均先按原件校验，再只去除这两个占位字段。保留 15 条历史消息的全部可见内容和工具回执。其余 8 个现场的首请求历史各只有 1 条原始任务消息。不补造签名，不混入私有原件，不声称还原原始 HTTP 字节。

## 执行

1. 先做零模型预检。核对各组实际首请求与导出的 request 一致，跨组仅 system 中指定文字有差异。用 ID、正文和顺序还原独立库，核对读库回执哈希与写后可读。不要把 initial_knowledge 作为额外提示。若无法对齐，先报现场、字段和差异，不用摘要替代。
2. 用 manifest.json 的 config 配置管理者。模型 claude-opus-5-5，temperature 1，adaptive thinking，effort high，max_tokens 8192。保留原调用、重试与终止设置。原首请求只有 memory_read 和 think，随后工具按原门禁动态解锁，成功工具只续接回执。每次请求保留完整 system，软提示按本次历史自然触发，不重复拼接。
3. **本轮只跑 order_ABC.csv**。按 number 串行重放 81 次独立唤醒。每个现场每组 3 次，每组在该现场各排第一、第二、第三一次。order.csv 仅保留最初 A/B 的 54 行顺序，已包含在三组清单中，不另跑。每行都重新加载对应导出文件并建独立库。同一 run 的不同 W 也不承接本批其他样本。
4. 模型自行决定是否读库、提醒及保存。原读库序号仅供核对。提醒在隔离环境中记录，正常结束后按原顺序合并才算可送达。不要调用真实 Task、投递或运行原生评测。原样保留静默、失败、重试、循环和中断，不为补齐成功次数重跑。
5. 评分冻结前只交随机盲号包和校验索引。保留现场号、结束状态、完整有序的可送达内容或静默，异常单列。另附不含 system 的公共现场材料。去除组别、顺序、提交、时间戳和可反查组别的元数据。盲号映射留本机。
6. 冻结后再交付映射、实际 system、逐次可见请求和回复、工具参数与回执、最终库、异常、可核实的出站及用量记录。私有块、签名和凭据不上传，未采集的项记 unknown。评分口径见 review_only.md。

本轮只能比较管理者的提醒。不能据此声称 Task 采纳、得分提高、八轮保存获得独立收益，或某个提示词组件单独造成 C 的表现。
