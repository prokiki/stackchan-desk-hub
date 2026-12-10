import Foundation
import AVFoundation
import Vision
import CoreImage
import ImageIO
import UniformTypeIdentifiers
import Network
import Accelerate

// Lightweight macOS GUI-session Vision + Audio Beat agent for ASUS ROG Eye (GC21).
// Serves HTTP on port 8771:
//   Camera:
//     GET  /status       -> JSON camera status & latest face coordinates
//     POST /start        -> start 10Hz face detection stream on GC21 Video
//     POST /stop         -> stop camera capture (releases camera & LED)
//     GET  /snapshot     -> 1080p JPEG bytes (uses live buffer if running, else on-demand)
//     GET  /events       -> SSE stream of face coordinates at ~10Hz
//   Audio (GC21-Audio 48kHz beamforming mic):
//     GET  /audio/status -> JSON audio engine status & latest 3-band FFT / beat state
//     POST /audio/start  -> start ~20Hz 3-band FFT + beat onset stream on GC21-Audio
//     POST /audio/stop   -> stop audio capture
//     GET  /audio/events -> SSE stream of {rms, bass, mid, high, beat, ts}

func encodePixelBufferAsJPEGData(_ pixelBuffer: CVPixelBuffer, context: CIContext, quality: CGFloat = 0.86) -> Data? {
    let ciImage = CIImage(cvPixelBuffer: pixelBuffer)
    let extent = ciImage.extent
    guard let cgImage = context.createCGImage(ciImage, from: extent) else { return nil }
    let data = NSMutableData()
    guard let dest = CGImageDestinationCreateWithData(data as CFMutableData, UTType.jpeg.identifier as CFString, 1, nil) else {
        return nil
    }
    let options: [CFString: Any] = [kCGImageDestinationLossyCompressionQuality: quality]
    CGImageDestinationAddImage(dest, cgImage, options as CFDictionary)
    guard CGImageDestinationFinalize(dest) else { return nil }
    return data as Data
}

func findROGCamera(preferred: String = "GC21") -> AVCaptureDevice? {
    let session = AVCaptureDevice.DiscoverySession(
        deviceTypes: [.external, .builtInWideAngleCamera],
        mediaType: .video,
        position: .unspecified
    )
    let devices = session.devices
    if let match = devices.first(where: { $0.localizedName.localizedCaseInsensitiveContains(preferred) || $0.modelID.contains("2821") }) {
        return match
    }
    return devices.first
}

func findROGMic(preferred: String = "GC21") -> AVCaptureDevice? {
    let session = AVCaptureDevice.DiscoverySession(
        deviceTypes: [.external, .microphone],
        mediaType: .audio,
        position: .unspecified
    )
    let devices = session.devices
    if let match = devices.first(where: {
        $0.localizedName.localizedCaseInsensitiveContains(preferred) ||
        $0.modelID.localizedCaseInsensitiveContains("0B05") ||
        $0.modelID.localizedCaseInsensitiveContains("9D09")
    }) {
        return match
    }
    return devices.first
}

func authStatusString(for mediaType: AVMediaType) -> String {
    switch AVCaptureDevice.authorizationStatus(for: mediaType) {
    case .authorized: return "authorized"
    case .notDetermined: return "not_determined"
    case .denied: return "denied"
    case .restricted: return "restricted"
    @unknown default: return "unknown"
    }
}

final class CameraEngine: NSObject, AVCaptureVideoDataOutputSampleBufferDelegate {
    private let session = AVCaptureSession()
    private let sessionQueue = DispatchQueue(label: "rog.agent.session")
    private let videoQueue = DispatchQueue(label: "rog.agent.video", qos: .userInitiated)
    private let ciContext = CIContext(options: [.useSoftwareRenderer: false])
    private let lock = NSLock()

    private var isRunning = false
    private var configured = false
    private var cameraName = "GC21"
    private var width = 1920
    private var height = 1080
    private var targetInterval: Double = 0.1
    private var lastDetectTime: CFAbsoluteTime = 0

    private var latestBuffer: CVPixelBuffer?
    private var latestFrame: [String: Any] = ["faces": 0, "ts": 0.0]
    private var sseClients: [ObjectIdentifier: NWConnection] = [:]

    func statusDict() -> [String: Any] {
        lock.lock()
        let running = isRunning
        let frame = latestFrame
        let cam = cameraName
        let w = width
        let h = height
        let clients = sseClients.count
        lock.unlock()

        return [
            "ok": true,
            "auth": authStatusString(for: .video),
            "audio_auth": authStatusString(for: .audio),
            "running": running,
            "camera": cam,
            "width": w,
            "height": h,
            "sse_clients": clients,
            "latest": frame,
        ]
    }

    func addSSEClient(_ conn: NWConnection) {
        lock.lock()
        sseClients[ObjectIdentifier(conn)] = conn
        lock.unlock()
    }

    func removeSSEClient(_ conn: NWConnection) {
        lock.lock()
        sseClients.removeValue(forKey: ObjectIdentifier(conn))
        lock.unlock()
    }

    private func broadcastSSE(_ payload: [String: Any]) {
        guard let data = try? JSONSerialization.data(withJSONObject: payload, options: []),
              let jsonStr = String(data: data, encoding: .utf8) else { return }
        let chunk = Data("data: \(jsonStr)\n\n".utf8)
        lock.lock()
        let conns = Array(sseClients.values)
        lock.unlock()
        for conn in conns {
            conn.send(content: chunk, completion: .contentProcessed { [weak self] err in
                if err != nil {
                    self?.removeSSEClient(conn)
                    conn.cancel()
                }
            })
        }
    }

    private func ensureConfigured() -> String? {
        if configured { return nil }
        guard let device = findROGCamera() else {
            return "No ROG Eye (GC21) camera found"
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
                session.commitConfiguration()
                return "Cannot add camera input"
            }
        } catch {
            session.commitConfiguration()
            return "Camera input error: \(error.localizedDescription)"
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
            session.commitConfiguration()
            return "Cannot add video output"
        }
        session.commitConfiguration()
        let dims = CMVideoFormatDescriptionGetDimensions(device.activeFormat.formatDescription)
        lock.lock()
        cameraName = device.localizedName
        width = Int(dims.width)
        height = Int(dims.height)
        configured = true
        lock.unlock()
        return nil
    }

    func startStream(fps: Double = 10.0) -> (Bool, String?) {
        let auth = AVCaptureDevice.authorizationStatus(for: .video)
        if auth != .authorized {
            return (false, "Camera permission is '\(authStatusString(for: .video))'. Please allow camera access on Mac mini M5.")
        }
        var errMsg: String? = nil
        sessionQueue.sync {
            if let err = ensureConfigured() {
                errMsg = err
                return
            }
            lock.lock()
            targetInterval = 1.0 / max(2.0, min(20.0, fps))
            lock.unlock()
            if !session.isRunning {
                session.startRunning()
            }
            lock.lock()
            isRunning = true
            lock.unlock()
        }
        return (errMsg == nil, errMsg)
    }

    func stopStream() {
        sessionQueue.sync {
            if session.isRunning {
                session.stopRunning()
            }
            session.beginConfiguration()
            for inp in session.inputs { session.removeInput(inp) }
            for out in session.outputs { session.removeOutput(out) }
            session.commitConfiguration()
            lock.lock()
            configured = false
            isRunning = false
            latestBuffer = nil
            latestFrame = ["faces": 0, "ts": Date().timeIntervalSince1970]
            lock.unlock()
        }
    }

    func takeSnapshotJPEG() -> (Data?, String?) {
        let auth = AVCaptureDevice.authorizationStatus(for: .video)
        if auth != .authorized {
            return (nil, "Camera permission is '\(authStatusString(for: .video))'. Please allow camera access on Mac mini M5.")
        }

        lock.lock()
        let running = isRunning
        let existing = latestBuffer
        lock.unlock()

        if running, let buf = existing {
            if let data = encodePixelBufferAsJPEGData(buf, context: ciContext) {
                return (data, nil)
            }
            return (nil, "Failed to encode live frame")
        }

        let (ok, err) = startStream(fps: 10.0)
        if !ok { return (nil, err) }

        let deadline = Date().addingTimeInterval(3.5)
        var captured: CVPixelBuffer? = nil
        Thread.sleep(forTimeInterval: 0.35)
        while Date() < deadline {
            lock.lock()
            captured = latestBuffer
            lock.unlock()
            if captured != nil { break }
            Thread.sleep(forTimeInterval: 0.05)
        }
        stopStream()

        guard let buf = captured else {
            return (nil, "Timed out waiting for camera frame")
        }
        if let data = encodePixelBufferAsJPEGData(buf, context: ciContext) {
            return (data, nil)
        }
        return (nil, "Failed to encode JPEG")
    }

    func captureOutput(_ output: AVCaptureOutput, didOutput sampleBuffer: CMSampleBuffer, from connection: AVCaptureConnection) {
        guard let pixelBuffer = CMSampleBufferGetImageBuffer(sampleBuffer) else { return }

        lock.lock()
        latestBuffer = pixelBuffer
        let interval = targetInterval
        lock.unlock()

        let now = CFAbsoluteTimeGetCurrent()
        if now - lastDetectTime < interval { return }
        lastDetectTime = now

        let request = VNDetectFaceRectanglesRequest()
        let handler = VNImageRequestHandler(cvPixelBuffer: pixelBuffer, orientation: .up, options: [:])
        do {
            try handler.perform([request])
            let results = request.results ?? []
            var payload: [String: Any] = [
                "type": "frame",
                "ts": Date().timeIntervalSince1970,
                "faces": results.count,
            ]
            if let best = results.max(by: { ($0.boundingBox.width * $0.boundingBox.height) < ($1.boundingBox.width * $1.boundingBox.height) }) {
                let box = best.boundingBox
                payload["cx"] = round(Double(box.origin.x + box.size.width * 0.5) * 10000) / 10000
                payload["cy"] = round(Double(box.origin.y + box.size.height * 0.5) * 10000) / 10000
                payload["w"] = round(Double(box.size.width) * 10000) / 10000
                payload["h"] = round(Double(box.size.height) * 10000) / 10000
            }
            lock.lock()
            latestFrame = payload
            lock.unlock()
            broadcastSSE(payload)
        } catch {
            // Ignore transient vision errors
        }
    }
}

final class AudioBeatEngine: NSObject, AVCaptureAudioDataOutputSampleBufferDelegate {
    private let session = AVCaptureSession()
    private let sessionQueue = DispatchQueue(label: "rog.audio.session")
    private let audioQueue = DispatchQueue(label: "rog.audio.capture", qos: .userInitiated)
    private let lock = NSLock()

    private var isRunning = false
    private var configured = false
    private var micName = "GC21-Audio"
    private var sampleRate: Double = 48000.0
    private var latestBeat: [String: Any] = ["rms": 0.0, "bass": 0.0, "mid": 0.0, "high": 0.0, "beat": false, "ts": 0.0]
    private var sseClients: [ObjectIdentifier: NWConnection] = [:]

    // Ring buffer & FFT (512 samples)
    private let fftSize = 512
    private let log2n = vDSP_Length(9) // 2^9 = 512
    private var fftSetup: FFTSetup?
    private var window: [Float] = []
    private var sampleRing: [Float] = []
    private var lastEmitTime: CFAbsoluteTime = 0
    private var emitInterval: Double = 0.05 // 20 Hz

    // Adaptive beat onset state
    private var avgBass: Float = 0.002
    private var lastBeatTime: CFAbsoluteTime = 0

    override init() {
        super.init()
        self.fftSetup = vDSP_create_fftsetup(log2n, FFTRadix(kFFTRadix2))
        self.window = [Float](repeating: 0, count: fftSize)
        vDSP_hann_window(&self.window, vDSP_Length(fftSize), Int32(vDSP_HANN_NORM))
    }

    deinit {
        if let setup = fftSetup {
            vDSP_destroy_fftsetup(setup)
        }
    }

    func statusDict() -> [String: Any] {
        lock.lock()
        let running = isRunning
        let mic = micName
        let sr = sampleRate
        let latest = latestBeat
        let clients = sseClients.count
        lock.unlock()
        return [
            "ok": true,
            "auth": authStatusString(for: .audio),
            "running": running,
            "mic": mic,
            "sample_rate": sr,
            "sse_clients": clients,
            "latest": latest,
        ]
    }

    func addSSEClient(_ conn: NWConnection) {
        lock.lock()
        sseClients[ObjectIdentifier(conn)] = conn
        lock.unlock()
    }

    func removeSSEClient(_ conn: NWConnection) {
        lock.lock()
        sseClients.removeValue(forKey: ObjectIdentifier(conn))
        lock.unlock()
    }

    private func broadcastSSE(_ payload: [String: Any]) {
        guard let data = try? JSONSerialization.data(withJSONObject: payload, options: []),
              let jsonStr = String(data: data, encoding: .utf8) else { return }
        let chunk = Data("data: \(jsonStr)\n\n".utf8)
        lock.lock()
        let conns = Array(sseClients.values)
        lock.unlock()
        for conn in conns {
            conn.send(content: chunk, completion: .contentProcessed { [weak self] err in
                if err != nil {
                    self?.removeSSEClient(conn)
                    conn.cancel()
                }
            })
        }
    }

    private func ensureConfigured() -> String? {
        if configured { return nil }
        guard let device = findROGMic() else {
            return "No ROG Eye (GC21-Audio) microphone found"
        }
        session.beginConfiguration()
        do {
            let input = try AVCaptureDeviceInput(device: device)
            if session.canAddInput(input) {
                session.addInput(input)
            } else {
                session.commitConfiguration()
                return "Cannot add microphone input"
            }
        } catch {
            session.commitConfiguration()
            return "Microphone input error: \(error.localizedDescription)"
        }
        let output = AVCaptureAudioDataOutput()
        output.audioSettings = [
            AVFormatIDKey: kAudioFormatLinearPCM,
            AVLinearPCMBitDepthKey: 32,
            AVLinearPCMIsFloatKey: true,
            AVLinearPCMIsBigEndianKey: false,
            AVLinearPCMIsNonInterleaved: false,
            AVNumberOfChannelsKey: 1,
            AVSampleRateKey: 48000.0,
        ]
        output.setSampleBufferDelegate(self, queue: audioQueue)
        if session.canAddOutput(output) {
            session.addOutput(output)
        } else {
            session.commitConfiguration()
            return "Cannot add audio output"
        }
        session.commitConfiguration()
        lock.lock()
        micName = device.localizedName
        sampleRate = 48000.0
        configured = true
        lock.unlock()
        return nil
    }

    func startStream() -> (Bool, String?) {
        let auth = AVCaptureDevice.authorizationStatus(for: .audio)
        if auth != .authorized {
            return (false, "Microphone permission is '\(authStatusString(for: .audio))'. Please allow microphone access on Mac mini M5.")
        }
        var errMsg: String? = nil
        sessionQueue.sync {
            if let err = ensureConfigured() {
                errMsg = err
                return
            }
            if !session.isRunning {
                session.startRunning()
            }
            lock.lock()
            isRunning = true
            sampleRing.removeAll(keepingCapacity: true)
            avgBass = 0.002
            lock.unlock()
        }
        return (errMsg == nil, errMsg)
    }

    func stopStream() {
        sessionQueue.sync {
            if session.isRunning {
                session.stopRunning()
            }
            session.beginConfiguration()
            for inp in session.inputs { session.removeInput(inp) }
            for out in session.outputs { session.removeOutput(out) }
            session.commitConfiguration()
            lock.lock()
            configured = false
            isRunning = false
            sampleRing.removeAll(keepingCapacity: true)
            latestBeat = ["rms": 0.0, "bass": 0.0, "mid": 0.0, "high": 0.0, "beat": false, "ts": Date().timeIntervalSince1970]
            lock.unlock()
        }
    }

    func captureOutput(_ output: AVCaptureOutput, didOutput sampleBuffer: CMSampleBuffer, from connection: AVCaptureConnection) {
        guard let blockBuffer = CMSampleBufferGetDataBuffer(sampleBuffer) else { return }
        var length = 0
        var dataPointer: UnsafeMutablePointer<Int8>?
        let status = CMBlockBufferGetDataPointer(blockBuffer, atOffset: 0, lengthAtOffsetOut: nil, totalLengthOut: &length, dataPointerOut: &dataPointer)
        guard status == kCMBlockBufferNoErr, let ptr = dataPointer, length >= 4 else { return }

        let count = length / MemoryLayout<Float>.size
        let floatPtr = UnsafeRawPointer(ptr).bindMemory(to: Float.self, capacity: count)
        let chunk = Array(UnsafeBufferPointer(start: floatPtr, count: count))

        sampleRing.append(contentsOf: chunk)
        if sampleRing.count > fftSize * 4 {
            sampleRing.removeFirst(sampleRing.count - fftSize)
        }
        guard sampleRing.count >= fftSize else { return }

        let now = CFAbsoluteTimeGetCurrent()
        if now - lastEmitTime < emitInterval { return }
        lastEmitTime = now

        let frame = Array(sampleRing.suffix(fftSize))
        analyzeAndEmit(frame: frame, now: now)
    }

    private func analyzeAndEmit(frame: [Float], now: CFAbsoluteTime) {
        // Compute RMS
        var rms: Float = 0
        vDSP_rmsqv(frame, 1, &rms, vDSP_Length(fftSize))

        // Apply Hann window + real FFT
        var windowed = [Float](repeating: 0, count: fftSize)
        vDSP_vmul(frame, 1, window, 1, &windowed, 1, vDSP_Length(fftSize))

        let halfN = fftSize / 2
        var realp = [Float](repeating: 0, count: halfN)
        var imagp = [Float](repeating: 0, count: halfN)
        var magnitudes = [Float](repeating: 0, count: halfN)

        realp.withUnsafeMutableBufferPointer { realBuf in
            imagp.withUnsafeMutableBufferPointer { imagBuf in
                var splitComplex = DSPSplitComplex(realp: realBuf.baseAddress!, imagp: imagBuf.baseAddress!)
                windowed.withUnsafeBytes { rawBuf in
                    let complexPtr = rawBuf.bindMemory(to: DSPComplex.self).baseAddress!
                    vDSP_ctoz(complexPtr, 2, &splitComplex, 1, vDSP_Length(halfN))
                }
                if let setup = fftSetup {
                    vDSP_fft_zrip(setup, &splitComplex, 1, log2n, FFTDirection(FFT_FORWARD))
                    vDSP_zvmags(&splitComplex, 1, &magnitudes, 1, vDSP_Length(halfN))
                }
            }
        }

        // Convert power to amplitude scale
        var scale = Float(1.0 / Float(fftSize))
        vDSP_vsmul(magnitudes, 1, &scale, &magnitudes, 1, vDSP_Length(halfN))
        var sqrtCount = Int32(halfN)
        vvsqrtf(&magnitudes, magnitudes, &sqrtCount)

        // Bin frequency step = 48000 / 512 = 93.75 Hz per bin
        // Bass: bins 1..3 (~94..281 Hz)
        // Mid:  bins 4..21 (~375..1970 Hz)
        // High: bins 22..85 (~2060..7970 Hz)
        func bandAvg(_ lo: Int, _ hi: Int) -> Float {
            let a = max(1, min(halfN - 1, lo))
            let b = max(a, min(halfN - 1, hi))
            var sum: Float = 0
            for idx in a...b { sum += magnitudes[idx] }
            return sum / Float(b - a + 1)
        }

        let bass = bandAvg(1, 3)
        let mid = bandAvg(4, 21)
        let high = bandAvg(22, 85)

        // Adaptive beat onset detection on bass + RMS
        let bassEnergy = bass * 0.75 + rms * 0.25
        let isBeat = (bassEnergy > max(0.012, avgBass * 1.48)) && ((now - lastBeatTime) >= 0.18)
        if isBeat {
            lastBeatTime = now
        }
        avgBass = avgBass * 0.88 + bassEnergy * 0.12

        let payload: [String: Any] = [
            "type": "audio",
            "ts": Date().timeIntervalSince1970,
            "rms": round(Double(rms) * 10000) / 10000,
            "bass": round(Double(bass) * 10000) / 10000,
            "mid": round(Double(mid) * 10000) / 10000,
            "high": round(Double(high) * 10000) / 10000,
            "beat": isBeat,
        ]
        lock.lock()
        latestBeat = payload
        lock.unlock()
        broadcastSSE(payload)
    }
}

final class MiniHTTPServer {
    let port: UInt16
    let camera: CameraEngine
    let audio: AudioBeatEngine
    private var listener: NWListener?
    private let queue = DispatchQueue(label: "rog.agent.http")

    init(port: UInt16, camera: CameraEngine, audio: AudioBeatEngine) {
        self.port = port
        self.camera = camera
        self.audio = audio
    }

    func start() throws {
        let params = NWParameters.tcp
        params.allowLocalEndpointReuse = true
        let nwPort = NWEndpoint.Port(rawValue: port)!
        let listener = try NWListener(using: params, on: nwPort)
        listener.newConnectionHandler = { [weak self] conn in
            self?.handleConnection(conn)
        }
        listener.start(queue: queue)
        self.listener = listener
    }

    private func sendResponse(_ conn: NWConnection, status: String, contentType: String, body: Data) {
        let header = "HTTP/1.1 \(status)\r\nContent-Type: \(contentType)\r\nContent-Length: \(body.count)\r\nConnection: close\r\n\r\n"
        var full = Data(header.utf8)
        full.append(body)
        conn.send(content: full, completion: .contentProcessed { _ in
            conn.cancel()
        })
    }

    private func sendJSON(_ conn: NWConnection, status: String = "200 OK", obj: [String: Any]) {
        let data = (try? JSONSerialization.data(withJSONObject: obj, options: [])) ?? Data("{}".utf8)
        sendResponse(conn, status: status, contentType: "application/json", body: data)
    }

    private func handleConnection(_ conn: NWConnection) {
        conn.start(queue: queue)
        conn.receive(minimumIncompleteLength: 1, maximumLength: 16384) { [weak self] data, _, _, err in
            guard let self = self, err == nil, let data = data,
                  let reqStr = String(data: data, encoding: .utf8) else {
                conn.cancel()
                return
            }
            let firstLine = reqStr.components(separatedBy: "\r\n").first ?? ""
            let parts = firstLine.components(separatedBy: " ")
            guard parts.count >= 2 else {
                conn.cancel()
                return
            }
            let method = parts[0]
            let rawPath = parts[1]
            let path = rawPath.components(separatedBy: "?").first ?? rawPath

            switch (method, path) {
            case ("GET", "/status"), ("GET", "/health"):
                self.sendJSON(conn, obj: self.camera.statusDict())

            case ("POST", "/start"), ("GET", "/start"):
                let (ok, errMsg) = self.camera.startStream(fps: 10.0)
                var res = self.camera.statusDict()
                res["ok"] = ok
                if let errMsg = errMsg { res["error"] = errMsg }
                self.sendJSON(conn, status: ok ? "200 OK" : "403 Forbidden", obj: res)

            case ("POST", "/stop"), ("GET", "/stop"):
                self.camera.stopStream()
                self.sendJSON(conn, obj: self.camera.statusDict())

            case ("GET", "/snapshot"), ("POST", "/snapshot"):
                DispatchQueue.global(qos: .userInitiated).async {
                    let (jpeg, errMsg) = self.camera.takeSnapshotJPEG()
                    if let jpeg = jpeg {
                        self.sendResponse(conn, status: "200 OK", contentType: "image/jpeg", body: jpeg)
                    } else {
                        self.sendJSON(conn, status: "500 Internal Server Error", obj: [
                            "ok": false,
                            "error": errMsg ?? "Snapshot failed",
                        ])
                    }
                }

            case ("GET", "/events"):
                let header = "HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\nCache-Control: no-cache\r\nConnection: keep-alive\r\n\r\n"
                conn.send(content: Data(header.utf8), completion: .contentProcessed { err in
                    if err != nil {
                        conn.cancel()
                        return
                    }
                    self.camera.addSSEClient(conn)
                    conn.stateUpdateHandler = { state in
                        switch state {
                        case .failed, .cancelled:
                            self.camera.removeSSEClient(conn)
                        default:
                            break
                        }
                    }
                })

            case ("GET", "/audio/status"):
                self.sendJSON(conn, obj: self.audio.statusDict())

            case ("POST", "/audio/start"), ("GET", "/audio/start"):
                let (ok, errMsg) = self.audio.startStream()
                var res = self.audio.statusDict()
                res["ok"] = ok
                if let errMsg = errMsg { res["error"] = errMsg }
                self.sendJSON(conn, status: ok ? "200 OK" : "403 Forbidden", obj: res)

            case ("POST", "/audio/stop"), ("GET", "/audio/stop"):
                self.audio.stopStream()
                self.sendJSON(conn, obj: self.audio.statusDict())

            case ("GET", "/audio/events"):
                let header = "HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\nCache-Control: no-cache\r\nConnection: keep-alive\r\n\r\n"
                conn.send(content: Data(header.utf8), completion: .contentProcessed { err in
                    if err != nil {
                        conn.cancel()
                        return
                    }
                    self.audio.addSSEClient(conn)
                    conn.stateUpdateHandler = { state in
                        switch state {
                        case .failed, .cancelled:
                            self.audio.removeSSEClient(conn)
                        default:
                            break
                        }
                    }
                })

            default:
                self.sendJSON(conn, status: "404 Not Found", obj: ["ok": false, "error": "Not found"])
            }
        }
    }
}

// Entry point
let cameraEngine = CameraEngine()
let audioEngine = AudioBeatEngine()

if AVCaptureDevice.authorizationStatus(for: .video) == .notDetermined {
    AVCaptureDevice.requestAccess(for: .video) { granted in
        NSLog("RogVisionAgent camera permission: %@", granted ? "YES" : "NO")
    }
}
if AVCaptureDevice.authorizationStatus(for: .audio) == .notDetermined {
    AVCaptureDevice.requestAccess(for: .audio) { granted in
        NSLog("RogVisionAgent microphone permission: %@", granted ? "YES" : "NO")
    }
}

let server = MiniHTTPServer(port: 8771, camera: cameraEngine, audio: audioEngine)
do {
    try server.start()
    NSLog("RogVisionAgent (Video + Audio Beat) listening on :8771")
} catch {
    NSLog("RogVisionAgent failed to start: %@", error.localizedDescription)
    exit(1)
}

RunLoop.main.run()
