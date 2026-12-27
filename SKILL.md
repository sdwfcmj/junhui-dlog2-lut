---
name: junhui-dlog2-lut
description: 批量把大疆 DJI Osmo Pocket 4P（D-Log2 / D-Log）、影石 Insta360 Ace Pro 3（I-Log）与 Apple iPhone（Apple Log 2 / Apple Log）的 Log 视频素材套「对应官方→Rec.709 还原 LUT + 俊晖 CoolTravel 浓郁旅拍创意 LUT」双 LUT 调色。当用户给出一个素材文件夹，要求把里面的 Log 视频统一调成俊晖风格、批量出片时使用：脚本自动判定品牌与 Log 曲线并选对应官方还原表，码率 80Mbps，成片输出到素材文件夹下新建的「色彩处理」子文件夹（文件名加 -junhuilut 后缀），并在「色彩处理/色彩处理说明.md」写明完整处理过程及所有未完成色彩处理的文件与原因。适用于 macOS 本机与 Mac mini 等其他 Mac 设备。
---

# 俊晖风格双 LUT 批量调色（大疆 D-Log2 / D-Log + 影石 I-Log + Apple iPhone Apple Log 2 / Apple Log）

## 前置条件

- 设备已安装 `ffmpeg` 与 `ffprobe`（PATH 可直接调用）；脚本启动即校验，缺失会直接报错退出并提示安装。
- 素材为相机直出的 Log 片段（大疆 Osmo Pocket 4P：D-Log2 / D-Log；影石 Ace Pro 3：I-Log；Apple iPhone：Apple Log 2 / Apple Log），含品牌自定义元数据 tag 或 Apple Log 文件内标识。
- 官方还原表与创意 LUT 均已随包携带在 `assets/` 下（含影石 Ace Pro 3 与 Apple Log 2 / Apple Log 的官方表），无需联网下载。
- 若 `assets/insta360_acepro3_ilog_to_rec709.cube` 被人为移除，脚本不会报错退出，而是把影石素材全部列入「待人工确认（缺少官方还原表）」，大疆素材照常处理。

## 快速开始

用户给出素材文件夹后，运行批量脚本（把文件夹路径替换为用户指定的目录）：

```bash
python3 "<skill目录>/scripts/batch_grade.py" "<素材文件夹路径>"
```

- 仅判定、不编码，先看识别结果：追加 `--dry-run`（不建文件夹、不写报告）。
- 递归处理子文件夹：追加 `--recursive`（成片在「色彩处理」内按相对路径镜像子目录）。
- 覆盖已存在的输出：追加 `--overwrite`。
- 强制指定还原曲线：追加 `--curve dlog2` / `--curve dlog`（大疆）、`--curve ilog`（影石）或 `--curve applelog2` / `--curve applelog`（Apple），默认 `auto`。
- 旧版行为（成片放源文件同目录、不建「色彩处理」、不写 md）：追加 `--flat`。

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
- **单张复合 LUT**：首次用到某张官方表时，把「官方还原表 → 俊晖创意表」烘焙成一张 65 阶复合表，缓存到 `assets/_composed/<官方表名>__<创意表名>_65.cube`（纯标准库 Python 生成，每张 <1 秒；源表更新后自动重建；可随时删除，下次运行重建；不纳入版本库）。出片时一次 `lut3d` 查找完成两级调色，同帧与两级串联的 PSNR ≈ 46–48 dB（肉眼无差）；烘焙失败自动回退为两张表串联。
- **滤镜插值用 `trilinear`**（比 ffmpeg 默认的 `tetrahedral` 快约 25%，PSNR ≈ 48 dB）。
- **解码优先 `-hwaccel videotoolbox` 硬件解码**（4K60 HEVC 10bit 把 CPU 留给滤镜），该文件/环境不支持时自动回退软件解码。
- 三项合计实测约 **2 倍速**（M5 10 核：4K60 大疆素材 0.32x → 0.64x 实时，18.8 分钟素材约 61 分钟 → 约 30 分钟）；瓶颈仍是 CPU 上的 3D LUT 查找，多进程并行收益很小（约 1.1x），脚本不做并行。

滤镜链（复合表）：`lut3d=interp=trilinear:file=<复合表>, format=yuv420p10le, setparams=color_primaries=bt709:color_trc=bt709:colorspace=bt709`（回退双表时为 `lut3d=interp=trilinear:file=官方还原, lut3d=interp=trilinear:file=创意, ...`）；输出统一标记 Rec.709，避免 iPhone 原片的 bt2020nc / 未指定传输特性被带出；音频默认原样拷贝，目标封装不支持该音轨编码时自动回退 AAC 重编码，封装 `+faststart`。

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
| `--bitrate` | 视频目标码率，默认 `80M`（即 80Mbps） |
| `--curve` | `auto`（默认）/ `dlog2` / `dlog` / `ilog` / `applelog2` / `applelog`，强制指定还原曲线 |

## 输出规则

- 默认在素材文件夹下新建 `色彩处理/`，所有成片放入其中，命名为 `<原文件名主干>-junhuilut<原扩展名>`（后缀可用 `--suffix` 修改）；`--recursive` 时在 `色彩处理/` 内按原相对路径镜像子目录。
- `色彩处理/` 目录本身不会被当作素材扫描（递归时也不会二次处理成片）。
- 已存在的输出默认跳过；`--overwrite` 时覆盖。
- 编码失败会自动清理残留的 0 字节/半成品输出文件，不会让下次运行误判为「已存在」。
- 每次运行（非 `--dry-run`、非 `--flat`、且扫描到视频时）都会重写 `色彩处理/色彩处理说明.md`：包含运行时间、素材目录、处理参数、处理链路、内置 LUT 清单与状态、结果汇总，以及「已完成色彩处理」成片表（源文件 / 品牌机型 / Log 曲线 / 官方还原 LUT / 输出文件 / 编码方式）和「未完成色彩处理的文件」清单（待人工确认 / 跳过：非 Log 或不支持机型 / 编码失败，逐条写原因），以及「已跳过（已存在 / 已是本技能输出）」清单。
- 脚本结束同时打印控制台报告：已处理 / 已存在跳过 / 已是本技能输出跳过 / 跳过（非 Log / 不支持的机型或曲线）/ 待人工确认（未完成）/ 失败。

## 编码与跨设备

- macOS 优先 `hevc_videotoolbox`（Main10，默认 80Mbps，`hvc1`）；不可用或失败时回退 `libx265`（`-b:v 80M`，medium，10bit），**回退时音频仍保持原样拷贝**。
- 解码优先 `-hwaccel videotoolbox` 硬解（仅当 `ffmpeg -hwaccels` 列出 videotoolbox 时启用），失败自动回退软解。
- 音频默认 `-c:a copy`；仅当所有视频预设 + 音频 copy 都失败时，才换 AAC 192k 重编码重试一次。
- 输出统一通过 `setparams` 标记为 Rec.709（bt709 原色 / 传输 / 矩阵）；iPhone Apple Log 2 原片为 bt2020nc + 未指定传输/原色，不强制标记会被播放器误判色彩。
- 整个技能文件夹（`scripts/` + `assets/`）保持相对结构拷贝到另一台 Mac / Mac mini 即可使用，LUT 随包携带，不依赖本机绝对路径；`assets/_composed/` 复合表缓存可拷可不拷，缺了首跑自动重建（每张 <1 秒）。

## 注意事项

- 成片仍保留原相机元数据，重复扫描本会被再次识别为 Log 素材；脚本已自动跳过文件名带输出后缀的成片（默认 `-junhuilut` 始终排除，自定义 `--suffix` 同步生效），单独归入「已是本技能输出，跳过」并注明，避免二次调色。
- 切段/转封装（`-c copy`）可能丢失相机自定义 gamma 标签，导致被判为「待人工确认」；请对相机直出原片整批处理。
- 创意 LUT 为近似风格模拟；若需调整浓淡、冷暖，修改 `assets/junhui_cooltravel_v2.cube` 后重新运行即可。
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
