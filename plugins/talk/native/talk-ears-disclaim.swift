// Spawn a program so that macOS asks about THAT program, not about us.
//
// macOS attributes a permission prompt to the "responsible process", the top of the launch
// chain, not the process that asked. Talk's server is Python, so a grant would land on the
// interpreter, which an upgrade replaces, and capture would go silent with no error. The
// disclaim attribute makes the spawned program responsible for itself, so the Screen Recording
// and Microphone grants land on talk-ears and stay there.
//
// This launcher asks for no permission of its own: it spawns, forwards stop signals, and exits
// with its child's status. stdio is inherited untouched (PCM on stdout, LEVEL lines on stderr).
import Darwin
import Foundation

// The name is `responsibility_spawnattrs_setdisclaim` (SPI, resolved at run time).
typealias SetDisclaim = @convention(c) (UnsafeMutableRawPointer, Int32) -> Int32

var childPid: pid_t = 0

func forwardSignal(_ sig: Int32) {
    if childPid > 0 { kill(childPid, sig) }
}

func die(_ message: String, _ code: Int32) -> Never {
    FileHandle.standardError.write("talk-ears-disclaim: \(message)\n".data(using: .utf8)!)
    exit(code)
}

let args = Array(CommandLine.arguments.dropFirst())
guard !args.isEmpty else { die("usage: talk-ears-disclaim <program> [args...]", 64) }

guard let sym = dlsym(dlopen(nil, RTLD_NOW), "responsibility_spawnattrs_setdisclaim") else {
    // Fail loudly: going on without it would put the grant back on the interpreter.
    die("responsibility_spawnattrs_setdisclaim is unavailable on this macOS", 70)
}
let setDisclaim = unsafeBitCast(sym, to: SetDisclaim.self)

var attr: posix_spawnattr_t?
posix_spawnattr_init(&attr)
let disclaimed = withUnsafeMutablePointer(to: &attr) { setDisclaim(UnsafeMutableRawPointer($0), 1) }
guard disclaimed == 0 else { die("could not set the disclaim attribute (rc=\(disclaimed))", 70) }

var argv: [UnsafeMutablePointer<CChar>?] = args.map { strdup($0) }
argv.append(nil)

let rc = posix_spawn(&childPid, args[0], nil, &attr, &argv, environ)
posix_spawnattr_destroy(&attr)
guard rc == 0 else { die("could not spawn \(args[0]) (rc=\(rc))", 71) }

// Plain C handlers installed after the spawn (the parked waitpid below services no dispatch queue).
for sig in [SIGTERM, SIGINT, SIGHUP] { signal(sig, forwardSignal) }

var status: Int32 = 0
while waitpid(childPid, &status, 0) == -1 && errno == EINTR {}

if (status & 0x7f) == 0 { exit((status >> 8) & 0xff) }
exit(128 + (status & 0x7f))
