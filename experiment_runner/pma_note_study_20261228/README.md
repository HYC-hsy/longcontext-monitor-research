# 旁注的终点与显式草稿

问题很窄。管理者对问题的解释可能有误，后来的读者还能不能拿这份记忆重新判断？强制写一次草稿，对这件事有没有独立帮助？

这是一套离线诊断候选。生产入口、正式提示词、Task 和评价器都没改。两个补丁只在实验副本应用。一次实验共 43 次隔离的管理者唤醒，未在此提交中调用模型。

| 版本 | 写入目标 | 写入动作 | 副本补丁，按列出顺序 |
| --- | --- | --- | --- |
| A | 现行旁注版 | 显式草稿后写入 | 无 |
| S | 说明记忆何时写完 | 显式草稿后写入 | stop.patch |
| D | 现行旁注版 | 直接写 | direct.patch |
| SD | 与 S 相同 | 直接写 | direct.patch 再 stop.patch |

S 只在第二步末尾加一段。后来的读者能找回细节、看出原来是谁说了什么或实际观察到了什么，这条记录就写完了。即使问题还没解决，也可以停笔。

D 去掉单独的 `think` 工具、相应指令与一次写入的前置授权。保留模型原生推理设置。照旧一次回复只写一条、只用工具回执续接、完整保留 system、沿用同样的条件软提示和调用上限。旧的非缓冲模式会切去另一套提示词，所以不能直接用它。比较的是整套显式草稿流程，有工具可见性和回合数的变化，无法单独归因于某个词或内部推理。

## 输入与顺序

[plan.json](plan.json) 固定三个公开归档的提交、路径、哈希、切点及运行顺序。[systems.json](systems.json) 固定各组实际使用的两份源码和两种 system 的哈希，按 LF 文本核验。旁注版基线是 `171af6e3`，两题实跑提交 `7134c786` 中的管理者源码与它相同。

- 28 次为七个现场乘四组。九个真实切点来自财务、RStan 和 C4，另有一个在 C4 旧库上只改一处措辞的合成压力现场。题面和新轨迹不改。
- 12 次读者实验。早期四组各自自然完成唤醒。隔 12 个 Task 回合，固定用 A 读者，分别接收早期结束时的完整库。三条链都不补中间几轮的写入。
- 3 次读者对照。每条链再给 A 一次相同的晚期输入，只传早期唤醒前已有的库。不传新增记忆，保留旧信息。
- 全部使用脱敏可见输入。每次只保留原题锚点、本次原始轨迹与指定库。原轨迹中 Task 已见的旧提醒照留。管理者自己的旧对话和草稿不继承。这是在固定材料上控制输入的实验，不能称为原运行逐字重现。

## 零模型预检

在独立干净的工作副本中操作。每组以本清单所在提交为起点，关闭自动换行转换，例如 `git -c core.autocrlf=false worktree add --detach <新目录> <清单提交>`。在各自仓库根目录对表中补丁逐一运行 `git apply --check <补丁路径>` 和 `git apply <补丁路径>`。不要把 D 副本用于完整任务。

在能读到 plan 中三个归档提交的仓库根目录，用二进制方式把 ZIP 放进同一目录。也可直接下载对应固定版本的原始 ZIP，文件名不变。

```python
import json, subprocess
from pathlib import Path

kit = Path("experiment_runner/pma_note_study_20261228")
dest = Path("local-study-inputs")
dest.mkdir(exist_ok=True)
for src in json.loads((kit / "plan.json").read_text(encoding="utf-8"))["sources"]:
    data = subprocess.check_output(["git", "show", src["ref"] + ":" + src["path"]])
    (dest / Path(src["path"]).name).write_bytes(data)
```

用原实验的 Python 3.12 和 Harbor 环境。将本组副本的 `method_discovery/curator_supervisor_convergence_v0/pma_full_upstream_ga_v1_20261013/vendor/pma_89e5c0d/src` 放在 PYTHONPATH 最前，并加入它所属的 `pma_full_upstream_ga_v1_20261013`、仓库根目录与清单目录。各组用独立进程运行以下命令。

```text
python experiment_runner/pma_note_study_20261228/preflight.py <A或S或D或SD> <ZIP目录>
```

每组都应返回 10 个切点，含合成对照。脚本用模拟回执验证首请求、读库、条件提示、工具和续接。四组共用输入指纹应为 `1654299d1b16d65746dc6cc9b4c63610189216797fa867523e5b22062b97b480`。这一步不验证真实 HTTP 请求，真实运行时仍要逐次核对。

## 接到原实验线程

清单只提供现场构造器。沿用实验机已有的本地 profile、Claude 适配器、调用审计与脱敏打包方式。不要通过完整 Task 入口运行，它默认启用缓冲。每个 slot 启动独立进程，选对应组的副本，复用以下调用方法。跨进程保存 completed 时按数字恢复键。

```python
from types import SimpleNamespace
from manager_llm import ClaudeManagerLLM
from worker_main import install_transport_audit, install_http_wire_audit
from study import PLAN, load_cases, prepare_slot

async def one(profile, slot, zip_dir, completed, logdir):
    assert profile["model"] == PLAN["model"]
    llm = ClaudeManagerLLM(profile, temperature=1, explicit_temperature=True,
                           continuation_mode="receipt_only")
    agent, wake = prepare_slot(llm, slot, load_cases(zip_dir), completed)
    host = SimpleNamespace(_memory_llm=llm, _memory_agent=agent,
                           _research_candidate="pma_predictive_read_context_v1")
    scope = install_transport_audit(host, logdir)
    install_http_wire_audit(logdir, scope)
    result = await agent.process("", step_count=wake)
    bank = [(row.id, row.content) for row in agent.memory.knowledge]
    return bank, result
```

运行前创建该次私有 logdir。每次正常结束把返回的 bank 原样存为 completed[slot]，保留 result 中的逐条工具结果、未发送和隔离提醒。不要把结果送给 Task。每条链转移的是完整库，不能只传新增条目或回填历史晚期库。新条目按写入序号获得不含分组信息的固定 ID。读者对照由构造器直接加载前缀。

模型为 `claude-opus-5-5`，温度 1，原生 adaptive、high、8192 输出上限。每次唤醒最多 24 次逻辑调用，全批最高 1032 次，底层重试另计，费用未知。按 1–43 串行各一次。保留自然沉默和工具拒绝，禁止补抽。来源、system、分组、出站或隔离核对失败即暂停并报告。若某次唤醒未正常结束，标明失败和无法开展的依赖项，不得把半成品库传下去。

[判读口径](review.md) 只给审计者。不得把题解、评分标准或组别放进模型上下文。每一批先交随机盲号包和校验索引，再交完整脱敏证据和映射。不得上传密钥、原始服务响应、签名、私有推理或本机 profile。
