// system-audio-tap: records everything this Mac plays (the other side of a
// call) and writes it to stdout as raw little-endian float32, mono, 16 kHz.
//
// dictate.py starts it and reads stdout. It never prints anything else there.
// Exit codes: 0 = stopped (SIGTERM, or the reader closed the pipe)
//             2 = setup failed (one line on stderr says which step)
//             3 = the default output device or the audio format changed
//                 (e.g. a Bluetooth headset switched to call mode); start it again
//
// How it works: a Core Audio "process tap" copies the mix of all apps' audio.
// A tap can't be read directly, so we wrap it in a private aggregate device
// (together with the current output device, which supplies the clock) and
// read that device's input like a microphone.
//
// Threads: setup, listeners, SIGTERM and cleanup all run on the main queue.
// The audio callback runs on Core Audio's real-time thread and never waits;
// a separate writer thread does the (possibly blocking) writes to stdout.

import AVFoundation
import AudioToolbox
import CoreAudio
import Foundation

// MARK: - Small helpers

func fail(_ step: String, _ status: OSStatus) -> Never {
    FileHandle.standardError.write("system-audio-tap: \(step) failed (\(status))\n".data(using: .utf8)!)
    finish(2)
}

func address(_ selector: AudioObjectPropertySelector) -> AudioObjectPropertyAddress {
    AudioObjectPropertyAddress(
        mSelector: selector,
        mScope: kAudioObjectPropertyScopeGlobal,
        mElement: kAudioObjectPropertyElementMain)
}

// Reads a fixed-size property (an ID, a format struct...) from a Core Audio
// object. Returns nil if Core Audio says no.
func tryReadProperty<T: BitwiseCopyable>(_ object: AudioObjectID, _ selector: AudioObjectPropertySelector,
                                         _ initial: T) -> (T?, OSStatus) {
    var addr = address(selector)
    var value = initial
    var size = UInt32(MemoryLayout<T>.size)
    let status = AudioObjectGetPropertyData(object, &addr, 0, nil, &size, &value)
    return (status == noErr ? value : nil, status)
}

// Same, but a failure during setup ends the program with exit 2.
func readProperty<T: BitwiseCopyable>(_ object: AudioObjectID, _ selector: AudioObjectPropertySelector,
                                      _ initial: T, step: String) -> T {
    let (value, status) = tryReadProperty(object, selector, initial)
    guard let value else { fail(step, status) }
    return value
}

// MARK: - State
// Touched from the main queue only, except where noted.
// This is a tiny single-purpose tool, so plain globals are clearer than a class.

nonisolated(unsafe) var tapID = AudioObjectID(kAudioObjectUnknown)
nonisolated(unsafe) var aggregateID = AudioObjectID(kAudioObjectUnknown)
nonisolated(unsafe) var ioProcID: AudioDeviceIOProcID?

// Stops recording and removes the tap and aggregate device, so nothing is left
// behind in the system. Safe to call at any point during setup.
func cleanUp() {
    if aggregateID != kAudioObjectUnknown {
        if let proc = ioProcID {
            AudioDeviceStop(aggregateID, proc)  // harmless if it never started
            AudioDeviceDestroyIOProcID(aggregateID, proc)
            ioProcID = nil
        }
        AudioHardwareDestroyAggregateDevice(aggregateID)
        aggregateID = AudioObjectID(kAudioObjectUnknown)
    }
    if tapID != kAudioObjectUnknown {
        AudioHardwareDestroyProcessTap(tapID)
        tapID = AudioObjectID(kAudioObjectUnknown)
    }
}

func finish(_ code: Int32) -> Never {
    // Backstop: if a Core Audio call in cleanUp ever hangs, still exit with the
    // right code after 2 s. (macOS removes a dead process's private tap and
    // aggregate device by itself.)
    DispatchQueue.global().asyncAfter(deadline: .now() + 2) { _exit(code) }
    cleanUp()
    exit(code)
}

// A closed stdout must show up as a failed write we can handle, not kill us.
signal(SIGPIPE, SIG_IGN)

// MARK: 1. The tap: a mono mix of every process's output, heard but not muted.

let description = CATapDescription(monoGlobalTapButExcludeProcesses: [])
description.isPrivate = true  // only this process can see the tap
description.muteBehavior = .unmuted  // the user still hears the call
var status = AudioHardwareCreateProcessTap(description, &tapID)
if status != noErr { fail("AudioHardwareCreateProcessTap", status) }

// MARK: 2. The tap's audio format (usually 48 kHz float32 mono).

var tapASBD = readProperty(tapID, kAudioTapPropertyFormat, AudioStreamBasicDescription(),
                           step: "reading tap format")
guard let tapFormat = AVAudioFormat(streamDescription: &tapASBD) else {
    fail("AVAudioFormat(tap format)", -1)
}

// MARK: 3. The current output device; the aggregate device runs on its clock.

let outputID = readProperty(AudioObjectID(kAudioObjectSystemObject),
                            kAudioHardwarePropertyDefaultOutputDevice,
                            AudioObjectID(kAudioObjectUnknown), step: "reading default output device")
let outputUID: String = {
    var addr = address(kAudioDevicePropertyDeviceUID)
    var uid: Unmanaged<CFString>?
    var size = UInt32(MemoryLayout<Unmanaged<CFString>?>.size)
    let status = AudioObjectGetPropertyData(outputID, &addr, 0, nil, &size, &uid)
    guard status == noErr, let uid else { fail("reading output device UID", status) }
    return uid.takeRetainedValue() as String
}()

// MARK: 4. A private aggregate device made of the output device plus the tap.

let aggregateDescription: [String: Any] = [
    kAudioAggregateDeviceNameKey: "Transcriber System Audio",
    kAudioAggregateDeviceUIDKey: UUID().uuidString,
    kAudioAggregateDeviceIsPrivateKey: true,
    kAudioAggregateDeviceIsStackedKey: false,
    kAudioAggregateDeviceTapAutoStartKey: true,
    kAudioAggregateDeviceMainSubDeviceKey: outputUID,
    kAudioAggregateDeviceSubDeviceListKey: [[kAudioSubDeviceUIDKey: outputUID]],
    kAudioAggregateDeviceTapListKey: [
        [kAudioSubTapUIDKey: description.uuid.uuidString, kAudioSubTapDriftCompensationKey: true]
    ],
]
status = AudioHardwareCreateAggregateDevice(aggregateDescription as CFDictionary, &aggregateID)
if status != noErr { fail("AudioHardwareCreateAggregateDevice", status) }

let aggregateRate = readProperty(aggregateID, kAudioDevicePropertyNominalSampleRate, Float64(0),
                                 step: "reading aggregate sample rate")

// MARK: 5a. Hand-off from the audio thread to stdout.
// The audio callback must never wait, so it only appends samples here; the
// writer thread does the blocking writes. If the reader falls behind by more
// than 5 seconds, the oldest audio is dropped.

let maxPending = 16000 * 5
let pendingLock = NSLock()
let pendingReady = DispatchSemaphore(value: 0)
// Guarded by pendingLock. Space is reserved up front so appends don't allocate.
nonisolated(unsafe) var pending: [Float] = {
    var samples = [Float]()
    samples.reserveCapacity(maxPending + 16000)
    return samples
}()

func queueForWriting(_ samples: UnsafeBufferPointer<Float>) {
    pendingLock.lock()
    pending.append(contentsOf: samples)
    if pending.count > maxPending { pending.removeFirst(pending.count - maxPending) }
    pendingLock.unlock()
    pendingReady.signal()
}

let writer = Thread {
    var batch = [Float]()
    batch.reserveCapacity(maxPending + 16000)
    while true {
        pendingReady.wait()
        pendingLock.lock()
        swap(&batch, &pending)  // take everything queued, leave an empty array
        pendingLock.unlock()
        if batch.isEmpty { continue }
        let data = batch.withUnsafeBytes { Data($0) }
        batch.removeAll(keepingCapacity: true)
        do {
            try FileHandle.standardOutput.write(contentsOf: data)
        } catch {
            // The reader went away: that's the normal way to be stopped.
            DispatchQueue.main.async { finish(0) }
            return
        }
    }
}

// MARK: 5b. Read the device's input and convert it to 16 kHz mono.

let outFormat = AVAudioFormat(commonFormat: .pcmFormatFloat32, sampleRate: 16000,
                              channels: 1, interleaved: false)!
guard let converter = AVAudioConverter(from: tapFormat, to: outFormat) else {
    fail("AVAudioConverter", -1)
}
// Reused every callback (audio thread only); replaced only if a block is bigger than ever before.
nonisolated(unsafe) var converted = AVAudioPCMBuffer(pcmFormat: outFormat, frameCapacity: 4096)!

// Converts one block of tap audio (a one-buffer list in the tap's format) and
// queues it for the writer. Runs on the audio thread.
func convertAndQueue(_ tapAudio: UnsafePointer<AudioBufferList>) {
    guard let input = AVAudioPCMBuffer(pcmFormat: tapFormat, bufferListNoCopy: tapAudio,
                                       deallocator: nil) else { return }
    let bytesPerFrame = tapFormat.streamDescription.pointee.mBytesPerFrame
    input.frameLength = tapAudio.pointee.mBuffers.mDataByteSize / bytesPerFrame
    if input.frameLength == 0 { return }

    // Room for the resampled audio, plus a little for the converter's leftovers.
    let needed = AVAudioFrameCount(Double(input.frameLength) * 16000 / tapFormat.sampleRate) + 64
    if needed > converted.frameCapacity {
        converted = AVAudioPCMBuffer(pcmFormat: outFormat, frameCapacity: needed)!
    }

    // The converter pulls input through this callback: hand over this block
    // once, then say "no more for now" so it keeps its state for the next one.
    var handedOver = false
    var error: NSError?
    converter.convert(to: converted, error: &error) { _, inputStatus in
        if handedOver {
            inputStatus.pointee = .noDataNow
            return nil
        }
        handedOver = true
        inputStatus.pointee = .haveData
        return input
    }
    if error != nil || converted.frameLength == 0 { return }
    queueForWriting(UnsafeBufferPointer(start: converted.floatChannelData![0],
                                        count: Int(converted.frameLength)))
}

let ioQueue = DispatchQueue(label: "system-audio-tap.io")
status = AudioDeviceCreateIOProcIDWithBlock(&ioProcID, aggregateID, ioQueue) {
    _, inputData, _, _, _ in
    // If the output device has its own mic (a USB headset, say), the aggregate
    // device's input holds that mic's audio first and the tap's last.
    let buffers = UnsafeMutableAudioBufferListPointer(UnsafeMutablePointer(mutating: inputData))
    guard let last = buffers.last, last.mNumberChannels == tapFormat.channelCount else { return }
    withUnsafePointer(to: AudioBufferList(mNumberBuffers: 1, mBuffers: last)) { convertAndQueue($0) }
}
if status != noErr { fail("AudioDeviceCreateIOProcIDWithBlock", status) }

// MARK: 6. Stop cleanly when told to, or restart when the audio setup changes.
// All of this is in place before the device starts, because starting can wait
// until some app plays sound.

func listen(_ object: AudioObjectID, _ selector: AudioObjectPropertySelector, step: String,
            _ handler: @escaping () -> Void) {
    var addr = address(selector)
    let status = AudioObjectAddPropertyListenerBlock(object, &addr, DispatchQueue.main) { _, _ in handler() }
    if status != noErr { fail(step, status) }
}

// The aggregate device is tied to the old output device, so the caller should
// start a fresh helper on the new one.
listen(AudioObjectID(kAudioObjectSystemObject), kAudioHardwarePropertyDefaultOutputDevice,
       step: "listening for output device changes") { finish(3) }

// The converter only knows the starting format. A Bluetooth headset dropping
// to call quality changes the rate without changing the output device, and
// the audio would come out at the wrong speed, so restart on any real change.
func restartIfFormatChanged() {
    let (asbd, _) = tryReadProperty(tapID, kAudioTapPropertyFormat, AudioStreamBasicDescription())
    let (rate, _) = tryReadProperty(aggregateID, kAudioDevicePropertyNominalSampleRate, Float64(0))
    if asbd?.mSampleRate != tapASBD.mSampleRate
        || asbd?.mChannelsPerFrame != tapASBD.mChannelsPerFrame
        || rate != aggregateRate {
        finish(3)
    }
}
listen(tapID, kAudioTapPropertyFormat, step: "listening for tap format changes") {
    restartIfFormatChanged()
}
listen(aggregateID, kAudioDevicePropertyNominalSampleRate,
       step: "listening for sample rate changes") { restartIfFormatChanged() }

// SIGTERM is handled on the main queue (not in a raw signal handler), so it's
// safe to call Core Audio from there.
signal(SIGTERM, SIG_IGN)
let termSource = DispatchSource.makeSignalSource(signal: SIGTERM, queue: .main)
termSource.setEventHandler { finish(0) }
termSource.resume()

// MARK: 7. Start. Off the main queue, because with tap auto-start this call can
// wait until some app plays sound, and SIGTERM must still be handled meanwhile.

writer.start()
DispatchQueue.global().async {
    let status = AudioDeviceStart(aggregateID, ioProcID)
    if status != noErr { DispatchQueue.main.async { fail("AudioDeviceStart", status) } }
}

dispatchMain()
