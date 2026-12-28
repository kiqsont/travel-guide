# L3 生成 —— 编排规范

> 本文档是 travel-guide skill 的 L3 层实现规范：主 agent 先做 L3.0 食宿实价核查，再起 5 个隔离 subagent 并行（4 底座 + 1 美食猎手），收敛成七章稿。

## 1. 定位与边界

L3 把人工确认后的命中攻略，融合生成攻略正文。输入全部来自上游产物，L3 不重新采集**景点语料**（食宿实价是唯一例外，见 §3.0）。

> 🛑 **入口条件（硬性）**：进入 L3 前，必须已满足「人工确认」闸门的放行条件——用户已在上一轮看到推荐方案表 + 景点介绍，并回复了方案选择或「继续」授权。**没有这条回复，本节任何步骤都不许执行**（含第 2 步读输入、起 subagent、写 md/html）。若用户未回复就当轮产出成品，属于流程违规。

- **读**：`requirement.json` / `valuation.json`（`user_label ≠ 无价值` 的条目）/ `qualified.json`（全文兜底）/ `route_plans.json`（选定 `plan_id` 主线）。
- **做**：**L3.0 食宿实价核查**（主 agent，脚本辅助）→ 起 5 个隔离 subagent 并行（4 底座 + 1 美食猎手）→ 主 agent 收敛。
- **写**：`<产物目录>/food_lodging.json` + `<产物目录>/L3/` 五份中间稿 + 产物目录根最终 md+html。

## 2. 输入准备（主 agent 第一步）

1. 读 `requirement.json` → 组装需求字段。**若缺 `departure`，默认注入「广州」。**
2. 读 `valuation.json` → 取 `user_label ≠ 无价值` 的条目作「命中攻略」；若 `user_label` 全空（未人工标注），回退用 `qualified.json` 全集。
3. 读 `route_plans.json` → 取用户选中的 `plan_id`（未选则取 `score` 最高的方案）作主线；其 `route` + `alt_stops` + `sources` 喂给 subagent。
4. 组装「命中攻略摘要」：每篇 `title / platform / author / url / matched_dims / extracted.days / extracted.route / text` 前若干字。

## 3.0 L3.0 食宿实价核查（起 subagent 之前，主 agent 自做）

第三章的住宿/餐饮数字必须现成可填，**不能交给底座自己编**。规程见 `references/food-lodging.md`，脚本 `scripts/food_lodging.py`：

```bash
# ① 出探查清单（每道菜/每个住宿片区一条检索式）
python "<SKILL_DIR>/scripts/food_lodging.py" plan \
    --cities "大理,丽江,泸沽湖,香格里拉,昆明,江川" \
    --areas "大理:才村,大理:双廊,丽江:束河,香格里拉:独克宗,飞来寺:飞来寺" \
    --cates "酸辣鱼,腊排骨火锅,牦牛肉火锅,湖鱼,铜锅鱼,米线" \
    --out "<产物目录>/food_lodging_plan.md"

# ② 逐条按 L1 检索式 WebSearch（site:dianping.com / site:meituan.com / site:hotels.ctrip.com）
#    拿不到数字再上 Edge 采集（限速 5s/次，遇滑块记 blocked）
#    每批结果落 tier1.json / tier2.json（字段见 food-lodging.md §4）

# ③ 聚合 + 达标判定
python "<SKILL_DIR>/scripts/food_lodging.py" merge \
    --inputs "<产物目录>/tier1.json" "<产物目录>/tier2.json" \
    --out "<产物目录>/food_lodging.json"
```

- `merge` 打印「达标 / 价格打架 / 单源 / 无评分 / 核价过期 / 被拦」六类计数与名单。**无评分项写「平台暂无评分（已查 X/Y）」+ 挂深链，不许编数字。**
- 完成标准：`food_lodging_plan.md` 里每一项都落到 `food_lodging.json` 的一条记录（含 rating / price / url / verified_at / status）。
- 平台被整体拦截时，在附录写明「本轮点评/美团采集被拦，评分沿用 L1 检索结果，核价日期 X」。

## 3. 五 subagent 编排

主 agent 用 Agent 工具起 5 个隔离 subagent（general-purpose），**并行**执行、互不通信。

### 3.1 底座与输出文件

| 底座 | 输出文件（`L3/` 子目录） | 原生格式 |
|---|---|---|
| travel-roadmap | `roadmap.md` | md（六模块，可附 html/pdf） |
| travel-itinerary-planner | `itinerary-planner.html` | 单文件自包含 html |
| smart-travel-itinerary | `smart-itinerary.md` | 逐日早/中/晚行程表 md |
| roadbook-planner | `roadbook.md` | md 事实源（六维路书） |
| **美食猎手（food-scout）** | `food-notes.json` + `food-notes.md` | 小红书美食帖的结构化摘录 |

> 前四篇是**攻略对照稿**，不是最终交付物；最终 html 不从这里取版式，统一由 `scripts/md2html.py` 生成（见 §5）。
> 第五篇不是攻略，是**第三章美食的素材**：只负责"本地人/游客实际在吃哪几家、点什么、人均多少、原帖怎么说"，不写行程、不排日程。

### 3.2 subagent prompt 模板（必须自包含）

每个 subagent 的 prompt 含以下七段，缺一不可：

```
[角色]
你是「旅游攻略生成」的一个生成底座，用你的原生工作流产出一份可执行的攻略正文。
你的技能是 <底座 skill 名>，按该 skill 的 SKILL.md 工作流执行。

[需求字段]
从 <产物目录>/requirement.json 读取，已解出的关键字段：
- 目的地：粤北；出发地：广州（缺省注入）；天数：4 天；日期段：11月底（11-20~11-30）
- 玩法：自由行；出行类型：自驾；预算：中等；人群：情侣/朋友（2人）

[命中攻略·参考素材]
读 <产物目录>/valuation.json（取 user_label≠无价值 的条目；若全空则读 qualified.json）。
这些是从小红书/B站/搜索采集并人工确认过的真实攻略（共 N 篇），作为参考素材。
生成时参考其真实内容，同时可自由联网实查补充实时价格/评分/营业状态。

[主线约束]
读 <产物目录>/route_plans.json，取 score 最高的方案作为行程骨架：
- 主线 route：帽子峰→坪田→…（逐日行程沿它展开）
- 备选点 alt_stops：黄金大道、小芳坪、三影塔

[引用清单·尽力而为]
如能在文末附一份「参考来源」清单，请指向上述命中攻略（平台/标题/作者/链接/命中维度）。
生成不出也没关系，主 agent 会兜底，不强求。

[输出要求]
- 写到 <产物目录>/L3/<文件名>
- **结构必须按 <skill目录>/templates/guide.md 的七章骨架**（一 出行概览 / 二 每日详细行程 / 三 住宿与美食 / 四 倒计时与预约 / 五 实用提醒与避雷 / 六 行李清单 / 七 天气与调整建议-本章留空由 L4 填），章序与编号照骨架，不许改章名、不许另起章节、不许加第五章之外的编号体系
- 你的原生特长拿来填内容，不要拿来定结构（例：必玩/选玩双轨 → 用在第二章每个点上；六维/餐行钩 → 用在二、三章；倒计时与预约 → 用在第四章）
- 细节硬度：每个行程点都要有 停留时长 / 开销（¥0 也写）/ 怎么去（方式·耗时·票价）/ 体力 / 是否预约 / 避坑；每天早午晚三行必有
- 未就绪的部分是正常的：**第七章天气由 L4 补**（你留空即可），**附录参考来源由主 agent 兜底**，你只把一到六章写满

[副作用禁用]
- 禁止部署 CloudStudio / 生成分享链接
- 禁止 present_files / 交互式追问
- 禁止增量编辑交互；一次性产出，不等待用户
- 只写文件，不向用户汇报
```

### 3.2b 美食猎手 prompt（单独一段，不套底座模板）

```
[角色]
你是「美食猎手」。只做一件事：去小红书把本趟目的地的真实吃帖捞干净，
供第三章「住宿与美食」用。你不写行程、不排日程、不做预算。

[检索]
用 <SKILL_DIR>/tools/Spider_XHS（scripts/xhs_collect.py --with-note --sort hot），每城 2-4 个关键词：
- "{城市}美食" / "{城市}必吃" / "{城市}本地人推荐" / "{片区}吃饭"（片区取自第一章速览表的住宿点）
- 单城 ≤12 篇、总量 ≤40 篇；限速 0.5s/篇，失败不重试到超时

[抽取]（每篇只抽这些，别抄正文）
{"city","area","shop","dishes":[],"price_per_person","verdict","source":{"title","author","url","likes"},"quote","risk"}
- shop 必须有名字；"某家米线"这种没名字的直接丢
- verdict 只允许：强烈推荐 / 可以一试 / 避雷
- quote 摘一句原话（≤40 字）；risk 写排队/翻台/只收现金/游客价这类

[输出]
- <产物目录>/L3/food-notes.json（上述数组）
- <产物目录>/L3/food-notes.md（按城市分组的人读版，每家一行）
- **不写任何评分数字**：平台评分由主 agent 从 food_lodging.json 取，你只出口碑与原话

[副作用禁用]
- 不写行程、不改任何 md/html、不 present_files、不部署、不向用户汇报
```

### 3.3 冲突处理

多篇攻略对同一景点/路线观点不一致时，列出分歧 + 多数意见，交用户定夺，不自动掩盖争议。底座在正文内体现，主 agent 在收敛时汇总。

## 4. 主 agent 收敛

五个 subagent 都产出后，主 agent 做四件事。归并时参考「底座 → 章节」特长映射：

| 底座 | 它最强的地方 | 落到哪一章 |
|---|---|---|
| travel-roadmap | 每日六要素（时长/交通/预约/体力/避坑）、住宿美食的「评分带平台+有链接」 | 二、三 |
| smart-travel-itinerary | 节奏原则（首日轻/中间重/末日收）、同区域合并减折返、预算五块拆分 | 一、二 |
| roadbook-planner | 倒计时 T-N、预约状态表、避雷「真实场景+应对」、餐行机械钩、装备「本趟特有项优先」 | 四、五、六 |
| travel-itinerary-planner | 必玩/选玩双轨（每天必玩 ≤2、选玩带「如果…就去」）、开头速览表 | 二 |

### 4.1 对比点评表

| 维度 | roadmap | itinerary-planner | smart-itinerary | roadbook |
|---|---|---|---|---|
| 板块完整度 | | | | |
| 引用溯源 | | | | |
| 价格核验 | | | | |
| 排版美观 | | | | |
| 适合人群 | | | | |

表后加一段推荐意见（推荐哪篇、为什么、适合谁）。

### 4.2 冲突汇总

四篇对同一景点有分歧时，列出「分歧点 + 各自观点 + 多数意见」，交用户定夺。

### 4.3 引用清单兜底（最终稿必带）

- 概览一句：本次查看了 N 篇攻略、采用了 K 篇匹配需求的（放**附录**开头）。
- 逐篇明细：来源平台 / 标题 / 作者 / 链接 / 命中维度 / 采用或落选理由（放附录表格）。

> 引用清单不占正文章号，是文末不编号的「附录 · 参考来源」。

### 4.4 第三章合并规则（食宿两张表怎么合）

第三章不是"选一篇底座的住宿/美食章节照抄"，而是按下面三条重组：

| 内容 | 取哪 | 写法 |
|---|---|---|
| 评分 / 人均 / 门店链接 | `food_lodging.json`（L3.0 产物） | `4.5（大众点评）/ 4.6（美团）` + 详情链接 + 核价日期；单源标「单源」；无评分写「平台暂无评分（已查点评/美团）」+ 深链 |
| 口碑句 / 必点菜 / 排队与现金提示 | `L3/food-notes.json`（美食猎手） | 挂在店名后一句原话，≤40 字，不复制整段 |
| 片区与价位带 | 底座稿 + `food_lodging.json` | `才村／龙龛 ¥80—120，湖边村子走路 3 分钟到岸` |

- **平台查不到、但小红书反复提到的店**：进「备选池」，标「仅 UGC，未核价」——不许倒推一个评分。
- **平台高分但帖子说避雷**：两行都写，标明分歧来源，不做平均。
- 美食猎手只做参照，**不许用它覆盖平台实价**；价格冲突以 `food_lodging.json` 为准。

## 5. 最终收敛（用户选定后）

用户选一篇后，主 agent 把该篇**按骨架归并**成最终 md + html：

- **md**：结构一律按 `templates/guide.md` 的**七章骨架**，把选定稿的内容**拆开重填进对应章**——不是照搬它的原生章节顺序。底座原稿中骨架装不下的内容（如"为什么这么排"的论证）并进第一章，过时或重复的板块直接丢弃。第一章的速览表由主 agent 自己按逐日开销重算，**不从底座稿抄**。第七章留空待 L4 填，附录写参考来源。
  - 归并时各项硬规则补齐（见 guide.md「字段硬规则」）：每点六件套、逐点开销、🔴 必玩 ≤2/游玩日（转场日可 0 但须注明）、⚪ 选玩带"如果…就去"、每天早午晚三行、评分带平台 + 链接 + 核价日期。
  - **第三章必须引 `food_lodging.json` 与 `food-notes.json`**，不许现编评分（见 §4.4）。
  - 归并后跑 `md2html.py --check` 校验七章齐全（退出码 3 = 不合格，按报告补章）。
- **html**：**只用 `scripts/md2html.py` 从这份 md 生成**，命令与版式见 SKILL.md「最终 md / html 结构（单一来源）」。四个底座自带的 html（尤其 `itinerary-planner.html`）**只是 L3 对照稿，不进最终稿**。
- 命名：产物目录根下 `<目的地>-<日期段>.md / .html`。

## 6. 命名规范

- 中间稿：`<产物目录>/L3/{roadmap.md, itinerary-planner.html, smart-itinerary.md, roadbook.md, food-notes.json, food-notes.md}`
- 食宿数据：`<产物目录>/{food_lodging_plan.md, food_lodging.json, tier1.json, tier2.json}`
- 最终稿：`<产物目录>/<目的地>-<日期段>.md / .html`
