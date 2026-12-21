# Source before building: points pkg-config at the unpacked dev files. Run from voice-rd/runtime.
S="$(cd "$(dirname "${BASH_SOURCE[0]:-$0}")/.." && pwd)/build/sysroot"
export PKG_CONFIG_SYSROOT_DIR="$S"
export PKG_CONFIG_LIBDIR="$S/usr/lib/x86_64-linux-gnu/pkgconfig:$S/usr/share/pkgconfig"
