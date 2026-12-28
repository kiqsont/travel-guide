# travel-guide · 旅游攻略生成（可溯源）

一个自包含的 WorkBuddy skill：检索小红书、B站、搜索引擎的真实攻略 → 筛选打分 → 人工双闸门确认 → 生成七章攻略 md/html + TAS 行程版 → 附天气与调整建议。全程零付费接口。

本仓库 = skill 本体 + 运行所需全部外部工具，**clone 下来配好 Cookie 即可用**。

---

## 一、仓库结构

```
travel-guide/
├── SKILL.md                    # skill 入口：流程索引、命令、铁律
├── README.md                   # 本文件
├── requirements.txt            # Python 依赖（一次装齐）
├── install.py                  # 把仓库安装到 .workbuddy/skills/travel-guide
├── references/                 # 各阶段规程（7 篇）
│   ├── l2-scoring.md           #   L2 筛选打分
│   ├── spot-picking.md         #   L2.4 大区分诊 + 闸门A
│   ├── route-plan.md           #   L2.5 路线方案 + 景点介绍
│   ├── food-lodging.md         #   L3.0 食宿实价核查
│   ├── l3-generation.md        #   L3 五 subagent 生成与收敛
│   ├── l4-weather.md           #   L4 天气
│   └── tas-export.md           #   L5 TAS 版式
├── scripts/                    # 12 个基础脚本 + check_env.py 自检
│   ├── ensure_edge.py          #   拉起 Edge（登录态前置）
│   ├── xhs_collect.py          #   L1 小红书（封装 Spider_XHS）
│   ├── merge.py                #   L1 三通道合并去重
│   ├── l2_score.py             #   L2 打分
│   ├── gen_scoring_doc.py      #   同步打分参数文档
│   ├── route_plan.py           #   L2.4 / L2.5 路线聚类
│   ├── region_gate.py          #   L2.4 开关判定
│   ├── spot_extract.py         #   L2.5 景点去重抽取
│   ├── food_lodging.py         #   L3.0 食宿清单/合并
│   ├── weather_l4.py           #   L4 天气（Open-Meteo）
│   ├── tas_export.py           #   L5 校验 + 调 TAS 渲染器
│   ├── md2html.py              #   md → html + 七章校验
│   └── check_env.py            #   环境自检
├── templates/                  # 最终攻略模板
│   ├── guide.md                #   七章大纲契约
│   ├── guide.html / guide.css  #   html 骨架与主题
│   ├── README.md               #   模板占位符契约
│   └── tas_trip.sample.json    #   TAS 输入示例
├── example/                    # 一次真实运行产物（云南 21 天，2027.01.04—01.24）
│   └── 云南-21天/               #   中间 JSON + L3 对照稿 + 最终 md/html/TAS + 运行记录.md
└── tools/                      # 随仓库携带的外部工具
    ├── Spider_XHS/             #   小红书采集（含 node_modules/crypto-js）
    ├── bilibili/               #   B站采集（bili_cli.py + README）
    └── travel-agent-skill/     #   TAS 网页渲染器（MIT）
```

### 示例运行（example/云南-21天）

`example/云南-21天/` 是用本 skill 真实跑出的一条 21 天单人线路（昆明→大理→丽江→香格里拉→梅里/孔雀山→无底湖→稻城亚丁→318→成都）：

| 文件 | 说明 |
|---|---|
| `云南-2027元旦后.md` / `.html` | 最终七章攻略（可溯源正文） |
| `云南-2027元旦后-TAS.html` | TAS 行程版（逐日开销、预约、导航入口） |
| `运行记录.md` | 实际执行命令、结果、与理想流程的差异（如实记录） |
| `requirement.json` → `candidates.json` → `valuation.json` → `route_plans.json` / `spots.json` | L1–L2.5 中间产物 |
| `food_lodging.json`、`weather.json`、`weather_archive_ref.json` | 食宿核价与天气数据 |
| `景点介绍.md`、`L3/*` | L2.5 景点介绍与 L3 五份对照稿 |
| `tas_trip.json` | 从最终 md 抽取的 TAS 输入 |

### 依赖关系（谁用谁）

| 使用方 | 依赖文件 / 工具 | 说明 |
|---|---|---|
| `scripts/xhs_collect.py` | `tools/Spider_XHS/xhs_cli.py`、`.env` | 优先读 skill 自带 `tools/`，找不到再回退工作区 `<workspace>/tools/` |
| `tools/Spider_XHS` | `node`（>=18）、`node_modules/crypto-js`、Python 包 | 签名要用 Node；`node_modules` 已入库免 `npm install` |
| `SKILL.md` L1 通道2 | `tools/bilibili/bili_cli.py` | 搜索免登录；字幕需 Edge 登录态 |
| `scripts/md2html.py` | `templates/guide.html`、`templates/guide.css`、`markdown` | 默认路径相对 skill 目录 |
| `scripts/tas_export.py` | `tools/travel-agent-skill/scripts/generate_travel_web.py` | 可用 `--tas` 或环境变量 `TRAVEL_GUIDE_TAS` 覆盖 |
| `scripts/gen_scoring_doc.py` | `scripts/l2_score.py` → `references/l2-scoring.md` | 改权重后同步文档 |
| `scripts/check_env.py` | 以上全部 | 安装后跑一遍 |
| `SKILL.md` 全部阶段 | `references/*.md`、`templates/guide.md` | 规程与骨架，缺一不可 |

---

## 二、环境要求

| 项 | 要求 | 用途 |
|---|---|---|
| Python | 3.9+ | 全部脚本 |
| Node.js | 18+ | Spider_XHS 的小红书签名 |
| Microsoft Edge | 已安装 + 登录小红书/B站 | B站字幕、登录态页面（**只用 Edge，不用内置浏览器**） |
| WorkBuddy | 开启浏览器扩展控制 Edge | 登录态采集 |
| 网络 | 可访问小红书、B站、Open-Meteo | 采集与天气 |

> 验证环境为 Windows；`ensure_edge.py` 的进程检测用 `tasklist`，其他系统可手动启动 Edge 后继续。

---

## 三、安装

### 方式 A：直接 clone 到 skill 目录（推荐）

在 WorkBuddy 工作区根目录执行（项目级，仅当前工作区可用）：

```bash
git clone <本仓库地址> .workbuddy/skills/travel-guide
```

或安装到用户级（所有项目可用）：

```bash
git clone <本仓库地址> ~/.workbuddy/skills/travel-guide
```

### 方式 B：已 clone 到别处，再安装

```bash
python install.py                 # 装到当前工作区 .workbuddy/skills/travel-guide
python install.py --user          # 装到 ~/.workbuddy/skills/travel-guide
python install.py --target <目录> --force
```

### 安装 Python 依赖

```bash
pip install -r requirements.txt
# 国内可加镜像：pip install -r requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple
```

### 配置小红书 Cookie（必填，且不入库）

```bash
# Windows Git Bash / macOS / Linux
cp tools/Spider_XHS/.env.example tools/Spider_XHS/.env
# Windows PowerShell: Copy-Item tools\Spider_XHS\.env.example tools\Spider_XHS\.env
```

打开 `tools/Spider_XHS/.env`，填入浏览器登录小红书后的 Cookie（至少含 `a1` 与 `web_session`）：

```dotenv
COOKIES='a1=xxxx; web_session=xxxx; ...'
```

> `.env` 已在 `.gitignore` 中，**不会**被提交；Cookie 过期后重填即可。

### 安装后自检

```bash
python scripts/check_env.py
```

全部 `OK`（允许 WARN，如尚未填 Cookie 会 WARN）即可开始使用。

---

## 四、使用

在 WorkBuddy 对话中触发（如「帮我做一份云南 7 天旅游攻略」或 `@skill:travel-guide`），skill 会：

1. 在工作区根建 `<目的地>-<天数>天/` 目录，产物全部落在这里；
2. 按 `SKILL.md` 的 L1 → L2 →（L2.4 闸门A）→ L2.5 → 闸门B → L3 → L4 → L5 执行；
3. 关键命令示例（`<SKILL_DIR>` 替换为实际 skill 路径）：

```bash
# L1 小红书
python "<SKILL_DIR>/scripts/xhs_collect.py" \
  --queries "云南旅游攻略,云南自由行" --num 8 --sort hot --with-note \
  --out "<产物目录>/xhs_candidates.json"

# L1 B站
python "<SKILL_DIR>/tools/bilibili/bili_cli.py" collect \
  --queries "云南旅游攻略" --num 8 --must-contain "云南,大理,丽江" \
  --out "<产物目录>/bili_candidates.json"

# 环境自检
python "<SKILL_DIR>/scripts/check_env.py"
```

### 路径解析规则

- `xhs_collect.py` 找 Spider_XHS 的顺序：`TRAVEL_GUIDE_XHS_DIR` → `<skill>/tools/Spider_XHS` → `<workspace>/tools/Spider_XHS`；
- `tas_export.py` 找渲染器的顺序：`TRAVEL_GUIDE_TAS` → `<skill>/tools/travel-agent-skill/...` → `<workspace>/tools/travel-agent-skill/...`；
- `md2html.py` 默认用本 skill 的 `templates/`。

因此无论装在项目级、用户级，还是沿用旧的工作区 `tools/` 布局都能跑。

---

## 五、常见问题

| 现象 | 处理 |
|---|---|
| 小红书返回登录失效 / `COOKIES` 为空 | 重新登录小红书，更新 `tools/Spider_XHS/.env` 的 `COOKIES` |
| `Node runtime failed to start` | 安装 Node.js（>=18）并确保 `node` 在 PATH |
| B站字幕取不到 | 先 `python scripts/ensure_edge.py` 拉起 Edge，并确认 WorkBuddy 浏览器扩展已启用；视频本身无 `ai-zh` 轨时按 `SKILL.md` 兜底（只留标题+简介） |
| `markdown` 缺失 | `pip install -r requirements.txt` |
| 想提交代码 | `git status` 确认没有把 `.env` 加入暂存区 |

## 六、第三方工具与许可

- `tools/Spider_XHS/`：小红书采集，来源上游仓库，说明见其 `README.md`；
- `tools/bilibili/`：B站采集 CLI，说明见其 `README.md`；
- `tools/travel-agent-skill/`：TAS 网页渲染器，MIT License（见目录内 `LICENSE`）。

以上工具版权归各自作者所有，随仓库打包仅为开箱即用；如对外分发请遵守各自许可。
