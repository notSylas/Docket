//! The private channel between the daemon and the window it starts: the child is this test program itself.
#![cfg(feature = "tokio")]
use docket_platform::ipc;
use std::io::{Read, Write};
use std::process::Command;
use tokio::io::{AsyncReadExt, AsyncWriteExt};

#[test]
fn the_child_that_was_started_gets_the_channel() {
    if std::env::var_os("DOCKET_CHANNEL_CHILD").is_some() {
        let mut stream = ipc::adopt_channel().expect("a channel");
        assert!(ipc::adopt_channel().is_none(), "it is taken once");
        stream.write_all(b"ready\n").unwrap();
        let mut answer = [0u8; 2];
        stream.read_exact(&mut answer).unwrap();
        assert_eq!(&answer, b"ok");
        return;
    }
    let runtime = tokio::runtime::Builder::new_current_thread()
        .enable_all()
        .build()
        .unwrap();
    runtime.block_on(async {
        let mut command = Command::new(std::env::current_exe().unwrap());
        command
            .args(["--exact", "the_child_that_was_started_gets_the_channel"])
            .env("DOCKET_CHANNEL_CHILD", "1");
        let pending = ipc::child_channel(&mut command).unwrap();
        let mut child = command.spawn().unwrap();
        let mut channel = pending.connect(child.id()).await.unwrap();
        let mut hello = [0u8; 6];
        channel.read_exact(&mut hello).await.unwrap();
        assert_eq!(&hello, b"ready\n");
        channel.write_all(b"ok").await.unwrap();
        assert!(child.wait().unwrap().success());
    });
}
