#!/usr/bin/env python3
"""
批量把 Log 素材套双 LUT（官方还原 LUT + 俊晖 CoolTravel 创意 LUT）：
  1) 自动判定品牌与 Log 曲线（大疆 DJI Osmo Pocket 4P：D-Log2 / D-Log；影石 Insta360 Ace Pro 3：I-Log；Apple iPhone：Apple Log 2 / Apple Log）
  2) 先套对应官方还原 LUT 转 Rec.709，再套俊晖 CoolTravel 创意 LUT（浓郁旅拍风格）

默认输出到素材文件夹下的「色彩处理」子文件夹，文件名追加后缀（默认 -junhuilut），
并在「色彩处理/色彩处理说明.md」写明完整处理过程与未完成色彩处理的文件清单。
追加 --flat 可恢复旧行为：成片输出到源文件同目录。

性能：官方表 + 创意表会烘焙成单张复合 LUT（assets/_composed/ 缓存）。出片有两条引擎：
  - GPU 引擎（默认 auto，仅 macOS）：内置 scripts/gpu_grade.swift（首次运行自动 swiftc 编译到
    assets/_bin/）走「VideoToolbox 硬解 → Metal 3D-LUT 三线性采样 → HEVC Main10 硬编」全硬件链路，
    再由 ffmpeg 原样拷贝音频并 +faststart 封装；4K60 约 0.5x 实时，较 ffmpeg 链路约 3 倍速，
    成片与 ffmpeg 链路 PSNR 约 50–51 dB（同编码噪声级）。
  - ffmpeg 引擎（回退/其他平台/--engine cpu）：复合表 lut3d trilinear + VideoToolbox 硬解 + 硬编。
GPU 不可用或任一步失败时自动回退 ffmpeg 引擎，不影响出片。

跨平台：macOS 优先 hevc_videotoolbox，不可用时回退 libx265；依赖 ffmpeg/ffprobe。
"""
import argparse
import os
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
# 「官方还原表 → 俊晖创意表」烘焙后的单张复合 LUT 缓存目录（自动生成、可随时删除重建，不进版本库）
COMPOSED_DIR = ASSETS / "_composed"
COMPOSED_SIZE = 65
# 复合表与两级表统一用 trilinear：比默认 tetrahedral 快约 25%，同帧 PSNR ≈ 48 dB（肉眼无差）
LUT_INTERP = "trilinear"

# 过曝压暗（--dim-highlights，单位 EV）：只压中高光、阴影保护，烘焙进复合表输出端。
# 显示编码值（Rec.709 OETF）<= DIM_SHADOW_Y 的暗部不动；>= DIM_FULL_Y 的中高光按 2^(-EV) 压暗；
# 中间按亮度 smoothstep 过渡；在线性光里对 RGB 同比缩放（保色相、不偏色）。
DIM_SHADOW_Y = 0.30
DIM_FULL_Y = 0.55

# GPU 加速器（macOS）：Swift 源码随技能分发，首次运行时用 swiftc 编译到 assets/_bin/（缓存、不入版本库）
GPU_TOOL_SRC = SKILL_ROOT / "scripts" / "gpu_grade.swift"
GPU_TOOL_BIN = ASSETS / "_bin" / "gpu_grade"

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
# Apple iPhone 官方还原表：曲线标识 -> cube（Apple Log 2 用 Apple Wide Gamut 色域，Apple Log 一代用 BT.2020 色域，两张表不可混用）
APPLE_REC_LUTS = {
    "applelog2": ASSETS / "apple_applelog2_to_rec709.cube",
    "applelog": ASSETS / "apple_applelog_to_rec709.cube",
}
APPLE_LUT_LABELS = {
    "applelog2": "Apple Log 2→Rec.709 官方 LUT（Apple_Log_2_LUTs v1.0）",
    "applelog": "Apple Log→Rec.709 官方 LUT（AppleLogLUTsv1.0）",
}
# iPhone Apple Log 文件在视频轨 stsd 的 `logs` 子原子 / QuickTime 元数据里写入的标识串
APPLE_LOG_MARKERS = [
    (b"com.apple.apple-wide-gamut.apple-log", "applelog2"),
    (b"com.apple.rec2020.apple-log", "applelog"),
]

# Pocket 4P 写入的 D-Log 标签不区分老 D-Log 与 D-Log2（固件都写 "D-Log"），
# auto 模式下按此默认曲线还原；若素材实为另一曲线，用 --curve 显式指定。
DJI_DEFAULT_CURVE = "dlog2"

# 机型 / 品牌识别正则
POCKET4P_RE = re.compile(r"pocket\s*4p|osmo\s*pocket\s*4p|PP-041", re.I)
DJI_RE = re.compile(r"dji|osmo|PP-041", re.I)
INSTA360_RE = re.compile(r"insta360|影石|ace\s*pro|acepro|go\s*ultra|goultra|luna\s*(ultra|pro)", re.I)
APPLE_RE = re.compile(r"com\.apple\.quicktime|iphone|ipad|apple\s*log|applelog|apple-wide-gamut", re.I)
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
    """返回 (brand, source)。brand: DJI / Insta360 / Apple / 未知。"""
    cam_model = tags.get("com.dji.camera.CameraModel", "")
    encoder = tags.get("encoder", "")
    if cam_model or POCKET4P_RE.search(encoder) or DJI_RE.search(blob):
        return "DJI", "元数据"
    if INSTA360_RE.search(blob):
        return "Insta360", "元数据"
    # Apple：QuickTime 元数据 com.apple.quicktime.make=Apple / model=iPhone ... 或 Apple Log 标识
    make = tags.get("com.apple.quicktime.make", "")
    model = tags.get("com.apple.quicktime.model", "")
    if make.lower() == "apple" or "iphone" in model.lower() or "ipad" in model.lower() \
            or "apple-log" in blob.lower() or "apple-wide-gamut" in blob.lower():
        return "Apple", "元数据"
    # 元数据无品牌信息时，用文件名 / 扩展名兜底
    low = filename.lower()
    if INSTA360_RE.search(filename) or low.endswith((".insv", ".insp")):
        return "Insta360", "文件名"
    if DJI_RE.search(filename):
        return "DJI", "文件名"
    if "iphone" in low or "apple" in low:
        return "Apple", "文件名"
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


def scan_apple_log_marker(path: Path) -> str:
    """读取 MOV/MP4 的 moov 顶层原子，查找 Apple Log 标识串。

    iPhone 的 Apple Log 曲线标识不在 ffprobe 可见的 tag 里，而是写在视频轨
    stsd 的 `logs` 子原子中：Apple Log 2 为 `com.apple.apple-wide-gamut.apple-log`，
    Apple Log 一代为 `com.apple.rec2020.apple-log`。返回 "applelog2" / "applelog" / ""。
    """
    try:
        size = path.stat().st_size
        with path.open("rb") as f:
            pos = 0
            while pos + 8 <= size:
                f.seek(pos)
                hdr = f.read(16)
                if len(hdr) < 8:
                    break
                asize = int.from_bytes(hdr[0:4], "big")
                atype = hdr[4:8]
                hdr_len = 8
                if asize == 1:
                    if len(hdr) < 16:
                        break
                    asize = int.from_bytes(hdr[8:16], "big")
                    hdr_len = 16
                elif asize == 0:
                    asize = size - pos
                if asize < hdr_len:
                    break
                if atype == b"moov":
                    remaining = asize - hdr_len
                    overlap = 64
                    tail = b""
                    while remaining > 0:
                        chunk = f.read(min(4 * 1024 * 1024, remaining))
                        if not chunk:
                            break
                        remaining -= len(chunk)
                        buf = tail + chunk
                        for marker, curve in APPLE_LOG_MARKERS:
                            if marker in buf:
                                return curve
                        tail = buf[-overlap:]
                    return ""
                pos += asize
    except OSError:
        pass
    return ""


def classify_apple(tags: dict, apple_marker: str, filename: str, override: str) -> Decision:
    model = (tags.get("com.apple.quicktime.model") or "iPhone").strip()
    curve = apple_marker
    # 兜底：QuickTime 元数据（如 com.apple.proapps.customgamma）里若直接带 Apple Log 标识
    if not curve:
        low_blob = " ".join(f"{k}={v}" for k, v in tags.items()).lower()
        if "apple-wide-gamut.apple-log" in low_blob or "applelog2" in low_blob or "apple-log2" in low_blob:
            curve = "applelog2"
        elif "rec2020.apple-log" in low_blob or "apple-log" in low_blob or "applelog" in low_blob:
            curve = "applelog"
    if override in ("applelog2", "applelog"):
        curve, source = override, "命令行 --curve 指定"
    else:
        source = "文件内 Apple Log 标识（logs 原子 / 元数据）" if curve else ""

    if not curve:
        return Decision("uncertain", "Apple", model, "",
                        reason="Apple / iPhone 素材但未识别到 Apple Log / Apple Log 2 标识（可能为非 Log 视频，或元数据被转封装/重编码丢失），未处理")

    lut = APPLE_REC_LUTS.get(curve)
    if lut is None or not lut.exists():
        return Decision("uncertain", "Apple", model, curve,
                        reason=f"Apple {curve}：缺少官方还原表 assets/{lut.name if lut else ''}，未处理")
    label = APPLE_LUT_LABELS[curve]
    curve_disp = "Apple Log 2" if curve == "applelog2" else "Apple Log"
    return Decision("processed", "Apple", model, curve_disp, lut, label,
                    f"{source}，判定为 {curve_disp}，套用 {label}")


def classify(tags: dict, blob: str, filename: str, override: str = "auto", apple_marker: str = "") -> Decision:
    brand, source = detect_brand(tags, blob, filename)
    if brand == "DJI":
        d = classify_dji(tags, override)
    elif brand == "Insta360":
        d = classify_insta360(blob, filename, override)
    elif brand == "Apple":
        d = classify_apple(tags, apple_marker, filename, override)
    else:
        return Decision("uncertain", "未知", "", "",
                        reason="无法识别品牌（大疆 / 影石 / Apple）及 Log 曲线，未处理")
    if source == "文件名":
        d.reason += "（品牌按文件名判定）"
    return d


def ffmpeg_esc_path(p: Path) -> str:
    # 滤镜串以单引号包裹路径，且 ffmpeg 会对 -vf 字符串做两层解析（filtergraph 层 + 选项层）。
    # 反斜杠最先转义；单引号在单引号包裹内无法用 \' 转义（实测会被吃掉），
    # 正确写法是「闭引号 + 三层转义 + 开引号」，即替换为 '\''' 这 6 个字符。
    s = str(p).replace("\\", "\\\\").replace(":", "\\:")
    return s.replace("'", r"'\\\''")


def build_vf(rec_lut: Path, composed: bool = False) -> str:
    # 末尾 setparams 把输出统一标记为 Rec.709：iPhone Apple Log 2 原片的 colr 原子是
    # bt2020nc + 未指定传输/原色，若原样带出会被播放器误判；DJI / 影石原片本就 Rec.709，无副作用。
    if composed:
        chain = f"lut3d=interp={LUT_INTERP}:file='{ffmpeg_esc_path(rec_lut)}'"
    else:
        chain = (
            f"lut3d=interp={LUT_INTERP}:file='{ffmpeg_esc_path(rec_lut)}',"
            f"lut3d=interp={LUT_INTERP}:file='{ffmpeg_esc_path(JUNHUI_LUT)}'"
        )
    return (
        f"{chain},"
        f"format=yuv420p10le,"
        f"setparams=color_primaries=bt709:color_trc=bt709:colorspace=bt709"
    )


def load_cube(path: Path):
    """读取 .cube 3D LUT（纯标准库）：返回 (阶数, 扁平值列表)，顺序 r 最快、再 g、再 b。"""
    n = None
    vals = []
    for line in path.read_text(encoding="utf-8", errors="ignore").splitlines():
        s = line.strip()
        if not s or s[0] in "#;":
            continue
        up = s.upper()
        if up.startswith("LUT_3D_SIZE"):
            n = int(s.split()[1])
            continue
        if up.startswith(("TITLE", "DOMAIN_MIN", "DOMAIN_MAX", "LUT_1D")):
            continue
        parts = s.split()
        if len(parts) < 3:
            continue
        try:
            vals.append((float(parts[0]), float(parts[1]), float(parts[2])))
        except ValueError:
            continue
    if not n or len(vals) != n ** 3:
        raise ValueError(f"LUT 数据不完整: {path.name}（size={n}, rows={len(vals)}）")
    return n, vals


def _cube_interp(n: int, vals, r: float, g: float, b: float):
    """三线性插值查表。"""
    x = r * (n - 1); y = g * (n - 1); z = b * (n - 1)
    x0 = n - 2 if x >= n - 1 else int(x)
    y0 = n - 2 if y >= n - 1 else int(y)
    z0 = n - 2 if z >= n - 1 else int(z)
    fx = x - x0; fy = y - y0; fz = z - z0
    base = (z0 * n + y0) * n + x0
    i000 = base; i100 = base + 1; i010 = base + n; i110 = base + n + 1
    i001 = base + n * n; i101 = i001 + 1; i011 = i001 + n; i111 = i001 + n + 1
    c000 = vals[i000]; c100 = vals[i100]; c010 = vals[i010]; c110 = vals[i110]
    c001 = vals[i001]; c101 = vals[i101]; c011 = vals[i011]; c111 = vals[i111]
    out = []
    for ch in range(3):
        a = c000[ch] + (c100[ch] - c000[ch]) * fx
        bb = c010[ch] + (c110[ch] - c010[ch]) * fx
        c = c001[ch] + (c101[ch] - c001[ch]) * fx
        d = c011[ch] + (c111[ch] - c011[ch]) * fx
        ab = a + (bb - a) * fy
        cd = c + (d - c) * fy
        out.append(ab + (cd - ab) * fz)
    return out


def _rec709_decode(y: float) -> float:
    """Rec.709 OETF 逆函数（显示编码值 → 线性光）。"""
    return y / 4.5 if y <= 0.081 else ((y + 0.099) / 1.099) ** (1.0 / 0.45)


def _rec709_encode(l: float) -> float:
    """线性光 → Rec.709 显示编码值（钳到 [0,1]）。"""
    l = 0.0 if l < 0 else (1.0 if l > 1 else l)
    return 4.5 * l if l <= 0.018 else 1.099 * (l ** 0.45) - 0.099


def _dim_gain(r: float, g: float, b: float, k: float, lo: float, hi: float) -> float:
    """线性光下按亮度加权的曝光压暗增益：暗部 1.0，中高光 1-k，中间 smoothstep 过渡。"""
    y = 0.2126 * _rec709_decode(r) + 0.7152 * _rec709_decode(g) + 0.0722 * _rec709_decode(b)
    t = (y - lo) / (hi - lo)
    t = 0.0 if t < 0 else (1.0 if t > 1 else t)
    return 1.0 - k * (t * t * (3.0 - 2.0 * t))


def compose_cube(official: Path, creative: Path, out: Path, size: int = COMPOSED_SIZE,
                 dim_ev: float = 0.0) -> Path:
    """把两张 LUT 烘焙成一张复合表：out(x) = creative(official(x))，中间值按 lut3d 语义钳到 [0,1]。

    dim_ev > 0 时在创意表输出端再做一层「中高光压暗、阴影保护」的曝光修正（线性光增益 2^-dim_ev），
    等效于对过曝素材整体降曝光但暗部基本不动；结果直接烘焙进同一张表，GPU / ffmpeg 链路都生效。
    """
    on, ov = load_cube(official)
    cn, cv = load_cube(creative)
    inv = 1.0 / (size - 1)
    dim_k = 1.0 - 2.0 ** (-dim_ev) if dim_ev > 0 else 0.0
    dim_lo = _rec709_decode(DIM_SHADOW_Y)
    dim_hi = _rec709_decode(DIM_FULL_Y)
    lines = []
    for bi in range(size):
        b = bi * inv
        for gi in range(size):
            g = gi * inv
            for ri in range(size):
                r = ri * inv
                v = _cube_interp(on, ov, r, g, b)
                v0 = 0.0 if v[0] < 0 else (1.0 if v[0] > 1 else v[0])
                v1 = 0.0 if v[1] < 0 else (1.0 if v[1] > 1 else v[1])
                v2 = 0.0 if v[2] < 0 else (1.0 if v[2] > 1 else v[2])
                y = _cube_interp(cn, cv, v0, v1, v2)
                y0 = 0.0 if y[0] < 0 else (1.0 if y[0] > 1 else y[0])
                y1 = 0.0 if y[1] < 0 else (1.0 if y[1] > 1 else y[1])
                y2 = 0.0 if y[2] < 0 else (1.0 if y[2] > 1 else y[2])
                if dim_k > 0:
                    gain = _dim_gain(y0, y1, y2, dim_k, dim_lo, dim_hi)
                    if gain < 1.0:
                        y0 = _rec709_encode(_rec709_decode(y0) * gain)
                        y1 = _rec709_encode(_rec709_decode(y1) * gain)
                        y2 = _rec709_encode(_rec709_decode(y2) * gain)
                lines.append("%.6f %.6f %.6f" % (y0, y1, y2))
    tmp = out.with_suffix(".tmp")
    with tmp.open("w", encoding="utf-8") as f:
        dim_note = f" dim-highlights={dim_ev:g}EV" if dim_ev > 0 else ""
        f.write(f'TITLE "composed {official.stem} -> {creative.stem} ({size}){dim_note}"\n')
        f.write(f"LUT_3D_SIZE {size}\n")
        f.write("DOMAIN_MIN 0.0 0.0 0.0\nDOMAIN_MAX 1.0 1.0 1.0\n")
        f.write("\n".join(lines))
        f.write("\n")
    os.replace(tmp, out)
    return out


def effective_lut(rec_lut: Path, dim_ev: float = 0.0):
    """返回 (实际使用的 LUT 路径, 是否复合单表)。

    优先把「官方还原表 → 俊晖创意表」烘焙成单张 65 阶复合表（缓存于 assets/_composed/，
    源表更新时自动重建；启用 --dim-highlights 时压暗一并烘焙进表，缓存名带 _dim<EV> 后缀）；
    任何异常都回退为两张表串联，不影响出片。
    """
    try:
        COMPOSED_DIR.mkdir(parents=True, exist_ok=True)
        tag = f"_dim{dim_ev:g}" if dim_ev > 0 else ""
        dst = COMPOSED_DIR / f"{rec_lut.stem}__{JUNHUI_LUT.stem}_{COMPOSED_SIZE}{tag}.cube"
        fresh = (dst.exists()
                 and dst.stat().st_size > 0
                 and dst.stat().st_mtime >= max(rec_lut.stat().st_mtime, JUNHUI_LUT.stat().st_mtime))
        if not fresh:
            compose_cube(rec_lut, JUNHUI_LUT, dst, COMPOSED_SIZE, dim_ev=dim_ev)
        return dst, True
    except Exception as e:  # 烘焙失败不应阻断出片
        print(f"  [提示] 复合 LUT 生成失败，回退双 LUT 串联: {e}")
        return rec_lut, False


def hwaccel_available(name: str = "videotoolbox") -> bool:
    try:
        p = run(["ffmpeg", "-hide_banner", "-hwaccels"], check=False)
        return any(line.strip() == name for line in p.stdout.splitlines())
    except Exception:
        return False


def parse_bitrate(text: str):
    """把 ffmpeg 风格码率（如 '80M' / '80000k' / '80000000'）解析为 bps 整数；无法解析返回 None。"""
    s = str(text).strip().upper()
    mult = 1
    if s.endswith(("K", "M", "G")):
        mult = {"K": 1000, "M": 1000_000, "G": 1000_000_000}[s[-1]]
        s = s[:-1]
    try:
        val = float(s)
    except ValueError:
        return None
    bps = int(val * mult)
    return bps if bps > 0 else None


def prepare_gpu_tool(verbose: bool = True):
    """准备 macOS Metal GPU 调色工具：需要时编译并自检。可用返回可执行文件路径，否则 None（回退 ffmpeg 链路）。"""
    if sys.platform != "darwin":
        return None
    try:
        src, binp = GPU_TOOL_SRC, GPU_TOOL_BIN
        if not src.exists():
            return None
        if (not binp.exists()) or binp.stat().st_mtime < src.stat().st_mtime:
            swiftc = shutil.which("swiftc")
            if not swiftc:
                if verbose:
                    print("  [提示] 未找到 swiftc（Xcode Command Line Tools），跳过 GPU 加速，使用 ffmpeg 链路")
                return None
            binp.parent.mkdir(parents=True, exist_ok=True)
            tmp = binp.with_name(f"{binp.name}.build{os.getpid()}")
            if verbose:
                print("  [首次使用] 正在编译 Metal GPU 调色工具（约 2–3 秒）…")
            c = subprocess.run(
                [swiftc, "-O", "-swift-version", "5", "-parse-as-library", str(src), "-o", str(tmp)],
                capture_output=True, text=True,
            )
            if c.returncode != 0:
                try:
                    tmp.unlink(missing_ok=True)
                except OSError:
                    pass
                if verbose:
                    print(f"  [提示] GPU 工具编译失败，回退 ffmpeg 链路: {c.stderr.strip()[-200:]}")
                return None
            os.replace(tmp, binp)
            os.chmod(binp, 0o755)
        st = subprocess.run([str(binp), "--selftest"], capture_output=True, text=True, timeout=30)
        if st.returncode != 0:
            if verbose:
                print(f"  [提示] GPU 自检未通过（{(st.stdout or st.stderr).strip()[:160]}），回退 ffmpeg 链路")
            return None
        return binp
    except Exception as e:
        if verbose:
            print(f"  [提示] GPU 加速不可用，回退 ffmpeg 链路: {e}")
        return None


def encode_one_gpu(src: Path, dst: Path, lut_path: Path, bitrate: str, gpu_bin: Path):
    """GPU 链路：Metal 3D-LUT 调色 + HEVC Main10 硬编（纯视频临时文件），再 ffmpeg 拷贝音频 + faststart 封装。

    成功返回 (True, 说明)；失败返回 (False, 原因)，调用方回退 ffmpeg 链路。
    """
    bps = parse_bitrate(bitrate)
    if not bps:
        return False, f"无法解析码率: {bitrate}"
    pid = os.getpid()
    tmp_video = dst.with_name(f".{dst.stem}.gpu-video.{pid}.mp4")
    tmp_out = dst.with_name(f".{dst.stem}.gpu-mux.{pid}{dst.suffix}")
    try:
        p = subprocess.run([str(gpu_bin), str(src), str(lut_path), str(tmp_video), str(bps)],
                           capture_output=True, text=True)
        if p.returncode != 0 or not tmp_video.exists() or tmp_video.stat().st_size == 0:
            return False, f"GPU 调色失败({p.returncode}): {(p.stderr or p.stdout).strip()[-300:]}"
        # 音频原样拷贝 + faststart；输入 0 是 GPU 纯视频，输入 1 是原片（取其音轨与容器元数据）
        r = subprocess.run(
            ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
             "-i", str(tmp_video), "-i", str(src),
             "-map", "0:v:0", "-map", "1:a?", "-c", "copy",
             "-map_metadata", "1", "-movflags", "+faststart", "-tag:v", "hvc1",
             str(tmp_out)],
            capture_output=True, text=True,
        )
        if r.returncode != 0 or not tmp_out.exists() or tmp_out.stat().st_size == 0:
            return False, f"GPU 视频封装/音频拷贝失败: {r.stderr.strip()[-300:]}"
        os.replace(tmp_out, dst)
        return True, f"Metal GPU 调色 + hevc_videotoolbox 硬编 {bitrate}bps（硬件解码，音频拷贝）"
    except Exception as e:
        return False, f"GPU 链路异常: {e}"
    finally:
        for t in (tmp_video, tmp_out):
            try:
                t.unlink(missing_ok=True)
            except OSError:
                pass


def encode_one(src: Path, dst: Path, rec_lut: Path, encoder: str, bitrate: str, overwrite: bool,
               hwaccel: bool = False, engine: str = "cpu", gpu_bin: Path | None = None,
               dim_ev: float = 0.0):
    if dst.exists() and not overwrite:
        return "exists", "目标已存在，跳过"

    lut_path, composed = effective_lut(rec_lut, dim_ev)
    vf = build_vf(lut_path, composed)

    # 出片引擎：auto/gpu 优先走 Metal GPU 全硬件链路（需复合表 + 硬件编码）；失败或不可用时回退下方 ffmpeg 链路
    if engine == "gpu" and encoder == "libx265":
        return "error", "GPU 链路使用硬件编码 hevc_videotoolbox，不能与 --encoder libx265 同用"
    if engine in ("auto", "gpu") and encoder in ("auto", "videotoolbox"):
        if gpu_bin is not None and composed:
            ok, msg = encode_one_gpu(src, dst, lut_path, bitrate, gpu_bin)
            if ok:
                return "processed", msg
            if engine == "gpu":
                return "error", msg
            print(f"  [提示] GPU 链路失败，回退 ffmpeg 链路: {msg[:200]}")
        elif engine == "gpu":
            return "error", "GPU 链路需要复合 LUT，但复合 LUT 生成失败，无法使用 --engine gpu"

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

    # 解码：优先 VideoToolbox 硬件解码（4K60 可省下大量 CPU 给 LUT 滤镜），
    # 该文件/平台不支持时自动回退软件解码。
    decode_variants = []
    if hwaccel:
        decode_variants.append(("hw", ["-hwaccel", "videotoolbox"]))
    decode_variants.append(("sw", []))

    # 音频优先原样拷贝；仅当目标封装不支持该音轨编码时（如 .mxf/.avi 的 PCM 进 mp4/mov），
    # 才回退 AAC 重编码。
    # 顺序：同一解码方式 + 音频模式下先把所有视频预设试完（硬编失败应回退软编且保留音频 copy），
    # 全部视频预设都失败后才换 AAC 重试，避免把「视频编码失败」误当成「音频不兼容」。
    audio_tries = [
        ("copy", ["-c:a", "copy"]),
        ("aac", ["-c:a", "aac", "-b:a", "192k"]),
    ]
    last_err = ""
    for dec_name, dec_args in decode_variants:
        for audio_name, audio_args in audio_tries:
            for preset_name, vpreset in video_presets:
                common = dec_args + ["-i", str(src), "-vf", vf] + audio_args
                p = run(["ffmpeg", "-y"] + common + vpreset +
                        ["-movflags", "+faststart", str(dst)], check=False)
                if p.returncode == 0:
                    audio_note = "" if audio_name == "copy" else "（音频重编码 AAC）"
                    dec_note = "（硬件解码）" if dec_name == "hw" else ""
                    return "processed", f"{preset_name}{dec_note}{audio_note}"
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
        f"加速引擎 {args.engine}（auto 即 macOS 且 Metal/Swift 可用时优先走 GPU 全硬件链路，否则用 ffmpeg 链路）；"
        f"文件名后缀 `{args.suffix}`；递归扫描：{'是' if args.recursive else '否'}；"
        f"强制曲线：{args.curve}；"
        f"过曝压暗：{(f'-{args.dim_highlights:g} EV（仅压中高光，阴影保护）' if args.dim_highlights > 0 else '未启用')}"
    )
    lines.append(f"- 本次耗时：{elapsed:.1f} 秒")
    lines.append("")
    lines.append("## 处理链路")
    lines.append("")
    lines.append("1. 读取素材元数据（合并容器级 format 标签与视频流级 stream 标签，format 优先），判定品牌：大疆 DJI / 影石 Insta360 / Apple iPhone。")
    lines.append("2. 判定 Log 曲线：大疆看 `com.dji.camera.ColorGammaSxS`（D-Log2 / D-Log / D-Log M）；影石看 I-Log 标记与机型；Apple 解析 MOV `moov` 中视频轨 `logs` 原子（Apple Log 2：`com.apple.apple-wide-gamut.apple-log`；Apple Log：`com.apple.rec2020.apple-log`）。")
    lines.append("3. 按品牌 + 机型 + 曲线选对应官方还原 LUT（Log→Rec.709），再叠加俊晖 CoolTravel v2 创意 LUT（`assets/junhui_cooltravel_v2.cube`）。")
    lines.append(
        f"4. 两张表在首次运行时烘焙成**单张 {COMPOSED_SIZE} 阶复合 LUT**（缓存于 `assets/_composed/`，自动生成、可删重建，"
        f"不进版本库），出片时一次 `lut3d` 查找（{LUT_INTERP} 插值）完成两级调色；烘焙失败时自动回退为两张表串联。"
    )
    if args.dim_highlights > 0:
        lines.append(
            f"4b. **过曝压暗（`--dim-highlights {args.dim_highlights:g}`，即 -{args.dim_highlights:g} EV）**：在创意表输出端（Rec.709 显示编码值）"
            f"转线性光后按亮度加权压曝光——显示亮度 ≤ {DIM_SHADOW_Y:.0%} 的暗部不动、≥ {DIM_FULL_Y:.0%} 的中高光按 2^-{args.dim_highlights:g} 压暗、"
            f"中间 smoothstep 平滑过渡，线性 RGB 同比缩放（保色相不偏色）；结果与复合表一起烘焙成同一张表（缓存文件名带 `_dim{args.dim_highlights:g}` 后缀），"
            f"GPU 与 ffmpeg 两条链路同样生效，速度不变。用于救过曝素材：高光回到正常亮度、暗部不被压死。"
        )
    lines.append(
        f"5. 出片引擎（`--engine auto`，默认）：macOS 且 Metal GPU / Swift 可用时，优先用内置 `scripts/gpu_grade.swift`"
        f"（首次运行自动编译并缓存到 `assets/_bin/`，不入版本库）走全硬件链路：VideoToolbox 硬解 → Metal 计算着色器对复合 LUT 做"
        f"硬件三线性采样（BT.709 limited range 10bit 精确换算）→ HEVC Main10 硬编（优先速度模式，画质与默认模式 PSNR 差 <0.4 dB），"
        f"再由 ffmpeg 原样拷贝音频、写入 bt709 标记并 `+faststart` 封装。成片与 ffmpeg 链路 PSNR ≈ 50–51 dB（同编码噪声级），"
        f"4K60 约 0.5x 实时（较 ffmpeg 链路约 3 倍速）。GPU 不可用或任一步失败时自动回退下方 ffmpeg 链路；`--engine cpu` 可强制走 ffmpeg 链路。"
    )
    lines.append(
        f"6. ffmpeg 链路（回退 / 其他平台 / `--engine cpu`）：解码优先 `-hwaccel videotoolbox` 硬件解码（不支持时自动回退软件解码）；"
        f"编码输出：HEVC Main10 / yuv420p10le，目标码率 {args.bitrate}bps；"
        "输出统一标记 Rec.709（bt709 原色/传输/矩阵）；"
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
    for key, label in (
        ("applelog2", "Apple Log 2→Rec.709 官方还原表（Apple_Log_2_LUTs v1.0，65 阶）"),
        ("applelog", "Apple Log→Rec.709 官方还原表（AppleLogLUTsv1.0，65 阶）"),
    ):
        lut = APPLE_REC_LUTS[key]
        lines.append(
            f"| `assets/{lut.name}` | {label} | "
            f"{'已内置' if lut.exists() else '**未配置**（对应 Apple 素材将列入未完成）'} |"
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
    ap = argparse.ArgumentParser(description="批量套俊晖风格双 LUT（大疆 Pocket 4P D-Log2/D-Log + 影石 Ace Pro 3 I-Log + Apple iPhone Apple Log 2/Apple Log）")
    ap.add_argument("folder", help="素材所在文件夹")
    ap.add_argument("--suffix", default=DEFAULT_SUFFIX, help="输出文件名后缀，默认 -junhuilut")
    ap.add_argument("--recursive", action="store_true", help="递归子文件夹（成片在「色彩处理」内按相对路径镜像）")
    ap.add_argument("--overwrite", action="store_true", help="覆盖已存在的输出")
    ap.add_argument("--dry-run", action="store_true", help="只判定不编码，不创建文件夹、不写报告")
    ap.add_argument("--flat", action="store_true", help="旧行为：成片输出到源文件同目录，不建「色彩处理」文件夹、不写 md 报告")
    ap.add_argument("--encoder", choices=["auto", "videotoolbox", "libx265"], default="auto")
    ap.add_argument("--engine", choices=["auto", "gpu", "cpu"], default="auto",
                    help="出片引擎：auto（默认，macOS 且 GPU 可用时优先 Metal GPU 全硬件链路，否则 ffmpeg 链路）/ gpu（强制 GPU，不可用则报错）/ cpu（强制 ffmpeg 链路）")
    ap.add_argument("--bitrate", default=DEFAULT_BITRATE, help="视频目标码率，默认 80M（即 80Mbps）")
    ap.add_argument("--curve", choices=["auto", "dlog2", "dlog", "ilog", "applelog2", "applelog"], default="auto",
                    help="强制指定还原曲线；auto 按机内标签/文件内标识（大疆 4P 的 D-Log 标签默认 dlog2）")
    ap.add_argument("--dim-highlights", type=float, default=0.0, metavar="EV",
                    help="过曝压暗（单位 EV，默认 0 关闭，建议 0.8–1.4）：只压中高光、阴影保护——显示亮度 ≤30%% 灰的暗部不动，"
                         "≥55%% 灰的中高光按 2^-EV 压暗，中间平滑过渡；烘焙进复合 LUT，GPU / ffmpeg 链路同样生效、速度不变")
    args = ap.parse_args()
    if not (0.0 <= args.dim_highlights <= 3.0):
        print("[错误] --dim-highlights 取值范围 0–3（EV），0 表示关闭。")
        sys.exit(1)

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
    hw_ok = hwaccel_available("videotoolbox")

    # GPU 引擎（默认 auto）：dry-run 不编译；gpu 强制指定但不可用则直接报错；auto 不可用则静默回退 ffmpeg 链路
    gpu_bin = None
    if args.engine in ("auto", "gpu") and not args.dry_run:
        gpu_bin = prepare_gpu_tool(verbose=True)
        if args.engine == "gpu" and gpu_bin is None:
            print("[错误] --engine gpu 指定了 GPU 链路，但当前环境不可用（需要 macOS + Metal 显卡 + swiftc / Xcode Command Line Tools）。"
                  "可改用 --engine auto 或 --engine cpu。")
            sys.exit(1)
        if gpu_bin is not None:
            print(f"🚀 出片引擎：Metal GPU 全硬件链路（{gpu_bin.name}）")
        elif args.engine == "auto":
            print("出片引擎：ffmpeg 链路（GPU 加速不可用，已自动回退）")
    elif args.engine == "cpu":
        print("出片引擎：ffmpeg 链路（--engine cpu）")

    t0 = time.time()
    if args.dim_highlights > 0:
        print(f"🌤️ 过曝压暗：中高光 -{args.dim_highlights:g} EV（阴影 ≤{DIM_SHADOW_Y:.0%} 灰不动，≥{DIM_FULL_Y:.0%} 灰全量压暗，烘焙进复合 LUT）")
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
            # Apple 素材：再解析 MOV moov 里的 `logs` 原子（ffprobe 不暴露），判定 Apple Log 2 / Apple Log
            apple_marker = ""
            if APPLE_RE.search(blob) or "iphone" in src.name.lower() or "apple" in src.name.lower():
                apple_marker = scan_apple_log_marker(src)
            d = classify(tags, blob, src.name, args.curve, apple_marker)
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
        result, msg = encode_one(src, dst, d.lut, args.encoder, args.bitrate, args.overwrite,
                                 hwaccel=hw_ok, engine=args.engine, gpu_bin=gpu_bin,
                                 dim_ev=args.dim_highlights)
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
