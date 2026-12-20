# F 版整体效果试验

检验接入完整机制能否提高强 Task 的原生得分，同时保留反向干预和额外开销的证据。10 题各做两对，顺序已冻结，共 40 次独立真实 Task。先做零模型预检，全部通过后才启动一次正式队列。这里没有运行结果。

## 两个目录各自做什么

- **运行目录**固定在 [540b3c46](https://github.com/HYC-hsy/longcontext-monitor-research/commit/540b3c465bacb5fcfe5902f9a1baadd5c31ad5e7)。A 和 B 均用这个 SHA。它的唯一父提交是 [原 F](https://github.com/HYC-hsy/longcontext-monitor-research/commit/d1814b276c188469209c185e8d83a7d40a255151)。原 F 的 GA-only 入口只允许旧 Task 模型，和 B 无法直接配对。兼容提交允许单独的 GA-only 使用同一 Opus 5 Task，保留 profile 校验。A 不启动管理者。两组都沿用原任务、完成协议及原生评价。F 的管理者提示词、think、记忆工具、送达逻辑均未修改。
- **材料目录**为当前 README 所在目录。用本目录文件准备实验，运行时请切换到上面的固定提交。材料所在分支还保留了后续版本的提示词。不要在该分支头运行，也不要把本目录加入运行目录或提供给模型。

在已有仓库中获取材料和运行目录的示例（PowerShell，首次执行，两个目标路径须尚不存在）。用交付给你的固定材料 SHA 替换占位符。先核对每条 git 命令成功。

```powershell
$delivery = '<交付的材料提交完整 SHA>'
$runtime = '540b3c465bacb5fcfe5902f9a1baadd5c31ad5e7'
git fetch --no-tags origin $delivery $runtime
git -c core.autocrlf=false worktree add --detach ../pilot-materials $delivery
git -c core.autocrlf=false worktree add --detach ../pilot-runtime $runtime
$kit = (Resolve-Path '../pilot-materials/experiment_runner/pma_overall_pilot_20261220').Path
Set-Location ../pilot-runtime
git rev-parse HEAD
git status --porcelain
```

如本机已有对应的干净工作树，可直接使用。稀疏检出时确保正式运行依赖和实验材料均已取齐。保持执行代码、题库和 Harbor 分离。工作树不包含本机私有 profile、模型密钥或题目镜像。

## 零模型预检

1. 将 [pilot.template.json](pilot.template.json) 复制到本机私有目录，命名为 `pilot.local.json`。只改 `dataset.source_git` 和 `environment` 中的本机路径，使用绝对路径。使用此前双模型真实任务的环境。Task profile 的容器名仍为 `native_claude_cc_vibe_opus48`，以其中实际的模型字段为准。管理者用对应的私有 `pma_model` 配置。两组都需要同一对文件做校验。不要把私有配置或输出目录放进 Git 或 Task 可见目录。
2. `ga_source` 和 `bench_root` 指向运行工作树内的 `GenericAgent-main` 和 `long_context_bench`。核对 Harbor 干净且为 `459ff6ec99417589b7f679d14ddf3b3f0ae4f1dc`。官方题库须能解析 `2fd12b88aafdd04a52c298e3940bcb189f9766d6`。核对 10 题镜像、资源和可用磁盘。准备阶段沿用已验证的宿主环境和依赖，尤其核对 worker 与 Harbor 的解释器。
3. 用本机既有的 runner Python 执行下列命令，`$private` 设为独立的本机私有目录。路径 `queue` 由 prepare 新建。每条命令成功再继续。不得指定 `--task`、`--method`、`--all-tasks` 等覆盖选项。

```powershell
$private = '<本机私有目录绝对路径>'
$cfg = Join-Path $private 'pilot.local.json'
$queue = Join-Path $private 'queue'
python "$kit/check_pilot.py" $cfg
if ($LASTEXITCODE -ne 0) { throw 'config' }
python -m experiment_runner plan --config $cfg --output "$private/resolved.json"
if ($LASTEXITCODE -ne 0) { throw 'plan' }
python -m experiment_runner prepare --config $cfg --output $queue
if ($LASTEXITCODE -ne 0) { throw 'prepare' }
python "$kit/check_pilot.py" $cfg --prepared $queue
if ($LASTEXITCODE -ne 0) { throw 'prepared' }
```

4. 对照 [排程](overall_pilot_order.csv) 和生成的 40 份 manifest。校验器读取配置和已有文件，不调用模型。它核对运行 SHA、条件、模型、续接方式、有效预算、题目资产一致性和已启动标记。A 的历史默认轮次是 300，实际生效值须和 B 一样为 uncapped。核对两组 Task 的原题、初始 system、工具、上下文管理、完成协议和原生验收，记录所有与方法开关相关的差异。零模型阶段核对可还原的配置和输入。真实出站信息要在运行中另行核查。不能确认同条件时先报具体缺项。
5. 固定 Task 为 `claude-opus-5`，管理者为 `claude-opus-5-5`，温度均为 1。公开字段列在 [check_pilot.py](check_pilot.py)。B 用原 F 的初始唤醒和后续每四轮唤醒、think 门禁、`receipt_only` 及原条件软提示。无额外模板。以 UTF-8 编码文本计算，管理者基础 system SHA-256 为 `01eaa8cbcd34c925f865007f46e15bd720e2d6a4f975823145f7d357b209873f`，软提示版为 `22287bada406fa26b1f9350eb8be1e2f44a8ab870e1a2b813277f7f1e3314136`。按实际请求核对，允许某次任务不触发软提示。

## 正式启动及异常

核对通过后在用户可见的长任务终端中执行一次，保留日志、队列目录和 run_id。使用上面已预检的同一配置和队列。启动时确认终端可见，避免重复启动。

```powershell
python -m experiment_runner run --config $cfg --output $queue
```

同一时刻只跑一项。每次从干净状态开始，库、会话、任务文件、容器和可写卷隔离。两臂采用同一依赖准备和缓存策略。A 用 `ga-only`，无附加管理者。B 用 `pma-predictive-read-context`，保留正式提醒投递和自然静默。不要自行追加请求或覆盖默认送达。

不补样、不择优。保留原始错误、超时、拒绝和清理结果。模板的 `on_slot_failure=continue` 沿用 runner 自带的隔离故障判定。只有符合既有条件的评价不可用会继续，其他阻塞按原门禁停下并报告。队列退出非零时逐项读 `selection_result.json`，区分已尝试、未开始和未知。不要删除 `run_claim.json`、跳过门禁、换配置或另开队列重跑。评价缺失填 unknown，完成评价后得到的 0 填 0。

## 交付

- 复制 [results.csv](results.csv) 在运行目录外填写，保持原 40 行，未开始也留行。每行保留运行 ID、原生分数及分项、执行与评价状态、失败或缺失原因、Task 轮次、管理者唤醒、实际送达、双方调用、时长、用量、费用和清理。无法核实的值填 unknown，A 未启用的机制计数为 0。记录计时边界、用量单位和计费币种。
- 按 [review.md](review.md) 冻结原生成绩。分别打包原生成绩与可见行为证据，使行为审计可先不看分数。保留配置和计划哈希、原生测试分项、可核验产物，双方逐次可见请求、工具调用和回执，B 的库、实际 system、think 工具调用、提醒原文和实际进入 Task 的坐标。也保留静默、未采纳、返工、已恢复和没有送达窗口的情况。凡未采集的层次明确标为 unknown。
- 只上传脱敏材料、逐文件 SHA-256 索引与运行事实到独立证据提交。对远端回读并给出完整 SHA 和固定链接。私有 profile、凭据、原始服务响应、私有推理及未授权公开的评价源码均留在受控本机。不得将本说明、排程标签或审计问题注入 Task 或管理者。

## 交付前已做的检查

本地运行了 23 个生产路径测试文件，共通过 423 项与 50 个子测试。另跑 F 的提示词断言和 Claude 双模型绑定，共通过 4 项。使用模拟题库、资产、镜像和测试 profile 走过 40 项 prepare，并对顺序、模型、续接、版本、条件、镜像和重复启动做拒绝测试。未调用真实模型。实验机仍需按上文完成真实预检。

另行核对旧 `test_model4_transport.py`，原始 F 和兼容提交同为 7 项通过、9 项失败（计入参数子项）。其中旧类名断言仍期望 `RemindFirstMemoryAgent`，历史 Responses 用例缺少显式 `legacy_text`。保留失败事实，未修改这些旧用例或改变本轮 Claude Messages 路径。
