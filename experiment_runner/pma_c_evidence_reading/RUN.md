# 给实验线程的指令

请用本目录对应的固定提交，按 `sessions.csv` 串行完成 72 次独立管理者重放。每个现场四组各三次，每个现场的四组顺序按轮次交错。使用原来四组实验的管理者环境及原模型配置。只运行管理者，不运行 Task、原生评测或真实投递。不要改提示词、工具配置、切点和顺序，不因静默、异常或效果不理想而补样。

## 启动

从干净的固定提交根目录运行。保留完整 `experiment_runner` 及对应的 PMA 目录和 vendor，使用原实验的 Python 3.12 worker 解释器及依赖。同一终端下的 PATH 要有 ripgrep 的 `rg` 可执行文件，保存版本号。真实运行前核对 HEAD、工作区、模型和私有 profile 哈希。私有配置采用原 `pma_model` 结构，使用不含 observation 的副本，不修改原配置。固定 `claude-opus-5-5`、温度 1、adaptive、high、8192 输出、receipt_only。保持原有传输重试配置。每醒最多 32 个逻辑调用，72 醒上限 2,304 个逻辑调用。底层重试另计，费用及耗时以实际记录为准。

本目录的 `cuts.zip`、`plan.json`、`sessions.csv` 已准备完毕，不用下载历史包或另找切点。核对 ZIP SHA-256 为 `429a1009882a4d8ef62dd61dba30efc42b81ab694b3d54ece679db4e1cded71e`。顺序表按 LF 规范化后的 SHA-256 为 `ab3ca0628730a87e858b8c77596da4c8facc2d2bd9c23c88686f339bc532b826`。

在 PowerShell 中，先将下列三个环境变量分别指向原实验 Python、私有配置文件、仓库外一个全新且受控的结果目录。在用户可见终端运行，保留进程输出。

```powershell
$Python = $env:PMA_WORKER_PYTHON
$ProfilePath = $env:PMA_STUDY_PROFILE
$OutputRoot = $env:PMA_STUDY_OUTPUT
$Study = "experiment_runner/pma_c_evidence_reading"
git rev-parse HEAD
git status --short
if (!$Python -or !$ProfilePath -or !$OutputRoot) { throw "Missing PMA environment variables" }
if (Test-Path -LiteralPath $OutputRoot) { throw "Use a new private directory" }
if ((Get-FileHash "$Study/cuts.zip" -Algorithm SHA256).Hash -ne "429a1009882a4d8ef62dd61dba30efc42b81ab694b3d54ece679db4e1cded71e") {
    throw "Cut archive mismatch"
}
& $Python "$Study/run.py" --check
if ($LASTEXITCODE -ne 0) { throw "Preflight failed" }
foreach ($Row in Import-Csv "$Study/sessions.csv") {
    & $Python "$Study/run.py" --session $Row.session --profile $ProfilePath --private $OutputRoot
    if ($LASTEXITCODE -ne 0) { throw "Stopped at session $($Row.session)" }
}
& $Python "$Study/blind.py" $OutputRoot
if ($LASTEXITCODE -ne 0) { throw "Blind export failed" }
```

每个位置启动独立进程，使用全新目录和独立的切点前知识库副本。库中仅有当时已经写入的旧条目。不要把前一次写入带入下一次。让模型自主选择查阅方式、范围和次数。不能把审计标准、关键词、盲号或组别加入请求。保留所有工具拒绝、未查词、预算耗尽和静默结果。若硬错误中断，保留已产生的请求、回执和原目录，报告具体位置与已完成数量，不覆盖或自动重跑。预检不通过时不启动模型。

## 交付

逐次核对实际模型、系统提示、请求与工具定义、回执、终止状态、最终知识库和出站完整性。保留切点、版本、耗时和用量，缺项记 unknown。若原环境有旁路采集，按原有受控流程保存，不向公开包加入凭据、原始服务响应、签名或私有推理。

先仅交付 `review/blind.json` 和其 SHA-256，另报告总体完成数、硬故障和出站核对状态。不要发布 `PRIVATE_KEY.json`、运行顺序对应关系、原始工具过程或任何能对应到盲号的版本信息。完成评分冻结后，再提供映射与脱敏逐次证据，包括管理者的实际 system、工具定义、可见请求与响应、工具回执、前后库、提醒、出站核对及用量统计。不得将整个输出目录直接推送。上传后回读远端链接、提交号与文件哈希。
