---
name: travel-guide
description: 旅游攻略生成（可溯源）。用户要查询/生成某目的地攻略、需参考小红书与B站真实攻略来规划行程，或输入「目的地+天数+日期+玩法+预算」时使用。流程：L1 三通道采集 → L2 筛选打分 →（可选 L2.4 景点分诊）→ L2.5 路线方案 → 🛑人工双闸门确认 → L3 生成 → L4 天气 → L5 TAS 版式。零付费：小红书 Spider_XHS 本地采集、B站官方接口+登录态字幕、Open-Meteo 天气。
---

# 旅游攻略生成（可溯源）

> 本文命令中的 `<SKILL_DIR>` 指本 skill 所在目录：项目级为 `.workbuddy/skills/travel-guide`，用户级为 `~/.workbuddy/skills/travel-guide`。所有脚本在仓库内自包含运行。

检索小红书、B站、搜索引擎的**真实攻略**作参考，筛选匹配项，生成攻略正文，并标明查看了哪些攻略、哪些匹配场景及理由。

## 总体流程（唯一索引）

```
[输入要求] → [建工作目录] → [L1 粗采] → [L2 筛选] → ⟦L2.4 大区分诊+景点推荐⟧ → 🛑闸门A·选点 → [定向精采+L2 复跑] → [L2.5 路线+景点介绍] → 🛑闸门B·选路线 → [L3.0 食宿核查] → [L3.1 五 subagent 并行] → [L3.2 收敛] → [L4 天气] → [L5 TAS 版式] → [输出]
```

- **⟦L2.4 + 闸门A + 定向精采⟧ 是条件分支**：`region_gate.py` 判 `need_pick=false`（已点名景点 / 目的地已是市县级 / 语料只一个走向）时整段跳过，从 L2 直接进 L2.5。判定口径见 `references/spot-picking.md`。
- **两道闸门缺一不可**（触发分支时）：闸门 A 选「去哪几个点」，闸门 B 选「这几个点怎么串」。全流程**只有这两个暂停点**，其余环节一口气跑完——别在采集/打分/重采中途插问，也别把两道闸门合成一道。

## 工作目录与产物地图

接到输入**第一步**就在工作区根建目录 `<目的地>-<天数>天`（目的地取核心地名、去掉「旅游攻略」等噪声词，天数缺省按 5）。目录已存在则复用。所有产物（中间 JSON + 最终 md/html/TAS html）都落这里，不散落到工作区根。

| 产物 | 作用 | schema 见 |
|---|---|---|
| requirement.json | 需求字段（scope / must_visit…） | 本文「输入」 |
| xhs/bili/search_candidates.json → candidates.json | L1 三通道 → 合并去重（≤30 篇） | 本文「L1」 |
| valuation.json / qualified.json | L2 价值表 / 合格候选全集（含全文） | references/l2-scoring.md |
| region_plans.json / region_gate.json / region_spots.json / 大区与景点推荐.md | L2.4 大区分诊 + 选点底稿 | references/spot-picking.md |
| route_plans.json / spots.json / 景点介绍.md | L2.5 路线方案 + 景点介绍 | references/route-plan.md |
| food_lodging.json / L3/* | L3.0 食宿实价 / L3 五份中间稿 | references/food-lodging.md、l3-generation.md |
| weather.json | L4 天气数据 | references/l4-weather.md |
| tas_trip.json → -TAS.html | L5 TAS 版式输入 → 输出 | references/tas-export.md |
| <目的地>-<日期段>.md / .html | 最终攻略（七章） | templates/guide.md |

## 输入：需求字段采集

用户描述后追问补全，缺项用默认值兜底（天数 5、日期仅月份、玩法自由行、出行类型不限）。

| 字段 | 说明 | 示例 |
|---|---|---|
| 目的地 | 城市/区域 | 云南 |
| 景点 must_visit | 用户点名的必去点（可空，空则触发 L2.4） | 西江千户苗寨、小七孔 |
| 天数 | 整数 | 5 |
| 日期段 | 出行日期范围 | 2026-07-10 ~ 07-16 |
| 玩法 / 出行类型 | 自由行；自驾·公共交通·包车·报团（可不指定） | 自由行 |
| 预算 | 档位 | 中等 |
| scope | 目的地粒度：province\|region / city | 云南=province；大理=city |

两个字段特别处理：

- **must_visit**：用户在对话里点名的点**必须落进数组**，只留 note 不算——`region_gate.py` 靠它判「要不要分诊」。没点名就留空，**不要替他从语料挑一个填**。
- **scope**：省/自治区/大区词 → `province`/`region`；单个地级市或县 → `city`。由你判定，决定后面走不走 L2.4。

写 `requirement.json` 到工作目录。

## L1 采集（三通道，零付费）

产物 `candidates.json`（小红书 ≤10、B站 ≤3、搜索引擎 ≤7）。工具细节见各工具 README，这里只留执行入口 + 关键坑。

**通道 1 · 小红书**（Spider_XHS，主通道）：

```bash
python "<SKILL_DIR>/scripts/xhs_collect.py" \
    --queries "{目的地}旅游攻略,{目的地}{玩法},{目的地}几{天数}日游" \
    --num 8 --sort hot --with-note --out "<产物目录>/xhs_candidates.json"
```

关键词 2-4 个；`--sort hot` 最热优先；`--with-note` 逐篇补正文（限速 0.5s/篇、上限 15）。依赖 `<SKILL_DIR>/tools/Spider_XHS/.env` 的 COOKIES（a1 + web_session），过期重填。

**通道 2 · B站**（工具在 `<SKILL_DIR>/tools/bilibili/`，操作细节见其 README）：

```bash
python "<SKILL_DIR>/tools/bilibili/bili_cli.py" collect \
    --queries "{目的地}旅游攻略,{目的地}{玩法}攻略" \
    --num 8 --must-contain "{目的地},{核心地名1},{核心地名2}" \
    --out "<产物目录>/bili_candidates.json"
```

- `--order totalrank` 最贴攻略；`click`（按播放）会混进猎奇片，不要用。`--must-contain` 必传（综合搜索会串味出别省）。
- 转文字只对选中 ≤3 条做，且**必须 wbi 签名版**接口（普通 `x/player/v2` 的 subtitle_url 是空串）：

```bash
python "<SKILL_DIR>/tools/bilibili/bili_cli.py" url --bvid <BV号>     # 取签名地址
# 把 URL 交 Edge（登录态）打开 → 全选复制 → 剪贴板落盘
python "<SKILL_DIR>/tools/bilibili/bili_cli.py" sub --bvid <BV号> \
    --player-json "<产物目录>/_player_<bvid>.json" --candidates "<产物目录>/bili_candidates.json"
```

回写 `text = 口播字幕（带 [mm:ss]）+【视频简介】`，置 `has_subtitle=true`。B站 `ai-zh` 字幕**本身无标点**，是特性不是出错。

- **兜底**：旅行 vlog 常无 `ai-zh` 轨，此时 text 只留「标题+简介」——简介常自带行程清单，**不要重试到超时，直接进 L2**。
- **关键帧（可选，默认不做）**：仅当画面才是信息主体（地图讲解/行程表/价格表/图文合集）且字幕缺行程细节时才抽，限 ≤8 帧、≤2 视频。命令见 `<SKILL_DIR>/tools/bilibili/README.md`。

**通道 3 · 搜索引擎**：`WebSearch` / `domain_search`，`site:xiaohongshu.com`、`site:bilibili.com` 限定，作补充。

**合并去重**：

```bash
python "<SKILL_DIR>/scripts/merge.py" \
    --inputs "<产物目录>/xhs_candidates.json" "<产物目录>/bili_candidates.json" "<产物目录>/search_candidates.json" \
    --out "<产物目录>/candidates.json"
```

脚本自动：按 url/标题去重（留互动量最高）、相对时间转绝对日期、按通道裁剪（未登记通道走 `--other-limit`，不静默丢弃）。

## L2 筛选

按 `references/l2-scoring.md` 执行（结构化抽取 7 字段 + 打分 + 商业标记）：

```bash
python "<SKILL_DIR>/scripts/l2_score.py" \
    --requirement "<产物目录>/requirement.json" \
    --candidates "<产物目录>/candidates.json" \
    --out "<产物目录>/valuation.json" \
    --qualified-out "<产物目录>/qualified.json"
```

产出 `valuation.json`（价值表，含 text+extracted 全文）+ `qualified.json`（合格全集，L3 直接引用，无需回查原文）。改权重后跑 `scripts/gen_scoring_doc.py` 同步文档，避免漂移。

## L2.4 景点分诊与点选（条件分支，闸门 A）

**先判开关，别凭感觉**：

```bash
python "<SKILL_DIR>/scripts/route_plan.py" --valuation "<产物目录>/valuation.json" --out "<产物目录>/region_plans.json" --max-plans 5
python "<SKILL_DIR>/scripts/region_gate.py" --requirement "<产物目录>/requirement.json" --plans "<产物目录>/region_plans.json" --out "<产物目录>/region_gate.json"
```

读 `region_gate.json` 的 `decision`（四选一，含义与后续动作见 `references/spot-picking.md`）照走。`pick` 时做 S1-S4（大区收口 → 景点池 → 🛑闸门A选点 → 回填+定向精采）；**大区表/景点表格式、关键词构造、坑位全在 `references/spot-picking.md`**。两条硬规矩：

- 选点后必须定向重采（关键词换景点级），**第一轮语料归档成 `.round1.json` 不许覆盖**。
- 闸门 A 之前**不许出现逐日行程**（大区表只给「建议天数」）。

## L2.5 路线规划 + 景点介绍

```bash
python "<SKILL_DIR>/scripts/route_plan.py" --valuation "<产物目录>/valuation.json" --out "<产物目录>/route_plans.json"
python "<SKILL_DIR>/scripts/spot_extract.py" --plans "<产物目录>/route_plans.json" --out "<产物目录>/spots.json"
```

脚本聚类出 ≤5 条主路线方案 + 景点去重，**LLM 校订后呈现**（命名/推荐理由/变体/来源帖子）。算法、可调参数、呈现规范、景点介绍写法见 `references/route-plan.md`。

## 人工确认（两道闸门，硬性暂停 🛑）

两闸门决策对象不同（「去哪几个点」vs「这几个点怎么串」），**必须分两次、都停**，不得合并、不得同轮继续下一步。

**闸门 A · 选点**（L2.4 后，仅 `need_pick=true`）：贴「大区表 + 景点表」，问「走哪个大区 / 去哪些点」，结束本轮。放行条件、三种回复的对应动作见 `references/spot-picking.md` §S3。

**闸门 B · 选路线**（L2.5 后，永远执行）：分两层呈现——① 推荐方案表（≤5 条 + 各自来源帖子）+ 景点介绍（核心景点当面列，不是只落盘文件）；② 候选价值表（供逐条标「高/一般/无价值」）。**放行前必做「需求点覆盖核对」**：逐项比对 `requirement.must_visit`/`note` 与 `spots.json`，用户点名但语料没覆盖的点，联网实查后补进 `景点介绍.md` 单列一节（是什么/怎么去/当季可达性/是否值得单开），**不要假装进了主路线、也不要硬塞进逐日行程**。

两闸门都要求**已收到用户明确回复**（选方案，或授权「继续/你定」）才放行。用户只说「直接给我攻略」也不能免——先展示方案+景点，一句话请他确认。标注结果回写 `valuation.json` 的 `user_label`（高价值优先、无价值剔除）。

## L3 生成

按 `references/l3-generation.md` 执行。要点：

1. 输入：`requirement.json`（缺 `departure` 默认注入「广州」；`must_visit` 是硬约束，拆不开要在正文说明）+ `valuation` 取 `user_label≠无价值`（未标注用 qualified）+ `route_plans` 选定的 plan_id 主线。
2. **L3.0 食宿实价核查**（主 agent 自做，起 subagent 之前；规程 `references/food-lodging.md`）：`food_lodging.py plan` 出清单 → 逐条 WebSearch → 拿不到上 Edge（限速 5s，遇滑块记 blocked）→ `food_lodging.py merge` 落 `food_lodging.json`。第三章数字**只许从这里取**，查不到写「平台暂无评分（已查 X/Y）」+ 深链。
3. **起 5 个隔离 subagent 并行**（general-purpose，互不通信）输出到 `L3/`——4 底座 + 美食猎手（只捞真实吃帖，不写行程、不出评分数字）。名字、输出文件、prompt 模板见 `references/l3-generation.md`。
4. **收敛**：出对比点评表 + 推荐意见 + 冲突汇总，交用户选一篇，再按 `templates/guide.md` 七章骨架归并成最终 md+html（速览表按逐日开销重算、章末景点一览从第二章回填，不抄底座稿）。

## L4 天气

按 `references/l4-weather.md` 执行。要点：读逐日行程选 3-4 个核心地点（户外密集优先 + 出发/返程城市），跑脚本（未来/过去双轨，零 key）：

```bash
python "<SKILL_DIR>/scripts/weather_l4.py" \
    --cities "广州,从化,新丰,南雄" --start 2026-11-27 --end 2026-11-30 \
    --format json > "<产物目录>/weather.json"
```

`--cities` 参数写法、坐标坑（`CN_COORDS`）、输出字段见 `references/l4-weather.md` §2。LLM 生成四部分（概览表/逐日调整/穿衣带伞/装备），**固定写进第七章**——md 只替换第七章、不动一~六章，再从同一份 md 重跑 `md2html.py`（不许手改 html）。

## L5 TAS 版式（从 md 派生，必做）

按 `references/tas-export.md`（§3 契约/§4 映射/§5 坑位）执行。两份交付物分工固定：md/html 回答「凭什么可信」，`-TAS.html` 回答「几点在哪、花多少、点哪下单」。

1. **LLM 抽 `tas_trip.json`**（只搬 md 事实）：`cost` 人均整数元；`platform` 仅 `12306/携程/大众点评/高德`；`desc` 以时间打头；不新增 md 没有的事实。
2. **校验+渲染**：

```bash
python "<SKILL_DIR>/scripts/tas_export.py" \
    --trip "<产物目录>/tas_trip.json" --md "<产物目录>/<目的地>-<日期段>.md" --out "<产物目录>/<目的地>-<日期段>-TAS.html"
```

退出码与 `--allow-mismatch` 等开关见 `references/tas-export.md` §2。渲染器不弹浏览器，交付用 present_files。

## 最终 md / html 结构（单一来源）

- **md 七章骨架、验收标准、字段硬规则、自查清单全在 `templates/guide.md`**。章号固定「一~七」，附录「参考来源」不编号。
- **html 一律由 `md2html.py` 从 md 生成**，不手写：

```bash
python "<SKILL_DIR>/scripts/md2html.py" \
    "<产物目录>/<目的地>-<日期段>.md" "<产物目录>/<目的地>-<日期段>.html" \
    --title "<目的地>攻略" --sub "<天数> · <出行类型> · 含天气与行程调整" --check
```

版式骨架/主题/占位符契约见 `templates/README.md`；`--check` 校验七章齐全+顺序+第一章首尾两表。唯一例外是 `-TAS.html`（TAS 渲染器产物，改它见 L5）。

## 铁律（最高优先级，勿违反）

1. **L3 前必须暂停**：L2.5 后展示方案+景点即结束本轮，未获明确回复前禁起 subagent、禁写正文、禁出成品。
2. **L2.4 走不走听 `region_gate.py`**，不得凭感觉跳过；`need_pick=true` 必走分诊+闸门A。
3. **浏览器只用 Edge**：登录态/打开网页操作经浏览器插件操控本机已登录 Edge，禁止 WorkBuddy 内置浏览器。
4. **数字必须可溯源**：第三章食宿取自 `food_lodging.json`、TAS 数字与 md 同源；查不到写「暂无评分（已查 X/Y）」+ 深链，禁编。
5. **零付费**：禁一切付费 skill/接口；小红书 Spider_XHS、B站官方接口、天气 Open-Meteo/wttr.in；控制采集频率，遵守平台速率限制。
