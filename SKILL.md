---
name: junhui-dlog2-lut
description: 批量把大疆 DJI Osmo Pocket 4P（D-Log2 / D-Log）、影石 Insta360 Ace Pro 3（I-Log）与 Apple iPhone（Apple Log 2 / Apple Log）的 Log 视频素材套「对应官方→Rec.709 还原 LUT + 俊晖 CoolTravel 浓郁旅拍创意 LUT」双 LUT 调色。当用户给出一个素材文件夹，要求把里面的 Log 视频统一调成俊晖风格、批量出片时使用：脚本自动判定品牌与 Log 曲线并选对应官方还原表，码率 80Mbps，成片输出到素材文件夹下新建的「色彩处理」子文件夹（文件名加 -junhuilut 后缀），并在「色彩处理/色彩处理说明.md」写明完整处理过程及所有未完成色彩处理的文件与原因。素材过曝时可加 `--dim-highlights <EV>` 只压中高光、保护阴影地降低亮度。适用于 macOS 本机与 Mac mini 等其他 Mac 设备（macOS 上自动启用 Metal GPU 全硬件加速，较纯 ffmpeg 链路约 3 倍速，画质不变）。
---

# 俊晖风格双 LUT 批量调色（大疆 D-Log2 / D-Log + 影石 I-Log + Apple iPhone Apple Log 2 / Apple Log）

## 前置条件

- 设备已安装 `ffmpeg` 与 `ffprobe`（PATH 可直接调用）；脚本启动即校验，缺失会直接报错退出并提示安装。
- 素材为相机直出的 Log 片段（大疆 Osmo Pocket 4P：D-Log2 / D-Log；影石 Ace Pro 3：I-Log；Apple iPhone：Apple Log 2 / Apple Log），含品牌自定义元数据 tag 或 Apple Log 文件内标识。
- 官方还原表与创意 LUT 均已随包携带在 `assets/` 下（含影石 Ace Pro 3 与 Apple Log 2 / Apple Log 的官方表），无需联网下载。
- 若 `assets/insta360_acepro3_ilog_to_rec709.cube` 被人为移除，脚本不会报错退出，而是把影石素材全部列入「待人工确认（缺少官方还原表）」，大疆素材照常处理。
- 加速（可选，自动启用）：macOS 上若装有 Xcode Command Line Tools（`swiftc`）且 Metal 可用，脚本首次运行会自动把内置 `scripts/gpu_grade.swift` 编译到 `assets/_bin/`（约 2–3 秒，缓存，不入版本库），出片走 GPU 全硬件链路；没有 `swiftc`、非 macOS 或任一步失败时自动回退 ffmpeg 链路，功能不受影响。

## 快速开始

用户给出素材文件夹后，运行批量脚本（把文件夹路径替换为用户指定的目录）：

```bash
python3 "<skill目录>/scripts/batch_grade.py" "<素材文件夹路径>"
```

- 仅判定、不编码，先看识别结果：追加 `--dry-run`（不建文件夹、不写报告）。
- 递归处理子文件夹：追加 `--recursive`（成片在「色彩处理」内按相对路径镜像子目录）。
- 覆盖已存在的输出：追加 `--overwrite`。
- 强制指定还原曲线：追加 `--curve dlog2` / `--curve dlog`（大疆）、`--curve ilog`（影石）或 `--curve applelog2` / `--curve applelog`（Apple），默认 `auto`。
- 素材过曝时压暗亮度：追加 `--dim-highlights <EV>`（单位 EV，如 `--dim-highlights 1.1`，建议 0.8–1.4；默认 0 关闭）。只压中高光、阴影保护，详见下方「过曝压暗」。
- 旧版行为（成片放源文件同目录、不建「色彩处理」、不写 md）：追加 `--flat`。
- 指定出片引擎：`--engine auto`（默认，macOS 且 GPU 可用时优先 GPU）/ `--engine gpu`（强制 GPU，不可用报错）/ `--engine cpu`（强制 ffmpeg 链路）。

脚本路径以本技能实际目录为准；可在技能根目录用 `./scripts/batch_grade.py` 调用。

## 处理链路

对每个识别通过的视频，按顺序套两层 LUT，不做剪辑、裁切、变速：

1. **官方还原表（按品牌 + 机型 + 曲线选择）**
   - 大疆 Pocket 4P D-Log2：`assets/dji_pocket4p_dlog2_to_rec709.cube`
   - 大疆 Pocket 4P D-Log（老曲线）：`assets/dji_pocket4p_dlog_to_rec709.cube`
   - 影石 Ace Pro 3 I-Log：`assets/insta360_acepro3_ilog_to_rec709.cube`（官方 I-Log LUT v2.0，输出 Rec.709 / BT.1886，65 阶）
   - Apple iPhone Apple Log 2：`assets/apple_applelog2_to_rec709.cube`（Apple 官方 `Apple_Log_2_LUTs` 包中的 `AppleLog2ToRec709-v1.0.cube`，65 阶）
   - Apple iPhone Apple Log（一代）：`assets/apple_applelog_to_rec709.cube`（Apple 官方 `AppleLogLUTsv1.0` 包中的 `AppleLogToRec709-v1.0.cube`，65 阶）
2. `assets/junhui_cooltravel_v2.cube` —— 俊晖 CoolTravel 创意 LUT（暖润肤色、灰绿环境、红橙浓郁、天空清透、黑位扎实）。该表基于俊晖JAN本人两期正片（新疆和田约特干故城、哈密雅丹大海道）共 100 帧均匀采样标定：暖橙偏浓郁、绿色收敛为灰绿、蓝青清透、肤色保护不泛红。

**性能优化（脚本自动执行，无需参数）**
- **GPU 全硬件链路（macOS 默认，`--engine auto`）**：内置 `scripts/gpu_grade.swift`（首次运行自动编译缓存到 `assets/_bin/`，不入版本库）走「VideoToolbox 硬件解码 → Metal 计算着色器对 65 阶复合 LUT 做硬件三线性采样（BT.709 limited range 10bit 精确换算）→ HEVC Main10 硬件编码（优先速度模式，画质与默认模式 PSNR 差 <0.4 dB）」全硬件链路，再由 ffmpeg 原样拷贝音频、写入 bt709 标记并 `+faststart` 封装。滤镜计算在 GPU 上几乎不耗时，瓶颈只剩硬件编码器；**4K60 约 0.5x 实时，较 ffmpeg 链路约 3 倍速**。成片与 ffmpeg 链路成片 PSNR ≈ 50–51 dB、SSIM ≥ 0.993（同编码噪声级，画质不降）。GPU 不可用或任一步失败自动回退下方 ffmpeg 链路。
- **单张复合 LUT**：首次用到某张官方表时，把「官方还原表 → 俊晖创意表」烘焙成一张 65 阶复合表，缓存到 `assets/_composed/<官方表名>__<创意表名>_65.cube`（纯标准库 Python 生成，每张 <1 秒；源表更新后自动重建；可随时删除，下次运行重建；不纳入版本库）。GPU 与 ffmpeg 两条链路都直接吃这张复合表；烘焙失败自动回退为两张表串联。
- **ffmpeg 链路保留的优化**（回退 / 非 macOS / `--engine cpu`）：`lut3d` 用 `trilinear` 插值（比默认 `tetrahedral` 快约 25%，PSNR ≈ 48 dB）；解码优先 `-hwaccel videotoolbox` 硬解；编码优先 `hevc_videotoolbox` 硬编。三项合计约 2 倍速（4K60 大疆素材 0.32x → 0.64x 实时）。
- **实测对比（M5 10 核）**：大疆 Pocket 4P 4K60 202s 素材 322.8s → **102.9s**（3.14 倍，PSNR 50.26 dB / SSIM 0.9931）；iPhone Apple Log 2 4K60 72s 素材 131.7s → **37.8s**（3.5 倍，PSNR 51.06 dB / SSIM 0.9966）。相对最初版（双表串联 + 软解）累计约 6 倍速。

GPU 链路不经过 ffmpeg 滤镜：输入 10bit 双平面像素缓冲直接由 Metal 计算着色器读 Y/UV 平面 → 按 BT.709 limited range 转 RGB → 3D LUT 纹理线性采样 → 转回 10bit YUV（2×2 像素共享一个色度样本并取平均）→ 写入输出像素缓冲交硬件编码器；视频轨编码完成后由 ffmpeg 仅做 `-c copy` 封装（音频原样拷贝、容器元数据取自原片、`+faststart`）。

ffmpeg 链路滤镜链（复合表）：`lut3d=interp=trilinear:file=<复合表>, format=yuv420p10le, setparams=color_primaries=bt709:color_trc=bt709:colorspace=bt709`（回退双表时为 `lut3d=interp=trilinear:file=官方还原, lut3d=interp=trilinear:file=创意, ...`）；输出统一标记 Rec.709，避免 iPhone 原片的 bt2020nc / 未指定传输特性被带出；音频默认原样拷贝，目标封装不支持该音轨编码时自动回退 AAC 重编码，封装 `+faststart`。

## 品牌与曲线识别规则（脚本自动执行）

脚本合并容器级（format）与视频流级（stream）标签，任一级命中即可，format 优先，把所有标签拼成文本做关键词匹配；元数据无品牌信息时再用文件名 / 扩展名兜底。

**品牌判定**
- 出现 DJI 特征（`com.dji.camera.CameraModel`、`encoder` 含 DJI / PP-041、任意标签含 `dji`/`osmo`）→ 大疆。
- 出现影石特征（标签含 `insta360`/`影石`/`ace pro`/`acepro`/`go ultra`/`luna ultra|pro`）→ 影石；文件名含影石特征或以 `.insv`/`.insp` 结尾也判影石（原因里注明「品牌按文件名判定」）。
- 出现 Apple 特征（`com.apple.quicktime.make=Apple`、`com.apple.quicktime.model` 含 `iPhone`/`iPad`，或标签含 `apple-log`/`apple-wide-gamut`）→ Apple；文件名含 `iphone`/`apple` 兜底判 Apple（注明「品牌按文件名判定」）。
- 都匹配不到 → 待人工确认，不自动套 LUT。

**大疆分支**
- 读 `com.dji.camera.ColorGammaSxS`：含 `D-Log2` → D-Log2；含 `D-Log M` → D-Log M；含 `D-Log` → D-Log；其他值 → 跳过（非 Log 素材）；缺失 → 待人工确认。
- **重要**：Pocket 4P 固件对 D-Log 与 D-Log2 写入的 gamma 标签都叫 `D-Log`，元数据里**无法区分**二者。`auto` 模式下，4P 的 `D-Log` 标签素材按默认曲线 `dlog2` 还原；若确认某批素材拍的是老 D-Log，运行时显式加 `--curve dlog`。
- **D-Log M**：未备 D-Log M 还原表 → 待人工确认；标签明确为 D-Log M 时，`--curve` 不会把它强制覆盖成 dlog2/dlog。
- **其他机型**的 D-Log / D-Log2：官方还原表不跨机型互用 → 跳过。

**影石分支**
- 机型：标签或文件名含 `Ace Pro 3` / `AcePro3` → Ace Pro 3；含 `Ace Pro 2` / `AcePro2` → Ace Pro 2；否则记为未知机型。
- Log 判定：标签或文件名含 `I-Log` / `ILog` / `I Log` → I-Log；否则待人工确认（「未识别到 I-Log 标记，可能非 Log 或元数据不足」）。
- Ace Pro 3 + I-Log → 处理（若 `assets/insta360_acepro3_ilog_to_rec709.cube` 缺失则待人工确认：缺少官方还原表）。
- 其他影石机型 I-Log、或识别不到机型 → 待人工确认（当前仅配置 Ace Pro 3 官方还原表）。

**Apple 分支**
- Apple Log 曲线标识不在 ffprobe 可见的 tag 里，而是写在 MOV `moov` 中视频轨 `stsd` 的 `logs` 子原子：**Apple Log 2** 为 `com.apple.apple-wide-gamut.apple-log`（Apple Wide Gamut 色域）；**Apple Log 一代** 为 `com.apple.rec2020.apple-log`（BT.2020 色域）。脚本在判定为 Apple 素材后会解析 `moov` 顶层原子读取该标识；此外也会兜底检查 QuickTime 元数据（如 `com.apple.proapps.customgamma`）里的 Apple Log 标识。
- Apple Log 2 → `assets/apple_applelog2_to_rec709.cube`；Apple Log → `assets/apple_applelog_to_rec709.cube`。两张表色域不同，**不可混用**。
- 未识别到 Apple Log / Apple Log 2 标识（可能是 iPhone 普通非 Log 视频，或文件被剪辑软件转码/转封装导致标识丢失）→ 待人工确认，不自动套表；确认是 Log 素材时可用 `--curve applelog2` / `--curve applelog` 显式指定。
- 对应官方表缺失 → 待人工确认（缺少官方还原表）。

## 脚本参数

| 参数 | 说明 |
| --- | --- |
| `folder` | 必填，素材所在文件夹 |
| `--suffix` | 输出文件名后缀，默认 `-junhuilut` |
| `--recursive` | 递归扫描子文件夹 |
| `--overwrite` | 覆盖已存在输出 |
| `--dry-run` | 只判定不编码（不创建「色彩处理」文件夹、不写报告） |
| `--flat` | 旧行为：成片输出到源文件同目录，不建「色彩处理」、不写 md 报告 |
| `--encoder` | `auto`（默认，macOS 优先硬编，失败回退软编）/ `videotoolbox` / `libx265` |
| `--engine` | `auto`（默认，macOS 且 GPU 可用时优先 Metal GPU 全硬件链路，否则 ffmpeg 链路）/ `gpu`（强制 GPU，不可用报错）/ `cpu`（强制 ffmpeg 链路） |
| `--bitrate` | 视频目标码率，默认 `80M`（即 80Mbps） |
| `--curve` | `auto`（默认）/ `dlog2` / `dlog` / `ilog` / `applelog2` / `applelog`，强制指定还原曲线 |
| `--dim-highlights` | 过曝压暗，单位 EV，默认 `0`（关闭），取值范围 0–3，建议 0.8–1.4。只压中高光、阴影保护，烘焙进复合 LUT，GPU / ffmpeg 链路同样生效、速度不变 |

## 过曝压暗（`--dim-highlights`，可选）

当素材本身曝光偏高（套完双 LUT 后大面积发白、高光贴顶、颜色发灰发淡），用 `--dim-highlights <EV>` 把中高光按曝光档位压暗：

- **阴影保护**：复合 LUT 输出（Rec.709 显示编码值）转线性光后，按像素亮度加权压曝光——显示亮度 ≤ 30% 灰（≈8-bit 77）的暗部**完全不动**；≥ 55% 灰（≈8-bit 140）的中高光按 `2^-EV` 压暗；中间 smoothstep 平滑过渡。线性 RGB 同比缩放，保色相不偏色。
- **烘焙进复合表**：压暗与「官方还原 → 俊晖创意」一起烘焙进同一张 65 阶复合表（缓存名带 `_dim<EV>` 后缀，如 `..._65_dim1.1.cube`），GPU 与 ffmpeg 两条链路同样生效，速度不变；不加该参数时缓存与行为完全不变（默认关闭）。
- **为什么不用全局降曝光**：同一条素材往往「室外过曝、室内/车内正常」，全局降曝光会把暗部压死；按亮度加权的压暗只动中高光，亮场景回到正常反差，暗场景基本不变。
- **怎么选 EV**：先看几帧亮场景套 LUT 后的观感/亮度——典型过曝（平均亮度 200+ / 255、中位 220+）用 `1.0–1.2`；轻度偏亮用 `0.6–0.8`；压完仍偏亮再加到 `1.3–1.5`；超过 1.5 通常会让天空发灰发闷。`--dry-run` 不编码，但可用于确认参数校验；改 EV 后重跑需加 `--overwrite` 覆盖旧成片（不同 EV 的复合表缓存互不覆盖）。
- 实测（iPhone 17 Pro Max Apple Log 2 过曝素材，`--dim-highlights 1.1`）：室外平均亮度 205–220 → 约 150–165，白色墙面/天空恢复层次、颜色不再发灰；室内暗场景（平均 30–80）亮度变化 < 5%，车内人物肤色仅轻微变深。

## 输出规则

- 默认在素材文件夹下新建 `色彩处理/`，所有成片放入其中，命名为 `<原文件名主干>-junhuilut<原扩展名>`（后缀可用 `--suffix` 修改）；`--recursive` 时在 `色彩处理/` 内按原相对路径镜像子目录。
- `色彩处理/` 目录本身不会被当作素材扫描（递归时也不会二次处理成片）。
- 已存在的输出默认跳过；`--overwrite` 时覆盖。
- 编码失败会自动清理残留的 0 字节/半成品输出文件，不会让下次运行误判为「已存在」。
- 每次运行（非 `--dry-run`、非 `--flat`、且扫描到视频时）都会重写 `色彩处理/色彩处理说明.md`：包含运行时间、素材目录、处理参数、处理链路、内置 LUT 清单与状态、结果汇总，以及「已完成色彩处理」成片表（源文件 / 品牌机型 / Log 曲线 / 官方还原 LUT / 输出文件 / 编码方式）和「未完成色彩处理的文件」清单（待人工确认 / 跳过：非 Log 或不支持机型 / 编码失败，逐条写原因），以及「已跳过（已存在 / 已是本技能输出）」清单。
- 脚本结束同时打印控制台报告：已处理 / 已存在跳过 / 已是本技能输出跳过 / 跳过（非 Log / 不支持的机型或曲线）/ 待人工确认（未完成）/ 失败。

## 编码与跨设备

- macOS 默认走 GPU 链路（需 Metal GPU + `swiftc`；二进制缓存于 `assets/_bin/gpu_grade`，源码更新后自动重编译）：VideoToolbox 硬解 → Metal 3D-LUT → AVAssetWriter `HEVC Main10` 硬编（80Mbps，`hvc1`，bt709 标记，优先速度模式）→ ffmpeg `-c copy` 拷贝音频并 `+faststart` 封装。`--engine cpu`、`--encoder libx265`、非 macOS 或无 `swiftc` 时走下方 ffmpeg 链路。
- ffmpeg 链路：macOS 优先 `hevc_videotoolbox`（Main10，默认 80Mbps，`hvc1`）；不可用或失败时回退 `libx265`（`-b:v 80M`，medium，10bit），**回退时音频仍保持原样拷贝**。
- 解码优先 `-hwaccel videotoolbox` 硬解（仅当 `ffmpeg -hwaccels` 列出 videotoolbox 时启用），失败自动回退软解。
- 音频默认 `-c:a copy`；仅当所有视频预设 + 音频 copy 都失败时，才换 AAC 192k 重编码重试一次。
- 输出统一通过 `setparams` 标记为 Rec.709（bt709 原色 / 传输 / 矩阵）；iPhone Apple Log 2 原片为 bt2020nc + 未指定传输/原色，不强制标记会被播放器误判色彩。
- 整个技能文件夹（`scripts/` + `assets/`）保持相对结构拷贝到另一台 Mac / Mac mini 即可使用，LUT 随包携带，不依赖本机绝对路径；`assets/_composed/` 复合表缓存可拷可不拷，缺了首跑自动重建（每张 <1 秒）。

## 注意事项

- 成片仍保留原相机元数据，重复扫描本会被再次识别为 Log 素材；脚本已自动跳过文件名带输出后缀的成片（默认 `-junhuilut` 始终排除，自定义 `--suffix` 同步生效），单独归入「已是本技能输出，跳过」并注明，避免二次调色。
- 切段/转封装（`-c copy`）可能丢失相机自定义 gamma 标签，导致被判为「待人工确认」；请对相机直出原片整批处理。
- 创意 LUT 为近似风格模拟；若需调整浓淡、冷暖，修改 `assets/junhui_cooltravel_v2.cube` 后重新运行即可。
- 素材过曝（成片大面积发白、高光贴顶）时加 `--dim-highlights <EV>`（建议 0.8–1.4）只压中高光、阴影保护；换 EV 重跑记得加 `--overwrite`。
- 若新素材来自其他大疆机型、使用 D-Log M，或其他影石机型，先确认其 Log 曲线并补对应官方还原表（放进 `assets/` 并在脚本 `INSTA360_REC_LUTS` / `DJI_REC_LUTS` 中登记），不要跨机型套用还原表。
- 影石 Ace Pro 3 官方 I-Log 还原表已内置（用户提供的官方包 v2.0，2026-05-20，取其中 `Rec709_BT1886_s65` 版本）；官方包里的 HLG / PQ（Rec.2020）版本未纳入，因本技能输出 SDR Rec.709。切勿用 Ace Pro 2 的表替代 Ace Pro 3。
- Apple 官方 LUT 已内置：`Apple_Log_2_LUTs` 包（v1.0，2025-09）的 `AppleLog2ToRec709-v1.0.cube` 与 `AppleLogLUTsv1.0` 包的 `AppleLogToRec709-v1.0.cube`；Apple 官方下载入口在 Apple Developer 下载页（需 Apple ID 登录），本仓库内置文件来自公开镜像。两张表仅用于 Apple Log 2 / Apple Log 还原 Rec.709，勿与 DJI / 影石表混用。
- iPhone 素材被剪辑软件转码/转封装后可能丢失 `logs` 原子标识，会被判为「待人工确认」；此时确认曲线后加 `--curve applelog2`（iPhone 17 Pro 及之后机型）或 `--curve applelog`（Apple Log 一代）强制指定。

## 资源

- `assets/dji_pocket4p_dlog2_to_rec709.cube`：DJI 官方 Pocket 4P D-Log2→Rec.709 还原 LUT（33 阶）。
- `assets/dji_pocket4p_dlog_to_rec709.cube`：DJI 官方 Pocket 4P D-Log→Rec.709 还原 LUT（33 阶，老曲线）。
- `assets/insta360_acepro3_ilog_to_rec709.cube`：影石 Ace Pro 3 I-Log→Rec.709(BT.1886) 官方还原 LUT（v2.0，65 阶）。
- `assets/apple_applelog2_to_rec709.cube`：Apple Log 2→Rec.709 官方还原 LUT（`Apple_Log_2_LUTs` v1.0，65 阶）。
- `assets/apple_applelog_to_rec709.cube`：Apple Log→Rec.709 官方还原 LUT（`AppleLogLUTsv1.0`，65 阶）。
- `assets/junhui_cooltravel_v2.cube`：俊晖风格创意 LUT（33 阶，基于两期正片 100 帧采样标定）。
- `assets/_composed/`：运行时生成的「官方还原表 → 俊晖创意表」65 阶复合 LUT 缓存（自动生成，不纳入版本库）。
- `scripts/batch_grade.py`：扫描、品牌/曲线识别、选表、复合 LUT 烘焙、批量编码与 md 报告脚本。
- `scripts/gpu_grade.swift`：macOS Metal GPU 调色 + 硬件编码工具源码（首次运行自动编译到 `assets/_bin/`，`--selftest` 可自检；不入版本库）。
- `assets/_bin/`：运行时自动编译的 GPU 工具缓存（自动生成，不纳入版本库）。
