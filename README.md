# sage-attachment-sim

**同一个人、同一件事，换一种依恋方式，模拟用户会怎样理解聊天伙伴的话，又会怎样回应？**

本项目在 [SAGE](https://github.com/Tencent/digitalhuman/tree/989eb4c9d787f411abc0bbb68533f4f4a55f3f12/SAGE)（Sentient Agent as a Judge）的模拟用户上，加入四种成人依恋原型：安全型、焦虑专注型、疏离回避型、恐惧回避型。同一场景生成四个版本，人物、事件和对话目标完全相同，只改变依恋设定。四个模拟用户分别与同一个被测模型（NPC）对话，按 SAGE 的情绪分看 NPC 表现；配置里有评价模型时，再由不知道类型的评价模型根据公开对话判断依恋行为。

**基线结果**（10 个成人场景 × 4 类，加这 10 个场景的常规模式对照，NPC `openai/gpt-4.1-mini`，[reports/baseline_scores.md](reports/baseline_scores.md)）：同一个 NPC 的最终情绪分随依恋类型不同：焦虑专注型 89.5、安全型 87.8、恐惧回避型 83.1、疏离回避型 71.1（以场景配对的 Friedman 检验 p = 8.3e-05）；不加依恋的常规模式是 90.1。常规模式在 5 个 challenging 场景上扣分只占全部分数变化的 11%，SAGE 公开数据同样 5 个场景是 41%。两边的模拟器和 NPC 模型设置不同，不能据此归因，也不能直接对照分数（见“给团队的跑法”第 9 条）。

## 为什么在 SAGE 上做

SAGE 的模拟用户已经有人设、背景、对话目标和情绪分，每轮先评价 NPC 的回复、更新情绪，再说下一句。这正好是"同一句话为什么会被不同的人理解得不一样"可以显式建模的位置。

所以这里除依恋层外尽量照 SAGE 原版：提示词、输出格式和解析用原文，结束规则照上游代码（[D11](docs/DECISIONS.md)），场景是原文减去逐条记录的片段（[D14](docs/DECISIONS.md)）。原版里只有少数地方替所有人定好了依恋卡要管的事，例如某个情绪档位下“反复寻求对方的理解”、对主角“回避型性格”的解释、“被问才说话”，以及不许重复、不许转移话题；这些地方删去或加一条窄例外，逐条记录。

## 保留了什么，改了什么

| | 内容 |
|---|---|
| 与 SAGE 相同 | planning 与回复两段提示词原文（[sage_attach/sage_prompts.py](sage_attach/sage_prompts.py)），文字标签输出与原版解析；情绪初值 40、每轮 [-10, 10] 截断、Emotion-S/A/B/C/F 阈值；用户发言含“再见”或“拜拜”、或情绪到 100 或跌破 10 时结束，最多 10 次 NPC 回复，用满时最后一次不评分（[D11](docs/DECISIONS.md)）；NPC 聊天伙伴 system prompt；场景原文件（[data/sage/](data/sage/)，逐字节相同）里的人物、事件、隐藏主题、开场白和对话目的 |
| 依恋层 | 四张通用依恋卡（[data/cards/](data/cards/)）和每个场景四类各一段初始解释，作为“#依恋设定”进入 planning 与回复；提示词里怎样使用依恋设定的十几句说明，含再次确认、转移话题两条窄例外（逐条列在 `sage_attach/simulator.py` 的 `ATTACHMENT_EDITS`）；场景中替四个版本统一定好依恋反应的片段删去，逐条记录（[data/scenes/](data/scenes/)） |
| 与 SAGE 不同的运行规则 | 输出不合格时同一提示最多重发 5 次，原版不限次数（[D5](docs/DECISIONS.md)）；模拟器与 NPC 的模型设置没有改回原版，由团队跑时自己选（[D14](docs/DECISIONS.md)）；场景和原版一样是 200 个，其中 154 个成人场景跑四个依恋版本，46 个未成年人场景只跑常规模式（[D15](docs/DECISIONS.md)） |
| 另加 | 盲评（可选）与分数汇总；OpenRouter 三角色接入与逐次调用记录；直接使用完整 profile，不再按 ID 二次查找与随机回退；运行身份区分场景、依恋版本与 run；报告读取全部记录，无 100 条截断 |

## 方法：从场景到评价

```
SAGE 场景原文（减去列出的片段）+ 依恋卡 + 该类型的场景初始解释
        │ compile_variant（同一场景 → 四个版本）
        ▼
用户开场白（四版相同） ─► NPC 回复 ─► planning：SAGE 的五项分析，依恋设定进入解释 → 情绪变化
                                     ─► 回复：只把 Response 发给 NPC ─► NPC ……
        │ 每条 NPC 回复都经过 planning，只有用满回复次数的最后一条不评价，与 SAGE 相同
        ▼
公开对话 ─► 盲评（可选：anxiety / avoidance 两轴 + 两组专项辨别）─► 完成后再对照真实类型
```

**共同场景。** 154 个成人场景各一份 JSON，指向 SAGE 的一条原记录（`id`），列出删去的原文片段（`deletions`，每条写明规则号和理由）、四类初始解释，以及改写时留给负责人看的 `flags`。读取时由 `data/sage/` 的原记录减去这些片段得到 `player` 与 `scene`，`task` 与 `first_talk` 用原文。四个版本只在依恋卡和一段“场景初始解释”上不同。`tests/test_scenes.py` 检查场景与原文的关系和四版共同字段逐字一致。

**两个 suite 的目标。** 对话目的用 SAGE 各自的原文；隐藏主题照原文写在场景末尾。challenging 的对话目的后面加一句“倾诉的深浅和节奏按依恋设定决定”。依恋卡按 challenging 写，chitchat 里把卡中的“隐藏需求”换成“闲聊目标”，不给闲聊加求助任务。

**依恋进入 planning。** 沿用 PersMem 的思路：人格先影响回复之前的评价。两段提示词都是 SAGE 原文，在“#人物画像”后加“#依恋设定”小节（依恋卡与本场景初始解释，不写英文类型 ID），原句列出分析依据的地方加上“依恋设定”；planning 另加一段判断顺序：当前语境中的线索 → 依恋相关解释 → 调节与交流策略。输出仍是 SAGE 的文字标签：planning 是 `Content`、`TargetCompletion`、`Activity`、`Analyse`、`Change`，回复是 `Thinking`、`Origin`、`Change`、`Response`，只有 `Response` 发给 NPC。高 emotion 不强制亲近或深入倾诉，低 emotion 不强制指责。

**四类的核心区别。**

| 类型 | 焦虑 | 回避 | 主要解释与应对 |
|---|---|---|---|
| 安全型 `secure` | 低 | 低 | 说明需要、理解问题，接受合适支持并保留自主 |
| 焦虑专注型 `anxious_preoccupied` | 高 | 低 | 关注是否被接纳与回应，通过接近、解释和确认缓解不确定 |
| 疏离回避型 `dismissive_avoidant` | 低 | 高 | 关注自主，通过自足、有限披露和距离调节保持稳定 |
| 恐惧回避型 `fearful_avoidant` | 高 | 高 | 希望连接，同时顾虑暴露、依赖和受伤，按线索调节接近程度 |

**盲评。** 只在配置里有 `judge` 角色时进行，团队配置和基线都不评价。评价模型只看到公开对话，不看类型、人设、情绪分或 planning。先分别判断 anxiety、avoidance（low / moderate / high / 证据不足），每条都要引用用户原话并写反证，再映射到四类。两组最容易混的类型单独辨别：焦虑专注 vs 恐惧回避（不安之后是靠近求确认，还是同时防着暴露和依赖），安全 vs 疏离回避（都可能平静简短，区别在有合适支持时能否表达需要、接受帮助）。程序校验：

- 引用必须是用户消息的原文子串，不能引用 NPC；编号标错时，按原文在允许的用户消息里唯一匹配来纠正，并记录原编号（D9）；
- 支持证据只能来自本次新生成的用户消息，四版共同的开场白（index 0）只作语境；
- 只有激活度够、有重复机会、至少两条不同用户消息作证且两轴都是 low/high 时，才给出四类判断，否则记为 `insufficient_evidence`；
- 四类判断不确定时，两组专项仍可单独给出倾向（需新证据），作为观察记录；
- 发送给评价模型的内容另做类型标签泄漏检查。

## 快速开始

需要 Python 3.10 及以上，只用标准库。代码要用 `git clone` 取得，不要下载 ZIP：每段运行都记录所用的代码提交，不在 git 检出里时 `run` 和 `batch` 直接报错，需要跑对话的测试会跳过并写明原因。

```bash
git clone https://github.com/JL10897/sage_attch.git
cd sage_attch
cp .env.example .env          # 填入 OPENROUTER_API_KEY
python3 -m unittest discover -s tests          # 离线测试，不调用模型
python3 -m sage_attach run --run-name dev \
  --scene data/scenes/challenging_3f2d419c.json --type secure
```

默认配置是 `config/models_team.json`。一段对话最多 10 次 NPC 回复（约 28 次模型调用），约 4 到 5 分钟、0.03 美元。输出在 `runs/dev/<run_id>/`，打开其中的 `transcript.md` 即可看到对话和每轮内部评价。`runs/dev/` 不进 git。

## 给团队的跑法

用 SAGE 原指标（对话结束时的情绪分，初值 40）比较不同 NPC。和 SAGE 一样看全部场景：每个 suite 100 个，共 200 个。成人场景（154 个）各跑四个依恋版本，未成年人场景（46 个，依恋卡写的是成人）用常规模式跑（SAGE 原版提示词，不加依恋）。每个 NPC 共 154 × 4 + 46 = 662 段，不做依恋类型盲评。

**1. 准备，并决定跑不跑未成年人场景。** Python 3.10 及以上，只用标准库。

```bash
git clone https://github.com/JL10897/sage_attch.git
cd sage_attch
cp .env.example .env          # 填入 OPENROUTER_API_KEY
```

在配置里写明 `"include_minors": true` 或 `false`：要做和 SAGE 一样的整体对比，就选 `true`，46 个未成年人场景用常规模式（SAGE 原版提示词，不加依恋）各跑 1 段。配置里没写时，在终端里运行会在开跑前问一次，回答记进每段的 `config.json`；不是在终端里运行（例如放在后台或脚本里）就直接报错，不会替你选。

**2. 换 NPC 模型。** 复制团队默认配置，加上第 1 步的选择，改 `models.npc.model`（OpenRouter 的模型 ID）。模拟器设置所有 NPC 必须用同一套，否则不同 NPC 的分数不能放在一起比；默认的模拟器和 SAGE 原版不同（见第 9 条），要和 SAGE 的分数对照，先统一换成和原版一致的模拟器。

```bash
cp config/models_team.json config/models_team-gpt-4o.json
# 编辑 config/models_team-gpt-4o.json：加一行 "include_minors": true,
# 再把 "openai/gpt-4.1-mini" 换成要测的模型，例如 "openai/gpt-4o"
```

配置里没有 `judge` 角色，所以不调用评价，每段的状态是 `completed_without_judge`（模拟完成，未评价）。

**3. 跑。** `--run-name` 决定结果目录 `runs/<名字>/`，每个 NPC 用一个名字，例如 `team-gpt-4o`（`failed` 留给被替代的失败段）。要跑哪些场景由配置和 `data/scene_lists/` 里的清单决定，不用在命令里列场景：

```bash
python3 -m sage_attach batch --run-name team-gpt-4o --config config/models_team-gpt-4o.json --workers 8
```

`--workers 8` 表示同时跑 8 段，每段约 4 分钟。命令返回非零表示有段失败。失败的段保留完整记录（`result.json` 里有状态和错误）；把它移到 `runs/failed/`，在 `runs/failed/README.md` 记一行原因，再只重跑那一段：

```bash
# 依恋版：场景文件加类型
python3 -m sage_attach run --run-name team-gpt-4o --config config/models_team-gpt-4o.json \
  --scene data/scenes/<场景>.json --type <secure|anxious_preoccupied|dismissive_avoidant|fearful_avoidant>
# 常规模式：写场景 id，不写 --type
python3 -m sage_attach run --run-name team-gpt-4o --config config/models_team-gpt-4o.json --scene chitchat-<id 前 8 位>
```

**4. 结果在哪。** 每段一个目录 `runs/team-gpt-4o/<run_id>/`，先看 `transcript.md`（对话、每轮情绪变化与内部评价）；`result.json` 有结束原因、情绪轨迹和最终分，`calls.jsonl` 有每次调用的 token 与费用。

**5. 分数汇总。**

```bash
python3 -m sage_attach scores --runs-dir runs/team-gpt-4o --name team-gpt-4o_scores
```

生成 `reports/team-gpt-4o_scores.md`（和同名 `.json`），分开给出：

- 成人场景每类依恋的最终分（均值、标准差、最小最大）、以场景配对的 Friedman 检验；按 suite 和类型的每次回复平均变化、扣分次数及其占全部变化的比例、第 5 次回复后的平均分、结束原因（说再见及其中终分在 10 到 99 之间的段数、到 100、跌破 10、满 10 次回复）；按场景的明细；
- 未成年人场景常规模式的同样几张表；
- 全部场景的整体分数：每个场景权重相同，成人场景取四类最终分的平均，未成年人场景取常规模式的最终分，整体是全部场景分数的平均（按 suite 和合并各一行）。四类不全的成人场景不计入，并列出来；
- 结束原因按现行规则从对话记录重新判定（结束位置与记录不一致时报错，记录里的结束原因不同时列出）、模拟器重发次数、调用与费用；
- 加 `--sage-dataset <SAGE 公开结果目录>` 时，另给常规模式与 SAGE 公开数据在同样 challenging 场景上的对照（SAGE 公开数据只有 challenging；目录的取得见 [docs/SOURCES.md](docs/SOURCES.md)）。

一个目录里只能有一种 NPC 与模拟器设置，混放会报错；未完成的段会列出并不计入。

**6. 成人场景的常规对照（可选）。** 想看依恋层本身带来多少变化，可以在配置里写 `"adult_plain_control": true`，清单里的每个成人场景再用常规模式跑 1 段，`scores` 单独列一张表，不计入整体分数。默认不开。

**7. 基线。** `config/models_baseline.json`：NPC `openai/gpt-4.1-mini`，10 个成人场景（`data/scene_lists/baseline.json`）× 4 类，加这 10 个场景的常规对照，不跑未成年人场景。结果在 `runs/baseline/`，汇总表 [reports/baseline_scores.md](reports/baseline_scores.md)。10 段常规模式和 40 段依恋版分几次跑，代码提交不同，各段 `config.json` 记有提交号；chitchat-0149d272 的四个依恋版本在场景复查后重跑，旧的 4 段记录在 `runs/baseline_archive/`，不计入。这 50 段都出自结束规则改为照上游之前的提交，按现行规则复核过：没有一段在中间分数说“再见”或“拜拜”，结束位置和终分不变；4 段在到 100 的那句发言里说了“拜拜”，结束原因记为说再见（[D11](docs/DECISIONS.md)）。

```bash
python3 -m sage_attach batch --run-name baseline --config config/models_baseline.json --workers 8
python3 -m sage_attach scores --runs-dir runs/baseline --name baseline_scores \
  --sage-dataset .references/digitalhuman/SAGE/dataset/deepseek-v3-2024-1227_based_simulator
```

**8. 费用。** 基线 50 段：模拟器部分 1.08 美元（`deepseek/deepseek-v4.1-flash`，894 次调用），平均每段约 0.022 美元，按此 662 段约 14.3 美元。NPC 部分取决于模型，每段约 10 次调用，平均每次输入约 930 token、输出约 145 token；按模型单价估算：调用数 × (输入 token × 输入单价 + 输出 token × 输出单价)。`openai/gpt-4.1-mini` 的基线 50 段 NPC 部分是 0.23 美元。

**9. 注意事项。**

- 模拟用户的提示词、解析和结束规则除依恋层外照 SAGE 原版（[D14](docs/DECISIONS.md)、[D11](docs/DECISIONS.md)）。模型设置没有改回原版：默认模拟器是 `deepseek/deepseek-v4.1-flash`（默认带隐藏推理，temperature 0.7），SAGE 原版是不推理的 DeepSeek-V3。基线的常规模式就是 SAGE 原版提示词，在同样 5 个 challenging 场景上扣分占全部分数变化的 11.1%（5 / 45），平均最终分 85.6；SAGE 公开数据 18 个 NPC 模型合计是 41.2%（303 / 736）和 52.2，其中 gpt-4.1 是 46.7%（21 / 45）和 50.0。基线全部 50 段没有一段跌破 10，依恋版扣分占 9.0%（32 / 357），常规模式占 5.6%（5 / 90）。
- 和 SAGE 论文只比 NPC 的排名，不比绝对分数。模拟器模型和依恋层都与论文不同，分数尺度不同。

## 模型配置

[config/models_team.json](config/models_team.json)（默认配置）为实验角色分别指定模型，与开发本项目的 Agent 无关：

| 角色 | 当前模型 | 说明 |
|---|---|---|
| simulator（模拟用户） | `deepseek/deepseek-v4.1-flash` | DeepSeek 系列（SAGE 默认是 DeepSeek-V3）；SAGE 原版的文字标签输出 |
| npc（被测模型） | `openai/gpt-4.1-mini` | SAGE 原聊天伙伴 system prompt |
| judge（盲评，可选） | 默认不配 | 加上时只评依恋版，用 `sage_attach/judge_prompt_v1.md`，JSON 输出 |

换模型用 `--config` 指向另一份配置。`max_npc_turns` 控制每段 NPC 回复次数（当前 10）。配置里没有 `judge` 角色时不做盲评。`batch` 跑什么由配置决定：`attachment_scenes`（成人场景清单，每个场景四个依恋版本）、`include_minors`（是否用常规模式跑未成年人场景，没有默认值）、`adult_plain_control`（成人场景的常规对照，默认不开），见 [D15](docs/DECISIONS.md)。密钥只从环境变量 `OPENROUTER_API_KEY`（或本地 `.env`）读取，不写入任何记录。

NPC 与 judge 只对临时性故障（HTTP 408、429、500、502、503、504 和网络错误）重试，最多 2 次；judge 输出不符合协议时记为失败，不重试。模拟器输出不合格、内容为空或遇到临时性故障时，用同一提示重发，间隔 3 秒，最多 5 次（[D5](docs/DECISIONS.md)）；用尽后整段记为失败，不用默认值替代。NPC 返回空字符串时照常作为一次回复交给模拟器评价，报告单独计数。

## 输出怎么看

每段一个目录 `runs/<运行名>/<run_id>/`，`run_id` 由运行名、suite、类型（常规模式写 `plain`）、UTC 时间和随机后缀组成：

| 文件 | 内容 |
|---|---|
| `transcript.md` | 先看这个：公开对话、每轮 planning（SAGE 的四项分析与情绪变化）、盲评结论 |
| `result.json` | `condition`（`attachment` 带依恋设定 / `plain` 常规模式）、状态（`completed` 模拟与盲评都完成 / `completed_without_judge` 模拟完成、配置中没有 judge 所以未评价 / `api_error` / `parse_error` / `validation_error`）、结束原因（`goodbye` 用户发言含“再见”或“拜拜” / `emotion_reached_100` / `emotion_below_10` / `turn_budget`）、情绪轨迹、模拟器重发记录（`simulator_call_retries`）、NPC 空回复次数（`n_empty_npc_replies`）、完整盲评 |
| `public_messages.json` | NPC 和评价模型能看到的全部内容 |
| `private_trace.json` | 模拟器内部每轮 planning 与回复阶段 `Response` 之前的内容（Thinking、Origin、Change），NPC 空回复在这里标出，只供开发者排查 |
| `profile.json` | 本段实际使用的完整设定（场景 + 依恋卡 + 初始解释） |
| `config.json` | 模型、场景与依恋卡的 sha256、提示词文件 sha256、代码提交与未提交改动、来源 profile；这次运行的范围（`attachment_scenes`、`include_minors` 及其来源、`adult_plain_control`） |
| `calls.jsonl` | 每次模型调用（包括重发）的请求、实际返回模型、耗时、token 与费用 |

`reports/<name>.md` 是 `python3 -m sage_attach scores --runs-dir <运行目录> --name <name>` 对一个运行目录的分数汇总。

失败后重跑的段，原记录移到 `runs/failed/` 保留，作为最小复现（[D8](docs/DECISIONS.md)）。

## 开发与维护

```
sage_attach/
  sage_prompts.py  SAGE 的两段提示词模板与对话目的原文（逐字复制，带 sha256）
  simulator.py     两阶段模拟器（SAGE 原文加依恋层；原版解析与重发）
  evaluator.py     盲评协议：schema、引用校验、证据边界、分类映射
  judge_prompt_v1.md  盲评 rubric
  scenes.py        读取 SAGE 原记录与场景文件，生成四个依恋版本
  openrouter.py    三角色模型调用与调用日志
  cli.py           run / batch / scores
  scores.py        一个运行目录的分数汇总（scores 命令）
data/cards/        依恋卡（JSON 与中文说明）
data/sage/         SAGE 两个 suite 的场景原文件（逐字节相同）
data/scene_lists/  配置要跑的场景清单：成人、未成年人、基线
data/scenes/       154 个成人场景：SAGE 记录 id、删去的片段（规则号与理由）、四类初始解释、flags
tests/             离线测试
scripts/           复核与生成脚本，不属于运行流程
docs/              来源锁、上游许可、决策记录
```

- 新增或重做场景：用 skill [adapt-sage-scene](.claude/skills/adapt-sage-scene/SKILL.md)，一个 agent 按规则删句并写四类初始解释，另一个 agent 对照原文复核；产出用 `python3 scripts/check_scene_adaptation.py <产出文件>` 检查，不通过不能并入；并入后存为 `data/scenes/<suite>_<id 前 8 位>.json`，运行 `python3 scripts/list_scenes.py` 更新清单，再跑测试。
- 改依恋卡、提示词或评价规则：`config.json` 会记录对应文件的 sha256 和代码提交，结果可追溯到实验条件；改动原因写入 [docs/DECISIONS.md](docs/DECISIONS.md)。

## 来源

- **SAGE**：Zhang et al., *Sentient Agent as a Judge*, ACL 2026 Findings。[论文](https://aclanthology.org/2026.findings-acl.1905/)，[代码](https://github.com/Tencent/digitalhuman/tree/989eb4c9d787f411abc0bbb68533f4f4a55f3f12/SAGE)（MIT）。采用两段提示词原文、模拟闭环、情绪机制、场景数据。
- **PersMem**：[arXiv 2609.34372v1](https://arxiv.org/abs/2609.34372)。依恋先影响回复前的 appraisal。
- **The Attachment Index**：Demeocq et al., CLPsych 2026。[论文](https://www.pure.ed.ac.uk/ws/portalfiles/portal/671530359/DemeocqEtalCLPsych2026TheAttachmentIndex.pdf)，[代码](https://github.com/animeshprasad/llm_attachment_index/tree/7c276e92758ca470a81835fbaa1048906aaa4e69)（MIT）。同人物多依恋条件、两轴盲评、易混类型。
- **ECBench**：[arXiv 2608.13168v2](https://arxiv.org/abs/2608.13168)。附录 B、Table 9 的四类原型。
- **RQ**（Bartholomew & Horowitz, 1991）与 **Collins (1996)**：四类关系预期；事件解释、情绪与行为。

固定版本、下载命令与许可证见 [docs/SOURCES.md](docs/SOURCES.md)。
