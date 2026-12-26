#!/usr/bin/env python3
"""
批量把 Log 素材套双 LUT（官方还原 LUT + 俊晖 CoolTravel 创意 LUT）：
  1) 自动判定品牌与 Log 曲线（大疆 DJI Osmo Pocket 4P：D-Log2 / D-Log；影石 Insta360 Ace Pro 3：I-Log）
  2) 先套对应官方还原 LUT 转 Rec.709，再套俊晖 CoolTravel 创意 LUT（浓郁旅拍风格）

默认输出到素材文件夹下的「色彩处理」子文件夹，文件名追加后缀（默认 -junhuilut），
并在「色彩处理/色彩处理说明.md」写明完整处理过程与未完成色彩处理的文件清单。
追加 --flat 可恢复旧行为：成片输出到源文件同目录。

跨平台：macOS 优先 hevc_videotoolbox，不可用时回退 libx265；依赖 ffmpeg/ffprobe。
"""
import argparse
import re
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

VIDEO_EXTS = {".mp4", ".mov", ".m4v", ".mxf", ".avi", ".mpg", ".mpeg", ".ts"}
DEFAULT_SUFFIX = "-junhuilut"
OUT_DIR_NAME = "色彩处理"
REPORT_NAME = "色彩处理说明.md"
DEFAULT_BITRATE = "80M"

SKILL_ROOT = Path(__file__).resolve().parent.parent
ASSETS = SKILL_ROOT / "assets"
JUNHUI_LUT = ASSETS / "junhui_cooltravel_v2.cube"

# 大疆 Pocket 4P 官方还原表：曲线标识 -> cube
DJI_REC_LUTS = {
    "dlog2": ASSETS / "dji_pocket4p_dlog2_to_rec709.cube",
    "dlog": ASSETS / "dji_pocket4p_dlog_to_rec709.cube",
}
# 影石 Insta360 官方 I-Log 还原表：机型标识 -> cube
INSTA360_REC_LUTS = {
    "acepro3": ASSETS / "insta360_acepro3_ilog_to_rec709.cube",
}
INSTA360_LUT_LABELS = {
    "acepro3": "Insta360 Ace Pro 3 I-Log→Rec.709(BT.1886) 官方 LUT",
}

# Pocket 4P 写入的 D-Log 标签不区分老 D-Log 与 D-Log2（固件都写 "D-Log"），
# auto 模式下按此默认曲线还原；若素材实为另一曲线，用 --curve 显式指定。
DJI_DEFAULT_CURVE = "dlog2"

# 机型 / 品牌识别正则
POCKET4P_RE = re.compile(r"pocket\s*4p|osmo\s*pocket\s*4p|PP-041", re.I)
DJI_RE = re.compile(r"dji|osmo|PP-041", re.I)
INSTA360_RE = re.compile(r"insta360|影石|ace\s*pro|acepro|go\s*ultra|goultra|luna\s*(ultra|pro)", re.I)
INSTA360_LOG_RE = re.compile(r"i[-_ ]?log", re.I)
# 影石机型识别：(正则, 显示名, 内部 key)。key 为空表示当前未配置官方还原表
INSTA360_MODELS = [
    (re.compile(r"ace\s*pro\s*3|acepro3|ace_pro_3", re.I), "Ace Pro 3", "acepro3"),
    (re.compile(r"ace\s*pro\s*2|acepro2|ace_pro_2", re.I), "Ace Pro 2", "acepro2"),
    (re.compile(r"ace\s*pro(?!\s*[23])|acepro(?![23])", re.I), "Ace Pro", "acepro"),
    (re.compile(r"go\s*ultra|goultra", re.I), "GO Ultra", "goultra"),
    (re.compile(r"luna\s*ultra", re.I), "Luna Ultra", "lunaultra"),
    (re.compile(r"luna\s*pro", re.I), "Luna Pro", "lunapro"),
    (re.compile(r"(?<![a-z0-9])x6(?![a-z0-9])", re.I), "X6", "x6"),
    (re.compile(r"(?<![a-z0-9])x5(?![a-z0-9])", re.I), "X5", "x5"),
]


@dataclass
class Decision:
    status: str            # processed / skip / uncertain
    brand: str = "未知"
    model: str = ""
    curve: str = ""
    lut: Path | None = None
    lut_label: str = ""
    reason: str = ""


def run(cmd, check=True):
    p = subprocess.run(cmd, capture_output=True, text=True)
    if check and p.returncode != 0:
        raise RuntimeError(f"命令失败 ({p.returncode}): {' '.join(cmd)}\n{p.stderr[-1500:]}")
    return p


def probe_tags(path: Path):
    """返回 (format_tags dict, video_stream_tags dict)。"""
    fmt = run(["ffprobe", "-v", "error", "-show_entries", "format_tags",
               "-of", "default=noprint_wrappers=1", str(path)])
    st = run(["ffprobe", "-v", "error", "-select_streams", "v:0",
              "-show_entries", "stream=codec_name,width,height,pix_fmt,color_space",
              "-show_entries", "stream_tags",
              "-of", "default=noprint_wrappers=1", str(path)])

    def parse(text):
        out = {}
        for line in text.splitlines():
            if "=" in line:
                k, v = line.split("=", 1)
                k = k.strip()
                if k.startswith("TAG:"):
                    k = k[4:]
                out[k] = v.strip()
        return out

    return parse(fmt.stdout), parse(st.stdout)


def detect_brand(tags: dict, blob: str, filename: str):
    """返回 (brand, source)。brand: DJI / Insta360 / 未知。"""
    cam_model = tags.get("com.dji.camera.CameraModel", "")
    encoder = tags.get("encoder", "")
    if cam_model or POCKET4P_RE.search(encoder) or DJI_RE.search(blob):
        return "DJI", "元数据"
    if INSTA360_RE.search(blob):
        return "Insta360", "元数据"
    # 元数据无品牌信息时，用文件名 / 扩展名兜底
    low = filename.lower()
    if INSTA360_RE.search(filename) or low.endswith((".insv", ".insp")):
        return "Insta360", "文件名"
    if DJI_RE.search(filename):
        return "DJI", "文件名"
    return "未知", ""


def classify_dji(tags: dict, override: str) -> Decision:
    cam_model = tags.get("com.dji.camera.CameraModel", "")
    encoder = tags.get("encoder", "")
    gamma = tags.get("com.dji.camera.ColorGammaSxS", "")
    gl = gamma.lower()
    model = cam_model or encoder or "DJI 未知机型"

    if not gamma.strip():
        return Decision("uncertain", "DJI", model, "",
                        reason="大疆素材但缺少 ColorGamma 元数据，无法判定 Log 曲线，未处理")

    if "d-log2" in gl:
        tag_curve = "dlog2"
    elif "d-log m" in gl or "d-logm" in gl:
        tag_curve = "dlogm"
    elif "d-log" in gl:
        tag_curve = "dlog"
    else:
        return Decision("skip", "DJI", model, "",
                        reason=f"大疆非 Log 素材（ColorGamma={gamma}），无需套 Log 还原表")

    # D-Log M 无对应官方还原表：标签一旦明确为 dlogm，不被 --curve 强制覆盖
    if tag_curve == "dlogm":
        return Decision("uncertain", "DJI", model, "D-Log M",
                        reason="大疆 D-Log M：当前未备 D-Log M 官方还原表，未处理")

    is_p4p = bool(POCKET4P_RE.search(cam_model) or POCKET4P_RE.search(encoder))

    if override in ("dlog2", "dlog"):
        curve, source = override, "命令行 --curve 指定"
    elif tag_curve == "dlog":
        if not is_p4p:
            return Decision("skip", "DJI", model, "D-Log",
                            reason="非 Pocket 4P 的大疆 D-Log 素材：官方还原表不跨机型互用，未处理")
        curve, source = DJI_DEFAULT_CURVE, "机内标签为 D-Log（固件不区分 D-Log/D-Log2），按默认"
    else:
        curve, source = "dlog2", "机内标签"

    if curve not in ("dlog2", "dlog"):
        return Decision("uncertain", "DJI", model, curve,
                        reason=f"未能匹配 {curve} 的官方还原表，未处理")
    if not is_p4p:
        return Decision("skip", "DJI", model, curve,
                        reason=f"非 Pocket 4P 的大疆素材（{curve}）：官方还原表不跨机型互用，未处理")

    lut = DJI_REC_LUTS[curve]
    label = "DJI Pocket 4P " + ("D-Log2" if curve == "dlog2" else "D-Log") + "→Rec.709 官方 LUT"
    return Decision("processed", "DJI", "Osmo Pocket 4P", curve, lut, label,
                    f"{source}，套用 {label}")


def classify_insta360(blob: str, filename: str, override: str) -> Decision:
    model, model_key = "未知机型", ""
    for rx, name, key in INSTA360_MODELS:
        if rx.search(blob) or rx.search(filename):
            model, model_key = name, key
            break

    is_log = bool(INSTA360_LOG_RE.search(blob) or INSTA360_LOG_RE.search(filename)) or override == "ilog"
    if not is_log:
        return Decision("uncertain", "Insta360", model, "",
                        reason="影石素材但未识别到 I-Log 标记（可能非 Log 或元数据不足），未处理")

    if model_key == "acepro3":
        lut = INSTA360_REC_LUTS["acepro3"]
        if not lut.exists():
            return Decision("uncertain", "Insta360", model, "I-Log",
                            reason="影石 Ace Pro 3 I-Log：缺少官方还原表 assets/insta360_acepro3_ilog_to_rec709.cube，未处理")
        label = INSTA360_LUT_LABELS["acepro3"]
        return Decision("processed", "Insta360", model, "I-Log", lut, label,
                        f"识别为 Insta360 Ace Pro 3 I-Log，套用 {label}")

    if not model_key:
        return Decision("uncertain", "Insta360", model, "I-Log",
                        reason="影石 I-Log 素材，但未识别到具体机型（官方还原表按机型提供），未处理")

    return Decision("uncertain", "Insta360", model, "I-Log",
                    reason=f"影石 {model} I-Log：当前仅配置 Ace Pro 3 官方还原表，未备该机型官方 LUT，未处理")


def classify(tags: dict, blob: str, filename: str, override: str = "auto") -> Decision:
    brand, source = detect_brand(tags, blob, filename)
    if brand == "DJI":
        d = classify_dji(tags, override)
    elif brand == "Insta360":
        d = classify_insta360(blob, filename, override)
    else:
        return Decision("uncertain", "未知", "", "",
                        reason="无法识别品牌（大疆 / 影石）及 Log 曲线，未处理")
    if source == "文件名":
        d.reason += "（品牌按文件名判定）"
    return d


def ffmpeg_esc_path(p: Path) -> str:
    # 滤镜串以单引号包裹路径，且 ffmpeg 会对 -vf 字符串做两层解析（filtergraph 层 + 选项层）。
    # 反斜杠最先转义；单引号在单引号包裹内无法用 \' 转义（实测会被吃掉），
    # 正确写法是「闭引号 + 三层转义 + 开引号」，即替换为 '\''' 这 6 个字符。
    s = str(p).replace("\\", "\\\\").replace(":", "\\:")
    return s.replace("'", r"'\\\''")


def build_vf(rec_lut: Path) -> str:
    return (
        f"lut3d=file='{ffmpeg_esc_path(rec_lut)}',"
        f"lut3d=file='{ffmpeg_esc_path(JUNHUI_LUT)}',"
        f"format=yuv420p10le"
    )


def encode_one(src: Path, dst: Path, rec_lut: Path, encoder: str, bitrate: str, overwrite: bool):
    if dst.exists() and not overwrite:
        return "exists", "目标已存在，跳过"

    vf = build_vf(rec_lut)

    video_presets = []
    if encoder in ("auto", "videotoolbox"):
        video_presets.append((
            f"hevc_videotoolbox 硬编 {bitrate}bps",
            ["-c:v", "hevc_videotoolbox", "-profile:v", "main10",
             "-b:v", bitrate, "-tag:v", "hvc1", "-pix_fmt", "yuv420p10le"],
        ))
    if encoder in ("auto", "libx265"):
        video_presets.append((
            f"libx265 软编 {bitrate}bps",
            ["-c:v", "libx265", "-b:v", bitrate, "-preset", "medium",
             "-pix_fmt", "yuv420p10le", "-tag:v", "hvc1"],
        ))

    # 音频优先原样拷贝；仅当目标封装不支持该音轨编码时（如 .mxf/.avi 的 PCM 进 mp4/mov），
    # 才回退 AAC 重编码。
    # 顺序：同一音频模式下先把所有视频预设试完（硬编失败应回退软编且保留音频 copy），
    # 全部视频预设都失败后才换 AAC 重试，避免把「视频编码失败」误当成「音频不兼容」。
    audio_tries = [
        ("copy", ["-c:a", "copy"]),
        ("aac", ["-c:a", "aac", "-b:a", "192k"]),
    ]
    last_err = ""
    for audio_name, audio_args in audio_tries:
        for preset_name, vpreset in video_presets:
            common = ["-i", str(src), "-vf", vf] + audio_args
            p = run(["ffmpeg", "-y"] + common + vpreset +
                    ["-movflags", "+faststart", str(dst)], check=False)
            if p.returncode == 0:
                audio_note = "" if audio_name == "copy" else "（音频重编码 AAC）"
                return "processed", f"{preset_name}{audio_note}"
            last_err = p.stderr[-300:]

    # 全部尝试失败：清理可能残留的 0 字节/半成品目标文件，
    # 否则下次运行会命中「目标已存在，跳过」，把失败伪装成成功
    try:
        dst.unlink(missing_ok=True)
    except OSError:
        pass
    return "error", f"视频/音频编码失败: {last_err}"


def md_cell(text) -> str:
    return str(text).replace("|", "\\|").replace("\n", " ")


def build_report_md(folder: Path, out_root: Path, args, report: dict, elapsed: float) -> str:
    now = time.strftime("%Y-%m-%d %H:%M:%S")
    insta_lut = INSTA360_REC_LUTS["acepro3"]
    lines = []
    lines.append("# 色彩处理说明")
    lines.append("")
    lines.append(f"- 生成时间：{now}")
    lines.append(f"- 素材目录：`{folder}`")
    lines.append(f"- 输出目录：`{out_root}`（本文件所在目录）")
    lines.append(
        f"- 处理参数：目标码率 {args.bitrate}bps；编码器 {args.encoder}"
        f"（auto 即优先 hevc_videotoolbox 硬编，失败回退 libx265 软编）；"
        f"文件名后缀 `{args.suffix}`；递归扫描：{'是' if args.recursive else '否'}；"
        f"强制曲线：{args.curve}"
    )
    lines.append(f"- 本次耗时：{elapsed:.1f} 秒")
    lines.append("")
    lines.append("## 处理链路")
    lines.append("")
    lines.append("1. 读取素材元数据（合并容器级 format 标签与视频流级 stream 标签，format 优先），判定品牌：大疆 DJI / 影石 Insta360。")
    lines.append("2. 判定 Log 曲线：大疆看 `com.dji.camera.ColorGammaSxS`（D-Log2 / D-Log / D-Log M）；影石看 I-Log 标记与机型。")
    lines.append("3. 按品牌 + 机型 + 曲线套用对应官方还原 LUT，把 Log 转为 Rec.709。")
    lines.append("4. 再套俊晖 CoolTravel v2 创意 LUT（`assets/junhui_cooltravel_v2.cube`）。")
    lines.append(
        f"5. 编码输出：HEVC Main10 / yuv420p10le，目标码率 {args.bitrate}bps；"
        "音频优先原样拷贝，封装不支持时回退 AAC 192k；封装 `+faststart`。"
    )
    lines.append("")
    lines.append("## 内置 LUT 清单")
    lines.append("")
    lines.append("| LUT 文件 | 用途 | 状态 |")
    lines.append("| --- | --- | --- |")
    lines.append("| `assets/dji_pocket4p_dlog2_to_rec709.cube` | 大疆 Pocket 4P D-Log2→Rec.709 官方还原表 | 已内置 |")
    lines.append("| `assets/dji_pocket4p_dlog_to_rec709.cube` | 大疆 Pocket 4P D-Log→Rec.709 官方还原表 | 已内置 |")
    lines.append(
        f"| `assets/{insta_lut.name}` | 影石 Ace Pro 3 I-Log→Rec.709(BT.1886) 官方还原表（v2.0，65 阶） | "
        f"{'已内置' if insta_lut.exists() else '**未配置**（影石素材将全部列入未完成）'} |"
    )
    lines.append("| `assets/junhui_cooltravel_v2.cube` | 俊晖 CoolTravel v2 创意 LUT（所有成片共用） | 已内置 |")
    lines.append("")
    lines.append("## 结果汇总")
    lines.append("")
    lines.append("| 分类 | 数量 |")
    lines.append("| --- | --- |")
    lines.append(f"| 已完成色彩处理 | {len(report['processed'])} |")
    lines.append(f"| 未完成：待人工确认 | {len(report['uncertain'])} |")
    lines.append(f"| 未完成：跳过（非 Log / 不支持机型） | {len(report['skip'])} |")
    lines.append(f"| 未完成：编码失败 | {len(report['error'])} |")
    lines.append(f"| 已跳过：目标已存在 | {len(report['exists'])} |")
    lines.append(f"| 已跳过：已是本技能输出 | {len(report['done'])} |")
    lines.append("")

    def table(rows, cols, empty="（无）"):
        """cols: [(key, 中文列名), ...]"""
        if not rows:
            lines.append(empty)
            lines.append("")
            return
        lines.append("| " + " | ".join(label for _, label in cols) + " |")
        lines.append("| " + " | ".join(["---"] * len(cols)) + " |")
        for r in rows:
            lines.append("| " + " | ".join(md_cell(r.get(k, "")) for k, _ in cols) + " |")
        lines.append("")

    lines.append(f"## 已完成色彩处理（本次，{len(report['processed'])}）")
    lines.append("")
    lines.append("> 仅统计本次运行新编码的成片；此前已生成的成片见下方「已跳过：目标已存在」。")
    lines.append("")
    table(report["processed"],
          [("src", "源文件"), ("brand_model", "品牌 / 机型"), ("curve", "Log 曲线"),
           ("reason", "判定说明"), ("lut", "官方还原 LUT"), ("out", "输出文件"), ("enc", "编码方式")],
          "本次没有完成色彩处理的素材。")
    lines.append("## 未完成色彩处理的文件")
    lines.append("")
    lines.append(f"### 待人工确认（{len(report['uncertain'])}）")
    lines.append("")
    table(report["uncertain"],
          [("src", "文件"), ("brand_model", "品牌 / 机型"), ("reason", "原因")], "（无）")
    lines.append(f"### 跳过：非 Log 素材 / 不支持的机型或曲线（{len(report['skip'])}）")
    lines.append("")
    table(report["skip"],
          [("src", "文件"), ("brand_model", "品牌 / 机型"), ("reason", "原因")], "（无）")
    lines.append(f"### 编码失败（{len(report['error'])}）")
    lines.append("")
    table(report["error"],
          [("src", "文件"), ("out", "目标输出"), ("reason", "原因")], "（无）")
    lines.append("## 已跳过（未重复处理）")
    lines.append("")
    lines.append(f"### 目标已存在（{len(report['exists'])}）")
    lines.append("")
    table(report["exists"], [("src", "文件"), ("reason", "原因")], "（无）")
    lines.append(f"### 已是本技能输出（{len(report['done'])}）")
    lines.append("")
    table(report["done"], [("src", "文件"), ("reason", "原因")], "（无）")
    lines.append("## 备注")
    lines.append("")
    lines.append("- 未完成色彩处理的文件未套用任何 LUT，原文件保持不动。")
    lines.append("- 若需重跑并覆盖已有成片，请追加 `--overwrite`；若需旧版「成片放源文件同目录」行为，请追加 `--flat`。")
    lines.append("")
    return "\n".join(lines)


def main():
    ap = argparse.ArgumentParser(description="批量套俊晖风格双 LUT（大疆 Pocket 4P D-Log2/D-Log + 影石 Ace Pro 3 I-Log）")
    ap.add_argument("folder", help="素材所在文件夹")
    ap.add_argument("--suffix", default=DEFAULT_SUFFIX, help="输出文件名后缀，默认 -junhuilut")
    ap.add_argument("--recursive", action="store_true", help="递归子文件夹（成片在「色彩处理」内按相对路径镜像）")
    ap.add_argument("--overwrite", action="store_true", help="覆盖已存在的输出")
    ap.add_argument("--dry-run", action="store_true", help="只判定不编码，不创建文件夹、不写报告")
    ap.add_argument("--flat", action="store_true", help="旧行为：成片输出到源文件同目录，不建「色彩处理」文件夹、不写 md 报告")
    ap.add_argument("--encoder", choices=["auto", "videotoolbox", "libx265"], default="auto")
    ap.add_argument("--bitrate", default=DEFAULT_BITRATE, help="视频目标码率，默认 80M（即 80Mbps）")
    ap.add_argument("--curve", choices=["auto", "dlog2", "dlog", "ilog"], default="auto",
                    help="强制指定还原曲线；auto 按机内标签（大疆 4P 的 D-Log 标签默认 dlog2）")
    args = ap.parse_args()

    folder = Path(args.folder).expanduser().resolve()
    if not folder.is_dir():
        print(f"[错误] 不是文件夹: {folder}")
        sys.exit(1)

    # 前置校验依赖，避免缺工具时每条素材都落进「探测失败」
    missing_deps = [tool for tool in ("ffmpeg", "ffprobe") if shutil.which(tool) is None]
    if missing_deps:
        print(f"[错误] 缺少依赖: {', '.join(missing_deps)}。请先安装 ffmpeg（macOS: brew install ffmpeg）后重试。")
        sys.exit(1)

    if not JUNHUI_LUT.exists():
        print(f"[错误] 缺少创意 LUT: {JUNHUI_LUT}")
        sys.exit(1)
    missing = [p for p in DJI_REC_LUTS.values() if not p.exists()]
    if missing:
        print(f"[错误] 缺少大疆官方还原表: {missing}")
        sys.exit(1)

    out_root = folder / OUT_DIR_NAME

    def inside_out_dir(p: Path) -> bool:
        if args.flat:
            return False
        try:
            rel = p.relative_to(folder)
        except ValueError:
            return False
        return OUT_DIR_NAME in rel.parts[:-1]

    iterator = folder.rglob("*") if args.recursive else folder.iterdir()
    videos = sorted(p for p in iterator
                    if p.is_file() and p.suffix.lower() in VIDEO_EXTS and not inside_out_dir(p))

    report = {k: [] for k in ("processed", "exists", "done", "skip", "uncertain", "error")}

    # 默认后缀始终排除，避免先默认跑一遍、再自定义 --suffix 跑一遍时把已输出的成片二次调色
    skip_suffixes = tuple({s for s in (DEFAULT_SUFFIX, args.suffix) if s})

    t0 = time.time()
    for src in videos:
        rel = src.relative_to(folder)
        rel_s = str(rel)

        # 跳过本技能已输出的成片（文件名已带输出后缀），避免对同一素材二次调色
        if skip_suffixes and src.stem.endswith(skip_suffixes):
            report["done"].append({"src": rel_s, "reason": "已是本技能输出（带输出后缀），跳过避免二次调色"})
            continue

        try:
            fmt_tags, st_tags = probe_tags(src)
            # 合并容器级与视频流级标签：format 优先，stream 补充缺失键
            tags = {**st_tags, **fmt_tags}
            blob = " ".join(f"{k}={v}" for k, v in tags.items())
            d = classify(tags, blob, src.name, args.curve)
        except Exception as e:
            report["uncertain"].append({"src": rel_s, "brand_model": "未知",
                                        "reason": f"探测失败: {e}"})
            continue

        if d.status != "processed":
            report[d.status].append({
                "src": rel_s,
                "brand_model": f"{d.brand} {d.model}".strip(),
                "reason": d.reason,
            })
            continue

        if args.flat:
            dst = src.with_name(f"{src.stem}{args.suffix}{src.suffix}")
            out_display = dst.name
        else:
            dst = out_root / rel.parent / f"{src.stem}{args.suffix}{src.suffix}"
            out_display = str(dst.relative_to(folder))

        entry = {
            "src": rel_s,
            "brand_model": f"{d.brand} {d.model}".strip(),
            "curve": d.curve,
            "reason": d.reason,
            "lut": d.lut_label,
            "out": out_display,
            "enc": "",
        }

        if args.dry_run:
            entry["enc"] = f"[dry-run] 未编码（{d.reason}）"
            report["processed"].append(entry)
            continue

        dst.parent.mkdir(parents=True, exist_ok=True)
        result, msg = encode_one(src, dst, d.lut, args.encoder, args.bitrate, args.overwrite)
        if result == "processed":
            entry["enc"] = msg
            report["processed"].append(entry)
        else:
            report[result].append({"src": rel_s, "out": out_display, "reason": msg})

    elapsed = time.time() - t0

    def show(title, rows, key="reason"):
        if rows:
            print(f"\n{title} ({len(rows)})")
            for r in rows:
                extra = f" -> {r['out']}" if r.get("out") else ""
                print(f"  - {r['src']}{extra}  | {r.get(key, '')}")

    print(f"扫描文件夹: {folder}  视频数: {len(videos)}")
    show("✅ 已处理", report["processed"], key="enc")
    show("⏭️ 已存在跳过", report["exists"])
    show("⏭️ 已是本技能输出，跳过（避免二次调色）", report["done"])
    show("⏭️ 跳过（非 Log / 不支持的机型或曲线）", report["skip"])
    show("❓ 待人工确认（未完成）", report["uncertain"])
    show("❌ 失败", report["error"])

    if not args.flat and not args.dry_run and videos:
        out_root.mkdir(parents=True, exist_ok=True)
        md_path = out_root / REPORT_NAME
        md_path.write_text(build_report_md(folder, out_root, args, report, elapsed), encoding="utf-8")
        print(f"\n📄 报告已写入: {md_path}")

    if report["error"]:
        sys.exit(2)


if __name__ == "__main__":
    main()
