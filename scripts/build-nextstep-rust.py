#!/usr/bin/env python3
"""Build a native Rust/68k NeXT Mach-O runtime probe, NOT the full agent.

Prerequisites: rustup nightly with rust-src, m68k-elf-binutils, Python 3.
Run from any directory. All generated files stay in target/nextstep-rust-probe.
"""
from pathlib import Path
import hashlib
import os
import shlex
import struct
import subprocess

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "target" / "nextstep-rust-probe"
PAGE = 8192

RUST = r'''#![no_std]
#![no_main]

use core::panic::PanicInfo;

unsafe extern "C" {
    fn next_read(fd: i32, data: *mut u8, len: usize) -> i32;
    fn next_write(fd: i32, data: *const u8, len: usize) -> i32;
    fn next_exit(status: i32) -> !;
}

fn write_all(mut text: &[u8]) -> bool {
    while !text.is_empty() {
        let count = unsafe { next_write(1, text.as_ptr(), text.len()) };
        if count == -4 { continue; } // EINTR
        if count <= 0 { return false; }
        text = &text[count as usize..];
    }
    true
}

#[unsafe(no_mangle)]
pub extern "C" fn rust_main() -> i32 {
    if !write_all(b"Native Rust / Motorola 68030 / NeXT Mach-O\n\
Runtime probe only; this is NOT the AgentiLoop application.\n\
Type text to echo, or /quit to exit.\n") { return 1; }
    let mut buffer = [0u8; 256];
    loop {
        if !write_all(b"rust68k> ") { return 1; }
        let count = unsafe { next_read(0, buffer.as_mut_ptr(), buffer.len()) };
        if count == -4 { continue; }
        if count == 0 { return 0; }
        if count < 0 { return 1; }
        let text = &buffer[..count as usize];
        if text == b"/quit\n" || text == b"/quit\r\n" { return 0; }
        if !write_all(text) { return 1; }
    }
}

#[panic_handler]
fn panic(_: &PanicInfo) -> ! {
    unsafe { next_exit(101) }
}
'''

ASSEMBLY = r'''.section .text.start,"ax"
.globl _start
_start:
    jsr rust_main
    move.l %d0,-(%sp)
    jsr next_exit

.section .text,"ax"
.globl next_read, next_write, next_exit
next_read:
    moveq #3,%d0
    bra syscall3
next_write:
    moveq #4,%d0
syscall3:
    movem.l %d2-%d3,-(%sp)
    move.l 12(%sp),%d1
    move.l 16(%sp),%d2
    move.l 20(%sp),%d3
    trap #4
    bcc 1f
    neg.l %d0
1:
    movem.l (%sp)+,%d2-%d3
    rts
next_exit:
    move.l 4(%sp),%d1
    moveq #1,%d0
    trap #4
2:
    bra 2b
'''

LINKER = '''ENTRY(_start)
PHDRS { text PT_LOAD FLAGS(5); data PT_LOAD FLAGS(6); }
SECTIONS {
    . = 0x4000;
    .text : { KEEP(*(.text.start)) *(.text .text.*) } :text
    .rodata : { *(.rodata .rodata.*) } :text
    . = ALIGN(8192);
    .data : { *(.data .data.*) *(.got .got.*) } :data
    .bss : { *(.bss .bss.*) *(COMMON) } :data
    /DISCARD/ : { *(.eh_frame*) *(.comment) *(.note*) }
}
'''

MANIFEST = '''[package]
name = "nextstep-rust-probe"
version = "0.1.0"
edition = "2024"
[workspace]
[profile.release]
panic = "abort"
opt-level = "s"
codegen-units = 1
'''


def run(*args, **kwargs):
    print("+", shlex.join(map(str, args)), flush=True)
    return subprocess.run(list(map(str, args)), check=True, **kwargs)


def rounded(value):
    return (value + PAGE - 1) & -PAGE


def segment(name, address, size, offset, file_size, protection):
    return struct.pack(">II16s8I", 1, 56, name.encode(), address, size,
                       offset, file_size, protection, protection, 0, 0)


def package(elf):
    """Package fully linked ELF PT_LOAD bytes; never reinterpret ELF relocations."""
    header = struct.unpack_from(">16sHHIIIIIHHHHHH", elf)
    ident, kind, machine, version, entry, phoff, _, _, _, phsize, phnum, *_ = header
    if ident[:7] != b"\x7fELF\x01\x02\x01" or (kind, machine, version) != (2, 4, 1):
        raise ValueError("Expected big-endian ELF32 m68k executable")
    if phsize != 32:
        raise ValueError("Unexpected ELF program-header size")
    payload = bytearray(PAGE)
    commands = [segment("__HEADER", 0x2000, PAGE, 0, PAGE, 1)]
    ranges = [(0x2000, 0x4000)]
    executable = []
    for i in range(phnum):
        typ, offset, addr, _, filesz, memsz, flags, _ = struct.unpack_from(
            ">8I", elf, phoff + i * phsize)
        if typ in (2, 3):
            raise ValueError("Dynamic linking is not supported by this probe")
        if typ != 1 or memsz == 0:
            continue
        if addr % PAGE or filesz > memsz or offset + filesz > len(elf):
            raise ValueError("Invalid or unaligned ELF load segment")
        end = addr + rounded(memsz)
        if any(addr < hi and end > lo for lo, hi in ranges):
            raise ValueError("Overlapping mapped segments")
        ranges.append((addr, end))
        protection = ((flags & 4) >> 2) | (flags & 2) | ((flags & 1) << 2)
        name = "__TEXT" if flags & 1 else "__DATA"
        if flags & 1:
            executable.append((addr, addr + filesz))
        file_offset = len(payload)
        payload.extend(elf[offset:offset + filesz])
        payload.extend(bytes(rounded(len(payload)) - len(payload)))
        commands.append(segment(name, addr, rounded(memsz), file_offset, filesz, protection))
    if not any(lo <= entry < hi for lo, hi in executable):
        raise ValueError("Entry point is outside executable bytes")
    # NeXT_THREAD_STATE_REGS: d0..d7, a0..a7, pad/sr, pc (18 words).
    # LC_UNIXTHREAD makes the kernel allocate the Unix stack and install SP.
    state = [0] * 18
    state[17] = entry
    commands.append(struct.pack(">22I", 5, 88, 1, 18, *state))
    load_commands = b"".join(commands)
    # MH_MAGIC, CPU_TYPE_MC680x0, CPU_SUBTYPE_MC68030, MH_EXECUTE.
    mach_header = struct.pack(">7I", 0xFEEDFACE, 6, 1, 2,
                              len(commands), len(load_commands), 1)
    if len(mach_header) + len(load_commands) > PAGE:
        raise ValueError("Mach-O headers exceed reserved page")
    payload[:len(mach_header) + len(load_commands)] = mach_header + load_commands
    return payload


def main():
    (OUT / "src").mkdir(parents=True, exist_ok=True)
    for name, source in (("Cargo.toml", MANIFEST), ("src/main.rs", RUST),
                         ("start.s", ASSEMBLY), ("link.ld", LINKER)):
        (OUT / name).write_text(source)
    run("m68k-elf-as", "-m68030", "-o", OUT / "start.o", OUT / "start.s")
    env = os.environ.copy()
    env["CARGO_TARGET_DIR"] = str(OUT / "cargo")
    env.pop("RUSTFLAGS", None)
    env["CARGO_ENCODED_RUSTFLAGS"] = "\x1f".join([
        "-C", "target-cpu=M68030", "-C", "relocation-model=static",
        "-C", "linker=m68k-elf-ld", "-C", "linker-flavor=ld",
        "-C", f"link-arg=-T{OUT / 'link.ld'}",
        "-C", f"link-arg={OUT / 'start.o'}",
    ])
    run("cargo", "+nightly", "build", "--release", "--manifest-path", OUT / "Cargo.toml",
        "--target", "m68k-unknown-none-elf", "-Z", "build-std=core,compiler_builtins",
        "-Z", "build-std-features=compiler-builtins-mem", env=env)
    elf = OUT / "cargo/m68k-unknown-none-elf/release/nextstep-rust-probe"
    run("m68k-elf-readelf", "-h", "-l", elf)
    output = OUT / "rust68k-probe"
    output.write_bytes(package(elf.read_bytes()))
    output.chmod(0o755)
    run("file", output)
    print("SHA256:", hashlib.sha256(output.read_bytes()).hexdigest())
    print("Built:", output)
    print("NOT YET GUEST-TESTED. This is a runtime probe, not the full agent.")


if __name__ == "__main__":
    main()
