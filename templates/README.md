# templates/ —— 最终攻略 HTML 的版式定义

`scripts/md2html.py` 从此目录读版式，Python 里不再有 HTML 字符串常量。改版式只改这里。

| 文件 | 作用 | 对应参数 |
|---|---|---|
| `guide.html` | 骨架（head + 页头 + 正文容器） | `--template` |
| `guide.css` | 主题（配色 / 排版 / 表格 / 打印） | `--css` |
| `guide.md` | **最终攻略 md 的七章大纲契约**（L3 收敛、L4 天气都按它填） | 无（文档） |

## 骨架占位符（string.Template 语法）

| 占位符 | 含义 |
|---|---|
| `$title` | 文档标题，纯文本且已 HTML 转义；`<title>` 与 `<h1>` 共用 |
| `$sub` | 副标题**整块**（`<div class="sub">…</div>`）；`--sub` 为空时渲染为空串，不留空 div |
| `$css` | `guide.css` 全文，内联进 `<style>` 以保持产出单文件自包含 |
| `$body` | Markdown 渲染后的正文 |

四个占位符缺任何一个，脚本会直接报错并指出缺哪个。需要字面量美元符号时写连续两个。

## 正文结构从哪来

`$body` 是 `markdown.markdown(md, extensions=["tables","fenced_code","sane_lists"])` 的结果，所以**板块划分由 md 的标题层级决定，模板只管样式**：

| md | html | 视觉 |
|---|---|---|
| `## 板块名` | `<h2>` | 左侧 4px 橙色竖线，唯一的板块标记 |
| `### / ####` | `<h3>` / `<h4>` | 小节，逐级降色 |
| 表格 | `<table>` | 圆角卡片 + 隔行底色 |
| `> 引用` | `<blockquote>` | 左竖线米色块 |
| `---` | `<hr>` | 分隔线 |

要调板块划分，改 md；不要把 `<h2>` 手写进 md。

## 换一套版式

```bash
python scripts/md2html.py 攻略.md 攻略.html --template templates/guide.html --css my-theme.css
```

复制 `guide.css` 改 `:root` 里的七个变量即可换色；要做大改（加目录、加侧栏、双栏）复制 `guide.html` 改结构。

## 结构校验：`--check`

md 的结构契约在 `guide.md`（固定七章）。渲染时加 `--check` 会按章序校验二级标题：

```bash
python scripts/md2html.py 攻略.md 攻略.html --check
```

- 七章齐全且顺序正确 → 打印 `[ok]`，退出码 0。
- 缺章或错序 → 逐条打印问题，**仍会写出 html**，但退出码 3（流水线里当作失败处理）。

校验只认章标题里的关键词（见 `md2html.py` 的 `CHAPTERS`）：`出行概览 / 每日 / 住宿 / 倒计时 / 避雷 / 行李 / 天气`。所以章标题可以带前后缀（「二、每日详细行程（含开销）」也行），但关键词不能换。附录「参考来源」不在七章内，随便放最后，不参与校验。

## 与其它 skill 的 html 的关系

最终稿一律用本目录这套版式。`travel-itinerary-planner` 等底座自带的 HTML 模板只在 L3 中间稿 `L3/` 里作对照，**不参与最终稿**。
