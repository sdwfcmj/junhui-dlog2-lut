// junhui-dlog2-lut GPU 加速器（macOS）
// 链路：AVAssetReader 硬件解码 → Metal compute 3D-LUT（复合表 65 阶，硬件三线性采样）→
//       AVAssetWriter HEVC Main10 硬件编码（优先速度）→ 输出纯视频 mp4（音频由 Python 侧 ffmpeg 拷贝 remux）
//
// 用法：
//   gpu_grade --selftest                         自检 Metal 设备与着色器是否可用（可用打印 ok，退出码 0）
//   gpu_grade <src> <lut.cube> <dst.mp4> [bitrate_bps]
//
// 说明：
//   - 输入像素格式为 10bit 双平面（kCVPixelFormatType_420YpCbCr10BiPlanarVideoRange，'x420'），
//     10bit 样本在 16bit 字中左对齐（code<<6），读写时需 /64 与 *64 换算。
//   - 色彩换算固定按 BT.709 limited range 做 YUV↔RGB，输出统一标记 bt709（与 ffmpeg lut3d + setparams 链路一致）。
//   - 流水线：解码+GPU 提交（当前线程）→ 待编码队列（上限 8 帧）→ 编码线程；
//     输入帧引用保留到 GPU 读完，避免解码器复用像素缓冲导致花帧。
//   - 任何失败以非零退出码返回，由调用方回退到 ffmpeg 链路。
import AVFoundation
import Metal
import VideoToolbox
import CoreVideo
import CoreMedia
import Foundation

struct Params {
    var width: UInt32
    var height: UInt32
    var lutSize: UInt32
    var pad: UInt32 = 0
}

enum Shader {
static let source = """
#include <metal_stdlib>
using namespace metal;

struct Params { uint width; uint height; uint lutSize; uint pad; };

inline float3 yuvToRgb(float y, float u, float v) {
    // BT.709 limited range, 10-bit codes
    float yf = (y - 64.0) / 876.0;
    float cb = (u - 512.0) / 896.0;
    float cr = (v - 512.0) / 896.0;
    float r = yf + 1.5748 * cr;
    float g = yf - 0.187324 * cb - 0.468124 * cr;
    float b = yf + 1.8556 * cb;
    return float3(r, g, b);
}

inline float3 rgbToYuv(float3 rgb) {
    float yf = 0.2126 * rgb.r + 0.7152 * rgb.g + 0.0722 * rgb.b;
    float cb = (rgb.b - yf) / 1.8556;
    float cr = (rgb.r - yf) / 1.5748;
    return float3(yf * 876.0 + 64.0, cb * 896.0 + 512.0, cr * 896.0 + 512.0);
}

kernel void grade(
    texture2d<float, access::read> yIn [[texture(0)]],
    texture2d<float, access::read> uvIn [[texture(1)]],
    texture2d<float, access::write> yOut [[texture(2)]],
    texture2d<float, access::write> uvOut [[texture(3)]],
    texture3d<float> lut [[texture(4)]],
    sampler s [[sampler(0)]],
    constant Params &p [[buffer(0)]],
    uint2 gid [[thread_position_in_grid]])
{
    if (gid.x >= p.width / 2 || gid.y >= p.height / 2) return;
    float4 uvRaw = uvIn.read(gid);
    float u = uvRaw.r * 65535.0 / 64.0;
    float v = uvRaw.g * 65535.0 / 64.0;
    float uSum = 0.0, vSum = 0.0;
    for (int dy = 0; dy < 2; ++dy) {
        for (int dx = 0; dx < 2; ++dx) {
            uint2 pos = gid * 2 + uint2(dx, dy);
            float y = yIn.read(pos).r * 65535.0 / 64.0;
            float3 rgb = yuvToRgb(y, u, v);
            rgb = clamp(rgb, 0.0, 1.0);
            float3 coord = (rgb * float(p.lutSize - 1) + 0.5) / float(p.lutSize);
            float3 outc = lut.sample(s, coord).rgb;
            float3 yuv = rgbToYuv(outc);
            yuv = clamp(yuv, 0.0, 1023.0);
            yOut.write(float4(yuv.x * 64.0 / 65535.0, 0.0, 0.0, 1.0), pos);
            uSum += yuv.y;
            vSum += yuv.z;
        }
    }
    uvOut.write(float4(uSum * 0.25 * 64.0 / 65535.0, vSum * 0.25 * 64.0 / 65535.0, 0.0, 1.0), gid);
}
"""
}

func loadCube(_ path: String) throws -> (Int, [Float]) {
    let text = try String(contentsOfFile: path, encoding: .utf8)
    var n = 0
    var vals: [Float] = []
    for line in text.split(separator: "\n") {
        let s = line.trimmingCharacters(in: .whitespaces)
        if s.isEmpty || s.hasPrefix("#") || s.hasPrefix(";") { continue }
        let up = s.uppercased()
        if up.hasPrefix("LUT_3D_SIZE") {
            n = Int(s.split(separator: " ")[1])!
            vals.reserveCapacity(n * n * n * 4)
            continue
        }
        if up.hasPrefix("TITLE") || up.hasPrefix("DOMAIN_MIN") || up.hasPrefix("DOMAIN_MAX") || up.hasPrefix("LUT_1D") { continue }
        let parts = s.split(separator: " ")
        if parts.count < 3 { continue }
        guard let r = Float(parts[0]), let g = Float(parts[1]), let b = Float(parts[2]) else { continue }
        vals.append(r); vals.append(g); vals.append(b); vals.append(1.0)
    }
    if n == 0 || vals.count != n * n * n * 4 {
        throw NSError(domain: "gpu_grade", code: 1, userInfo: [NSLocalizedDescriptionKey: "LUT 数据不完整 \(path) size=\(n) rows=\(vals.count / 4)"])
    }
    return (n, vals)
}

func makeTex(_ pb: CVPixelBuffer, _ cache: CVMetalTextureCache, plane: Int, format: MTLPixelFormat, w: Int, h: Int) -> MTLTexture? {
    var cvTex: CVMetalTexture?
    let st = CVMetalTextureCacheCreateTextureFromImage(kCFAllocatorDefault, cache, pb, nil, format, w, h, plane, &cvTex)
    guard st == kCVReturnSuccess, let ct = cvTex, let t = CVMetalTextureGetTexture(ct) else { return nil }
    return t
}

func fourCC(_ fmt: OSType) -> String {
    let bytes = [UInt8((fmt >> 24) & 0xff), UInt8((fmt >> 16) & 0xff), UInt8((fmt >> 8) & 0xff), UInt8(fmt & 0xff)]
    return String(bytes: bytes, encoding: .ascii) ?? "?"
}

final class Pending {
    let pb: CVPixelBuffer
    let pts: CMTime
    let gpuDone: DispatchSemaphore
    let inPB: CVPixelBuffer?   // 保留输入帧引用直到 GPU 读完，避免解码器提前复用像素缓冲
    init(pb: CVPixelBuffer, pts: CMTime, gpuDone: DispatchSemaphore, inPB: CVPixelBuffer? = nil) {
        self.pb = pb; self.pts = pts; self.gpuDone = gpuDone; self.inPB = inPB
    }
}

final class Counter {
    private let lock = NSLock()
    private var v = 0
    private var err: Error?
    func inc() { lock.lock(); v += 1; lock.unlock() }
    func setError(_ e: Error) { lock.lock(); if err == nil { err = e }; lock.unlock() }
    var value: Int { lock.lock(); defer { lock.unlock() }; return v }
    var error: Error? { lock.lock(); defer { lock.unlock() }; return err }
}

@main
struct Main {
    static func main() async {
        let args = CommandLine.arguments
        if args.count >= 2 && args[1] == "--selftest" {
            do {
                guard let device = MTLCreateSystemDefaultDevice() else {
                    throw NSError(domain: "gpu_grade", code: 2, userInfo: [NSLocalizedDescriptionKey: "no metal device"])
                }
                let lib = try await device.makeLibrary(source: Shader.source, options: nil)
                _ = try await device.makeComputePipelineState(function: lib.makeFunction(name: "grade")!)
                print("ok \(device.name)")
                exit(0)
            } catch {
                print("selftest failed: \(error)")
                exit(2)
            }
        }
        guard args.count >= 4 else {
            print("usage: gpu_grade <src> <lut.cube> <dst.mp4> [bitrate_bps] | gpu_grade --selftest")
            exit(1)
        }
        let srcURL = URL(fileURLWithPath: args[1])
        let lutPath = args[2]
        let dstURL = URL(fileURLWithPath: args[3])
        let bitrate = args.count > 4 ? (Int(args[4]) ?? 80_000_000) : 80_000_000
        try? FileManager.default.removeItem(at: dstURL)

        do {
            let (lutSize, lutVals) = try loadCube(lutPath)

            guard let device = MTLCreateSystemDefaultDevice() else { throw NSError(domain: "gpu_grade", code: 2, userInfo: [NSLocalizedDescriptionKey: "no metal device"]) }
            let queue = device.makeCommandQueue()!
            let lib = try await device.makeLibrary(source: Shader.source, options: nil)
            let pipeline = try await device.makeComputePipelineState(function: lib.makeFunction(name: "grade")!)

            // 3D LUT 纹理（rgba32Float，硬件三线性采样）
            let td = MTLTextureDescriptor()
            td.textureType = .type3D
            td.pixelFormat = .rgba32Float
            td.width = lutSize; td.height = lutSize; td.depth = lutSize
            td.usage = .shaderRead
            td.storageMode = .shared
            let lutTex = device.makeTexture(descriptor: td)!
            lutVals.withUnsafeBytes { raw in
                lutTex.replace(region: MTLRegionMake3D(0, 0, 0, lutSize, lutSize, lutSize),
                               mipmapLevel: 0, slice: 0, withBytes: raw.baseAddress!,
                               bytesPerRow: lutSize * 4 * MemoryLayout<Float>.size,
                               bytesPerImage: lutSize * lutSize * 4 * MemoryLayout<Float>.size)
            }
            let sd = MTLSamplerDescriptor()
            sd.minFilter = .linear; sd.magFilter = .linear
            sd.sAddressMode = .clampToEdge; sd.tAddressMode = .clampToEdge; sd.rAddressMode = .clampToEdge
            sd.normalizedCoordinates = true
            let sampler = device.makeSamplerState(descriptor: sd)!

            // 读取源
            let asset = AVURLAsset(url: srcURL)
            guard let track = try await asset.loadTracks(withMediaType: .video).first else {
                throw NSError(domain: "gpu_grade", code: 3, userInfo: [NSLocalizedDescriptionKey: "no video track"])
            }
            let naturalSize = try await track.load(.naturalSize)
            let transform = try await track.load(.preferredTransform)
            let trackTS = try await track.load(.naturalTimeScale)
            let w = Int(abs(naturalSize.applying(transform).width))
            let h = Int(abs(naturalSize.applying(transform).height))
            if w % 2 != 0 || h % 2 != 0 || w < 2 || h < 2 {
                throw NSError(domain: "gpu_grade", code: 13, userInfo: [NSLocalizedDescriptionKey: "不支持的奇数/过小尺寸 \(w)x\(h)"])
            }

            let reader = try AVAssetReader(asset: asset)
            let readerOut = AVAssetReaderTrackOutput(track: track, outputSettings: [
                kCVPixelBufferPixelFormatTypeKey as String: kCVPixelFormatType_420YpCbCr10BiPlanarVideoRange
            ])
            readerOut.alwaysCopiesSampleData = false
            reader.add(readerOut)

            // 输出像素缓冲池
            let poolAttrs: [String: Any] = [
                kCVPixelBufferPixelFormatTypeKey as String: kCVPixelFormatType_420YpCbCr10BiPlanarVideoRange,
                kCVPixelBufferWidthKey as String: w,
                kCVPixelBufferHeightKey as String: h,
                kCVPixelBufferIOSurfacePropertiesKey as String: [:] as [String: Any],
                kCVPixelBufferMetalCompatibilityKey as String: true,
            ]
            var pool: CVPixelBufferPool?
            CVPixelBufferPoolCreate(kCFAllocatorDefault, nil, poolAttrs as CFDictionary, &pool)
            guard let pixelPool = pool else { throw NSError(domain: "gpu_grade", code: 4, userInfo: [NSLocalizedDescriptionKey: "pool fail"]) }

            // 编码器：HEVC Main10，目标平均码率；优先速度（画质与默认模式 PSNR 差 <0.4 dB，编码快约 1.7 倍）
            let writer = try AVAssetWriter(outputURL: dstURL, fileType: .mp4)
            let compression: [String: Any] = [
                AVVideoAverageBitRateKey: bitrate,
                AVVideoProfileLevelKey: kVTProfileLevel_HEVC_Main10_AutoLevel as String,
                kVTCompressionPropertyKey_PrioritizeEncodingSpeedOverQuality as String: true,
            ]
            let videoSettings: [String: Any] = [
                AVVideoCodecKey: AVVideoCodecType.hevc,
                AVVideoWidthKey: w,
                AVVideoHeightKey: h,
                AVVideoCompressionPropertiesKey: compression,
                AVVideoColorPropertiesKey: [
                    AVVideoColorPrimariesKey: AVVideoColorPrimaries_ITU_R_709_2,
                    AVVideoTransferFunctionKey: AVVideoTransferFunction_ITU_R_709_2,
                    AVVideoYCbCrMatrixKey: AVVideoYCbCrMatrix_ITU_R_709_2,
                ],
            ]
            let writerIn = AVAssetWriterInput(mediaType: .video, outputSettings: videoSettings)
            writerIn.expectsMediaDataInRealTime = false
            writerIn.mediaTimeScale = trackTS   // 用源时间基，避免 PTS 取整导致长片音画漂移
            let adaptor = AVAssetWriterInputPixelBufferAdaptor(assetWriterInput: writerIn, sourcePixelBufferAttributes: poolAttrs)
            writer.add(writerIn)

            var cache: CVMetalTextureCache?
            CVMetalTextureCacheCreate(kCFAllocatorDefault, nil, device, nil, &cache)
            guard let texCache = cache else { throw NSError(domain: "gpu_grade", code: 5, userInfo: [NSLocalizedDescriptionKey: "texcache fail"]) }

            guard reader.startReading() else { throw reader.error ?? NSError(domain: "gpu_grade", code: 6) }
            guard writer.startWriting() else { throw writer.error ?? NSError(domain: "gpu_grade", code: 7) }
            writer.startSession(atSourceTime: .zero)

            var params = Params(width: UInt32(w), height: UInt32(h), lutSize: UInt32(lutSize))
            let tgW = pipeline.threadExecutionWidth
            let tgH = max(1, pipeline.maxTotalThreadsPerThreadgroup / tgW)
            let gridW = (w / 2 + tgW - 1) / tgW
            let gridH = (h / 2 + tgH - 1) / tgH

            // 流水线：解码+GPU 线程（当前线程）→ 待编码队列 → 编码线程
            let lock = NSLock()
            var pendingFrames: [Pending] = []
            var readerFinished = false
            let frameAvailable = DispatchSemaphore(value: 0)
            let inflight = DispatchSemaphore(value: 8)
            let encDone = DispatchSemaphore(value: 0)
            let counter = Counter()

            let t0 = Date()
            var srcFmt = "?"

            let encodeQueue = DispatchQueue(label: "gpu_grade.encode")
            encodeQueue.async {
                while true {
                    frameAvailable.wait()
                    lock.lock()
                    if pendingFrames.isEmpty && readerFinished {
                        lock.unlock()
                        break
                    }
                    let item = pendingFrames.removeFirst()
                    lock.unlock()
                    item.gpuDone.wait()
                    while !writerIn.isReadyForMoreMediaData { usleep(200) }
                    if !adaptor.append(item.pb, withPresentationTime: item.pts) {
                        counter.setError(writer.error ?? NSError(domain: "gpu_grade", code: 11, userInfo: [NSLocalizedDescriptionKey: "append fail"]))
                        break
                    }
                    inflight.signal()
                    counter.inc()
                }
                encDone.signal()
            }

            var submitted = 0
            while let sb = readerOut.copyNextSampleBuffer() {
                if counter.error != nil { break }
                guard let inPB = CMSampleBufferGetImageBuffer(sb) else { continue }
                if srcFmt == "?" { srcFmt = fourCC(CVPixelBufferGetPixelFormatType(inPB)) }
                let pts = CMSampleBufferGetPresentationTimeStamp(sb)
                inflight.wait()

                var outPB: CVPixelBuffer?
                CVPixelBufferPoolCreatePixelBuffer(kCFAllocatorDefault, pixelPool, &outPB)
                guard let opb = outPB else { throw NSError(domain: "gpu_grade", code: 8) }

                guard let yIn = makeTex(inPB, texCache, plane: 0, format: .r16Unorm, w: w, h: h),
                      let uvIn = makeTex(inPB, texCache, plane: 1, format: .rg16Unorm, w: w / 2, h: h / 2),
                      let yOut = makeTex(opb, texCache, plane: 0, format: .r16Unorm, w: w, h: h),
                      let uvOut = makeTex(opb, texCache, plane: 1, format: .rg16Unorm, w: w / 2, h: h / 2) else {
                    throw NSError(domain: "gpu_grade", code: 9, userInfo: [NSLocalizedDescriptionKey: "texture wrap fail"])
                }

                guard let cmd = queue.makeCommandBuffer(), let enc = cmd.makeComputeCommandEncoder() else {
                    throw NSError(domain: "gpu_grade", code: 10)
                }
                enc.setComputePipelineState(pipeline)
                enc.setTexture(yIn, index: 0)
                enc.setTexture(uvIn, index: 1)
                enc.setTexture(yOut, index: 2)
                enc.setTexture(uvOut, index: 3)
                enc.setTexture(lutTex, index: 4)
                enc.setSamplerState(sampler, index: 0)
                enc.setBytes(&params, length: MemoryLayout<Params>.stride, index: 0)
                enc.dispatchThreadgroups(MTLSize(width: gridW, height: gridH, depth: 1), threadsPerThreadgroup: MTLSize(width: tgW, height: tgH, depth: 1))
                enc.endEncoding()
                let done = DispatchSemaphore(value: 0)
                cmd.addCompletedHandler { _ in done.signal() }
                cmd.commit()

                lock.lock()
                pendingFrames.append(Pending(pb: opb, pts: pts, gpuDone: done, inPB: inPB))
                lock.unlock()
                frameAvailable.signal()
                submitted += 1
            }
            let decodeErr = reader.error
            reader.cancelReading()

            lock.lock()
            readerFinished = true
            lock.unlock()
            frameAvailable.signal()
            encDone.wait()

            if let e = counter.error ?? decodeErr {
                throw e
            }
            if counter.value == 0 {
                throw NSError(domain: "gpu_grade", code: 14, userInfo: [NSLocalizedDescriptionKey: "没有编码出任何帧"])
            }
            writerIn.markAsFinished()
            await writer.finishWriting()
            if writer.status != .completed {
                throw writer.error ?? NSError(domain: "gpu_grade", code: 12, userInfo: [NSLocalizedDescriptionKey: "writer status \(writer.status.rawValue)"])
            }
            let elapsed = Date().timeIntervalSince(t0)
            let frames = counter.value
            print(String(format: "frames=%d elapsed=%.2fs fps=%.1f srcFmt=%@ out=%dx%d lut=%d", frames, elapsed, Double(frames) / elapsed, srcFmt, w, h, lutSize))
        } catch {
            print("ERROR: \(error)")
            try? FileManager.default.removeItem(at: dstURL)
            exit(2)
        }
    }
}
