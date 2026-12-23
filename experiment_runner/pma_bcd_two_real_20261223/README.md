# B、C、D 三个版本的两题实跑

本轮只跑六次。观察早期选材和后期呈现能否在同一件事上相互补足。候选编号只用于实验记录，所有运行都用 `pma-predictive-read-context`，runner 内部均为 `condition=B`。不要把研究目的、版本名或审计材料发给模型。

| 候选 | 运行提交 | think 与提醒 | 八轮预测 |
| --- | --- | --- | --- |
| B | [896d6919](https://github.com/HYC-hsy/longcontext-monitor-research/commit/896d69190d96442d3feebc283ec669e7848c0af8) | 在原记录里划重点 | 预测未来想回查的问题 |
| C | [8dbc1790](https://github.com/HYC-hsy/longcontext-monitor-research/commit/8dbc1790c1408c457caf1f78c175a403a7e80eda) | 原读者视角 | 预测继续或重新审视工作时要依靠的细节 |
| D | [a7fba091](https://github.com/HYC-hsy/longcontext-monitor-research/commit/a7fba091f4b50859af5ee21f7af19db2168c1f6f) | 在原记录里划重点 | 同 C |

[历史 A 版两题](https://github.com/HYC-hsy/longcontext-monitor-research/commit/9a7c859de586ded7cd0eb45ad3cf585f7f2f0caf)只提供运行配置和历史背景。以 [schedule.json](schedule.json) 的完整 SHA、题号、顺序和绑定为准。分支为 `experiment/pma-f-judgment-context-engineering-20261222`。本目录所在的提交仅提供材料。

| 顺序 | 版本 | 真实任务 |
| --- | --- | --- |
| 1 | B | financial-document-processor |
| 2 | C | rstan-to-pystan |
| 3 | D | financial-document-processor |
| 4 | D | rstan-to-pystan |
| 5 | C | financial-document-processor |
| 6 | B | rstan-to-pystan |

## 零模型准备

1. 取完整实验分支历史。将本材料提交与三个运行提交分别检出到独立工作树。进入相应运行提交根目录，使用原实验环境。材料目录、输出与私有配置均放在运行工作树外。每次启动使用独立进程、干净环境、新的知识库和输出根目录。
2. 按题复制 [财务模板](templates/financial-document-processor.json) 或 [RStan 模板](templates/rstan-to-pystan.json)，只在私有副本替换 `CHANGE_ME` 路径。沿用历史 A 的两份本地 profile、运行环境和各题独立的离线原生评价依赖包。依赖目录应包含对应的 manifest.json 和 payload.tar。模型、镜像、数据集、Harbor、依赖清单和超时策略见 schedule.json。不得将两题合并到同一依赖包。
3. 每个序号单独执行下方前三行。N 为 1 至 6，PACK 为本材料目录的绝对路径，CONFIG 为对应私有配置，OUT 为该序号全新的输出根目录，MANIFEST 为 prepare 在 OUT 的单题子目录内生成的 manifest.json，其旁有 plan.json。替换尖括号占位符再执行。

```text
python -B "<PACK>/verify.py" <N>
python -m experiment_runner prepare --config "<CONFIG>" --output "<OUT>"
python -B "<PACK>/verify.py" <N> --manifest "<MANIFEST>"
```

[verify.py](verify.py) 读取 [SHA256SUMS](SHA256SUMS)，核对当前 Git 提交、文件树、实际导入的基础和条件软提示文本，以及准备完成的单题身份。镜像、依赖包内容和运行门禁沿用正式 runner 的检查。预检不通过先处理具体缺项，禁止替换版本或降级评价。

## 真实运行和归档

六份准备核对通过后，按表串行执行下方命令，沿用每次 prepare 的工作树、配置和 OUT。使用可见的后台终端，记录进程、run ID 与日志位置。核对本轮已有的启动记录，保留失败和中断，每格最多启动一次，不补跑、不按得分改变后续安排。保留原有请求级重试。若资源未清理或门禁不允许继续，先保留现场并报告。

```text
python -m experiment_runner run --config "<CONFIG>" --output "<OUT>"
```

- Task 为 `claude-opus-5`，管理者为 `claude-opus-5-5`，温度均为 1。保留每四轮唤醒、八轮预测、think、receipt_only、条件软提示与 Task 收到的原模板。逐次对照 [systems](systems/) 的两个允许文本，记录实际切换。Task 时间和轮数 uncapped，原生 verifier 时限用 official，财务 1200 秒、RStan 1800 秒。
- 上传独立的脱敏证据归档和逐文件哈希。保存每格的提交、run ID、实际配置与资产身份、可见请求、system、工具调用和回执、读写库内容、提醒原文及送达位置、后续 Task 行为、原生逐项结果与产物证据、异常、重试、时长、可得用量和清理结果。无评价记 unknown 并附原因。区分适配器记录与实采 HTTP 证据。凭据、私有配置、服务原始响应和私有推理不上传。
- 从远端回读核对提交、ZIP、CRC 和成员哈希。回报六行事实表及归档链接，语义判断留给[事后审计](review_only.md)。历史两题的 Task 事件跨度合计约 53 分钟。按同一量级六次约 2 小时 39 分钟，另计启动与评价，非时限。总费用未知。
