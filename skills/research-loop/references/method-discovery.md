# 数学方法探索

在项目目录中给出科学问题、目标和硬约束。研究问题写清待估计量、数据来源和可接受的结论。可把原始研究说明、数据版本摘要和资源预算通过 `--context` 传入。目标还没有可靠的测量方式时，模型先设计评测并接受复核，再运行一个会给出有效数值但应被拒绝的对照方法。该方法意外达标时，流程退回修改评测。研究所需的真实数据无法取得时，应记录缺口以及恢复条件。

## 从问题开始

```powershell
python scripts/research_loop.py --cwd D:\Research discover start --study first --question "如何用两个相关的测量通道估计同一个物理量？" --goal "在保持无偏的条件下降低方差" --max-trials 8
python scripts/research_loop.py --cwd D:\Research discover next --study first
```

已有评测可以在 start 时传入 `--protocol <protocol.json>`。运行时安装在项目里时，入口路径为 `.agents/skills/research-loop/scripts/research_loop.py`。同一项目可用多个 study 名区分独立问题。

当前 Codex 会话读取 next 返回的任务、字段格式和 revision，按角色填入自己的推导或完整代码。将 JSON 通过 stdin 或 `discover submit --study first --revision N --file reply.json` 提交。next 返回 evaluate 时，调用 `discover evaluate --study first --revision N`。每次读回 next，直至终态。安装并登录 Codex CLI 的机器可运行 `discover run --study first --steps 24`，每个模型步骤使用新会话。可按本机可用模型指定 `--model gpt-6.2-astra --effort xhigh`。外部驱动可通过 `--driver` 接收 JSON 命令参数数组。驱动从 stdin 读取任务，向 stdout 输出一个 JSON 对象。再次运行可接续上一次的进度。MCP 工具 `research_method_discovery` 支持当前会话的逐步操作，submit 直接传 response 对象。

## 每轮产生什么

| 环节 | 留下的证据 | 如何决定下一步 |
| --- | --- | --- |
| 数学抽象 | 可观测量、未知量、目标函数、约束、假设、至少两条思路与区分它们的测试 | 有现成评测则进入推导，否则先设计和审核评测 |
| 推导与复核 | 命题、推导步骤、适用域、方法、定量预测和反例条件 | 尝试独立推导与边界检验，有实质疑点则返回，保留原尝试 |
| 实现与开发实验 | 从推导得到的代码、哈希、评测输入、标准输出和错误日志 | 实测与预测冲突则分析失败，结合观测选下一项能区分原因的实验 |
| 最终确认 | 同一个候选和基线在预留条件上的指标、门槛和协议哈希 | 全部达标才标记 validated_for_protocol；确认失败时有预登记的备用面板可继续探索，否则结束本轮研究 |

`discover report` 输出数学模型、每个分支的父候选、推导、诊断、实验数值、文件位置和结论范围。若实验推翻最初的建模假设，可在 diagnose 附上 revised_frame。原始问题与评测保持固定，各版数学表述均可追溯。只读 `resume --read-only` 会标出项目中已有的研究。候选数耗尽会标记 budget_exhausted。缺数据或缺可验证前提时可提交 blocker、evidence、needed；补齐证据后用 `unblock --revision N --resolution "…"` 恢复。测量基础设施故障可根据日志修复后重新运行开发实验。确认实验中断会消耗该面板。没有备用面板时，本次结论为 inconclusive。

## 评测接口

一个可执行示例位于源码仓库的 `examples/correlated_channels/`。以下字段组成评测协议。各路径相对于 protocol.json，使用本机可信的评测代码。候选程序继承执行器权限；处理外来代码或未公开数据时，将执行器置于适当隔离的研究环境。

```json
{
  "interface": "提交 candidate.py，按协议读写 JSON",
  "evaluator": "evaluate.py",
  "math_checker": "check.py",
  "math_scope": "这里说明有限测试的覆盖范围，或形式化证明器验证的具体命题",
  "panels": {"development": "development.json", "confirmation": "confirmation.json"},
  "metrics": {"loss": {"direction": "min", "target": 0.7, "min_gain": 0.1}},
  "inputs": ["dataset-manifest.json"],
  "timeout_seconds": 120
}
```

阈值由实际问题决定。min_gain 是与同条件基线比较的绝对改变量。研究以随机样本衡量改进时，应在评测器中定义重复测量、误差或置信界，把需要达标的量登记为指标。协议哈希涵盖声明的文件。使用大型数据的清单时，评测器应验证清单与实际数据一致。可选 confirmation_reserve 接受其他预登记面板的文件名列表。每块确认面板只用一次；前一块未达标时，后续模型只获得是否通过，下一候选使用全新的预留面板。复核任务只展示确认清单的结构与哈希，不展示内容。在同一会话生成题目和候选时，出题者可能记得数据。若研究需要盲测，应由独立来源提供预留样本，并隔离评测与开发环境。所有面板文件内容必须不同，科学上的独立性还要通过样本、种子、天区或观测批次的选择建立。

评测器读取 stdin 中的 JSON。candidate 是候选目录的绝对路径，panel 是本次面板数据，phase 指定 development 或 confirmation。评测器负责运行候选，独立计算指标，输出 `{"candidate":{"loss":0.5},"baseline":{"loss":1.0}}`。可添加 observations 数组或对象，记录导致失败的分层结果、残差或反例。候选本身出错时返回 candidate_error，评测基础设施故障使用非零退出码。工具重新检查源码、协议及每项数值和门槛。可选 math_checker 接收 candidate 和 derivation，返回具名布尔 checks 及说明 detail。模型评论、数值检查和形式化验证产生的证据应按各自的范围解释。

## 设计依据

- Aletheia 将提出证明、检验论证和按反馈修订分开，适合组织数学子问题的复核。[Towards Autonomous Mathematics Research](https://arxiv.org/abs/2602.10177)
- AlphaEvolve 用可执行评测器筛选程序，保存候选以供后续探索。[AlphaEvolve](https://deepmind.google/blog/alphaevolve-a-gemini-powered-coding-agent-for-designing-advanced-algorithms/)
- The Agentic Scientist 从可验证目标出发，以实际实验、基线对比和消融分析组织研究。[The Agentic Scientist](https://sakana.ai/agentic-scientist/)
- GPT-6.2 的官方指南强调清楚给出目标、评价标准和项目约束。[Prompting GPT-6.2 in Codex](https://learn.chatgpt.com/guides/prompting-gpt-6-2-astra)
