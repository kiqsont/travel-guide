# tools/bilibili — B站内容提取工具

L1 采集的 B站通道。**搜索免登录**（官方接口，只要首页下发的 `buvid3`），**字幕走登录态**（借浏览器的手，不做 Cookie 解密）。
零付费，只依赖 `requests`。

## 快速上手

```bash
# 1) 搜索 + 详情 → 统一候选清单（L1 主入口）
python tools/bilibili/bili_cli.py collect \
    --queries "云南旅游攻略,云南自驾攻略" --num 8 --detail-limit 6 \
    --must-contain "云南,大理,丽江,昆明" \
    --out .workbuddy/runs/云南-2026-12-06/bili_candidates.json

# 2) 生成 wbi 签名地址 → 交给已登录的 Edge 打开
python tools/bilibili/bili_cli.py url --bvid BV1bx7rztENR

# 3) 浏览器里全选复制 → 剪贴板落盘 → 解析并回写候选清单
python tools/bilibili/bili_cli.py sub --bvid BV1bx7rztENR \
    --player-json _player_BV1bx7rztENR.json \
    --candidates bili_candidates.json \
    --out-txt _sub_BV1bx7rztENR.txt
```

## 子命令

| 子命令 | 作用 | 关键参数 |
|---|---|---|
| `collect` | 多关键词搜索 + 详情补全 → 统一候选清单 JSON | `--queries`（必填）、`--num`、`--order`、`--must-contain`、`--detail-limit`、`--min/max-duration`、`--out` |
| `search` | 单关键词搜索，原始条目（排障/调参） | `keyword`、`--num`、`--order` |
| `view` | 单个视频详情（简介全文 / cid / 统计） | `bvid` |
| `url` | 生成 wbi 签名的 player 地址 | `--bvid`、`--aid`、`--cid` |
| `tracks` | 列出字幕轨，判断有没有 `ai-zh` | `--bvid`、`--player-json`（可省） |
| `sub` | player JSON → `[mm:ss]` 文本，可回写候选清单 | `--bvid`、`--player-json`、`--candidates`、`--max-chars` |
| `frames` | 抽关键帧（远程定位，不下整片） | `--bvid`、`--from-sub`、`--step`、`--max-frames`、`--points`、`--out` |
| `visual` | 把读到的画面文字回写候选清单 | `--bvid`、`--text`、`--candidates`、`--frames` |

## 输出契约（`collect`）

顶层：`success / schema_version / generated_at / platform / channel / queries / count / errors / items[]`

单条 `items[]`：

```
id            "bili-<BV号>"
platform      "bilibili"
channel       "bili_search"
title         已剥掉 <em> 高亮标签
author        UP主      author_id   mid
url           https://www.bilibili.com/video/<BV号>
publish_time  YYYY-MM-DD（东八区）
metrics       {likes, collects, comments, shares, plays, danmaku}
media_type    "video"
bvid / aid / cid / pages / duration_sec
desc          简介全文（view 接口；未补详情时是搜索结果的截断版）
text          title + "\n" + desc（有字幕后会被 sub 覆盖为「字幕 + 【视频简介】」）
guide_hits    攻略词命中数（0-4）
has_subtitle  bool（sub 成功回写后为 true）
has_visual    bool（visual 成功回写后为 true）  visual_chars / visual_frames
```

`channel` 固定 `bili_search`，对应 `merge.py` 的通道上限（默认 ≤3）。

## 三个必须知道的接口事实（2026-12 实测）

1. **搜索不需要登录**。`x/web-interface/search/type` 只要一个 `buvid3`（访问首页自动下发）；没有它会 `-412`，脚本会重建会话重试。
2. **字幕必须登录，且必须走 wbi 版**。普通 `x/player/v2` 的 `subtitle_url` 现在是**空串**，只有 `x/player/wbi/v2`（`w_rid` 签名）才给真实地址。签名不需要 Cookie，`url` 子命令现算（`wts` 有时效，打开前再生成）。
3. **`need_login_subtitle` 才是判别字段**。`true` = 没登录；`false` 且 `subtitles: []` = 这条视频本身没有 AI 字幕。旅行 vlog 里后者很常见，直接走「标题 + 简介」兜底，别反复重试。

## 字幕那一步怎么抓（浏览器侧）

`sub` 需要一份 player JSON。获取方式（用**用户自己的 Edge/Chrome 扩展**，不要用内置浏览器，它没有登录态）：

1. `tab_focus` 把标签页提到前台（**必须先 focus**，否则按键落到别的窗口，剪贴板里还是旧内容）。
2. 打开 `url` 子命令打印的地址。
3. 点一下页面 → `Ctrl+A` → `Ctrl+C`。
4. 落盘并校验大小：

```bash
powershell -NoProfile -Command "Get-Clipboard -Raw | Set-Content -Encoding UTF8 '_player.json'"
```

正常 3–5KB。只有一百多字节 = 复制没生效，重新 focus 再复制。

> 为什么必须走剪贴板：浏览器渲染 JSON 时内容在纯文本节点里，`dom_cua_get_visible_dom` 返回空字符串。剪贴板是唯一稳定的文本出口。复制来的 JSON 带视觉换行，脚本已压平。

## 关键帧（画面通道）

字幕告诉你**他说了什么**，关键帧告诉你**他展示了什么**。行程表、路线图、价格、店名、门票——
这些常常只在画面上，口播里一句带过甚至不提。

```bash
# 抽帧：远程 ffmpeg 定位，每帧约 1 秒，不用下载整片（17 分钟 720p 全片 230MB）
python tools/bilibili/bili_cli.py frames --bvid BV1bx7rztENR \
    --from-sub _sub_BV1bx7rztENR.txt --step 150 --max-frames 6 --out frames/

# 用 ViewImage 读 frames.json 里列的帧（一次 3-4 张），把画面文字写进 txt，再回写
python tools/bilibili/bili_cli.py visual --bvid BV1bx7rztENR \
    --text visual.txt --candidates bili_candidates.json --frames 6
```

回写后 `text` 末尾多一节 `【画面文字】`，与字幕/简介并列，L2 抽取时能区分来源。

**什么时候值得抽**：

- 值得：地图讲解、行程表/价格表、图文混排、合集盘点类——画面就是信息主体。
- 不值得：口播 vlog（人物 + 硬字幕）。实测 `BV1bx7rztENR` 抽 6 帧，内容全是「人物口播」或「车窗外风景 + 硬字幕」，
  与字幕轨高度重复，抽帧纯属浪费。
- 所以**默认不开**，先看字幕+简介够不够；不够再补 ≤8 帧（最多 2 个视频），别一次抽满。

**点位选择**：`--from-sub` 取字幕段落起点当锚点，但连续口播的 cue 之间几乎没有 >1s 停顿，
整段会被并成一个大段落（实测 17 分钟只切出 2 段）——所以脚本会在空档按 `--step` 补点，再均匀降采样到 `--max-frames`。

**清晰度**：免登录 `qn=64`（720p）是上限，读画面文字够用。1080p 需要登录态，但 `playurl` 要 Cookie，脚本拿不到，别为画质折腾。

## 实测基线

| 视频 | 结果 |
|---|---|
| `BV1bx7rztENR` 云南 6天5晚（17:28） | ai-zh 轨 → 575 cue / 6136 字 / 7 段，回写后 6011 字 |
| `BV1xS421o7bm` 云南5日游（11:28，59万播放） | `subtitles: []`，无 AI 字幕 → 简介兜底（简介本身就是 10 条行程建议） |
| `BV1bx7rztENR` 抽帧（6 帧 / 720p） | 每帧约 1 秒；画面为人物口播 + 车窗外景 + 硬字幕，与字幕轨重复，**抽帧收益低** |

字幕**没有标点是原样特性**（B站 ai-zh cue 即无标点短句），不要补——数字地名常跨 cue 被切断，乱补更糟。

## 坑位

- **`-412` / `-352`**：搜索风控，多半 `buvid3` 缺失/失效；脚本会重建会话重试，连续失败就降级搜索引擎通道。
- **标题带 `<em class="keyword">`**：入库前必须剥标签（脚本已做）。
- **`duration` 是 `"11:28"` 字符串**，不是秒（脚本已做转换）。
- **`desc` 可能是 `"-"`**：UP主没写简介，回写时会跳过，不写噪音行。
- **`ai_status` 0/1**：字幕还在生成，别死等。
- **`collect` 的 `--must-contain` 必传**：B站综合搜索会串味（搜云南能出重庆三日游）。
- **别用 `--order click`**：按播放排会混进大量猎奇/风景片，`totalrank`（默认）才贴攻略意图。
- **不需要抽帧**：攻略只要口播文案，不像技术视频要读画面上的代码表格，下视频抽帧成本高收益低。

## 依赖

- Python 3.9+、`requests`
- 取字幕额外需要：已登录 B站的浏览器 + WorkBuddy 浏览器扩展（接管标签页 + 剪贴板）
