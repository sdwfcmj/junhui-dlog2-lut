# junhui-dlog2-lut · 俊晖风格双 LUT 批量调色

一个可给 AI Agent 使用的 **Skill**（WorkBuddy、Claude Code 等支持 `SKILL.md` 的应用通用），也是一套可独立运行的 `ffmpeg` 批处理脚本：

把 **大疆 DJI Osmo Pocket 4P**（D-Log2 / D-Log）、**影石 Insta360 Ace Pro 3**（I-Log）与 **Apple iPhone**（Apple Log 2 / Apple Log）拍摄的 Log 素材，批量套上「对应官方还原 LUT → Rec.709」+「俊晖 CoolTravel v2 浓郁旅拍创意 LUT」，统一输出俊晖风格的成片。

## 功能特性

- **自动识别品牌与 Log 曲线**：先判大疆 / 影石 / Apple，再判曲线（D-Log2 / D-Log / I-Log / Apple Log 2 / Apple Log），选对应官方还原表；识别不出品牌、非 Log、机型无对应官方表的素材一律不乱套，全部列入报告并写明原因。
- **双 LUT 链路（自动烘焙为单张复合表）**：首次运行时把「官方还原表 → 俊晖 CoolTravel v2」烘焙成一张 65 阶复合 LUT（缓存于 `assets/_composed/`，纯标准库 Python 生成，每张 <1 秒，不进版本库），出片时一次 `lut3d`（trilinear 插值）完成两级调色，不剪辑、不裁切、不变速；烘焙失败自动回退两张表串联。
- **80Mbps 输出 + 硬件解码**：解码优先 `-hwaccel videotoolbox` 硬解（不支持时自动回退软解）；编码优先 `hevc_videotoolbox`（Main10，80Mbps，`hvc1`）硬编，失败自动回退 `libx265`（80Mbps，10bit）；音频默认原样拷贝。
- **GPU 全硬件加速（macOS 默认）**：内置 `scripts/gpu_grade.swift`（首次运行自动编译缓存到 `assets/_bin/`）走「VideoToolbox 硬解 → Metal 3D-LUT（65 阶复合表硬件三线性采样）→ HEVC Main10 硬编（优先速度模式）」全硬件链路，ffmpeg 只负责拷贝音频 + `+faststart` 封装；不可用或失败自动回退 ffmpeg 链路（`--engine cpu` 可强制）。
- **速度**：M5 10 核实测 4K60 素材——大疆 202s：322.8s → **102.9s**（3.14 倍）；iPhone Apple Log 2 72s：131.7s → **37.8s**（3.5 倍）；约 0.5x 实时。画质不降：与 ffmpeg 链路成片 PSNR **50–51 dB**、SSIM ≥ 0.993（同编码噪声级）。相对最初版（双表串联 + 软解）累计约 6 倍速。
- **规范的输出目录**：在素材文件夹下新建 `色彩处理/`，成片命名为 `<原名>-junhuilut.<原扩展名>` 全部放进去；`--recursive` 时子目录在 `色彩处理/` 内按原相对路径镜像。
- **自动生成处理说明**：每次运行写出 `色彩处理/色彩处理说明.md`，记录参数、处理链路、成片清单（品牌 / 曲线 / 所用 LUT / 编码方式），以及所有未完成色彩处理的文件与原因。
- **安全兜底**：自动跳过已带输出后缀的成片（防止二次调色）；编码失败自动清理半成品；已存在输出默认跳过、`--overwrite` 才覆盖。

## 目录结构

```
junhui-dlog2-lut/
├── SKILL.md                                   # AI Skill 定义（说明 + 使用规则）
├── scripts/
│   ├── batch_grade.py                         # 扫描 / 识别 / 套 LUT / 编码 / 写报告
│   └── gpu_grade.swift                        # macOS Metal GPU 调色 + 硬件编码工具（首次运行自动编译）
└── assets/
    ├── dji_pocket4p_dlog2_to_rec709.cube      # 大疆 Pocket 4P D-Log2 → Rec.709 官方还原 LUT
    ├── dji_pocket4p_dlog_to_rec709.cube       # 大疆 Pocket 4P D-Log → Rec.709 官方还原 LUT
    ├── insta360_acepro3_ilog_to_rec709.cube   # 影石 Ace Pro 3 I-Log → Rec.709 官方还原 LUT（v2.0，65 阶）
    ├── apple_applelog2_to_rec709.cube         # Apple Log 2 → Rec.709 官方还原 LUT（Apple_Log_2_LUTs v1.0，65 阶）
   ├── apple_applelog_to_rec709.cube          # Apple Log → Rec.709 官方还原 LUT（AppleLogLUTsv1.0，65 阶）
   ├── junhui_cooltravel_v2.cube              # 俊晖 CoolTravel v2 创意 LUT（自研）
   ├── _composed/                             # 运行时自动生成的 65 阶复合 LUT 缓存（不纳入版本库，可删可重建）
   └── _bin/                                  # 运行时自动编译的 GPU 工具缓存（不纳入版本库，可删可重建）
```

## 安装

### 方式一：作为 AI Skill 安装（推荐）

把仓库克隆到 WorkBuddy 用户级技能目录 `~/.workbuddy-ai/skills/`，文件夹名保持 `junhui-dlog2-lut`、内部相对结构不变：

```bash
# 若已手动装过同名技能，先备份再克隆，避免 git clone 报「目标目录已存在」
[ -d ~/.workbuddy-ai/skills/junhui-dlog2-lut ] && mv ~/.workbuddy-ai/skills/junhui-dlog2-lut ~/.workbuddy-ai/skills/junhui-dlog2-lut.bak

git clone https://github.com/sdwfcmj/junhui-dlog2-lut.git ~/.workbuddy-ai/skills/junhui-dlog2-lut
```

以后更新技能：

```bash
cd ~/.workbuddy-ai/skills/junhui-dlog2-lut && git pull
```

其他 AI 应用请换成各自的 skills 目录，同样保持文件夹名 `junhui-dlog2-lut` 与内部相对结构不变。

不想用 git 也可以直接在本仓库页面点 **Code → Download ZIP**，解压后把 `junhui-dlog2-lut` 文件夹放进 `~/.workbuddy-ai/skills/`（若已存在同名目录，先备份或移除）。

### 方式二：只当命令行脚本用

```bash
git clone https://github.com/sdwfcmj/junhui-dlog2-lut.git
cd junhui-dlog2-lut
python3 scripts/batch_grade.py "/path/to/素材文件夹"
```

## 环境依赖

- `ffmpeg` 与 `ffprobe`（PATH 可直接调用）：`brew install ffmpeg`
- Python 3.10 及以上
- macOS（Apple Silicon 优先硬编）或其他装有 ffmpeg 的系统均可；LUT 随仓库携带，运行时不联网
- GPU 加速为 macOS 可选能力：需要 Metal 显卡与 Xcode Command Line Tools（`swiftc`，首次运行自动编译，约 2–3 秒）；缺少时自动回退 ffmpeg 链路，功能不变

## 快速开始

```bash
# 1) 先干跑：只识别、不编码、不建文件夹、不写报告
python3 scripts/batch_grade.py "/素材文件夹" --dry-run

# 2) 确认识别结果无误后正式处理
python3 scripts/batch_grade.py "/素材文件夹"

# 3) 递归处理子文件夹
python3 scripts/batch_grade.py "/素材文件夹" --recursive
```

## 参数说明

| 参数 | 说明 |
| --- | --- |
| `folder` | 必填，素材所在文件夹 |
| `--suffix` | 输出文件名后缀，默认 `-junhuilut` |
| `--recursive` | 递归扫描子文件夹（成片在 `色彩处理/` 内按相对路径镜像） |
| `--overwrite` | 覆盖已存在的输出 |
| `--dry-run` | 只判定不编码（不创建文件夹、不写报告） |
| `--flat` | 旧行为：成片输出到源文件同目录，不建 `色彩处理/`、不写 md 报告 |
| `--encoder` | `auto`（默认，优先 `hevc_videotoolbox` 硬编，失败回退 `libx265`）/ `videotoolbox` / `libx265` |
| `--engine` | `auto`（默认，macOS 且 GPU 可用时优先 Metal GPU 全硬件链路，否则 ffmpeg 链路）/ `gpu`（强制 GPU，不可用报错）/ `cpu`（强制 ffmpeg 链路） |
| `--bitrate` | 视频目标码率，默认 `80M`（80Mbps） |
| `--curve` | `auto`（默认）/ `dlog2` / `dlog` / `ilog` / `applelog2` / `applelog`，强制指定还原曲线 |
| `--dim-highlights` | 过曝压暗，单位 EV，默认 `0`（关闭），建议 `0.8–1.4`：只压中高光（≥55% 灰按 `2^-EV` 压暗）、阴影保护（≤30% 灰不动），中间 smoothstep 过渡；烘焙进复合 LUT（缓存名带 `_dim<EV>` 后缀），GPU / ffmpeg 链路同样生效、速度不变 |

## 识别与选表规则

| 品牌 | 判定依据 | 支持曲线 | 官方还原表 |
| --- | --- | --- | --- |
| 大疆 DJI | `com.dji.camera.CameraModel`、`encoder`、标签含 `dji` / `osmo` | D-Log2；D-Log（Pocket 4P 固件对两者都写 `D-Log`，`auto` 默认按 D-Log2 还原，老 D-Log 请加 `--curve dlog`） | `dji_pocket4p_dlog2_to_rec709.cube` / `dji_pocket4p_dlog_to_rec709.cube` |
| 影石 Insta360 | 标签含 `insta360` / `ace pro` 等，或文件名特征 | Ace Pro 3 I-Log | `insta360_acepro3_ilog_to_rec709.cube` |
| Apple iPhone | `com.apple.quicktime.make=Apple`、`model=iPhone ...`，或文件名含 `iphone` / `apple` | Apple Log 2（`moov` 内 `logs` 原子 = `com.apple.apple-wide-gamut.apple-log`）；Apple Log 一代（`com.apple.rec2020.apple-log` / 元数据 `com.apple.proapps.customgamma`） | `apple_applelog2_to_rec709.cube` / `apple_applelog_to_rec709.cube` |

> Apple Log 2 与 Apple Log 一代的色域不同（Apple Wide Gamut vs BT.2020），两张官方表不可混用；脚本按文件内 `logs` 原子标识自动区分。iPhone 普通（非 Log）视频不会被处理。

以下情况**不会处理**，并会在 `色彩处理说明.md` 的「未完成色彩处理的文件」中逐条列出原因：

- 识别不到品牌或 Log 标记的素材
- 大疆 D-Log M、非 Pocket 4P 的大疆机型
- 影石其他机型（Ace Pro 2 / X5 等）的 I-Log，或识别不到机型的影石素材
- Apple / iPhone 素材中未识别到 Apple Log / Apple Log 2 标识（可能为非 Log 视频，或元数据被转封装/重编码丢失）
- 非 Log 的普通彩色素材

## 输出说明

- 成片：`<素材文件夹>/色彩处理/<原名>-junhuilut.<原扩展名>`
- 报告：`<素材文件夹>/色彩处理/色彩处理说明.md`
- 重复运行：已存在的成片跳过；文件名已带 `-junhuilut` 的成片跳过（避免二次调色）；`色彩处理/` 目录本身不会被当作素材扫描。

## 常见问题

**Q：为什么大疆素材的 D-Log 按 D-Log2 还原？**
Pocket 4P 固件对 D-Log 与 D-Log2 写入的 gamma 标签都是 `D-Log`，元数据无法区分。`auto` 默认按 D-Log2 处理；确认拍的是老 D-Log 时加 `--curve dlog`。

**Q：iPhone 拍的 Log 视频怎么处理？**
用 iPhone 自带相机拍 ProRes Log / HEVC Log（Apple Log 2，iPhone 17 Pro 及之后机型）或 Apple Log 一代的素材，脚本会读取 MOV 里的 `logs` 原子自动判定曲线，先套 Apple 官方 Rec.709 还原表，再套俊晖 CoolTravel v2。若文件被剪辑软件转码/转封装导致 `logs` 标识丢失，会被列入「待人工确认」，此时可用 `--curve applelog2` 或 `--curve applelog` 显式指定。

**Q：我的影石素材没被处理？**
目前仅配置了 Ace Pro 3 的官方还原表；其他影石机型或无法识别机型的素材会列入「未完成」。另外影石素材识别依赖元数据 / 文件名中的关键词，遇到未识别的情况可先 `--dry-run` 看判定原因。

**Q：想改创意 LUT 的浓淡冷暖？**
直接替换 `assets/junhui_cooltravel_v2.cube`（保持 33 阶 .cube 格式）后重跑即可。

**Q：不想新建 `色彩处理/` 文件夹？**
加 `--flat`，恢复成片输出到源文件同目录的旧行为。

**Q：处理速度慢怎么办？`assets/_composed/` 与 `assets/_bin/` 是什么？**
- macOS 上默认已启用 Metal GPU 全硬件加速（4K60 约 0.5x 实时，较 ffmpeg 链路约 3 倍速）：首次运行会把 `scripts/gpu_grade.swift` 编译到 `assets/_bin/`（约 2–3 秒，可删，下次自动重建），并把「官方还原表 → 俊晖创意表」烘焙成 65 阶复合表缓存到 `assets/_composed/`（每张约 7 MB，生成不到 1 秒，可删，下次自动重建；替换源表后自动重建）。
- 没有 `swiftc`、非 macOS 或 GPU 链路出错时会自动回退 ffmpeg 链路（硬解 + 单张复合表 + trilinear 插值，约 0.64x 实时）；也可用 `--engine cpu` 强制 ffmpeg 链路、`--engine gpu` 强制 GPU。
- 两条链路成片画质一致：PSNR 50–51 dB、SSIM ≥ 0.993。

## LUT 来源与版权声明

- `dji_pocket4p_dlog2_to_rec709.cube`、`dji_pocket4p_dlog_to_rec709.cube`：DJI 官方 Pocket 4P 还原 LUT，版权归 DJI 所有。
- `insta360_acepro3_ilog_to_rec709.cube`：影石官方 Ace Pro 3 I-Log LUT 包 v2.0（2026-05-20）中的 `Rec709_BT1886_s65` 版本，版权归影石 Insta360 所有。
- `apple_applelog2_to_rec709.cube`：Apple 官方 `Apple_Log_2_LUTs` 包（v1.0，2025-09-19）中的 `AppleLog2ToRec709-v1.0.cube`（65 阶），版权归 Apple 所有。
- `apple_applelog_to_rec709.cube`：Apple 官方 `AppleLogLUTsv1.0` 包中的 `AppleLogToRec709-v1.0.cube`（65 阶），版权归 Apple 所有。
- `junhui_cooltravel_v2.cube`：俊晖 CoolTravel v2 创意 LUT，基于俊晖 JAN 两期正片（新疆和田约特干故城、哈密雅丹大海道）100 帧采样标定，为本项目原创。

官方还原 LUT 在此仅作 Log 素材色彩还原用途随技能分发，版权归各厂商所有；如厂商要求，请联系删除对应文件。

## License

本项目代码与自研 LUT 采用 [MIT License](LICENSE)。随仓库分发的厂商官方 LUT 版权归原厂所有，不在 MIT 授权范围内。
