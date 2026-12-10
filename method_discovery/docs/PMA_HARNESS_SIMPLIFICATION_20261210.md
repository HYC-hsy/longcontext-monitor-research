# PMA 四项工程改进

基线：`e30679bfd27fb02d78d9ea9a52f1d495e4425ff6`。本轮沿用当前 Claude 管理者、只传回执续接和既有 think 工具协议；核心提示词、四轮唤醒、八轮预测、历史保留策略及 Task 提醒消费不变。没有运行真实模型、Task、Docker 或原生评价。

## 改了什么

1. **续接协议独立配置。** 当前候选的 profile 可显式设置 `continuation_mode`，取值为 `receipt_only` 或 `legacy_text`，默认仍为 `receipt_only`。温度不再兼任协议开关。准备清单和 worker ready 记录实际模式。Responses 适配器目前只支持原来的文本续接，使用该适配器须显式选择 `legacy_text`，不再因为换模型而静默换协议。未配置 profile 的历史入口保留原协议。
2. **绑定实际 worker 环境。** frontend prepare 使用 `environment.paths.worker_python` 探测 Python、平台和已安装的 SDK 依赖版本；实际启动前及 worker 内部各核对一次。环境变化或缺少绑定时要求重新 prepare，不自动安装或升级。修复了解析解释器路径时跟随虚拟环境符号链接、误选基础 Python 的问题。公开归档新增 `pma_worker_environment_public.json`，只含环境元数据。
3. **区分历史预算与模型容量。** 原有历史字符预算和裁剪逻辑不变；日志明确其范围是 history、单位是序列化字符。同时记录完整 HTTP 请求字节数，以及 system、messages、tools 的序列化字符数。profile 声明的模型窗口和最大输出单独记录；未声明窗口保持 null。字符数不冒充 token 数，受保护历史超出内部预算也不冒充模型上下文超限。
4. **简化当前构造路径。** 当前管理者和传输适配器直接注入构造，不再先创建旧管理者/模型再替换。Claude profile 与重试行为集中在一个 `ClaudeManagerLLM`；Harbor 暴露 `call_once`，无需访问重试装饰器的内部 `__wrapped__`。离线假网关只在离线分支导入，真实准备/启动不再加载其历史实验依赖。

没有引入新的调度器、插件注册表或第二套消息协议。历史候选、原有类继承及审计包装保留，未进行全仓重写。上下文部分是口径修正和观测补全，不是新增 token 计数服务或硬截断策略。

## 验证

- `python -B scripts/check_pma_harness.py`：397 passed，50 subtests passed，0 failed，0 skipped。保留三项现有 Pydantic ReadOnly 警告。
- 覆盖实际 worker 事件通道、prepare/启动参数、环境变化拒绝、虚拟环境路径、两种续接模式、工具拒绝后恢复、完整 system 保留、重试、上下文保护和公开归档。
- 使用两题历史归档的 97 次请求离线构造，其中 62 次只传回执续接。基线构造器与本次构造器在同一套已验证 SDK 下生成的 SDK 入参及转换后请求体摘要 97/97 一致。网络已禁用，没有生成新模型响应。这不是两次真实运行的效果比较。
- 核心提示词/工具循环文件、历史裁剪策略文件和 Task 知识文件消费实现与基线逐字节相同；历史记录类只新增三项预算说明字段。
- 机器可读记录见 `pma_evidence_review/harness_simplification_20261210/validation.json` 和 `request_comparison.json`，均不含提示词正文、凭据或推理文本。

## 实验交接

1. 拉取本次提交，沿用已选模型和实验参数。当前 Claude profile 无须增加字段即可保持只传回执模式。
2. 使用正常 frontend 重新 prepare，确保 `environment.paths.worker_python` 指向真正用于实验的虚拟环境解释器。旧 manifest 没有 worker 环境绑定，不能直接复用。prepare 后再改依赖会被启动检查拒绝。
3. `requirements/pma-worker-constraints.txt` 提供本次 Python 3.12.13 离线验证环境的依赖版本约束，可配合正常安装使用；不是自动安装步骤，也不替代目标机器上的回归。运行身份绑定的是目标 worker 实际版本，并非强制所有平台复制本机环境。
4. 实验后核对 `worker_ready.json` 的 `manager_continuation_mode`、环境归档，以及 `pma_http_wire_public.json` 的 `request_check_status`、`request_size`、`context_budget`。正常请求应为 matched；缺少权威 token 计数时 `input_tokens` 仍为 null，不据此声称请求未超模型窗口。

以上验证支持工程行为保持一致，不证明提醒质量或任务成绩提高。此次未运行全仓历史候选测试，也未声称冻结了服务端实现或全部操作系统依赖。
