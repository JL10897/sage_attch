# 来源与版本锁

核对与下载日期：2026-12-22。阅读缓存放在 `.references/`（不进 git），按下列命令可重建。

| 来源 | 版本 | 本项目采用的部分 | 许可 |
|---|---|---|---|
| [Tencent/digitalhuman SAGE](https://github.com/Tencent/digitalhuman/tree/989eb4c9d787f411abc0bbb68533f4f4a55f3f12/SAGE) | `989eb4c9d787f411abc0bbb68533f4f4a55f3f12` | 两阶段模拟闭环（planning → 情绪更新 → 用户回复）、情绪初值 40 与 [-10, 10] 限幅、Emotion-S/A/B/C/F 阈值、NPC 聊天伙伴 system prompt、下面列出的提示词与场景原文件；`data/scenes/` 的 154 个成人场景都取自这些原文件（challenging 90 个、chitchat 64 个，每个场景文件的 `id` 是原记录的 ID） | MIT，见 [LICENSE_SAGE.txt](LICENSE_SAGE.txt) |
| [animeshprasad/llm_attachment_index](https://github.com/animeshprasad/llm_attachment_index/tree/7c276e92758ca470a81835fbaa1048906aaa4e69) | `7c276e92758ca470a81835fbaa1048906aaa4e69` | 同一人物、不同依恋条件的实验结构；两轴盲评与两组易混类型 | MIT，见 [LICENSE_llm_attachment_index.txt](LICENSE_llm_attachment_index.txt) |
| [SAGE 论文](https://aclanthology.org/2026.findings-acl.1905/)（ACL 2026 Findings） | 正式版 PDF | 模拟用户设计与评价框架 | |
| [PersMem](https://arxiv.org/abs/2609.34372) | arXiv `2609.34372v1` | 人格先影响回复前的 appraisal：依恋卡进入 planning 阶段 | |
| [The Attachment Index](https://www.pure.ed.ac.uk/ws/portalfiles/portal/671530359/DemeocqEtalCLPsych2026TheAttachmentIndex.pdf)（CLPsych 2026） | 作者机构版 | 盲评两轴、易混类型、证据不足 | |
| [ECBench](https://arxiv.org/abs/2608.13168) | arXiv `2608.13168v2` | 附录 B、Table 9 的四类原型描述（依恋卡母本） | |
| [RQ](https://labs.psychology.illinois.edu/~rcfraley/measures/rq.html)、[Collins 1996](https://pubmed.ncbi.nlm.nih.gov/8888604/) | | 四类关系预期；事件解释、情绪与行为的关系 | |

依恋卡：`data/cards/attachment_cards_v0_2.json`（schema 0.2.0），来自本项目早期的 v0.1 依恋卡草稿，保留四张卡，删去了共同规则和两段补充指令。

## 逐字复制的 SAGE 文件与提示词

下列内容取自 SAGE（提交 `989eb4c`）的原文，版权归 Tencent，按 MIT 许可使用，许可全文见 [LICENSE_SAGE.txt](LICENSE_SAGE.txt)。行号与路径指 `SAGE/` 目录下的文件。`python3 scripts/check_sage_copies.py <SAGE 目录>` 逐字核对前四行。

| 复制到哪里 | 内容 | 出处 |
|---|---|---|
| `data/sage/challenging/simulator_profile_withfirsttalk.jsonl`、`data/sage/chitchat/simulator_profile_withfirsttalk.jsonl` | 两个 suite 的场景原文件，各 100 条，逐字节相同 | `challenging/profile/`、`chitchat/profile/` 下的同名文件 |
| `sage_attach/sage_prompts.py` 的 `PLANNING_TEMPLATE` | planning 提示词模板 | `challenging/simulator_response.py` 第 57 至 115 行（`chitchat/simulator_response.py` 第 56 至 114 行逐字相同） |
| `sage_attach/sage_prompts.py` 的 `REPLY_TEMPLATE` | 回复提示词模板 | `challenging/simulator_response.py` 第 177 至 264 行（`chitchat/simulator_response.py` 第 176 至 263 行逐字相同） |
| `sage_attach/sage_prompts.py` 的 `TARGET_PROMPT` | 两个 suite 的对话目的 | `challenging/simulator_response.py` 第 16 至 22 行，`chitchat/simulator_response.py` 第 16 至 21 行 |
| NPC 系统提示词（`sage_attach/cli.py` 的 `NPC_SYSTEM`） | 你是一个智能聊天伙伴，你擅长高情商地和用户聊天，让用户感到舒适、愉快或得到需要的帮助。 | `npc_response.py` 第 14 行 |
| 依恋层，回复提示词的 Emotion-A、B、C 档不告别（`sage_attach/simulator.py` 的 `ATTACHMENT_EDITS`） | 你不应该主动结束对话 | `chitchat/simulator_response.py` 第 18 行“你不应该主动提出隐藏目标，也不应该主动结束对话。”中的后半句，两个 suite 都用 |

基线报告里常规模式的对照数据，读自上面重建的 SAGE 检出里的公开结果 `SAGE/dataset/deepseek-v3-2024-1227_based_simulator/`（`scores --sage-dataset`），不复制进仓库。

`data/scene_lists/` 下的清单不是 SAGE 的文件，是从上面两个原文件里挑出的 id 清单（`scripts/list_scenes.py` 生成成人与未成年人清单，基线清单手选）。

两阶段输出的解析（`sage_attach/simulator.py` 的 `parse_planning`、`parse_reply`）照 `challenging/simulator_response.py` 第 141 至 150 行、第 306 至 307 行的表达式写成；情绪初值 40、Emotion-S/A/B/C/F 阈值与最多 10 轮的循环照上游代码实现。

## 重建参考缓存

```bash
mkdir -p .references/papers
git clone --filter=blob:none https://github.com/Tencent/digitalhuman.git .references/digitalhuman
git -C .references/digitalhuman checkout --detach 989eb4c9d787f411abc0bbb68533f4f4a55f3f12
git clone --filter=blob:none https://github.com/animeshprasad/llm_attachment_index.git .references/llm_attachment_index
git -C .references/llm_attachment_index checkout --detach 7c276e92758ca470a81835fbaa1048906aaa4e69
curl -fL https://aclanthology.org/2026.findings-acl.1905.pdf -o .references/papers/SAGE_ACL2026.pdf
curl -fL https://arxiv.org/pdf/2609.34372v1 -o .references/papers/PersMem_2609.34372v1.pdf
curl -fL https://www.pure.ed.ac.uk/ws/portalfiles/portal/671530359/DemeocqEtalCLPsych2026TheAttachmentIndex.pdf -o .references/papers/Attachment_Index_CLPsych2026.pdf
curl -fL https://arxiv.org/pdf/2608.13168v2 -o .references/papers/ECBench_2608.13168v2.pdf
```
