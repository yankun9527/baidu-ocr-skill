---
name: baidu-ocr
description: 基于百度云 OCR 的文字识别工具。支持通用文字识别（图片转文字 / 截图识别 / PDF 文字提取，按坐标智能排版成对 AI 友好的文本）和表格识别（还原成 Markdown 表格，含合并单元格）。输入支持本地图片、图片 URL、PDF。当用户需要「OCR」「识别图片/截图里的文字」「图片转文字」「提取 PDF 文字」「识别表格」「截图里的表格转 Markdown」时使用。
version: 0.1.0
origin: custom
---

# baidu-ocr

调用百度云 OCR 接口做文字识别。两个子命令：`general`（通用文字识别 + 智能排版）和 `table`（表格识别 → Markdown）。

## 前置条件

需要设置两个环境变量（百度智能云 OCR 应用的 API Key / Secret Key）：

```bash
export BAIDU_OCR_API_KEY="你的 API Key"
export BAIDU_OCR_SECRET_KEY="你的 Secret Key"
```

如何申请凭证、配置环境变量、以及常见错误码排查，见 `references/setup.md`。
access_token 会自动获取并缓存到 `~/.claude/.baidu_ocr_token.json`，无需手动管理。

## 用法

脚本路径：`{baseDir}/scripts/baidu_ocr.py`，仅依赖 `requests`。

### 通用文字识别

按文字坐标聚类还原行/阅读顺序，默认输出干净的纯文本：

```bash
python {baseDir}/scripts/baidu_ocr.py general --image screenshot.png
python {baseDir}/scripts/baidu_ocr.py general --url https://example.com/a.jpg
python {baseDir}/scripts/baidu_ocr.py general --pdf doc.pdf --page 2
```

- 默认用高精度含位置版；加 `--fast` 切到标准版（免费额度更高、精度略低）。
- 加 `--json` 输出含 `words` / `location` / `probability` 的完整结构。

### 表格识别

还原成 Markdown 表格（最易被 LLM 直接读懂），合并单元格按 span 铺格：

```bash
python {baseDir}/scripts/baidu_ocr.py table --image report.png
python {baseDir}/scripts/baidu_ocr.py table --pdf report.pdf --page 1
```

- 加 `--json` 输出 `{tables: [{rows: [[cell, ...]]}]}` 结构化数据。
- 多个表格会分别以 `## 表格 N` 标题输出。
- **合并单元格默认重复填充**：合并格（如分组列「结果指标」跨多行、跨列表头）的值会填满它覆盖的所有格，分组/合并表头不塌陷。加 `--no-merge-fill` 可改回「仅首格放字、跨格留空」。

### 批量识别

吃一个或多个图片文件 / 目录，自动跳过图标类小图，输出聚合 JSON：

```bash
python {baseDir}/scripts/baidu_ocr.py batch ./images_dir
python {baseDir}/scripts/baidu_ocr.py batch a.png b.png --mode table --output out.json
```

- `--mode general|table`：批量识别模式（默认 general）。
- `--min-bytes N`：小于此字节数的图视为图标跳过（默认 40000）。
- `--max-ratio R`：宽高比超过 R 的图跳过（默认 20，需 Pillow；设 0 关闭）。
- `--fast`：general 模式用标准版省额度。
- 输出聚合 JSON：`{mode, total_input, processed, skipped:[{file,reason}], results:[{file,status,result}]}`；每图独立重试，单图失败标 `no_data` 不中断整批；进度打到 stderr，数据走 stdout/`--output`。

### 公共参数（general / table）

| 参数 | 说明 |
|---|---|
| `--image PATH` | 本地图片（jpg/png，base64 上传，编码后 < 4M） |
| `--url URL` | 图片网络链接 |
| `--pdf PATH` | 本地 PDF |
| `--page N` | PDF 页码，默认 1 |
| `--json` | 输出完整结构化 JSON |
| `--output PATH` | 结果写文件（如 `out.md` / `out.json`）而非打印 |

输入 `--image` / `--url` / `--pdf` 三者必须且只能选一个（batch 子命令用位置参数指定图片/目录）。

## 接口契约（供其它 skill / 脚本串联调用）

这个 skill 设计成**可被其它 skill 直接当命令行工具调用**。契约稳定：

- **调用方式**：`python <SKILL_DIR>/scripts/baidu_ocr.py <general|table> <输入参数...>`，
  其中 `<SKILL_DIR>` = `~/.claude/skills/baidu-ocr`（在 SKILL 文档里用 `{baseDir}` 指代）。
- **stdout = 纯数据**：成功时 stdout 只含识别结果——
  - 非 `--json`：`general` 输出纯文本，`table` 输出 Markdown 表格；
  - 加 `--json`：stdout 是一段合法 JSON（见下）；
  - 加 `--output PATH`：结果写入文件，stdout 为空，仅 stderr 打印「已写入：PATH」。
- **stderr = 状态/告警**，不污染 stdout，便于直接管道或捕获。
- **退出码**：成功 `0`；配置类硬错误（缺凭证、输入参数错误、找不到文件）非零退出，信息打到 stderr。
- **重试与「无数据」**：单次识别遇到 **空结果 / 百度 error_code / 网络异常** 会自动重试，最多 **3 次**；token 失效（110/111）时自动刷新后重试。3 次仍无果则判为「无数据」——**退出码 0**，stdout 为空（`--json` 下为 `{"...": [], "status": "no_data", "detail": "..."}`），诊断信息打到 stderr。这样批量识别时单张失败不会中断整批。

调用方据此可以：捕获 stdout 拿结果、检查退出码判断成败、用 `--json` 拿结构化数据再自行解析。

### --json 输出结构

`general --json`（透传百度原始结构，关键字段）：

```json
{
  "words_result": [
    {"words": "第一行文字", "location": {"top": 30, "left": 40, "width": 200, "height": 28},
     "probability": {"average": 0.99, "min": 0.97, "variance": 0.0}}
  ],
  "words_result_num": 1,
  "log_id": 123456789
}
```

`table --json`（已整理成行列网格，合并单元格默认重复填充，`--no-merge-fill` 改为仅首格放字）：

```json
{
  "tables": [
    {"rows": [["姓名", "科目", "成绩"], ["张三", "数学", "95"]]}
  ]
}
```

### 串联示例

```bash
SKILL=~/.claude/skills/baidu-ocr/scripts/baidu_ocr.py

# 1) 截图转文字，结果交给其它处理
TEXT=$(python "$SKILL" general --image screenshot.png)

# 2) 表格图转 Markdown，写文件后供文档/PPT 类 skill 读取
python "$SKILL" table --image report.png --output table.md

# 3) 拿结构化 JSON 做后续解析（jq 取第一个表的行数）
python "$SKILL" table --image report.png --json | jq '.tables[0].rows | length'
```

## QPS 限速

百度每个接口默认 QPS=10。脚本默认放慢到 **5** 留富足空间，内置**按接口隔离的进程内限速**（内存时间戳 + 线程锁），保证同一接口两次调用有节流，无需手动加 sleep。

- **安全余量**：实际间隔取 `1.2 / QPS`（默认 QPS=5 → 0.24s ≈ 4.2 次/秒），避免卡在边界偶发超限。
- **可调**：设环境变量 `BAIDU_OCR_QPS`（如 `BAIDU_OCR_QPS=2` 放慢、`=10` 跑满）即可整体调速。
- **生效范围**：进程内（含多线程）。批量识别时若每张图单独起一个进程，进程内锁不跨进程——靠较低的默认 QPS 余量 + 下面的重试兜底；若需严格跨进程节流，在**单进程内循环**调用即可。
- **配合重试**：万一仍触发 QPS 超限（error_code 18），重试逻辑会退避至少一个 1 秒窗口后再试，最多 3 次。

## 说明

- 当前覆盖：通用文字识别 + 表格识别（含合并单元格还原）+ 批量识别。
- 后续可扩展：卡证票据识别、表格导出 xlsx（需额外依赖 openpyxl）、多栏版面切分、`auto` 自动判表。
