use std::path::PathBuf;

fn main() {
    // Dev headers come from Ubuntu .deb files unpacked into ../build/sysroot (no root needed); see env.sh.
    // DOCKET_VOICE_SYSROOT names a folder that holds `usr/` (for example a copy of the unpacked .deb files); it keeps the build
    // independent of where the checkout lives. The default is the in-tree ../build/sysroot.
    println!("cargo:rerun-if-env-changed=DOCKET_VOICE_SYSROOT");
    let root = match std::env::var_os("DOCKET_VOICE_SYSROOT") {
        Some(dir) => PathBuf::from(dir).join("usr"),
        None => {
            // Without an unpacked copy in this checkout, the system's own development packages are used.
            let here = PathBuf::from(std::env::var("CARGO_MANIFEST_DIR").unwrap()).join("../build/sysroot/usr");
            if here.is_dir() { here } else { PathBuf::from("/usr") }
        }
    };
    let lib = root.join("lib/x86_64-linux-gnu");
    println!("cargo:rustc-link-search=native={}", lib.display());
    println!("cargo:rustc-link-lib=dylib=speexdsp");
    cc::Build::new()
        .cpp(true)
        .std("c++17")
        .define("WEBRTC_POSIX", None)
        .include(root.join("include/webrtc_audio_processing"))
        .include("csrc/stubs")
        .file("csrc/webrtc_aec.cc")
        .warnings(false)
        .compile("webrtc_aec_shim");
    println!("cargo:rustc-link-lib=dylib=webrtc_audio_processing");
    println!("cargo:rerun-if-changed=csrc/webrtc_aec.cc");
}
