use std::path::PathBuf;

fn main() {
    // Dev headers come from Ubuntu .deb files unpacked into ../build/sysroot (no root needed); see env.sh.
    let root = PathBuf::from(std::env::var("CARGO_MANIFEST_DIR").unwrap()).join("../build/sysroot/usr");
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
