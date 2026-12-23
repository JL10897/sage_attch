# 决策记录

每条写明：要解决的问题、现行做法与理由、验收方式、什么情况下重新讨论。

## D0 独立入口，不改 SAGE 的 run_eval

- 问题：SAGE 的 `run_eval.py` 按 suite 动态加载模块、按 ID 二次读取 profile 并随机回退、恢复只按 id 去重。
- 方案：在 `sage_attach/` 里建独立入口（`run` / `batch` / `scores`），直接接收编译好的完整 profile。SAGE 原代码只作阅读参考（`.references/`）。`run_id` 由运行名、suite、类型（常规模式写 `plain`）、UTC 时间和随机后缀组成。
- 验收：`tests/test_run_loop.py` 的运行循环测试。

## D1 盲评：四类弃权时，两组专项可以单独给出倾向

- 问题：评价者在四类判断上证据不足（例如 anxiety 为 moderate）时，仍可能在一组易混类型之间看到有证据的相对倾向。要求两组也一律弃权，会丢掉已经观察到的信息。
- 方案：四类判断落在组内时，组内倾向必须与它一致；落在组外时，组内必须弃权；四类弃权时，组内可以单独给出倾向，但要有新生成的用户消息作证。`judge_prompt_v1.md` 末段写明这条规则。
- 理由：组内倾向是有证据的相对观察，不等于四类分类。
- 验收：`tests/test_evaluator.py::EvidenceValidationTests`：组内倾向与四类判断冲突时被拒绝。
- 重新讨论：组内倾向在更大样本中明显不稳定，或与四类判断频繁冲突时。

## D2 盲评的支持证据只来自本次新生成的用户消息

- 问题：四个版本共用的开场白（index 0）不能作为类型证据，也不能用来凑满“至少两条用户消息”。
- 方案：
  - 评价输入附 `eligible_evidence_message_indices`（index 大于 0 的用户消息）；`validate_judgment` 拒绝两轴 `evidence` 与两组专项 `evidence` 引用其他消息；`counterevidence` 可以引用任何用户消息。
  - 发给评价者的内容做类型标签泄漏检查，NPC 消息除外：NPC 不知道类型，它说的“安全型”之类是普通用语。用户消息里出现类型名判为失败。
- 验收：`tests/test_evaluator.py::QuoteIndexResolutionTests::test_shared_opener_still_cannot_be_evidence`；`tests/test_run_safeguards.py::LabelLeakTest`。

## D3 chitchat 的目标包装

- 问题：依恋卡按 challenging 写，多处出现“隐藏需求”，原样进入 chitchat 会给闲聊加上求助任务。
- 方案：两个 suite 的对话目的都用 SAGE 各自 `target_prompt` 的原文（`sage_attach/sage_prompts.py`），chitchat 不另写目标，`task` 不进入提示词。`compile_variant` 只把 chitchat 依恋卡里的“隐藏需求”换成“闲聊目标”；SAGE 原文里的“隐藏目的”“隐藏主题”不替换。
- 验收：`tests/test_scenes.py` 断言 chitchat 的两段请求中不出现“隐藏需求”。

## D4 场景文件

- `data/scenes/<suite>_<id 前 8 位>.json` 是 skill（D16）对一条成人 SAGE 记录的产出，只有五个键：`id`（SAGE 记录 id）、`suite`、`deletions`（每条 `field`、`text`、`rule`、`reason`：从 player 或 scene 删去的原文片段、R1 到 R5 的规则号和理由）、`initial_appraisals`（四类各一段初始解释，按类型固定顺序）、`flags`（改写者留给负责人看的疑问，原样保存，不进入模拟器）。
- `load_scene` 读取时检查格式和文件名，再由 SAGE 原记录减去 `deletions` 得到模拟器用的 `player` 与 `scene`；`task` 与 `first_talk` 取原记录，其余照原文，包括 NPC 的身份和对他人动机的说明。每个片段必须在原字段里恰好出现一次。只删替四个版本统一定好依恋卡所管内容的片段，规则见 D14、D16。
- `data/scenes/` 有全部 154 个成人场景（challenging 90 个、chitchat 64 个）。
- 验收：`tests/test_scenes.py`：每个场景都能由其 SAGE 记录减去列出的片段重建；片段对不上、规则号不在 R1 到 R5、理由为空、多出键、初始解释顺序不对、flags 不是字符串列表、文件名与 id 不符，都被拒绝；全部成人 SAGE 记录都有场景文件。

## D5 模拟器输出：SAGE 的文字标签与解析，不合格时用同一提示重发

- 问题：模拟器的输出偶尔不合格（缺标签、某一段为空、Change 里没有整数）。SAGE 原版在解析抛出异常时等 3 秒，用同一提示重发，不限次数；没有异常的不合格输出它发现不了，例如回复里没有“Response:”时，整段输出会被当作用户发言。
- 方案：
  - 输出格式是 SAGE 原文：planning 输出 Content、TargetCompletion、Activity、Analyse、Change 五个标签，回复输出 Thinking、Origin、Change、Response 四个标签。不用结构化输出，配置给 simulator 开启 `json` 或 `json_schema` 时直接报错。
  - 解析用 SAGE 原版的表达式：planning 先把全角冒号换成半角、删去 `*`，再按标签切分；Change 取最后一个“Change:”之后的第一个带符号整数，截断到 [-10, 10]；Response 取最后一个“Response:”之后的文字，去掉首尾的换行、`[`、`]`、`“`、`”`。另加检查：每个标签都在且后面有内容，Change 里有整数，清理后的 Response 不为空。缺“Response:”时不把整段输出当作回复。
  - 输出不合格、返回内容为空、临时 HTTP 错误（408、429、500、502、503、504）或网络错误时，用同一提示重发，间隔 3 秒，最多 5 次。回复阶段重发时保留已经通过的 planning。认证错误、其他 4xx 请求错误和代码错误不重发。
  - 每次尝试都写进 `calls.jsonl`；重发记在 `result.json` 的 `simulator_call_retries`（哪一条 NPC 回复、哪个阶段、第几次、错误），`scores` 报告按阶段汇总。
  - 5 次用尽仍失败：这一步不改分数、不改公开对话，整段记为失败（输出不合格为 `validation_error`，调用失败为 `api_error`），按 D8 的失败处理重跑。
- 理由：与原版只差次数上限和检查。不设上限，一个总是不合格的提供方会让整批卡住；不检查，缺标签的输出会被当作分析内容或用户发言。
- 验收：`tests/test_sage_bridge.py` 的 `ParseTests` 用 SAGE 风格的输出（全角冒号、星号、“+5（略升）”、多个“Change:”）核对解析结果与 SAGE 原表达式相同，缺标签、空段、没有整数都是格式错误；`RetryTests` 检查同一提示重发、回复重发保留 planning、用尽后这一步不改任何状态、认证与代码错误不重发。`tests/test_run_loop.py` 检查重发写进 `result.json`，用尽后整段记为 `validation_error`，情绪轨迹停在失败前。
- 重新讨论：某家提供方的格式失败率明显偏高，或重发用尽的段明显增多时。

## D8 运行设置与失败处理

- 每段最多 10 次 NPC 回复（`max_npc_turns`），与 SAGE 相同；结束规则见 D11。
- `batch --workers` 限制同时运行的段数，不写时全部同时运行。
- 模拟器排除 OpenRouter 的 Alibaba、Crusoe 与 Wafer，并设 `provider.require_parameters: true`；这是 D14 里暂不改的模型设置之一。角色配置可以带 OpenRouter 的 `provider` 对象，原样放进请求，每段 `config.json` 记录生效的设置。
- 失败处理：模拟失败的格（场景 × 类型）从头重跑，直到完整为止。被替代的尝试移到 `runs/failed/`，在其 README 记一行原因，`scores` 报告列出每格被替代的次数。同一格因同一原因反复失败时停下报告，不继续重跑。已完成的段因为场景改动而重跑时，旧记录不是失败段，移到 `runs/<运行名>_archive/` 并在其 README 写明原因，不计入分数。配对检验只用四类都完整的场景。分数统计用全部模拟完整的段，评价失败的段也算。
- NPC 返回空字符串或只有空白时，照常作为一次回复交给模拟器评价，`private_trace.json` 里标出，`result.json` 与 `scores` 报告计数。返回内容缺失或 HTTP 错误记为 `api_error`。模拟器和评价者的空返回是错误。
- 基线场景（`data/scene_lists/baseline.json`）：每个 suite 5 个成人场景。challenging 的 5 个隐藏需求两两不同（他人动机、可用建议、具体行为被夸奖、认同自己没有责任、深入共情），关系领域分别是伴侣、年迈父母、职场上级、老朋友兼合作方、离婚后相亲；chitchat 的 5 个话题分别是工作、游戏、美食、阅读、健身。年龄 19 到 44 岁，男女各 5 人。优先选不依赖上游 NPC 前一句的开场白。
- 验收：`tests/test_run_safeguards.py`：provider 设置进入请求；配置拒绝 simulator 的结构化输出；错误标明能否重发；NPC 的空回复照常返回。`tests/test_run_loop.py`：NPC 的空回复被评价并计数。
- 重新讨论：再出现输出不合格率明显偏高的提供方时，加入排除列表并记录。

## D9 盲评引用的编号标错时，按原文唯一匹配定位

- 问题：评价模型偶尔引用的原文正确、消息编号标错，整次评价被校验拒绝。
- 方案：`validate_judgment` 的引用校验按以下顺序：
  - 标注编号那条消息包含该引用：按原规则检查，是 NPC 消息或不在该字段允许的集合里就报错（共同开场白仍不能作为 `evidence`）。
  - 不包含（编号标错或越界）：在该字段允许的用户消息里找逐字包含该引用的消息。两轴 `evidence` 与两组专项 `evidence` 用新生成的用户消息，`counterevidence` 用全部用户消息。恰好一条时，把 `message_index` 改成它，并在这条引用上加 `original_message_index`（评价模型给的编号）和 `index_resolved: true`；零条或多条照旧报错。
  - 只做逐字子串匹配，不做模糊匹配，不改 `quote` 文本。允许集合只含用户消息；调用方传入的 eligible 含非用户消息时直接报错。
- 记录方式：发给评价模型的 JSON Schema 里没有这两个字段，模型自己输出会因额外字段被拒绝，所以它们只能由代码写入。编号正确的引用保持模型原样。校验后的评价可能多出这两个字段，所以 `validate_judgment` 只接受评价模型的原始输出。
- 验收：`tests/test_evaluator.py::QuoteIndexResolutionTests`：唯一匹配会被纠正并记录原编号，纠正后的编号参与“至少两条用户消息”的计数；零条和多条匹配仍失败；不会匹配到 NPC 消息；共同开场白仍不能作为 `evidence`；模型不能自带这两个字段。
- 重新讨论：纠正频繁出现，或者同一句话在多条消息里重复导致的多条匹配失败明显增多时。

## D11 结束规则：照 SAGE 上游代码

- 问题：一段对话在哪一轮结束决定最终分。结束规则与 SAGE 相同，分数才是 SAGE 的指标。
- 依据：SAGE 论文没有写结束规则，规则在上游代码里（固定提交 989eb4c）。`run_eval.py` 的循环（`for turn in range(1, MAX_TURNS + 1)`，`MAX_TURNS = 10`）第 1 轮发开场白；第 2 到 10 轮先由 `chat_player` 评价上一次 NPC 回复、生成用户发言，然后先判 `"再见" in text or "拜拜" in text`（`text` 是这句用户发言），再判 emotion `>= 100 or < 10`，任一成立就停止，否则请求下一次 NPC 回复；第 10 次 NPC 回复之后循环结束，这次回复没有评价。`test_npc.py` 两个 suite 的循环相同。两个 suite 的回复提示词让用户在 Emotion-S、Emotion-F 两档用“再见”或“拜拜”告别。
- 方案：
  - 每次 planning 与回复都通过后，按上游的文本和顺序检查这一轮的用户发言（经 SAGE 的清理、进入公开对话的那句）：含子串“再见”或“拜拜”就停止，`end_reason` 记 `goodbye`；否则 emotion 到 100 记 `emotion_reached_100`、低于 10 记 `emotion_below_10`，停止。子串照上游判断，“再见面”这类也算，不另加过滤；到 100 或跌破 10 的那句发言含这两个词时记 `goodbye`。开场白不检查，与上游相同。
  - 用满 `max_npc_turns`（10）次 NPC 回复时，最后一次回复与上游一样不评价、不生成用户发言，直接停止，记 `turn_budget`：跑满 10 次回复时只有前 9 次带来分数更新，最终分是第 9 次更新后的值。
  - 常规模式与依恋模式用同一规则，实现在 `sage_attach/simulator.py` 的 `end_reason_after_reply`。常规模式的提示词与上游相同。依恋层在回复提示词的 Emotion-F 一行后加“Emotion-A、Emotion-B、Emotion-C：你不应该主动结束对话，不说“再见”“拜拜”等告别的话。”（取自 chitchat 对话目的“也不应该主动结束对话”，两个 suite 都用），planning 加“对话何时结束由实验程序决定，不由人物选择”，并在两段提示词里说明依恋卡的“结束交流”“暂停交流”“暂缓交流”只在 Emotion-S 或 Emotion-F 适用（D14）。依恋版在中间档位仍说了这两个词时，同样停止。
  - 依恋层多这几句的原因：三张依恋卡写了结束或暂停交流（安全型卡“……暂停交流”、疏离回避型卡“……改变话题或结束交流”、恐惧回避型卡“……暂缓交流”）。不加说明，人物会在中间分数照卡告别，说出“再见”或“拜拜”就结束对话，结束时机由依恋卡而不是情绪分决定。加了以后，依恋版和上游提示词一样只在 Emotion-S、Emotion-F 告别。常规模式没有依恋卡，上游回复提示词本身只在这两档让用户用“再见”或“拜拜”告别，所以不需要这几句。
  - `scores` 不取 `result.json` 里记的结束原因，用同一函数从对话记录重新判定；记录的结束位置与规则不一致时报错。报告按 suite 和类型统计 `goodbye` 结束的段数和其中终分在 10 到 99 之间的段数，并列出记录里的结束原因与现行规则不同的段。
  - 基线 `runs/baseline/` 的 50 段出自结束规则改为照上游之前的提交（2f5654b、92902e1、18e5ad9）。按本规则复核：没有一段在 10 到 99 分时说“再见”或“拜拜”，结束位置和终分都不变；4 段在到 100 的那句发言里说了“拜拜”，结束原因由 `emotion_reached_100` 改记为 `goodbye`。
- 验收：
  - `tests/test_sage_bridge.py::EndingRuleTests`：中间分数下说“拜拜”就停止并记 `goodbye`，“再见面”也停止；到 100 且说“拜拜”记 `goodbye`；到 100、跌破 10 且不含这两个词时记 `emotion_reached_100`、`emotion_below_10`；恰好 10 分不停止。`AttachmentPromptTests`：两个 suite 的两段提示词中，凡是含“结束”“暂停”“暂缓”“离开”“告别”“再见”“拜拜”的行都在允许清单里。
  - `tests/test_run_loop.py`：不说这两个词时运行循环跑满 10 次 NPC 回复，恰好 9 次分数更新、18 次模拟器调用，最终分等于第 9 次更新后的值，第 10 次回复在 `transcript.md` 里标为不评分；中间分数说“拜拜”时在这一轮停止，不再请求 NPC 回复；到 100、跌破 10 时提前停止，第 9 次更新到 100 时不再请求第 10 次回复。`scores` 统计 `goodbye` 结束和其中 10 到 99 分的段；说再见之后记录仍继续的段被拒绝；结束位置相同、记录的结束原因不同的段按现行规则改记并列出。`tests/test_sage_bridge.py`：第 10 次回复只进入公开对话，不调用模型、不改分数。
  - `tests/test_sage_bridge.py::PlainPromptTests`：常规模式两段提示词与 SAGE 模板填入同样输入后逐字相同。
- 重新讨论：依恋版和常规模式说再见结束的比例差别明显，或子串误判（如“再见面”）在记录里实际出现时。

## D12 依恋盲评由配置决定；团队配置不评价

- 问题：团队用 SAGE 原指标（对话结束时的情绪分）比较 NPC，不需要依恋类型盲评，盲评又要额外调用一个模型。
- 方案：
  - 配置里没有 `judge` 角色就不调用评价，`result.json` 的状态记为 `completed_without_judge`（模拟完成，未评价），`transcript.md` 写“未评价：配置中没有 judge 角色。”。它既不是评价成功（`completed`），也不是失败。不加命令行参数。`models` 里出现三种角色以外的键直接报错，以免拼错 `judge` 后悄悄不评价。角色配置只认 `model`、`temperature`、`json`、`max_tokens`、`provider`（`sage_attach/openrouter.py` 的 `ROLE_KEYS`），其他键也直接报错，以免拼错的设置不进请求、却照样记进 `config.json`。
  - 配了 `judge` 时，依恋版的每段在模拟完成后评价一次，用 `sage_attach/judge_prompt_v1.md`（只给公开对话，规则见 D1、D2、D9）。评价失败的段记失败状态，不重新评价。
  - `config/models_team.json`（团队默认）与 `config/models_baseline.json`（基线）都不配 judge：模拟器 `deepseek/deepseek-v4.1-flash`，NPC `openai/gpt-4.1-mini`，每段最多 10 次 NPC 回复。
  - `run` / `batch` 的 `--run-name` 接受字母、数字、`-` 和 `_` 组成的名字，结果写到 `runs/<名字>/`；`failed` 不能用，`runs/failed/` 放被替代的失败尝试（D8）。基线写到 `runs/baseline/`，团队每个 NPC 用一个目录，名字以 `team` 开头，例如 `runs/team-gpt-4o/`；`scores` 的报告名与之对应（`reports/baseline_scores.md`、`reports/team-gpt-4o_scores.md`）。
  - `python3 -m sage_attach scores --runs-dir <目录> --name <名字>` 生成分数汇总（`reports/<名字>.md` 与 `.json`）：最终分、以场景配对的精确 Friedman 检验与 Kendall's W；按 suite 和类型给出每次回复的变化、扣分占全部变化的比例、第 5 次 NPC 回复评分后的平均分（更早结束的段取最终分）和结束原因（按 D11 从对话记录重新判定，含说再见结束的段数和其中终分在 10 到 99 之间的段数）；调用与费用。一个目录只能有一种模拟器与 NPC 设置（provider 以外的全部角色设置）和回复次数，否则报错。加 `--sage-dataset <SAGE 公开结果目录>` 时，另给常规模式在其 challenging 场景上与 SAGE 公开数据同样场景的对照（两边都按相邻两次分数之差计变化），并写明两边的模型设置不同；目录里的记录不是 challenging 场景、或分数不从 40 起到最终分止，都报错。
- 验收：`tests/test_run_loop.py`：没有 judge 时不发评价请求、状态与记录如上；`scores` 对合成的运行记录给出预期的四类均值、Friedman 统计量与每次回复平均变化，扣分占比和第 5 次回复后的分数（提前跌破 10 的段按最终分计入）；混合两种 NPC 或两种 `max_tokens` 的目录被拒绝；角色配置多写一个键时报错，错误信息里有角色名和键名；未完成的段列出且不计入；用合成的 SAGE 公开结果核对对照表的数字，分数不从 40 起的记录被拒绝。

## D13 记录里的本机路径改成相对仓库根目录

- 问题：仓库会公开。运行记录的 `traceback` 和 `error` 字段如果写开发机上的绝对路径，会带出本机目录结构和用户名。
- 方案：`sage_attach/local_paths.py` 的 `strip_local_paths` 在写入前处理错误与 traceback 文本：仓库内的路径改成相对仓库根目录（如 `sage_attach/cli.py`），Python 安装目录下的（标准库、site-packages）以 `<python>/` 开头，主目录下的其他路径以 `<home>/` 开头。`run` 与 `batch` 的失败记录都经过它。
- 验收：`tests/test_local_paths.py`：在临时目录里造一次解析失败，`result.json` 等记录里没有仓库绝对路径、主目录和本机用户名，traceback 中仓库文件是相对路径、标准库文件以 `<python>/` 开头。

## D14 除依恋层外尽量与 SAGE 原版一致

- 问题：要看的是依恋类型的影响。其余部分越接近 SAGE 原版，分数越能和原版对照，四类之间的差异也越不会混进别的改动。
- 与原版相同的部分：
  - 提示词：planning 与回复两段是 SAGE 模板原文（`challenging/simulator_response.py` 第 57 至 115 行、第 177 至 264 行），对话目的是各 suite `target_prompt` 的原文，逐字复制在 `sage_attach/sage_prompts.py`，记有 sha256；`scripts/check_sage_copies.py` 可对照一份 SAGE 检出逐字核对。每段只发一条用户消息，没有系统消息。填入的内容和顺序与原版相同：人物、场景、对话目的、对话历史，planning 填情绪分，回复填情绪档位名；历史里用户是“你”、NPC 是“NPC”，用缩进 2 的 JSON；回复阶段把最近两条单独放进“最新对话”，planning 的分析按原版拼成“对NPC回复的客观分析”“对NPC回复的主观分析”交给回复阶段。
  - 输出与解析：SAGE 的文字标签与解析表达式（D5）。只有 Response 进入公开对话；Thinking、Origin 与回复里的 Change 记在 `private_trace.json`。
  - 情绪：初值 40，每次变化截断到 [-10, 10]，上限 100，五档阈值与原版相同。
  - 结束规则与回复次数：用户发言含“再见”或“拜拜”、或情绪到 100 或跌破 10 时停止，最多 10 次 NPC 回复，用满时最后一次不评分（D11）。
  - NPC 系统提示词：原版的“智能聊天伙伴”一句。
  - 场景：`data/sage/<suite>/simulator_profile_withfirsttalk.jsonl` 是 SAGE 的原文件，逐字节相同。场景文件的 `task`、`first_talk` 是原文，`player` 与 `scene` 是原文减去列出的片段（`load_scene` 对照原文件检查）；人物性格、说话风格、各情绪档位下的语气、事件经过、隐藏主题和 NPC 贴合或偏离隐藏主题时的情绪变化都照原文。
  - 常规模式（profile 的 `condition` 为 `plain`）：两段提示词与原版完全相同，人物与场景用 SAGE 原记录，不做删减。
- 仍然不同的部分：
  - 依恋层（只在带依恋设定时）。提示词的改动逐条写在 `sage_attach/simulator.py` 的 `ATTACHMENT_EDITS`，每条必须在原文中恰好匹配一次：
    - 两段提示词在“#人物画像”后加“#依恋设定”小节，放依恋卡（中文类型名、焦虑与回避两轴和各项描述）和本场景初始解释，不写英文类型 ID。原句列出分析依据的地方加上“依恋设定”：planning 的身份句、任务、角色性格特征段、emotion 分析和第 3、4 维，回复的分析依据和第 3、4 维。
    - planning 的角色性格特征段后加一段：依恋设定稳定，影响人物怎样理解回应、怎样表达需要和接受帮助，不改变对话目的和隐藏主题；判断顺序是“当前语境中的线索 -> 依恋相关解释 -> 调节与交流策略”；当轮没有依恋相关线索时不强行激活差异；对话何时结束由程序决定。理由：只给依恋卡、不说怎样用，依恋设定容易只改变最后一句的语气。
    - 回复在情绪档位说明后加：Emotion-A、B、C 不主动结束、不告别，依恋卡里的结束、暂停、暂缓交流只在 Emotion-S 或 Emotion-F 适用（D11）；较高 emotion 不强制亲近或深入倾诉，较低 emotion 不强制指责。发言风格后加三句分寸说明（不必每句都展示依恋特点；害怕受伤与希望接近可以并存，但不能无故逐轮翻转；不刻意堆砌特征词）和“不得泄露依恋标签和设定卡”。理由：情绪分高低不应替依恋卡决定亲近或指责，类型也不应演成刻板的特征词。
    - 回复保留原版“不允许重复”“不许主动转移话题”，只加两条窄例外：依恋设定支持再次确认时，可以回到仍未解决的同一疑虑，但要换角度、带新线索，不能重复原话；依恋设定支持时（被追问、感到被施压或想减少暴露而收缩），可以把话题转向事实或别的事。理由：焦虑专注型卡的再次确认，疏离回避型和恐惧回避型卡的收缩，会被原版的禁令压掉；依恋层不让人物在中间档位告别（D11），转开话题是回避退缩唯一的公开方式。
    - 回复第 4 维去掉“如果根据人设你是被动型，则你的说话方式应该是被动、不主动提问”的注意。理由：它让四个版本都不追问、不核对理解，正好是焦虑专注型和安全型卡的反面。
    - challenging 的对话目的在原文七句之后加“倾诉的深浅和节奏按依恋设定决定”。理由：原文要求谈心倾诉，倾诉多深、多快正是依恋卡要决定的。
    - chitchat 的依恋卡把“隐藏需求”换成“闲聊目标”（D3）。
    - 依恋卡是 `data/cards/attachment_cards_v0_2.json` 里的四张卡。
  - 场景删减。只删替四个版本统一定好依恋卡所管内容的片段，按内容归类，不看出现在哪一节：主角人物设定里写死的情绪与私人生活透露多少、只等别人问才开口、遇事求不求助、对 NPC 的亲近或距离（含搭讪话术）、自我价值与人际中的自我评价、对别人回应的预期与信任（R1）；主角关于自我价值、是否被看见、愧疚、孤独、对关系的判断、是否需要认可、对别人回应的预期的感受（R2）；依恋式的性格心理解释，如“回避型性格”“害怕被抛弃”（R3）；各情绪档位和 NPC 回复反应里预设的依恋策略、写死倾诉变深或变浅、因为没被理解或受了伤而退缩的从句（R4、R5）。规则全文与边界见 skill（D16）。每条写在场景文件的 `deletions`，带规则号和理由，四个版本共用。删去的感受由每类一段场景初始解释替代。
  - 输出不合格：原版不限次数重发，这里最多 5 次，并检查标签（D5）。
  - 场景范围：依恋版只用 154 个成人场景，因为依恋卡写的是成人依恋；46 个未成年人场景按 D15 用常规模式跑，两者合起来是原版每个 suite 100 个场景。
  - 这一版不改的一项：模拟器与 NPC 的模型设置，即模拟器模型（这里是 `deepseek/deepseek-v4.1-flash`，默认带隐藏推理；原版是不推理的 DeepSeek-V3）、两者的采样温度、模拟器排除部分提供方且同一段的调用分散到多家提供方（D8）。理由：模型设置由团队跑时自己选，所有 NPC 用同一套；改了要重跑全部基线。基线里常规模式和 SAGE 公开数据的差距（同样 5 个 challenging 场景，扣分占比 11.1% 对 41.2%）见 `reports/baseline_scores.md`。
- 验收：
  - `tests/test_sage_bridge.py`：复制的模板与记录的 sha256 一致；常规模式两段提示词与 SAGE 模板填入同样输入后逐字相同，输入里没有依恋卡、类型名和初始解释；把 `ATTACHMENT_EDITS` 逆向撤销后，两段模板和两个 suite 的对话目的都与原文逐字相同；依恋卡和初始解释进入两个阶段，提示词里没有英文类型 ID；challenging 对话目的是原文加一句。
  - `tests/test_scenes.py`：`data/sage/` 两个文件的 sha256 与 SAGE 一致；每个场景都由其 SAGE 记录减去列出的片段得到，片段对不上被拒绝；四个版本共用的字段逐字一致。
  - `tests/test_scene_text.py`：场景中进入模拟器的文本不含类型名与依恋词汇。
- 重新讨论：模型设置另行决定时；基线显示某条依恋层说明没有作用或适得其反时。

## D15 一次运行跑哪些场景由配置和场景清单决定，未成年人场景跑前必须明确

- 问题：要和 SAGE 一样做整体对比，SAGE 每个 suite 跑全部 100 个场景。成人场景（challenging 90 个、chitchat 64 个，共 154 个）可以加依恋设定；未成年人场景（按 player 中的年龄小于 18 岁：challenging 10 个、chitchat 36 个）不适用成人依恋卡，只能不加依恋地跑。另外需要不加依恋的模拟用户在成人场景上的对照，看依恋层本身带来多少变化。
- 方案：
  - 常规模式是不加依恋的 SAGE 模拟用户：两段提示词与原版完全相同（D14），人物、场景、任务和开场白取 SAGE 原记录，不删减，不给依恋卡、类型名和初始解释。运行循环、结束规则（D11）、解析与重发（D5）与带依恋设定时相同。
  - 一次 `batch` 跑什么只由配置决定，不加命令行参数；具体场景由清单文件决定，不写在代码里：
    - `attachment_scenes`：成人场景清单，每个场景跑四个依恋版本。配置没有它时 `batch` 拒绝运行。
    - `include_minors`：是否同时用常规模式跑 `data/scene_lists/minors.json` 的 46 个未成年人场景。没有默认值：配置写了就照办；没写时，在终端里运行就在开跑前问“要不要同时跑 46 个未成年人场景（常规模式，不加依恋）？”，按回答执行；没有终端可问就报错退出，提示在配置里写明。
    - `adult_plain_control`：是否把 `attachment_scenes` 的每个场景再用常规模式跑一段。不写时不跑。
    - 配置出现其他顶层键、两个开关不是 true 或 false、清单里的场景没有场景文件，都直接报错，拼错不会退回默认。带 judge 的配置不能跑常规模式（没有类型可评）。
  - 清单：`data/scene_lists/adult.json` 是全部有依恋版本的成人场景（`data/scenes/` 每个文件一项），`data/scene_lists/minors.json` 是 46 个未成年人场景，两者由 `scripts/list_scenes.py` 生成，场景增减后重新生成；`data/scene_lists/baseline.json` 是我们自己的 10 个基线场景（D8），手选，必须在成人清单里。
  - 配置：团队默认 `config/models_team.json`，全部成人场景 × 4 类，不写 `include_minors`（跑前选择），不开常规对照；选 true 时每个 NPC、每个模拟器共 154 × 4 + 46 = 662 段。基线 `config/models_baseline.json`，10 个场景 × 4 类加 10 段常规对照，不跑未成年人场景。
  - `run` 重跑一段：带 `--type` 时 `--scene` 是场景文件；不带时 `--scene` 是这份配置用常规模式跑的场景 id（如 `challenging-10b5bb61`），未成年人场景先按上面的规则确定 `include_minors`。
  - 记录：每段 `config.json` 写 `condition`（`attachment` 或 `plain`）、`attachment_scenes`、`include_minors` 及其来源（`config` 或 `asked`）、`adult_plain_control`；常规模式的 `attachment_type` 为 null，另记清单文件、SAGE 文件及其 sha256、记录 id。`run_id` 里类型的位置写 `plain`。
  - `scores` 分组给出：成人场景每类依恋的分数（以场景配对的 Friedman 检验）、未成年人场景的常规模式分数、成人常规对照（若有），以及全部场景的整体分数。整体分数里每个场景权重相同：成人场景取四类最终分的平均，未成年人场景取常规模式的最终分，整体是这些场景分数的平均，按 suite 和合并各给一行；成人常规对照不计入，四类不全的成人场景不计入并列出。
- 验收：
  - `tests/test_run_loop.py`：团队默认只跑成人四类（154 × 4 = 616 段），选了未成年人才多 46 段常规模式；没写 `include_minors` 时无终端报错，终端里按回答执行（无效回答重问）并记下来源；基线是 40 段加 10 段常规对照；没有清单的配置不能 `batch`；键名拼错、开关不是布尔、常规对照没有清单、带 judge 又跑未成年人、清单不存在、清单里的场景没有场景文件，都报错；一段常规模式的记录；`scores` 的分组与整体分数（一个成人场景四类各 49、一个未成年人场景 58、对照 67，整体 53.5）。
  - `tests/test_sage_bridge.py::PlainPromptTests`：常规模式两段提示词与 SAGE 模板填入同样输入后逐字相同，输入里没有依恋卡、类型名和初始解释。
  - `tests/test_scenes.py`：成人与未成年人清单和脚本重新计算的结果一致；成人清单是 challenging 90 个、chitchat 64 个，共 154 个，等于全部成人 SAGE 记录；未成年人的年龄都小于 18，基线清单在成人清单里。
- 重新讨论：需要把常规对照放进四类检验，或整体分数要按别的权重合成时。

## D16 场景改写规则放进仓库：两个 agent 加自动检查

- 问题：把 SAGE 成人场景改成四个依恋版本时，删哪些句子、初始解释怎么写，需要一份固定、可复查的规则，每个场景按同样标准做。
- 方案：
  - 规则写在 skill `.claude/skills/adapt-sage-scene/SKILL.md`：只删不改，删句规则 R1 到 R5（R6 列出一律不删的内容），初始解释的写法，产出格式。一个 agent 改写，另一个不共享上下文的 agent 对照原文复核并直接改正；负责人看改写者的 flags 和复核者的修改记录。
  - `scripts/check_scene_adaptation.py` 做 skill 最后一节的自动检查，读 skill 的产出文件或 `data/scenes/` 的场景文件（两者格式相同）：删除片段逐字存在且在原字段里只出现一次；删完的文本和初始解释里没有类型名、“焦虑型”“回避型”和“依恋”；四段初始解释都在，各 40 到 90 个汉字；SAGE 记录是成人。检查不通过不能并入。
  - 通过的产出存为 `data/scenes/<suite>_<id 前 8 位>.json`，然后运行 `scripts/list_scenes.py` 重新生成场景清单（D15）。
- 验收：`tests/test_scene_adaptation.py`：`data/scenes/` 下全部场景通过；一份 skill 产出通过，片段不存在、片段出现多次、初始解释含“依恋”或“回避型”、缺一类、少于 40 或多于 90 个汉字、规则号不在 R1 到 R5、未成年人场景、缺键，各自不通过。
- 重新讨论：长度范围或禁用词需要调整时。
