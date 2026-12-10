import Foundation
import AVFoundation
import Vision
import CoreImage
import ImageIO
import UniformTypeIdentifiers

func emitJSON(_ dict: [String: Any]) {
    if let data = try? JSONSerialization.data(withJSONObject: dict, options: []),
       let line = String(data: data, encoding: .utf8) {
        print(line)
        fflush(stdout)
    }
}

func encodePixelBufferAsJPEGData(_ pixelBuffer: CVPixelBuffer, context: CIContext, quality: CGFloat = 0.85) -> (Data?, Int, Int, String?) {
    let ciImage = CIImage(cvPixelBuffer: pixelBuffer)
    let extent = ciImage.extent
    let width = Int(extent.width)
    let height = Int(extent.height)
    guard let cgImage = context.createCGImage(ciImage, from: extent) else {
        return (nil, width, height, "Failed to create CGImage")
    }
    let data = NSMutableData()
    guard let dest = CGImageDestinationCreateWithData(data as CFMutableData, UTType.jpeg.identifier as CFString, 1, nil) else {
        return (nil, width, height, "Failed to create JPEG data destination")
    }
    let options: [CFString: Any] = [kCGImageDestinationLossyCompressionQuality: quality]
    CGImageDestinationAddImage(dest, cgImage, options as CFDictionary)
    guard CGImageDestinationFinalize(dest) else {
        return (nil, width, height, "Failed to finalize JPEG data")
    }
    return (data as Data, width, height, nil)
}

func savePixelBufferAsJPEG(_ pixelBuffer: CVPixelBuffer, to path: String, context: CIContext, quality: CGFloat = 0.88) -> (Bool, Int, Int, String?) {
    let (jpegData, width, height, err) = encodePixelBufferAsJPEGData(pixelBuffer, context: context, quality: quality)
    guard let data = jpegData else {
        return (false, width, height, err ?? "Encode failed")
    }
    let tmpPath = path + ".tmp"
    do {
        try data.write(to: URL(fileURLWithPath: tmpPath))
        let fm = FileManager.default
        if fm.fileExists(atPath: path) {
            try fm.removeItem(atPath: path)
        }
        try fm.moveItem(atPath: tmpPath, toPath: path)
        return (true, width, height, nil)
    } catch {
        return (false, width, height, error.localizedDescription)
    }
}

func findCamera(preferredName: String) -> AVCaptureDevice? {
    let session = AVCaptureDevice.DiscoverySession(
        deviceTypes: [.external, .builtInWideAngleCamera],
        mediaType: .video,
        position: .unspecified
    )
    let devices = session.devices
    if !preferredName.isEmpty {
        if let exact = devices.first(where: { $0.localizedName.localizedCaseInsensitiveContains(preferredName) }) {
            return exact
        }
    }
    if let rog = devices.first(where: { $0.localizedName.localizedCaseInsensitiveContains("GC21") || $0.modelID.contains("2821") }) {
        return rog
    }
    return devices.first
}

final class VisionCaptureController: NSObject, AVCaptureVideoDataOutputSampleBufferDelegate {
    let mode: String // "snapshot" or "stream"
    let snapshotPath: String
    let targetInterval: Double
    let cameraName: String

    private let session = AVCaptureSession()
    private let videoQueue = DispatchQueue(label: "rog.vision.video", qos: .userInitiated)
    private let ciContext = CIContext(options: [.useSoftwareRenderer: false])
    private let bufferLock = NSLock()

    private var latestBuffer: CVPixelBuffer?
    private var frameCount = 0
    private var lastDetectTime: CFAbsoluteTime = 0
    private var done = false
    private let semaphore = DispatchSemaphore(value: 0)

    init(mode: String, snapshotPath: String, fps: Double, cameraName: String) {
        self.mode = mode
        self.snapshotPath = snapshotPath
        self.targetInterval = 1.0 / max(1.0, min(30.0, fps))
        self.cameraName = cameraName
        super.init()
    }

    func start() -> Int32 {
        guard let device = findCamera(preferredName: cameraName) else {
            emitJSON(["type": "error", "ok": false, "error": "No camera found matching '\(cameraName)'"])
            return 1
        }

        session.beginConfiguration()
        if session.canSetSessionPreset(.hd1920x1080) {
            session.sessionPreset = .hd1920x1080
        } else if session.canSetSessionPreset(.hd1280x720) {
            session.sessionPreset = .hd1280x720
        }

        do {
            let input = try AVCaptureDeviceInput(device: device)
            if session.canAddInput(input) {
                session.addInput(input)
            } else {
                emitJSON(["type": "error", "ok": false, "error": "Cannot add camera input"])
                return 2
            }
        } catch {
            emitJSON(["type": "error", "ok": false, "error": "Camera input error: \(error.localizedDescription)"])
            return 2
        }

        let output = AVCaptureVideoDataOutput()
        output.alwaysDiscardsLateVideoFrames = true
        output.videoSettings = [
            kCVPixelBufferPixelFormatTypeKey as String: kCVPixelFormatType_32BGRA
        ]
        output.setSampleBufferDelegate(self, queue: videoQueue)
        if session.canAddOutput(output) {
            session.addOutput(output)
        } else {
            emitJSON(["type": "error", "ok": false, "error": "Cannot add video output"])
            return 3
        }
        session.commitConfiguration()
        session.startRunning()

        if mode == "snapshot" || mode == "snapshot-b64" {
            let waitRes = semaphore.wait(timeout: .now() + 5.0)
            session.stopRunning()
            if waitRes == .timedOut {
                emitJSON(["type": "snapshot", "ok": false, "error": "Timed out waiting for camera frame"])
                return 4
            }
            return 0
        }

        // Stream mode
        let dims = CMVideoFormatDescriptionGetDimensions(device.activeFormat.formatDescription)
        emitJSON([
            "type": "ready",
            "ok": true,
            "camera": device.localizedName,
            "width": Int(dims.width),
            "height": Int(dims.height),
        ])

        // Listen for stdin commands ("SNAPSHOT /path.jpg", "QUIT")
        DispatchQueue.global(qos: .utility).async { [weak self] in
            while let line = readLine(strippingNewline: true) {
                let trimmed = line.trimmingCharacters(in: .whitespacesAndNewlines)
                if trimmed == "QUIT" {
                    self?.stop()
                    break
                } else if trimmed == "SNAPSHOT_B64" {
                    self?.handleLiveSnapshotB64()
                } else if trimmed.hasPrefix("SNAPSHOT ") {
                    let path = String(trimmed.dropFirst("SNAPSHOT ".count)).trimmingCharacters(in: .whitespaces)
                    self?.handleLiveSnapshot(path: path)
                }
            }
            self?.stop()
        }

        // Keep running until stopped
        semaphore.wait()
        session.stopRunning()
        return 0
    }

    func stop() {
        if !done {
            done = true
            semaphore.signal()
        }
    }

    private func handleLiveSnapshotB64() {
        bufferLock.lock()
        let buf = latestBuffer
        bufferLock.unlock()

        guard let pixelBuffer = buf else {
            emitJSON(["type": "snapshot", "ok": false, "error": "No camera frame captured yet"])
            return
        }
        let (data, w, h, err) = encodePixelBufferAsJPEGData(pixelBuffer, context: ciContext)
        var payload: [String: Any] = [
            "type": "snapshot",
            "ok": data != nil,
            "width": w,
            "height": h,
        ]
        if let data = data {
            payload["data_base64"] = data.base64EncodedString()
        }
        if let err = err {
            payload["error"] = err
        }
        emitJSON(payload)
    }

    private func handleLiveSnapshot(path: String) {
        bufferLock.lock()
        let buf = latestBuffer
        bufferLock.unlock()

        guard let pixelBuffer = buf else {
            emitJSON(["type": "snapshot", "ok": false, "path": path, "error": "No camera frame captured yet"])
            return
        }
        let (ok, w, h, err) = savePixelBufferAsJPEG(pixelBuffer, to: path, context: ciContext)
        var payload: [String: Any] = [
            "type": "snapshot",
            "ok": ok,
            "path": path,
            "width": w,
            "height": h,
        ]
        if let err = err {
            payload["error"] = err
        }
        emitJSON(payload)
    }

    func captureOutput(_ output: AVCaptureOutput, didOutput sampleBuffer: CMSampleBuffer, from connection: AVCaptureConnection) {
        guard !done, let pixelBuffer = CMSampleBufferGetImageBuffer(sampleBuffer) else { return }
        frameCount += 1

        if mode == "snapshot" || mode == "snapshot-b64" {
            // Skip first ~8 frames so auto-exposure & white balance settle
            if frameCount < 8 { return }
            done = true
            if mode == "snapshot-b64" {
                let (data, w, h, err) = encodePixelBufferAsJPEGData(pixelBuffer, context: ciContext)
                var payload: [String: Any] = [
                    "type": "snapshot",
                    "ok": data != nil,
                    "width": w,
                    "height": h,
                ]
                if let data = data {
                    payload["data_base64"] = data.base64EncodedString()
                }
                if let err = err {
                    payload["error"] = err
                }
                emitJSON(payload)
            } else {
                let (ok, w, h, err) = savePixelBufferAsJPEG(pixelBuffer, to: snapshotPath, context: ciContext)
                var payload: [String: Any] = [
                    "type": "snapshot",
                    "ok": ok,
                    "path": snapshotPath,
                    "width": w,
                    "height": h,
                ]
                if let err = err {
                    payload["error"] = err
                }
                emitJSON(payload)
            }
            semaphore.signal()
            return
        }

        // Keep latest buffer for instant zero-conflict snapshots
        bufferLock.lock()
        latestBuffer = pixelBuffer
        bufferLock.unlock()

        let now = CFAbsoluteTimeGetCurrent()
        if now - lastDetectTime < targetInterval { return }
        lastDetectTime = now

        let request = VNDetectFaceRectanglesRequest()
        let handler = VNImageRequestHandler(cvPixelBuffer: pixelBuffer, orientation: .up, options: [:])
        do {
            try handler.perform([request])
            let results = request.results ?? []
            if let best = results.max(by: { ($0.boundingBox.width * $0.boundingBox.height) < ($1.boundingBox.width * $1.boundingBox.height) }) {
                let box = best.boundingBox
                let cx = Double(box.origin.x + box.size.width * 0.5)
                let cy = Double(box.origin.y + box.size.height * 0.5)
                emitJSON([
                    "type": "frame",
                    "ts": Date().timeIntervalSince1970,
                    "faces": results.count,
                    "cx": round(cx * 10000) / 10000,
                    "cy": round(cy * 10000) / 10000,
                    "w": round(Double(box.size.width) * 10000) / 10000,
                    "h": round(Double(box.size.height) * 10000) / 10000,
                ])
            } else {
                emitJSON([
                    "type": "frame",
                    "ts": Date().timeIntervalSince1970,
                    "faces": 0,
                ])
            }
        } catch {
            emitJSON([
                "type": "warn",
                "error": error.localizedDescription,
            ])
        }
    }
}

// Parse CLI args
let args = CommandLine.arguments
var mode = "stream"
var snapshotPath = "./logs/rog_latest.jpg"
var fps = 10.0
var cameraName = "GC21"

var i = 1
while i < args.count {
    let a = args[i]
    if a == "--snapshot" && i + 1 < args.count {
        mode = "snapshot"
        snapshotPath = args[i + 1]
        i += 2
    } else if a == "--snapshot-b64" {
        mode = "snapshot-b64"
        i += 1
    } else if a == "--stream" {
        mode = "stream"
        i += 1
    } else if a == "--fps" && i + 1 < args.count {
        fps = Double(args[i + 1]) ?? 10.0
        i += 2
    } else if a == "--camera" && i + 1 < args.count {
        cameraName = args[i + 1]
        i += 2
    } else {
        i += 1
    }
}

signal(SIGINT) { _ in exit(0) }
signal(SIGTERM) { _ in exit(0) }

let controller = VisionCaptureController(mode: mode, snapshotPath: snapshotPath, fps: fps, cameraName: cameraName)
exit(controller.start())
