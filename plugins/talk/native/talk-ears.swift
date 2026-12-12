import Foundation
import ScreenCaptureKit
import AVFoundation
import CoreMedia
import CoreGraphics
import IOKit.pwr_mgt

// talk-ears: what the Mac hears (everything it plays, plus the microphone), streamed as
// raw 16 kHz mono signed 16-bit little-endian PCM on stdout. One ScreenCaptureKit stream
// with capturesAudio and captureMicrophone (macOS 15 or later); no virtual audio device.

let USAGE = """
talk-ears: the Mac's ears (system audio + microphone, no virtual devices)

USAGE:
  talk-ears --selftest                       exit 0 when both grants hold, else a reason on stderr
  talk-ears --stream [--mic UID] [--exclude-bundle ID]...
  talk-ears --help

--stream writes PCM (16 kHz, mono, s16le, system and microphone summed and clipped) to stdout,
about every 100 ms. On stderr: "LEVEL sys=<rms> mic=<rms>" about 5 times a second and
"ERROR <words>" on a failure. SIGINT, SIGTERM or a closed stdout stop it with exit 0.
--exclude-bundle leaves that application's sound out (repeatable).
"""

func err(_ s: String) {
    FileHandle.standardError.write(Data((s + "\n").utf8))
}

struct Args {
    var selftest = false
    var stream = false
    var help = false
    var mic: String? = nil
    var exclude: [String] = []
}

func parseArgs(_ argv: [String]) -> Args? {
    var a = Args()
    var i = 0
    while i < argv.count {
        switch argv[i] {
        case "--selftest": a.selftest = true
        case "--stream": a.stream = true
        case "--help", "-h": a.help = true
        case "--mic":
            i += 1; if i >= argv.count { return nil }; a.mic = argv[i]
        case "--exclude-bundle":
            i += 1; if i >= argv.count { return nil }; a.exclude.append(argv[i])
        default: return nil
        }
        i += 1
    }
    return a
}

guard let args = parseArgs(Array(CommandLine.arguments.dropFirst())) else {
    err(USAGE)
    exit(2)
}
if args.help { print(USAGE); exit(0) }
if !args.selftest && !args.stream {
    err("error: one of --selftest or --stream required\n\n" + USAGE)
    exit(2)
}
if !ProcessInfo.processInfo.isOperatingSystemAtLeast(OperatingSystemVersion(majorVersion: 15, minorVersion: 0, patchVersion: 0)) {
    err("ERROR needs macOS 15 or later (microphone capture through ScreenCaptureKit)")
    exit(3)
}
// A closed stdout must come back as a failed write(), not kill us with SIGPIPE.
signal(SIGPIPE, SIG_IGN)

// MARK: - Conversion to 16 kHz mono Int16

/// Converts one SCKit sample buffer to 16 kHz mono Int16, keeping a converter per input format.
final class Resampler {
    private let outFormat = AVAudioFormat(commonFormat: .pcmFormatInt16, sampleRate: 16000,
                                          channels: 1, interleaved: true)!
    private var conv: AVAudioConverter?
    private var inKey = ""

    func convert(_ sampleBuffer: CMSampleBuffer) -> [Int16] {
        guard let fmtDesc = CMSampleBufferGetFormatDescription(sampleBuffer),
              let asbdPtr = CMAudioFormatDescriptionGetStreamBasicDescription(fmtDesc) else { return [] }
        var asbd = asbdPtr.pointee
        let frames = AVAudioFrameCount(CMSampleBufferGetNumSamples(sampleBuffer))
        guard frames > 0, let inFormat = AVAudioFormat(streamDescription: &asbd),
              let inBuf = AVAudioPCMBuffer(pcmFormat: inFormat, frameCapacity: frames) else { return [] }
        inBuf.frameLength = frames
        let st = CMSampleBufferCopyPCMDataIntoAudioBufferList(
            sampleBuffer, at: 0, frameCount: Int32(frames), into: inBuf.mutableAudioBufferList)
        guard st == noErr else { return [] }

        let key = "\(inFormat.sampleRate)/\(inFormat.channelCount)/\(inFormat.commonFormat.rawValue)/\(inFormat.isInterleaved)"
        if conv == nil || key != inKey {
            conv = AVAudioConverter(from: inFormat, to: outFormat)
            inKey = key
        }
        guard let c = conv else { return [] }
        let outFrames = AVAudioFrameCount(Double(frames) * 16000.0 / inFormat.sampleRate + 16)
        guard let outBuf = AVAudioPCMBuffer(pcmFormat: outFormat, frameCapacity: outFrames) else { return [] }
        var cerr: NSError?
        var consumed = false
        c.convert(to: outBuf, error: &cerr) { _, status in
            if consumed { status.pointee = .noDataNow; return nil }
            consumed = true
            status.pointee = .haveData
            return inBuf
        }
        if cerr != nil || outBuf.frameLength == 0 { return [] }
        guard let ch = outBuf.int16ChannelData?[0] else { return [] }
        return Array(UnsafeBufferPointer(start: ch, count: Int(outBuf.frameLength)))
    }
}

// MARK: - Display choice

/// The display the stream is tied to. Only its sound is wanted, so any display will do: the built-in
/// panel first, since unplugging a monitor then never kills the stream (12 December 2026: WindowServer
/// hung twice in Apple's display driver a few seconds after a monitor was unplugged, once while this
/// helper captured that monitor and restarted its stream every 3 s during the reconfiguration).
func captureDisplay(_ displays: [SCDisplay]) -> SCDisplay? {
    displays.first { CGDisplayIsBuiltin($0.displayID) != 0 }
        ?? displays.first { $0.displayID == CGMainDisplayID() }
        ?? displays.first
}

// MARK: - Streamer

func writeAll(_ data: Data) -> Bool {
    var off = 0
    let total = data.count
    return data.withUnsafeBytes { (raw: UnsafeRawBufferPointer) -> Bool in
        while off < total {
            let n = write(1, raw.baseAddress! + off, total - off)
            if n < 0 {
                if errno == EINTR { continue }
                return false
            }
            off += n
        }
        return true
    }
}

final class Ears: NSObject, SCStreamOutput, SCStreamDelegate, @unchecked Sendable {
    private var stream: SCStream?
    private let micUID: String?
    private let exclude: [String]
    private var stopping = false
    private var reconnecting = false
    // Everything below is touched only on `q`.
    private let q = DispatchQueue(label: "ears.mix")
    private let sysRS = Resampler()
    private let micRS = Resampler()
    private var sysBuf: [Int16] = []
    private var micBuf: [Int16] = []
    private var sysSq: Double = 0, sysN = 0
    private var micSq: Double = 0, micN = 0
    private var ticks = 0
    private var timer: DispatchSourceTimer?

    init(micUID: String?, exclude: [String]) {
        self.micUID = micUID
        self.exclude = exclude
        super.init()
    }

    func start() async throws {
        let content = try await SCShareableContent.excludingDesktopWindows(false, onScreenWindowsOnly: false)
        guard let display = captureDisplay(content.displays) else {
            throw NSError(domain: "talk-ears", code: 10,
                          userInfo: [NSLocalizedDescriptionKey: "no display available for capture"])
        }
        let apps = content.applications.filter { exclude.contains($0.bundleIdentifier) }
        let filter = SCContentFilter(display: display, excludingApplications: apps, exceptingWindows: [])
        let cfg = SCStreamConfiguration()
        cfg.capturesAudio = true
        cfg.excludesCurrentProcessAudio = true
        cfg.sampleRate = 48000
        cfg.channelCount = 2
        cfg.minimumFrameInterval = CMTime(value: 1, timescale: 1)
        cfg.width = 2; cfg.height = 2
        cfg.captureMicrophone = true
        if let uid = micUID { cfg.microphoneCaptureDeviceID = uid }
        let s = SCStream(filter: filter, configuration: cfg, delegate: self)
        try s.addStreamOutput(self, type: .audio, sampleHandlerQueue: DispatchQueue(label: "ears.sys"))
        try s.addStreamOutput(self, type: .microphone, sampleHandlerQueue: DispatchQueue(label: "ears.mic"))
        try await s.startCapture()
        stream = s
        q.async { self.startTimer() }
    }

    private func startTimer() {
        if timer != nil { return }
        let t = DispatchSource.makeTimerSource(queue: q)
        t.schedule(deadline: .now() + 0.1, repeating: 0.1)
        t.setEventHandler { [self] in flush() }
        t.resume()
        timer = t
    }

    func stop() {
        stopping = true
        let sem = DispatchSemaphore(value: 0)
        if let s = stream {
            s.stopCapture { _ in sem.signal() }
            _ = sem.wait(timeout: .now() + 3)
        }
    }

    func stream(_ stream: SCStream, didOutputSampleBuffer sampleBuffer: CMSampleBuffer, of type: SCStreamOutputType) {
        guard CMSampleBufferGetNumSamples(sampleBuffer) > 0 else { return }
        if type == .audio {
            let pcm = sysRS.convert(sampleBuffer)
            q.async { self.sysBuf.append(contentsOf: pcm) }
        } else if type == .microphone {
            let pcm = micRS.convert(sampleBuffer)
            q.async { self.micBuf.append(contentsOf: pcm) }
        }
    }

    /// Runs on `q` every 100 ms: mix what has arrived, write it, report levels every other tick.
    private func flush() {
        let n = max(sysBuf.count, micBuf.count)
        guard n > 0 else { return }
        var out = [Int16](repeating: 0, count: n)
        for i in 0..<n {
            let a = i < sysBuf.count ? Int32(sysBuf[i]) : 0
            let b = i < micBuf.count ? Int32(micBuf[i]) : 0
            sysSq += Double(a) * Double(a) / 1_073_741_824.0
            micSq += Double(b) * Double(b) / 1_073_741_824.0
            out[i] = Int16(max(-32768, min(32767, a + b)))
        }
        sysN += n; micN += n
        sysBuf.removeAll(keepingCapacity: true)
        micBuf.removeAll(keepingCapacity: true)
        let data = out.withUnsafeBufferPointer { Data(buffer: $0) }   // little endian on every Mac
        if !writeAll(data) {
            // stdout closed: the reader is gone.
            exit(0)
        }
        ticks += 1
        if ticks % 2 == 0 {
            let s = sysN > 0 ? (sysSq / Double(sysN)).squareRoot() : 0
            let m = micN > 0 ? (micSq / Double(micN)).squareRoot() : 0
            err("LEVEL sys=\(String(format: "%.4f", s)) mic=\(String(format: "%.4f", m))")
            sysSq = 0; sysN = 0; micSq = 0; micN = 0
        }
    }

    // MARK: Restart, only once the displays are quiet

    /// Seconds with no display change before a new stream may start. A monitor plugged or unplugged
    /// sends a burst of changes over several seconds; starting a capture inside that burst is what
    /// came just before WindowServer hung on 12 December 2026.
    private let settleSeconds: TimeInterval = 5
    private var lastDisplayChange = Date.distantPast   // on `q`
    private var restartItem: DispatchWorkItem?         // on `q`

    /// Called by the display-reconfiguration callback for every change (begin, add, remove, mode).
    func displaysChanged() {
        q.async { [self] in
            lastDisplayChange = Date()
            if reconnecting { scheduleRestart() }   // push the pending restart past the burst
        }
    }

    /// The stream died (display sleep or unplug, coreaudiod reset, system sleep): say so, keep the
    /// process, and start again once the displays have been quiet for `settleSeconds`.
    func stream(_ stream: SCStream, didStopWithError error: Error) {
        guard stream === self.stream, !stopping else { return }
        err("ERROR stream stopped: \(error.localizedDescription) (restarting once the displays settle)")
        self.stream = nil
        q.async { [self] in
            if reconnecting { return }
            reconnecting = true
            scheduleRestart()
        }
    }

    /// On `q`: one pending restart, at least 3 s away and `settleSeconds` after the last display change.
    private func scheduleRestart() {
        restartItem?.cancel()
        let quietFor = Date().timeIntervalSince(lastDisplayChange)
        let wait = max(3, settleSeconds - quietFor)
        let item = DispatchWorkItem { [self] in Task { await self.restart() } }
        restartItem = item
        q.asyncAfter(deadline: .now() + wait, execute: item)
    }

    private func restart() async {
        if stopping { return }
        do {
            try await start()
            q.async { [self] in reconnecting = false; restartItem = nil }
            err("RESUMED")
        } catch {
            q.async { [self] in if !stopping { scheduleRestart() } }
        }
    }
}

// MARK: - Selftest

if args.selftest {
    final class Probe: NSObject, SCStreamOutput, SCStreamDelegate {
        let lock = NSLock()
        var gotSys = false, gotMic = false
        func stream(_ s: SCStream, didOutputSampleBuffer b: CMSampleBuffer, of t: SCStreamOutputType) {
            lock.lock(); defer { lock.unlock() }
            if t == .audio && CMSampleBufferGetNumSamples(b) > 0 { gotSys = true }
            if t == .microphone && CMSampleBufferGetNumSamples(b) > 0 { gotMic = true }
        }
        func stream(_ s: SCStream, didStopWithError e: Error) {}
        var both: Bool { lock.lock(); defer { lock.unlock() }; return gotSys && gotMic }
    }
    let probe = Probe()
    Task {
        do {
            let content = try await SCShareableContent.excludingDesktopWindows(false, onScreenWindowsOnly: false)
            guard let display = captureDisplay(content.displays) else {
                err("selftest: no display to capture from"); exit(5)
            }
            let cfg = SCStreamConfiguration()
            cfg.capturesAudio = true; cfg.sampleRate = 48000; cfg.channelCount = 2
            cfg.width = 2; cfg.height = 2
            cfg.captureMicrophone = true
            let filter = SCContentFilter(display: display, excludingWindows: [])
            let s = SCStream(filter: filter, configuration: cfg, delegate: probe)
            try s.addStreamOutput(probe, type: .audio, sampleHandlerQueue: DispatchQueue(label: "probe"))
            try s.addStreamOutput(probe, type: .microphone, sampleHandlerQueue: DispatchQueue(label: "probe.mic"))
            try await s.startCapture()
            DispatchQueue.global().async {
                let until = Date().addingTimeInterval(4)
                while Date() < until && !probe.both { usleep(50_000) }
                probe.lock.lock(); let sys = probe.gotSys, mic = probe.gotMic; probe.lock.unlock()
                if sys && mic { s.stopCapture { _ in exit(0) }; return }
                if !sys && !mic { err("selftest: no audio from the system or the microphone in 4 s; grant Screen Recording and Microphone") }
                else if !sys { err("selftest: no system audio in 4 s; grant Screen Recording to this program") }
                else { err("selftest: no microphone audio in 4 s; grant Microphone to this program") }
                exit(5)
            }
        } catch {
            err("selftest: \(error.localizedDescription); grant Screen Recording to this program")
            exit(5)
        }
    }
    dispatchMain()
}

// MARK: - Streaming

let ears = Ears(micUID: args.mic, exclude: args.exclude)

// Keep the display awake while listening: the capture stream dies when it sleeps.
var assertion: IOPMAssertionID = 0
if IOPMAssertionCreateWithName(kIOPMAssertionTypePreventUserIdleDisplaySleep as CFString,
                               IOPMAssertionLevel(kIOPMAssertionLevelOn),
                               "talk-ears: listening to a meeting" as CFString, &assertion) != kIOReturnSuccess {
    err("ERROR could not hold a display-sleep assertion; the display may sleep and stop capture")
}

var sigSources: [DispatchSourceSignal] = []
for sig in [SIGINT, SIGTERM] {
    signal(sig, SIG_IGN)
    let src = DispatchSource.makeSignalSource(signal: sig, queue: .main)
    src.setEventHandler { ears.stop(); exit(0) }
    src.resume()
    sigSources.append(src)
}

// Every display change (a monitor plugged or unplugged, a mode change, the lid) is told to `ears`,
// so a restart waits for the displays to settle. The callback runs on the main run loop.
CGDisplayRegisterReconfigurationCallback({ _, _, info in
    guard let info = info else { return }
    Unmanaged<Ears>.fromOpaque(info).takeUnretainedValue().displaysChanged()
}, Unmanaged.passUnretained(ears).toOpaque())

Task {
    do { try await ears.start() } catch {
        err("ERROR capture failed: \(error.localizedDescription)")
        exit(4)
    }
}
// A run loop, not dispatchMain(): the display callback needs the main run loop, which also serves the main queue.
CFRunLoopRun()
