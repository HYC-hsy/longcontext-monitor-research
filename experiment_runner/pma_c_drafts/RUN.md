# 实验线程指令

在指定提交的干净检出中，按 [sessions.csv](sessions.csv) 顺序串行完成全部 96 次隔离管理者重放。先做 42 次固定初稿 A/B，再做 54 次自然唤醒旧 C/A/B。两部分各自判读。不要运行 Task、原生评价或向 Task 发送提醒。不要补样、筛掉静默或重试整次唤醒。

使用原实验的 Python 3.12 worker 环境和受控私有 profile。保留仓库的 `experiment_runner`、PMA 目录和 vendor。profile 使用未附加 `observation` 的 `pma_model`，固定 `claude-opus-5-5`、温度 1、adaptive、high、8192 输出、receipt_only，沿用已有传输重试设置。保留版本、Python 环境、私有配置文件哈希。不要把凭据或实际 profile 放入仓库。

从仓库根目录在用户可见终端运行。先核实 HEAD 等于交付提交且工作树干净。在 PowerShell 中将下面三个环境变量分别设为 Python 可执行文件、私有配置文件和仓库外尚不存在的受控目录。预检失败立即停止。

```powershell
$Python = $env:PMA_WORKER_PYTHON
$ProfilePath = $env:PMA_STUDY_PROFILE
$OutputRoot = $env:PMA_STUDY_OUTPUT
$Study = "experiment_runner/pma_c_drafts"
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

每个位置使用新进程和独立目录，从该切点当时的库重新开始。脚本校验顺序表、各切点、基础和软提示版 system、历史初稿、首请求及出站一致性。工具错误、预算耗尽、静默都保留。若进程或 HTTP 核对硬失败，报告具体位置并保留原目录，禁止覆盖或自动补跑。

**计数口径**。固定初稿的工具回执中 `call_sequence=0` 是本地预置，按文件顺序与首请求中 `tool_use_id` 对齐。`complete.json` 的 `prefix` 单列这部分。每次唤醒的 32 轮预算包括预置调用。96 次共预置 228 轮，实际管理者逻辑请求最多 2,844 次，传输重试另计。自然唤醒没有预置。`calls` 只含管理者适配器调用，`attempts` 是能观察到的 HTTP 尝试。费用缺失记 unknown。

**先交付盲审**。只上传 `review/blind.json` 和 SHA-256，报告总体完成数、异常和出站核对状态。先不要公开 `PRIVATE_KEY.json`、初稿、样本对应顺序或可揭示分组的调用。盲审冻结后再交付映射和脱敏的逐次可见证据，包含实际 system、工具定义、可见请求与响应、预置与实际工具回执、前后知识库、最终隔离提醒、终止原因、出站核对、用量和耗时。保留原始响应、签名和任何私有字段在受控目录。上传后回读核对提交与哈希。
