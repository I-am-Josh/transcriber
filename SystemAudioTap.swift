// system-audio-tap: records everything this Mac plays (the other side of a
// call) and writes it to stdout as raw little-endian float32, mono, 16 kHz.
//
// dictate.py starts it and reads stdout. It never prints anything else there.
// Exit codes: 0 = stopped (SIGTERM, or the reader closed the pipe)
//             2 = setup failed (one line on stderr says which step)
//             3 = the default output device changed; start it again
//
// How it works: a Core Audio "process tap" copies the mix of all apps' audio.
// A tap can't be read directly, so we wrap it in a private aggregate device
// (together with the current output device, which supplies the clock) and
// read that device's input like a microphone.

import AVFoundation
import AudioToolbox
import CoreAudio
import Foundation

// MARK: - Small helpers

func fail(_ step: String, _ status: OSStatus) -> Never {
    FileHandle.standardError.write("system-audio-tap: \(step) failed (\(status))\n".data(using: .utf8)!)
    cleanUp()
    exit(2)
}

func address(_ selector: AudioObjectPropertySelector) -> AudioObjectPropertyAddress {
    AudioObjectPropertyAddress(
        mSelector: selector,
        mScope: kAudioObjectPropertyScopeGlobal,
        mElement: kAudioObjectPropertyElementMain)
}

// Reads a fixed-size property (an ID, a format struct...) from a Core Audio object.
func readProperty<T: BitwiseCopyable>(_ object: AudioObjectID, _ selector: AudioObjectPropertySelector,
                     _ initial: T, step: String) -> T {
    var addr = address(selector)
    var value = initial
    var size = UInt32(MemoryLayout<T>.size)
    let status = AudioObjectGetPropertyData(object, &addr, 0, nil, &size, &value)
    if status != noErr { fail(step, status) }
    return value
}

// MARK: - State
// Everything below is touched from the main queue only, except where noted.
// This is a tiny single-purpose tool, so plain globals are clearer than a class.

nonisolated(unsafe) var tapID = AudioObjectID(kAudioObjectUnknown)
nonisolated(unsafe) var aggregateID = AudioObjectID(kAudioObjectUnknown)
nonisolated(unsafe) var ioProcID: AudioDeviceIOProcID?
nonisolated(unsafe) var started = false

// Stops recording and removes the tap and aggregate device, so nothing is left
// behind in the system. Safe to call at any point during setup.
func cleanUp() {
    if aggregateID != kAudioObjectUnknown {
        if let proc = ioProcID {
            if started { AudioDeviceStop(aggregateID, proc) }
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

// MARK: 5. Read the device's input, convert to 16 kHz mono, write to stdout.

let outFormat = AVAudioFormat(commonFormat: .pcmFormatFloat32, sampleRate: 16000,
                              channels: 1, interleaved: false)!
guard let converter = AVAudioConverter(from: tapFormat, to: outFormat) else {
    fail("AVAudioConverter", -1)
}
let ioQueue = DispatchQueue(label: "system-audio-tap.io")
// Only touched on ioQueue: stops us asking to quit again after the first failed write.
nonisolated(unsafe) var writeFailed = false

// Converts one block of tap audio (a one-buffer list in the tap's format) and
// writes it to stdout. Runs on ioQueue.
func convertAndWrite(_ tapAudio: UnsafePointer<AudioBufferList>) {
    guard let input = AVAudioPCMBuffer(pcmFormat: tapFormat, bufferListNoCopy: tapAudio,
                                       deallocator: nil) else { return }
    let bytesPerFrame = tapFormat.streamDescription.pointee.mBytesPerFrame
    input.frameLength = tapAudio.pointee.mBuffers.mDataByteSize / bytesPerFrame
    if input.frameLength == 0 { return }

    // Room for the resampled audio, plus a little for the converter's leftovers.
    let capacity = AVAudioFrameCount(Double(input.frameLength) * 16000 / tapFormat.sampleRate) + 64
    guard let output = AVAudioPCMBuffer(pcmFormat: outFormat, frameCapacity: capacity) else { return }

    // The converter pulls input through this callback: hand over this block
    // once, then say "no more for now" so it keeps its state for the next one.
    var handedOver = false
    var error: NSError?
    converter.convert(to: output, error: &error) { _, inputStatus in
        if handedOver {
            inputStatus.pointee = .noDataNow
            return nil
        }
        handedOver = true
        inputStatus.pointee = .haveData
        return input
    }
    if error != nil || output.frameLength == 0 { return }

    let samples = Data(bytes: output.floatChannelData![0],
                       count: Int(output.frameLength) * MemoryLayout<Float>.size)
    do {
        try FileHandle.standardOutput.write(contentsOf: samples)
    } catch {
        // The reader went away: that's the normal way to be stopped.
        writeFailed = true
        DispatchQueue.main.async { finish(0) }
    }
}

status = AudioDeviceCreateIOProcIDWithBlock(&ioProcID, aggregateID, ioQueue) {
    _, inputData, _, _, _ in
    if writeFailed { return }
    // If the output device has its own mic (a USB headset, say), the aggregate
    // device's input holds that mic's audio first and the tap's last.
    let buffers = UnsafeMutableAudioBufferListPointer(UnsafeMutablePointer(mutating: inputData))
    guard let last = buffers.last, last.mNumberChannels == tapFormat.channelCount else { return }
    withUnsafePointer(to: AudioBufferList(mNumberBuffers: 1, mBuffers: last)) { convertAndWrite($0) }
}
if status != noErr { fail("AudioDeviceCreateIOProcIDWithBlock", status) }

status = AudioDeviceStart(aggregateID, ioProcID)
if status != noErr { fail("AudioDeviceStart", status) }
started = true

// MARK: 6. Stop cleanly when told to, or when the output device changes.

// The aggregate device is tied to the old output device, so the caller should
// start a fresh helper on the new one.
var defaultOutputAddress = address(kAudioHardwarePropertyDefaultOutputDevice)
status = AudioObjectAddPropertyListenerBlock(AudioObjectID(kAudioObjectSystemObject),
                                             &defaultOutputAddress, DispatchQueue.main) { _, _ in
    finish(3)
}
if status != noErr { fail("listening for output device changes", status) }

// SIGTERM is handled on the main queue (not in a raw signal handler), so it's
// safe to call Core Audio from there.
signal(SIGTERM, SIG_IGN)
let termSource = DispatchSource.makeSignalSource(signal: SIGTERM, queue: .main)
termSource.setEventHandler { finish(0) }
termSource.resume()

dispatchMain()
