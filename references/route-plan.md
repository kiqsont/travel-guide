# L2.5 路线规划推荐规则与契约

L2.5 是 L2 之后、人工确认之前的一步「小」路线规划推荐。职责：把合格候选（`initial_value != "无"`）的 `extracted.route` 聚成**至多 5 条主路线方案**，让用户看到「有几条主流走法、每条走法看哪些帖子」，据此确定大致流程，给 L3 提供优质前置输入（L3 可把用户选中的方案当主线约束）。

## 定位

- 输入：`valuation.json`（L2 产物，含 text / extracted / scores / commercial / initial_value）。
- 输出：`route_plans.json`。
- 性质：**确定性脚本聚类 + LLM 校订呈现**。脚本只出「分组骨架 + 融合路线 + 来源清单 + 自动名」，方案命名、推荐理由、变体提示由 LLM 在呈现环节完成。
- 不替代人工确认，而是它的前置：让用户先看「路线方向」，再看「价值表」逐条标注。

## 两种调用方式（别混用）

`route_plan.py` 服务于两个环节，输入语料和参数都不一样：

| 用途 | 语料 | 参数 | 产物 | 回答的问题 |
|---|---|---|---|---|
| **L2.4 大区分诊** | 第一轮粗采（省名/大区名关键词） | `--max-plans 5` | `region_plans.json` | 走哪片大区（可能互斥） |
| **L2.5 路线推荐** | 第二轮精采（景点级关键词） | 默认（`--max-plans 5`、`--threshold 0.20`） | `route_plans.json` | 这条线怎么串成 N 天 |

**关键坑**：`--max-plans` 是「**最多切成几片**」，不是「一定切出几片」——凝聚聚类降到该簇数就停，只受 `--threshold` 影响是否提前停。所以：

- 传 `--max-plans 8` 而语料只有 7 篇 → **一篇都不合并**，产出 7 个「方案」，等于没聚类。
- 传 `--max-plans 5` 而语料 30 篇 → 强制切成 5 簇，同属一片的（昆明·大理线 / 大理·洱海线）也会被拆开，**必须在呈现前人工合并**。

L2.4 的 `need_pick` 判定不看聚类出的「方案数」（那是被参数决定的），看 `requirement.scope` + `must_visit`，见 `references/spot-picking.md`。

## 算法（scripts/route_plan.py，确定性）

1. **过滤**：`initial_value != "无"` 且 `extracted.route` 非空。
2. **节点抽取**：route 按「→」拆**顶层节点**（主线地名），展开「()」**子点**（景点内部点位）；节点做尾缀归一化（去「森林公园/林场/市区」等）。
3. **去泛词**：`GENERIC = {韶关, 韶关站, 韶关东站, 南雄, 南雄市区, 粤北, 广东, 广州, 深圳}`（精确匹配）不参与聚类/命名——避免「韶关出发」这类行政泛词把市区美食帖吸进主线。
4. **相似度**：两条路线 = 去泛词后节点集合的覆盖率 `匹配数 / max(len(a), len(b))`；节点匹配用「相等 / 子串包含 / 公共子串 ≥2」表达「同区域」。
5. **凝聚聚类**（平均链接）：反复合并平均相似度最高的两簇，直到簇数 ≤ `MAX_PLANS` 或最相似度 < `THRESHOLD`。
6. **排序**：簇按 `W_VALUE×平均 total + W_SCALE×min(规模/4, 1)` 降序，取 top `MAX_PLANS` 为推荐方案，其余归 `others`。
7. **融合**：簇内顶层节点按「频次降序（折叠同义词后）」取前 `ROUTE_MAX` 个连主线；子点按频次列 `alt_stops`。
8. **同义词折叠** `_fold`：互相「真包含」的节点折叠到最高频代表（如「南雄帽子峰」→「帽子峰」），用于命名与融合，避免「南雄帽子峰·帽子峰」式重复。

## 可调参数（scripts/route_plan.py 顶部常量）

| 参数 | 默认 | 含义 |
|---|---|---|
| `MAX_PLANS`（`--max-plans`） | 5 | 聚类**最多**保留的簇数；簇数降到此值即停（见「两种调用方式」的坑） |
| `THRESHOLD`（`--threshold`） | 0.20 | 路线覆盖率低于此值不再合并（提前停） |
| `ROUTE_MAX` | 10 | 融合主线最多节点数 |
| `W_VALUE` / `W_SCALE` | 0.8 / 0.2 | 方案排序的价值 / 规模权重 |
| `GENERIC` | 见上 | 排除的泛行政词 |
| `SUFFIXES` | 见脚本 | 归一化尾缀 |

## 输出契约（route_plans.json）

```
顶层：schema_version / generated_at / requirement / method / threshold / max_plans
      / plan_count / qualified_source_count / plans[] / others[]
plans[i]：plan_id / name(自动名) / route(融合主线) / alt_stops(补充点) / days_hint
         / score / source_count / commercial_count / source_seqs / sources[]
sources[j]：seq / title / url / platform / initial_value / commercial / commercial_hints
           / total / days / route（按 total 降序，价值高的排前面）
others[]：name / route / source_seqs（超出 MAX_PLANS 的小簇，供 LLM 判断是否并入）
```

## LLM 呈现规范（脚本跑完后）

1. **校订命名**：自动名只作参考，改成用户能秒懂的方案名（如「帽子峰·坪田线」→「南雄银杏核心线」）。
2. **写推荐理由**：每条一句——为什么值得选、适合谁、和别的方案差在哪（长/短线、人多人少、赏叶/摄影/美食）。
3. **点明变体**：方案 sources 里若存在「同主线不同走法」（如从化进的 4 天版 vs 韶关进的 2 天版），在来源清单或理由里点出，帮用户选版本。
4. **列来源帖子**：每个方案**必须**带出 sources 清单（标题 + 链接 + 初判 + 商业标记 + 天数 + 路线），让用户点开对照。
5. **可合并/拆分**：脚本聚类是骨架，明显不合理的分组（如两方案其实同主题）可在呈现时合并；不要为凑 5 个而强行拆分。

## 景点整理与介绍（路线推荐之后）

路线推荐确定后，把推荐路线里的景点**整理去重**、再逐景点生成**介绍描述**，让用户看完路线就知道「每个点值不值得去、怎么玩、什么季节去」。分脚本抽取 + LLM 校订生成两步：

### ① 脚本抽取（scripts/spot_extract.py，确定性）

- 输入 `route_plans.json`，遍历每条 `route`（主线，role=核心）与 `alt_stops`（补充点，role=补充）。
- 节点归一化（去尾缀）、去泛行政词 `GENERIC`（与 route_plan.py 一致，另含「广深」）。
- 标 `kind`：命中「国道/省道/县道/公路/高速」→「道路」，否则「地点」。
- 去重：互相「真包含」折叠到最短高频代表（「南雄帽子峰」→「帽子峰」）；更细别名合并（「岭南红叶世界」≈「新丰红叶世界」）交 LLM。
- 输出 `spots.json`，按「核心在前 → 覆盖来源数降序」排序。

### ② LLM 校订 + 生成介绍（联网实查、可溯源）

1. **校订**：合并别名；剔除纯交通/泛词/短语节点（`G323国道`、`县道344`、`自驾进`、`广深` 等）；保留景观公路（`落羽杉公路`）；县名（乳源/始兴/阳山）保留作区域枢纽、给区域级介绍。
2. **写介绍**：每个景点一段 60–120 字——是什么 / 核心看点（含季节限定，银杏/红叶/落羽杉）/ 最佳时节 / 门票·交通·停留时长等实用提示。信息**联网实查**，并从该景点 `source_seqs` 对应的攻略帖里取实况佐证。
3. **回写与呈现**：把介绍写回 `spots.json` 的 `intro` 字段；生成 `景点介绍.md`（每景点一节，标注出现在哪几个推荐方案），作为 L2.5 呈现的一部分（与推荐方案表对照）。

### 输出契约（spots.json）

```
顶层：schema_version / generated_at / plan_count / spot_count / spots[]
spots[i]：name / aliases[] / kind(地点|道路) / role(核心|补充)
         / plans[]（出现在哪些推荐方案）/ source_seqs[] / source_count / intro(LLM 回写)
```

## 与 L3 的衔接

用户确认后，把「选中的方案（plan_id）+ 用户标注的 user_label」作为 L3 的主线约束与优先级输入；L3 参考内容仍读 `qualified.json`（含全文），`route_plans.json` 提供「主线骨架」帮 L3 定行程走向，`spots.json`（含 `intro`）提供「景点介绍素材」，帮 L3 直接引用景点描述、减少重复实查。
