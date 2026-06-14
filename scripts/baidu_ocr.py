#!/usr/bin/env python3
"""百度云 OCR CLI：通用文字识别（智能排版）+ 表格识别（Markdown）。

凭证读自环境变量 BAIDU_OCR_API_KEY / BAIDU_OCR_SECRET_KEY，
access_token 缓存于 ~/.claude/.baidu_ocr_token.json。
"""

import argparse
import base64
import json
import os
import sys
import threading
import time
import warnings
from pathlib import Path

warnings.filterwarnings("ignore")  # 屏蔽 urllib3/ssl 等无关告警，保持 stderr 干净

try:
    import requests
except ImportError:
    sys.exit("缺少依赖 requests，请先安装：pip install requests")

TOKEN_URL = "https://aip.baidubce.com/oauth/2.0/token"
ACCURATE_URL = "https://aip.baidubce.com/rest/2.0/ocr/v1/accurate"
GENERAL_URL = "https://aip.baidubce.com/rest/2.0/ocr/v1/general"
TABLE_URL = "https://aip.baidubce.com/rest/2.0/ocr/v1/table"
TOKEN_CACHE = Path.home() / ".claude" / ".baidu_ocr_token.json"
SETUP_HINT = "凭证配置见 references/setup.md"

def _env_int(name, default):
    try:
        v = int(os.environ.get(name, ""))
        return v if v > 0 else default
    except ValueError:
        return default


# QPS：百度每个接口默认 10，这里默认放慢到 5 留富足空间。可用环境变量覆盖。
QPS_LIMIT = _env_int("BAIDU_OCR_QPS", 5)
# 最小间隔留 20% 安全余量，避免卡在边界导致滚动 1 秒窗口内挤到 >QPS。
MIN_INTERVAL = 1.2 / QPS_LIMIT

MAX_ATTEMPTS = 3  # 空结果或报错时最多尝试 3 次，仍无果则判为「无数据」
TOKEN_INVALID_CODES = {110, 111}  # access_token 失效/过期 → 强制刷新后重试
QPS_ERROR_CODES = {18}  # QPS 超限 → 退避至少一个 1 秒窗口后重试


# --------------------------------------------------------------------------- #
# 进程内限速：按接口隔离的内存时间戳 + 线程锁，确保同一接口调用间隔 >= MIN_INTERVAL
# 注意：仅在单进程内生效（含多线程）；批量时若每张图单独起进程则不跨进程节流，
# 此时靠较低的默认 QPS 余量 + error_code 18 重试兜底。
# --------------------------------------------------------------------------- #
_throttle_lock = threading.Lock()
_last_call = {}  # endpoint_url -> 上次调用时间戳


def throttle(endpoint_url):
    """对单个接口做 QPS 限速（进程内、按接口隔离）。"""
    with _throttle_lock:  # 持锁期间串行化对同一接口的访问
        last = _last_call.get(endpoint_url, 0.0)
        wait = MIN_INTERVAL - (time.time() - last)
        if wait > 0:
            time.sleep(wait)
        _last_call[endpoint_url] = time.time()


# --------------------------------------------------------------------------- #
# 凭证 / token
# --------------------------------------------------------------------------- #
def get_access_token(force=False):
    """返回有效 access_token，优先用缓存；force=True 时忽略缓存强制重取。"""
    now = time.time()
    if not force and TOKEN_CACHE.exists():
        try:
            cached = json.loads(TOKEN_CACHE.read_text())
            if cached.get("token") and cached.get("expires_at", 0) > now + 60:
                return cached["token"]
        except (json.JSONDecodeError, OSError):
            pass

    api_key = os.environ.get("BAIDU_OCR_API_KEY")
    secret_key = os.environ.get("BAIDU_OCR_SECRET_KEY")
    if not api_key or not secret_key:
        sys.exit(
            "未设置环境变量 BAIDU_OCR_API_KEY / BAIDU_OCR_SECRET_KEY。\n" + SETUP_HINT
        )

    params = {
        "grant_type": "client_credentials",
        "client_id": api_key,
        "client_secret": secret_key,
    }
    try:
        resp = requests.get(TOKEN_URL, params=params, timeout=15)
        data = resp.json()
    except (requests.RequestException, json.JSONDecodeError) as exc:
        sys.exit(f"获取 access_token 失败：{exc}")

    if "access_token" not in data:
        sys.exit(
            f"获取 access_token 失败：{data.get('error_description') or data}\n" + SETUP_HINT
        )

    token = data["access_token"]
    expires_at = now + int(data.get("expires_in", 2592000))
    try:
        TOKEN_CACHE.parent.mkdir(parents=True, exist_ok=True)
        TOKEN_CACHE.write_text(json.dumps({"token": token, "expires_at": expires_at}))
    except OSError:
        pass  # 缓存失败不影响本次调用
    return token


# --------------------------------------------------------------------------- #
# 输入归一化
# --------------------------------------------------------------------------- #
def build_input_payload(args):
    """根据 --image / --url / --pdf 构造请求参数（三选一）。"""
    provided = [bool(args.image), bool(args.url), bool(args.pdf)]
    if sum(provided) != 1:
        sys.exit("请用 --image / --url / --pdf 三者之一指定输入。")

    if args.image:
        path = Path(args.image).expanduser()
        if not path.is_file():
            sys.exit(f"找不到图片文件：{path}")
        return {"image": base64.b64encode(path.read_bytes()).decode()}

    if args.url:
        return {"url": args.url}

    path = Path(args.pdf).expanduser()
    if not path.is_file():
        sys.exit(f"找不到 PDF 文件：{path}")
    return {
        "pdf_file": base64.b64encode(path.read_bytes()).decode(),
        "pdf_file_num": str(args.page),
    }


def call_ocr(url, token, payload, result_key):
    """POST 到百度 OCR，带重试。

    重试触发：网络/解析异常、返回 error_code、或结果为空（result_key 对应的
    数组为空）。最多尝试 MAX_ATTEMPTS 次。token 失效（110/111）时自动刷新。

    返回 (data, problem)：
      - 成功且有内容 → (data, None)
      - 全部尝试用尽仍无果 → (last_data_or_None, 问题描述字符串)，由调用方判为「无数据」
    """
    problem = None
    data = None
    for attempt in range(1, MAX_ATTEMPTS + 1):
        throttle(url)  # QPS 限速（按接口隔离，跨进程生效）
        try:
            resp = requests.post(
                url,
                params={"access_token": token},
                data=payload,
                headers={"Content-Type": "application/x-www-form-urlencoded"},
                timeout=30,
            )
            data = resp.json()
        except (requests.RequestException, json.JSONDecodeError) as exc:
            problem = f"网络/解析异常：{exc}"
            data = None
            time.sleep(0.5 * attempt)
            continue

        if "error_code" in data:
            code = data["error_code"]
            problem = f"error_code {code}：{data.get('error_msg', '')}"
            if code in TOKEN_INVALID_CODES:
                token = get_access_token(force=True)  # 刷新 token 后再试
                time.sleep(0.5 * attempt)
            elif code in QPS_ERROR_CODES:
                time.sleep(1.0 + 0.5 * attempt)  # 退避至少一个 1 秒窗口
            else:
                time.sleep(0.5 * attempt)
            continue

        if data.get(result_key):  # 有内容 → 成功
            return data, None

        problem = "空结果（未识别到内容）"  # 无 error 但结果为空，重试
        time.sleep(0.5 * attempt)

    return data, problem


# --------------------------------------------------------------------------- #
# general：智能排版
# --------------------------------------------------------------------------- #
def reflow_words(words_result):
    """按坐标把 words_result 聚类成行并保持阅读顺序，返回纯文本。"""
    items = []
    for w in words_result:
        loc = w.get("location") or {}
        items.append(
            {
                "words": w.get("words", ""),
                "top": loc.get("top", 0),
                "left": loc.get("left", 0),
                "height": loc.get("height", 0),
            }
        )
    if not items:
        return ""

    items.sort(key=lambda it: (it["top"], it["left"]))
    avg_h = sum(it["height"] for it in items) / len(items) or 1
    threshold = avg_h * 0.6

    lines = []
    current = [items[0]]
    current_top = items[0]["top"]
    for it in items[1:]:
        if abs(it["top"] - current_top) <= threshold:
            current.append(it)
        else:
            lines.append(current)
            current = [it]
            current_top = it["top"]
    lines.append(current)

    out = []
    for line in lines:
        line.sort(key=lambda it: it["left"])
        out.append(" ".join(it["words"] for it in line if it["words"]))
    return "\n".join(out)


def run_general(args, token):
    payload = build_input_payload(args)
    payload["probability"] = "true"
    url = GENERAL_URL if args.fast else ACCURATE_URL
    data, problem = call_ocr(url, token, payload, "words_result")

    if problem is not None:  # 重试 MAX_ATTEMPTS 次后仍无果 → 无数据
        print(f"[无数据] 已尝试 {MAX_ATTEMPTS} 次：{problem}", file=sys.stderr)
        if args.json:
            return json.dumps(
                {"words_result": [], "status": "no_data", "detail": problem},
                ensure_ascii=False,
                indent=2,
            )
        return ""

    if args.json:
        return json.dumps(data, ensure_ascii=False, indent=2)
    return reflow_words(data.get("words_result", []))


# --------------------------------------------------------------------------- #
# table：还原成 Markdown
# --------------------------------------------------------------------------- #
def cells_to_grid(cells, merge_fill=True):
    """根据 row/col span 把单元格列表铺成二维网格。

    百度的 row_end / col_end 是开区间（指向末位的下一格），故网格尺寸
    取 max(row_end) / max(col_end)。

    merge_fill=True（默认）：合并单元格的值**重复填满**它覆盖的所有格，
    分组列 / 合并表头不会塌陷（如「结果指标」跨 7 行会填满这 7 行）。
    merge_fill=False：仅在 (row_start, col_start) 放字、跨格留空。
    """
    if not cells:
        return []

    def span_end(c, key_end, key_start):
        return c.get(key_end, c.get(key_start, 0) + 1)

    height = max(span_end(c, "row_end", "row_start") for c in cells)
    width = max(span_end(c, "col_end", "col_start") for c in cells)
    grid = [["" for _ in range(width)] for _ in range(height)]
    for c in cells:
        r0 = c.get("row_start", 0)
        c0 = c.get("col_start", 0)
        word = (c.get("words", "") or "").strip()
        if merge_fill:
            r1 = span_end(c, "row_end", "row_start")
            c1 = span_end(c, "col_end", "col_start")
            for r in range(max(0, r0), min(height, r1)):
                for col in range(max(0, c0), min(width, c1)):
                    grid[r][col] = word
        elif 0 <= r0 < height and 0 <= c0 < width:
            grid[r0][c0] = word
    return grid


def grid_to_markdown(grid):
    if not grid:
        return ""
    width = max(len(row) for row in grid)
    norm = [row + [""] * (width - len(row)) for row in grid]

    def fmt(row):
        return "| " + " | ".join(cell.replace("|", "\\|") for cell in row) + " |"

    lines = [fmt(norm[0]), "| " + " | ".join(["---"] * width) + " |"]
    lines.extend(fmt(r) for r in norm[1:])
    return "\n".join(lines)


def run_table(args, token):
    payload = build_input_payload(args)
    data, problem = call_ocr(TABLE_URL, token, payload, "tables_result")

    if problem is not None:  # 重试 MAX_ATTEMPTS 次后仍无果 → 无数据
        print(f"[无数据] 已尝试 {MAX_ATTEMPTS} 次：{problem}", file=sys.stderr)
        if args.json:
            return json.dumps(
                {"tables": [], "status": "no_data", "detail": problem},
                ensure_ascii=False,
                indent=2,
            )
        return ""

    parsed = []
    merge_fill = getattr(args, "merge_fill", True)
    for t in data.get("tables_result", []):
        grid = cells_to_grid(t.get("body", []), merge_fill=merge_fill)
        parsed.append(grid)

    if args.json:
        return json.dumps(
            {"tables": [{"rows": g} for g in parsed]}, ensure_ascii=False, indent=2
        )

    if not parsed:
        return ""
    blocks = []
    for i, grid in enumerate(parsed, 1):
        header = f"## 表格 {i}\n\n" if len(parsed) > 1 else ""
        blocks.append(header + grid_to_markdown(grid))
    return "\n\n".join(blocks)


# --------------------------------------------------------------------------- #
# batch：批量识别一个目录 / 一组图，按尺寸过滤图标，输出聚合 JSON
# --------------------------------------------------------------------------- #
IMG_EXTS = {".png", ".jpg", ".jpeg", ".bmp", ".webp"}


def collect_images(paths, min_bytes, max_ratio):
    """从给定的文件/目录路径收集图片，按最小字节数与最大宽高比过滤图标。

    返回 (kept, skipped)：kept 为通过过滤的路径列表（已排序），
    skipped 为 [(path, 原因)]。宽高比过滤需要 Pillow，缺失则跳过该项过滤。
    """
    try:
        from PIL import Image  # 仅 batch 用到，按需导入
    except ImportError:
        Image = None

    candidates = []
    for p in paths:
        path = Path(p).expanduser()
        if path.is_dir():
            candidates.extend(
                sorted(x for x in path.iterdir() if x.suffix.lower() in IMG_EXTS)
            )
        elif path.is_file():
            candidates.append(path)
        else:
            candidates.append(path)  # 不存在，留给后面报 skip

    kept, skipped = [], []
    for path in candidates:
        if not path.is_file():
            skipped.append((str(path), "文件不存在"))
            continue
        if path.stat().st_size < min_bytes:
            skipped.append((str(path), f"过小（<{min_bytes}B，疑似图标）"))
            continue
        if Image is not None and max_ratio > 0:
            try:
                with Image.open(path) as im:
                    w, h = im.size
                ratio = max(w, h) / max(1, min(w, h))
                if ratio > max_ratio:
                    skipped.append((str(path), f"宽高比 {ratio:.1f} >{max_ratio}"))
                    continue
            except OSError:
                skipped.append((str(path), "无法打开图片"))
                continue
        kept.append(path)
    return kept, skipped


def run_batch(args, token):
    kept, skipped = collect_images(args.inputs, args.min_bytes, args.max_ratio)

    results = []
    for path in kept:
        # 为每张图构造一个轻量 args，复用 run_general / run_table
        sub_args = argparse.Namespace(
            image=str(path), url=None, pdf=None, page=1,
            json=True, output=None,
            fast=getattr(args, "fast", False),
            merge_fill=getattr(args, "merge_fill", True),
        )
        runner = run_table if args.mode == "table" else run_general
        raw = runner(sub_args, token)
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError:
            payload = {"status": "error", "detail": "结果非 JSON"}
        status = payload.get("status", "ok")
        results.append(
            {"file": str(path), "status": status, "result": payload}
        )
        print(f"  [{status}] {path.name}", file=sys.stderr)

    summary = {
        "mode": args.mode,
        "total_input": len(kept) + len(skipped),
        "processed": len(kept),
        "skipped": [{"file": f, "reason": r} for f, r in skipped],
        "results": results,
    }
    return json.dumps(summary, ensure_ascii=False, indent=2)


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #
def add_common_args(p):
    p.add_argument("--image", help="本地图片文件路径")
    p.add_argument("--url", help="图片 URL")
    p.add_argument("--pdf", help="本地 PDF 文件路径")
    p.add_argument("--page", type=int, default=1, help="PDF 页码（默认 1）")
    p.add_argument("--json", action="store_true", help="输出完整结构化 JSON")
    p.add_argument("--output", help="把结果写到文件而非打印到终端")


def main():
    parser = argparse.ArgumentParser(description="百度云 OCR CLI")
    sub = parser.add_subparsers(dest="command", required=True)

    p_general = sub.add_parser("general", help="通用文字识别（智能排版）")
    add_common_args(p_general)
    p_general.add_argument(
        "--fast", action="store_true", help="用标准版（省额度）代替高精度版"
    )

    p_table = sub.add_parser("table", help="表格识别 → Markdown")
    add_common_args(p_table)
    p_table.add_argument(
        "--no-merge-fill", dest="merge_fill", action="store_false",
        help="合并单元格不重复填充（仅首格放字）",
    )

    p_batch = sub.add_parser("batch", help="批量识别目录/多图，输出聚合 JSON")
    p_batch.add_argument("inputs", nargs="+", help="图片文件或目录（可多个）")
    p_batch.add_argument(
        "--mode", choices=["general", "table"], default="general",
        help="批量识别模式（默认 general）",
    )
    p_batch.add_argument(
        "--min-bytes", type=int, default=40000,
        help="小于此字节数的图视为图标跳过（默认 40000）",
    )
    p_batch.add_argument(
        "--max-ratio", type=float, default=20.0,
        help="宽高比超过此值的图跳过（默认 20，需 Pillow；设 0 关闭）",
    )
    p_batch.add_argument("--fast", action="store_true", help="general 模式用标准版")
    p_batch.add_argument("--output", help="把聚合 JSON 写到文件")

    args = parser.parse_args()
    token = get_access_token()

    if args.command == "general":
        result = run_general(args, token)
    elif args.command == "table":
        result = run_table(args, token)
    elif args.command == "batch":
        result = run_batch(args, token)
    else:
        parser.error("未知子命令")

    if getattr(args, "output", None):
        out_path = Path(args.output).expanduser()
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(result, encoding="utf-8")
        print(f"已写入：{out_path}", file=sys.stderr)  # 状态走 stderr，stdout 留给数据
    else:
        print(result)


if __name__ == "__main__":
    main()
