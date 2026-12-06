# Native Rust / NeXT 68k bootstrap

## What was actually built

`scripts/build-nextstep-rust.py` successfully cross-compiles a `no_std` Rust
terminal probe for the M68030 CPU, statically links it with GNU m68k ELF
binutils, and packages the resolved load segments into a big-endian NeXT
Mach-O executable. It does not turn a Linux executable into a NeXT program:
the only OS interfaces in the probe are explicit NeXT syscall wrappers.

Output: `target/nextstep-rust-probe/rust68k-probe` (24,576 bytes).

This is **not the AgentiLoop application**. It prints a banner, reads stdin,
echoes input, and exits on `/quit` or EOF. It exercises Rust code generation,
`core`, compiler memory builtins, stack calling conventions, and three syscall
wrappers. No remote agent, Linux emulation, libc, or dynamic libraries are used.

## Rebuild

Requirements: Python 3, GNU `m68k-elf-as` and `m68k-elf-ld` on PATH, and a Rust
nightly toolchain with the `rust-src` component. Run
`python3 scripts/build-nextstep-rust.py` from the repository.

The successful build used rustc 1.102.0-nightly (522d96a57 2026-12-05).
The builder selects the installed `nightly` toolchain; it is not version-pinned.
It builds `core` and `compiler_builtins` from source and leaves all generated
files in `target/nextstep-rust-probe`, outside the existing Cargo workspace.

## Validation and limits

Completed on the host:

- Cargo release compilation and static ELF link succeeded.
- `file` recognized the output as `Mach-O executable m68k`.
- `otool -hv -l` parsed the segment commands and `LC_UNIXTHREAD`, including
  an entry PC of `0x4000` and the 18-word m68k register state.
- Disassembly showed Rust code calling the supplied syscall wrappers.
- Packaging the same ELF again produced identical bytes.
- Negative packaging tests rejected a wrong CPU, wrong endianness, and an
  entry point outside executable bytes.

**Not completed:** execution under NeXTSTEP 3.3 or OPENSTEP 4.2. The existing
local guest command connection closed when queried; it returned no OS identity
or execution result. Recognition by `file`/`otool` is not proof of loader or
runtime compatibility. The CPU subtype is encoded as 1 (displayed as ALL by
`otool`); instructions are compiled for M68030.

## Why this route is worth pursuing

The compiler-to-executable packaging portion now builds locally. The next
required gate is running this probe on both OS releases, checking banner,
echo, EOF, `/quit`, and exit status. Transfer the file without text conversion,
mark it executable, and run it in a guest Terminal. Do not label either OS
supported until those tests pass.

For a full native agent, the proposed next step is a separate synchronous
`no_std` + `alloc` frontend with a small NeXT runtime: allocation, files,
processes, sockets, JSON, provider requests and the tool loop. This is a port,
not a claim that the existing dependency graph can compile unchanged. Direct
HTTPS additionally needs a working TLS implementation, entropy and certificate
validation on the guest; these have not been implemented or tested. An
HTTP-only trusted-LAN endpoint could be an explicit initial limitation, but
must not silently replace HTTPS or move tool execution to a modern host.

Alternatively, port Rust `std` and each required dependency to NeXTSTEP. That
larger route has not been implemented here. This bootstrap establishes an
alternative to stopping merely because rustup lacks a named NeXTSTEP target.

## Interface references

The build follows the published Rust `m68k-unknown-none-elf` target approach
and the archived NeXT kernel source `johnsonjh/NeXTMach`, directory `mk-108.1`:

- `next/locore.s`, trap4: syscall number in d0, arguments in d1-d7; error in d0
  when carry is set.
- `next/unix_traps.h`: fast Unix calls use trap #4.
- `next/thread_status.h`: integer thread state layout.
- `sys/loader.h`: Mach-O headers, segment commands and Unix-thread command.

These archived interfaces informed the implementation; they do not substitute
for testing the actual 3.3 and 4.2 kernels.
