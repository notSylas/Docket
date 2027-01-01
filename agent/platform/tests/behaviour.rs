//! The same behaviour is expected on every system. These run on Linux, and on Windows (or Wine).
use docket_platform::{fsx, ipc, lock, process, sys};
use std::fs::{self, OpenOptions};
use std::io::{Read, Write};
use std::path::PathBuf;
use std::process::{Command, Stdio};
use std::time::{Duration, Instant};

fn scratch(name: &str) -> PathBuf {
    let dir = std::env::temp_dir().join(format!("docket-platform-{name}-{}", std::process::id()));
    let _ = fs::remove_dir_all(&dir);
    fsx::make_private_dir(&dir).unwrap();
    dir
}

#[test]
fn a_local_connection_carries_bytes_times_out_and_shuts_down() {
    let dir = scratch("ipc");
    let path = dir.join("d.sock");
    assert!(!ipc::answers(&path), "nothing listens yet");
    let listener = ipc::Listener::bind(&path).unwrap();
    let server = std::thread::spawn(move || {
        let (mut stream, _) = listener.accept().unwrap();
        let mut got = [0u8; 4];
        stream.read_exact(&mut got).unwrap();
        stream.write_all(&got).unwrap();
        // Say nothing more until the client has given up.
        let mut rest = Vec::new();
        let _ = stream.read_to_end(&mut rest);
        rest
    });
    let mut client = ipc::Stream::connect(&path).unwrap();
    client.write_all(b"ping").unwrap();
    let mut back = [0u8; 4];
    client.read_exact(&mut back).unwrap();
    assert_eq!(&back, b"ping");

    client
        .set_read_timeout(Some(Duration::from_millis(200)))
        .unwrap();
    let started = Instant::now();
    let error = client.read(&mut back).unwrap_err();
    assert!(
        matches!(
            error.kind(),
            std::io::ErrorKind::TimedOut | std::io::ErrorKind::WouldBlock
        ),
        "{error:?}"
    );
    assert!(started.elapsed() >= Duration::from_millis(150));

    // A shutdown from a clone ends a read that is waiting.
    client.set_read_timeout(None).unwrap();
    let other = client.try_clone().unwrap();
    let stopper = std::thread::spawn(move || {
        std::thread::sleep(Duration::from_millis(200));
        other.shutdown(std::net::Shutdown::Both).unwrap();
    });
    assert_eq!(client.read(&mut back).unwrap_or(0), 0);
    stopper.join().unwrap();
    drop(client);
    assert_eq!(server.join().unwrap(), b"");
    let _ = fs::remove_dir_all(&dir);
}

#[test]
fn one_holder_at_a_time_and_the_text_stays_readable() {
    let dir = scratch("lock");
    let path = dir.join("writer.lock");
    let open = || {
        OpenOptions::new()
            .read(true)
            .write(true)
            .create(true)
            .truncate(false)
            .open(&path)
            .unwrap()
    };
    let mut first = open();
    assert!(lock::try_exclusive(&first).unwrap());
    first.write_all(b"{\"pid\":1}").unwrap();
    let second = open();
    assert!(!lock::try_exclusive(&second).unwrap());
    assert!(!lock::try_shared(&second).unwrap());
    // Others read who holds it while it is held.
    assert_eq!(fs::read_to_string(&path).unwrap(), "{\"pid\":1}");
    lock::unlock(&first).unwrap();
    assert!(lock::try_exclusive(&second).unwrap());
    let _ = fs::remove_dir_all(&dir);
}

#[test]
fn files_are_identified_and_publishing_does_not_replace() {
    let dir = scratch("fs");
    let (a, b) = (dir.join("a"), dir.join("b"));
    fs::write(&a, b"a").unwrap();
    fs::write(&b, b"b").unwrap();
    assert_ne!(
        fsx::path_identity(&a).unwrap(),
        fsx::path_identity(&b).unwrap()
    );
    let opened = fsx::open_nofollow(&a).unwrap();
    assert_eq!(
        fsx::identity(&opened).unwrap(),
        (fsx::path_identity(&a).unwrap(), 1)
    );
    assert_eq!(
        fs::canonicalize(fsx::path_of(&opened).unwrap()).unwrap(),
        fs::canonicalize(&a).unwrap()
    );
    assert!(
        fsx::rename_noreplace(&a, &b).is_err(),
        "an existing name is not replaced"
    );
    assert_eq!(fs::read(&b).unwrap(), b"b");
    drop(opened);
    fsx::rename_noreplace(&a, &dir.join("c")).unwrap();
    assert!(fsx::owned_by_me(&b).unwrap());
    let _ = fs::remove_dir_all(&dir);
}

fn sleeper() -> Command {
    let mut command = if cfg!(windows) {
        let mut c = Command::new("ping");
        c.args(["-n", "60", "127.0.0.1"]);
        c
    } else {
        let mut c = Command::new("sleep");
        c.arg("60");
        c
    };
    command
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::null());
    command
}

#[test]
fn a_group_is_stopped_as_a_whole() {
    let mut command = sleeper();
    process::new_group(&mut command);
    let mut child = command.spawn().unwrap();
    process::adopt(&child).unwrap();
    assert!(process::alive(child.id()));
    assert!(process::group_alive(child.id()));
    process::kill_group(child.id());
    let started = Instant::now();
    while child.try_wait().unwrap().is_none() {
        assert!(started.elapsed() < Duration::from_secs(5), "still running");
        std::thread::sleep(Duration::from_millis(20));
    }
}

#[test]
fn the_machine_can_be_asked() {
    let (total, available) = sys::memory().expect("memory");
    assert!(total > 1 << 28 && available <= total);
    let (mut a, mut b) = ([0u8; 16], [0u8; 16]);
    sys::random(&mut a).unwrap();
    sys::random(&mut b).unwrap();
    assert_ne!(a, b);
}

#[test]
fn an_opened_file_is_the_one_named() {
    let dir = scratch("same-path");
    let real = fs::canonicalize(&dir).unwrap();
    let file = real.join("a.txt");
    fs::write(&file, b"x").unwrap();
    // The spelling a program is given need not be the canonical one.
    let plain = std::path::PathBuf::from(file.to_string_lossy().trim_start_matches(r"\\?\"));
    let opened = fs::File::open(&plain).unwrap();
    let at = fsx::path_of(&opened).unwrap();
    assert!(fsx::same_path(&at, &plain), "{at:?} {plain:?}");
    assert!(fsx::same_path(&at, &file), "{at:?} {file:?}");
    assert!(!fsx::same_path(&at, &real.join("b.txt")));
}
