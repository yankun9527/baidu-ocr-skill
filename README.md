# baidu-ocr

> 基于百度云 OCR 的 Claude Code Skill —— 把图片 / 截图 / PDF 里的文字识别成对 AI 友好的文本与表格。

一个自包含的命令行工具，封装百度云通用文字识别与表格识别接口，专为「被 Claude / 其它 skill 编排调用」设计：稳定的 stdout 契约、退出码、自动重试、QPS 限速。

## 功能

- **通用文字识别**（`general`）：按文字坐标做智能排版，还原阅读顺序，输出干净纯文本；可选完整 JSON（含坐标 / 置信度）。
- **表格识别**（`table`）：还原成 Markdown 表格，**合并单元格 / 分组表头自动重复填充**，不塌陷。
- **批量识别**（`batch`）：吃目录 / 多图，按尺寸与宽高比自动跳过图标，输出聚合 JSON。
- **输入**：本地图片、图片 URL、PDF（按页）。
- **工程化**：access_token 自动获取与缓存、按接口隔离的 QPS 限速、空结果 / 报错最多重试 3 次、token 失效自动刷新。

## 快速开始

### 1. 申请凭证

到[百度智能云](https://console.bce.baidu.com/) 开通「文字识别 OCR」，创建应用，拿到 **API Key** 和 **Secret Key**。详见 [`references/setup.md`](references/setup.md)。

### 2. 配置环境变量

```bash
export BAIDU_OCR_API_KEY="你的 API Key"
export BAIDU_OCR_SECRET_KEY="你的 Secret Key"
```

> 凭证仅从环境变量读取，**不写入任何文件**；access_token 缓存在 `~/.claude/.baidu_ocr_token.json`（自动管理）。

### 3. 安装为 Claude Code Skill

把本仓库内容放到 `~/.claude/skills/baidu-ocr/`：

```bash
git clone <your-repo-url> ~/.claude/skills/baidu-ocr
```

之后在 Claude Code 里说「识别这张图的文字」「把这个表格转成 Markdown」即可触发。

### 4. 直接命令行使用

```bash
SKILL=~/.claude/skills/baidu-ocr/scripts/baidu_ocr.py

# 通用文字识别
python "$SKILL" general --image screenshot.png
python "$SKILL" general --pdf doc.pdf --page 2 --json

# 表格识别 → Markdown
python "$SKILL" table --image report.png
python "$SKILL" table --image report.png --output out.md

# 批量识别一个目录（自动跳过图标）
python "$SKILL" batch ./images_dir --mode general --output result.json
```

## 依赖

- Python 3，`requests`（必需）
- `Pillow`（仅 `batch` 的宽高比过滤需要，缺失时自动跳过该过滤）

```bash
pip install requests Pillow
```

## 文档

- [设计文档](docs/设计文档.md) —— 设计思路、流程图、配置说明、核心实现
- [接口契约 & 完整用法](SKILL.md)
- [凭证申请与排错](references/setup.md)
- [OCR 工具对比报告](docs/) —— baidu / PaddleOCR-VL / Tesseract / EasyOCR 四方实测

## 许可

MIT，见 [LICENSE](LICENSE)。

## 致谢

本 skill 与文档在 Claude Code 中协作完成。
