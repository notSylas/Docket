//! Startup smoke checks use only scratch configuration and fail before any socket or worker is opened.
use std::process::Command;

fn daemon(dir: &std::path::Path) -> Command {
    let mut c = Command::new(env!("CARGO_BIN_EXE_docketd"));
    c.env_clear()
        .env("HOME", dir)
        .env("DOCKET_ISOLATED", "1")
        .env("DOCKET_DATA_DIR", dir.join("data"))
        .env("DOCKET_SOCKET", dir.join("daemon.sock"))
        .env("DOCKET_WORKER_CMD", "/unused-scratch-worker")
        .env("DOCKET_KERNEL", "on")
        // A second sentinel: reached only if the main config was accepted, before any storage is opened.
        .env("DOCKET_KERNEL_MODEL_ADDR", "invalid-address");
    c
}

fn error(mut command: Command) -> String {
    let out = command.output().unwrap();
    assert!(!out.status.success());
    String::from_utf8(out.stderr).unwrap()
}

#[test]
fn startup_loads_the_named_file_and_an_environment_value_wins() {
    let dir = tempfile::tempdir().unwrap();
    let file = dir.path().join("provider.env");
    std::fs::write(&file, "DOCKET_WORKER_LIFECYCLE=invalid\n").unwrap();
    let mut c = daemon(dir.path());
    c.env("DOCKET_CONFIG_FILE", &file);
    assert!(error(c).contains("DOCKET_WORKER_LIFECYCLE must be"));
    let mut c = daemon(dir.path());
    c.env("DOCKET_CONFIG_FILE", &file)
        .env("DOCKET_WORKER_LIFECYCLE", "always");
    assert!(error(c).contains("DOCKET_KERNEL_MODEL_ADDR must be"));
}

#[test]
fn isolated_startup_ignores_the_implicit_file() {
    let dir = tempfile::tempdir().unwrap();
    let config = dir.path().join(".config/docket");
    std::fs::create_dir_all(&config).unwrap();
    std::fs::write(
        config.join("provider.env"),
        "DOCKET_WORKER_LIFECYCLE=invalid\n",
    )
    .unwrap();
    assert!(error(daemon(dir.path())).contains("DOCKET_KERNEL_MODEL_ADDR must be"));
}
