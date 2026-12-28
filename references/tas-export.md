# L5 · TAS 版式攻略导出

> 工具：`<SKILL_DIR>/tools/travel-agent-skill`（下称 TAS，JSON 配置版网页生成器）
> 渲染器：`<SKILL_DIR>/tools/travel-agent-skill/scripts/generate_travel_web.py`
> 封装脚本：`<SKILL_DIR>/scripts/tas_export.py`
> 样例：`templates/tas_trip.sample.json`

## 1. 为什么要有这一份

最终 md 追求「可溯源」，TAS 版式追求「可执行」：时间轴、每项人均开销、每日小计、一键跳 12306 / 携程 / 点评 / 高德。同一趟行程，两套交付物各答一半问题：

| | `<目的地>-<日期段>.md` / `.html`（md2html） | `<目的地>-<日期段>-TAS.html` |
|---|---|---|
| 回答 | 这条路线凭什么可信（参考了哪些帖、为什么这么排） | 我几点在哪、花多少钱、点哪下单 |
| 结构 | 七章骨架（概览→逐日→食宿→倒计时→提醒→行李→天气） | Hero + 逐日卡片 + 美食 + 预算条 + 清单 |
| 生成 | `md2html.py` 从 md 渲染 | TAS 从 `tas_trip.json` 渲染 |
| 数字来源 | L3/L4 正文 | **必须与 md 一致**（脚本会逐日核对，不一致退出码 3） |

**两份都不能省**：md 是主交付，TAS html 是「能照着走」的视图。TAS 版式**只从 md 派生**，不新增事实、不改口径。

## 2. 两步流程

```bash
# ① LLM 抽取：从最终 md 写 <产物目录>/tas_trip.json（结构见 §3 契约）
# ② 校验 + 与 md 逐日核对 + 渲染：
python "<SKILL_DIR>/scripts/tas_export.py" \
    --trip "<产物目录>/tas_trip.json" \
    --md   "<产物目录>/<目的地>-<日期段>.md" \
    --out  "<产物目录>/<目的地>-<日期段>-TAS.html"
```

脚本做的事：
1. **normalize**：补 `color` / `status` / `for` / `platforms` / `foods[].price` 默认值，LLM 只写有信息量的字段。
2. **validate**：结构 + 枚举校验（`platform` 只能是 12306/携程/大众点评/高德；`status` 只能 confirmed/pending；`cost` 为非负整数）。失败退出码 2，逐条列错。
3. **cross-check**：先从 md 章一「本趟速览」表取逐日人均开销（行首 `| D1 |`，取该行倒数第二个 `¥` 值=当日开销，最后一个是累计）；取不到回退章二每日引言里的「今日开销** ¥1,040」。逐日与 `sum(items.cost)` 比对，容差默认 5%（另有 10 元下限）。超差退出码 3 并给 `D3 +84` 这种明细。
4. **render**：把 normalize 后的 JSON 写到临时文件，调 TAS 渲染器 `--input/--output/--no-open`，输出到目标路径。失败退出码 4。

常用开关：`--allow-mismatch`（确认是 md 区间价/口径差异时降级为告警）、`--no-render`（只校验）、`--tol 0.08`（放宽容差）。

## 3. tas_trip.json 契约

```jsonc
{
  "trip":  { "name": "粤北赏秋 4天3晚", "subtitle": "广州出发 · 银杏红叶双线",
             "from_to": "广州南 - 韶关", "days": 3, "budget": 1500,
             "weather": "8~21°C 晴", "hero_desc": "可选，缺省用 weather" },
  "team":  [{ "name": "我" }, { "name": "妈妈", "age": 56, "notes": "少走路" }],
  "days":  [{ "day": 1, "theme": "广州 → 南雄 · 帽子峰银杏",
              "items": [{ "icon": "🚄", "title": "高铁出发",
                          "desc": "08:12 G6032 广州南→韶关 1h05 ¥104.5",
                          "cost": 105, "platform": "12306",
                          "status": "confirmed", "for": [0, 1],
                          "note": "妈妈不能吃辣，点清汤锅", "url": "可选的真实深链" }] }],
  "foods": [{ "name": "梅岭鹅王", "shop": "南雄梅岭鹅王(总店)", "price": "45元",
              "keyword": "南雄梅岭鹅王" }],
  "budget":[{ "label": "往返高铁", "cost": 210 }],
  "platforms": "可省，缺省补 12306/携程/点评/小红书/高德",
  "tips": ["≤5 条，每条 ≤30 字"],
  "checklist": ["≤8 条"]
}
```

字段规矩：

- `cost` 一律**人均**（整数，元）。渲染器只做加法，不做人数分摊——多人出行的包车/整间房先在脑内除完人数再写。
- `platform` 四选一，决定按钮颜色与跳转：火车 → `12306`；机票/酒店 → `携程`；吃饭/小吃 → `大众点评`；景点/班车/公交/自驾/导航 → `高德`。写别的值直接校验失败（TAS 的 `BURL` 只有这四家）。
- `url` 可选：md 里已有真实深链（酒店详情页、点评店铺页、景区购票页）就填，渲染器优先用它；不填则按 `platform` 拼搜索入口（高德会拼上 `title`）。**不填不报错，别为了填而编链接。**
- `status`：`confirmed` = md 里已核过实价/已确认可订；`pending` = 待确认。第二章「预约状态表」照抄最省事。
- `for`：下标指向 `team`，缺省全员。带老人小孩时用来标「只有谁参加」。
- `desc` 以时间开头（`09:00` / 或 `上午 ·`），因为 TAS 版式没有独立时间列，时间只能落在 desc 里。

## 4. md → TAS 字段映射（照这张表抽，别自创）

| TAS | 取自最终 md | 抽法 |
|---|---|---|
| `trip.name` | 一级标题 | 「目的地 + 天数」压成 `粤北赏秋 4天3晚` |
| `trip.subtitle` | 章一「一句话结论」 | 截到 ≤30 字，留最有说服力的半句 |
| `trip.from_to` | 章一「往返大交通」表首末段 | `广州南 - 韶关` |
| `trip.days` | 章二 `### Dn｜` 数量 | 与 `days[]` 长度必须相等 |
| `trip.budget` | 章一「总开销」合计中位数 | 只留数字（`8,500` → `8500`） |
| `trip.weather` | 章七「天气概览」 | 压成 `8~21°C 晴` |
| `days[].theme` | 章二标题 `Dn｜日期 周几 · 主题` | 取「·」之后；去掉「（宿：xx）」 |
| `days[].items[]` | 章二该天 上午/中午/下午/晚上 的 bullet | 一个可执行动作一条；合并「交通+买票」这类同源动作 |
| `items[].icon` | bullet 首个 emoji | 没有就从语义挑（🚄🚌🍜🍂🏨🎫🚶） |
| `items[].title` | bullet 加粗词 | ≤10 字 |
| `items[].desc` | bullet 的时长/车次/价格带/评分/体力 | 时间打头，塞最有决策价值的 2-3 个参数，≤40 字 |
| `items[].cost` | bullet 里的人均数字 | 区间取中位取整；md 没写就 0（门票免费） |
| `foods[]` | 章三「美食」 | `name` 菜名 / `shop` 店名 / `price` 人均 / `keyword` 小红书搜索词 |
| `budget[]` | 章一「总开销」表 | 分类名 ≤6 字，金额取中位 |
| `tips[]` | 章五 避雷表 + 省钱句 | 挑「不说会踩坑」的，≤5 条 |
| `checklist[]` | 章六 行李清单 | 本趟特有项优先，通用项砍到 ≤8 |

## 5. 坑位（踩过的）

- **预算条比例**：`budget[]` 合计应≈`trip.budget`，否则进度条失真（脚本只告警）。`trip.budget` 是「人均预估总花费」，不是用户口头的预算上限——写上限会让「总计 vs 剩余」看着像超支。
- **每日小计**：卡片右下角 `本日小计` = 该天 `items.cost` 之和，必须与 md 速览表的「当日开销」对得上。对不上先怀疑漏抽了住宿/门票。
- **hero 那句副标题**：原版渲染器把 `weather` 硬拼成「…的避暑天堂」，本项目已改成 `hero_desc or weather`。换季目的地（赏秋/冰雪）一定要给 `hero_desc` 或纯温度串，别再出现「避暑」。
- **别改渲染出的 HTML**：要改版式改 `<SKILL_DIR>/tools/travel-agent-skill/scripts/generate_travel_web.py` 的 `CSS`，要改内容重跑 `tas_export.py`。
- **不要用 `generate_final_guide.py`**：那份 24KB 脚本里 `TRIP`/`DAYS` 是成都+重庆 6 天 5 晚的硬编码，换目的地就得改代码，只作上游参考。
- **打开方式**：`tas_export.py` 传 `--no-open` 给渲染器，不弹浏览器；交付用 `present_files` 给用户看。

## 6. 交付话术

```
TAS 版式（能照着走、能点单）：<产物目录>/<目的地>-<日期段>-TAS.html
可溯源正文（为什么这么排）：<产物目录>/<目的地>-<日期段>.md（/ .html）
```

一句话区分两份文件的用途，别让用户以为重复。
