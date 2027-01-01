//! Spike for the Windows window: which address does the bundled page load from, and does an inherited approval pipe stay
//! in the window process instead of leaking to WebView2's or any other child?
//!
//! One program, two roles. With no handle in the environment it is the daemon stand-in: it makes two anonymous pipes and
//! starts itself with exactly the child ends inherited. The child is the window stand-in: it stops further inheritance,
//! opens a web view, starts another child of its own, then closes its end. If nothing else holds that end, the parent
//! sees end-of-file while everything is still running. `--keep-inherit` is the control and should see no end-of-file.

#[cfg(not(windows))]
fn main() {
    eprintln!("this spike runs on Windows only");
}

#[cfg(windows)]
fn main() {
    match std::env::var("DOCKET_SPIKE_HANDLES") {
        Ok(handles) => win::window(&handles),
        Err(_) => win::daemon(),
    }
}

#[cfg(windows)]
mod win {
    use std::fs::File;
    use std::io::{BufRead, BufReader, Write};
    use std::os::windows::io::FromRawHandle;
    use std::ptr::{null, null_mut};
    use std::sync::{mpsc, Mutex};
    use std::time::Duration;
    use tauri::webview::PageLoadEvent;
    use windows_sys::Win32::Foundation::{SetHandleInformation, HANDLE, HANDLE_FLAG_INHERIT, WAIT_TIMEOUT};
    use windows_sys::Win32::System::Pipes::CreatePipe;
    use windows_sys::Win32::System::Threading::{
        CreateProcessW, DeleteProcThreadAttributeList, InitializeProcThreadAttributeList, TerminateProcess,
        UpdateProcThreadAttribute, WaitForSingleObject, EXTENDED_STARTUPINFO_PRESENT, PROCESS_INFORMATION,
        PROC_THREAD_ATTRIBUTE_HANDLE_LIST, STARTUPINFOEXW,
    };

    fn inheritable(handle: HANDLE, on: bool) {
        let value = if on { HANDLE_FLAG_INHERIT } else { 0 };
        // SAFETY: a flag on a handle this process owns.
        assert!(
            unsafe { SetHandleInformation(handle, HANDLE_FLAG_INHERIT, value) } != 0,
            "SetHandleInformation"
        );
    }

    /// (read end, write end), neither inheritable.
    fn pipe() -> (HANDLE, HANDLE) {
        let (mut read, mut write) = (null_mut(), null_mut());
        // SAFETY: two out-pointers to local handles.
        assert!(
            unsafe { CreatePipe(&mut read, &mut write, null(), 0) } != 0,
            "CreatePipe"
        );
        (read, write)
    }

    fn file(handle: HANDLE) -> File {
        // SAFETY: ownership of an open handle passes to the file, which closes it.
        unsafe { File::from_raw_handle(handle as _) }
    }

    pub fn daemon() {
        let keep = std::env::args().any(|a| a == "--keep-inherit");
        let (child_read, parent_write) = pipe();
        let (parent_read, child_write) = pipe();
        let handles = [child_read, child_write];
        handles.iter().for_each(|h| inheritable(*h, true));
        std::env::set_var(
            "DOCKET_SPIKE_HANDLES",
            format!("{},{}", child_read as usize, child_write as usize),
        );
        if keep {
            std::env::set_var("DOCKET_SPIKE_KEEP", "1");
        }

        let program = std::env::current_exe().expect("own path");
        let mut command: Vec<u16> = format!("\"{}\"", program.display()).encode_utf16().chain([0]).collect();
        let mut size = 0;
        // SAFETY: the usual two-call sizing of an attribute list, then one attribute pointing at `handles`, which outlives
        // the process creation. All other pointers are to local values or null.
        let process = unsafe {
            InitializeProcThreadAttributeList(null_mut(), 1, 0, &mut size);
            let mut buffer = vec![0usize; size.div_ceil(std::mem::size_of::<usize>())];
            let list = buffer.as_mut_ptr().cast();
            assert!(
                InitializeProcThreadAttributeList(list, 1, 0, &mut size) != 0,
                "attribute list"
            );
            assert!(
                UpdateProcThreadAttribute(
                    list,
                    0,
                    PROC_THREAD_ATTRIBUTE_HANDLE_LIST as usize,
                    handles.as_ptr().cast(),
                    std::mem::size_of_val(&handles),
                    null_mut(),
                    null(),
                ) != 0,
                "handle list"
            );
            let mut startup: STARTUPINFOEXW = std::mem::zeroed();
            startup.StartupInfo.cb = std::mem::size_of::<STARTUPINFOEXW>() as u32;
            startup.lpAttributeList = list;
            let mut info: PROCESS_INFORMATION = std::mem::zeroed();
            let started = CreateProcessW(
                null(),
                command.as_mut_ptr(),
                null(),
                null(),
                1,
                EXTENDED_STARTUPINFO_PRESENT,
                null(),
                null(),
                &startup.StartupInfo,
                &mut info,
            );
            DeleteProcThreadAttributeList(list);
            assert!(started != 0, "CreateProcessW: {}", std::io::Error::last_os_error());
            info.hProcess
        };
        drop(file(child_read));
        drop(file(child_write));

        let (send, receive) = mpsc::channel();
        let from_child = file(parent_read);
        std::thread::spawn(move || {
            for line in BufReader::new(from_child).lines().map_while(Result::ok) {
                let _ = send.send(Some(line));
            }
            let _ = send.send(None);
        });

        let mut report = vec![format!("keep_inherit={keep}")];
        let mut closing = false;
        let end_of_file = loop {
            let wait = Duration::from_secs(if closing { 5 } else { 60 });
            match receive.recv_timeout(wait) {
                Ok(Some(line)) => {
                    closing |= line == "closing";
                    report.push(line);
                }
                Ok(None) => break closing,
                Err(_) => break false,
            }
        };
        // SAFETY: the process handle returned above, for a process this program started and may stop.
        let alive = unsafe { WaitForSingleObject(process, 0) } == WAIT_TIMEOUT;
        report.push(format!("page_reported={closing}"));
        report.push(format!("window_still_running={alive}"));
        report.push(format!("pipe_closed_while_running={}", end_of_file && alive));
        // SAFETY: as above.
        unsafe { TerminateProcess(process, 0) };
        drop(file(parent_write));

        let text = report.join("\n") + "\n";
        print!("{text}");
        let name = if keep { "window-control.txt" } else { "window.txt" };
        let folder = std::path::Path::new(env!("CARGO_MANIFEST_DIR"))
            .join("..")
            .join("results");
        std::fs::create_dir_all(&folder).expect("results folder");
        std::fs::write(folder.join(name), text).expect("write results");
    }

    pub fn window(handles: &str) {
        let mut parts = handles
            .split(',')
            .map(|p| p.parse::<usize>().expect("handle") as HANDLE);
        let (read, write) = (parts.next().expect("read end"), parts.next().expect("write end"));
        std::env::remove_var("DOCKET_SPIKE_HANDLES");
        // First thing, before any thread or child exists: nothing started from here may inherit the channel.
        if std::env::var_os("DOCKET_SPIKE_KEEP").is_none() {
            inheritable(read, false);
            inheritable(write, false);
        }
        let _keep_open = file(read);
        let channel = std::sync::Arc::new(Mutex::new(Some(file(write))));

        let navigations = std::sync::Arc::clone(&channel);
        let loaded = std::sync::Arc::clone(&channel);
        tauri::Builder::default()
            .setup(move |app| {
                tauri::WebviewWindowBuilder::new(app, "main", tauri::WebviewUrl::App("index.html".into()))
                    .on_navigation(move |url| {
                        if let Some(out) = navigations.lock().expect("channel").as_mut() {
                            let today = url.scheme() == "tauri" && url.host_str() == Some("localhost");
                            let _ = writeln!(out, "navigation={url} allowed_by_current_rule={today}");
                        }
                        true
                    })
                    .on_page_load(move |_, page| {
                        if page.event() != PageLoadEvent::Finished {
                            return;
                        }
                        let Some(mut out) = loaded.lock().expect("channel").take() else {
                            return;
                        };
                        // A child of the kind that does inherit whatever is inheritable.
                        let helper = std::env::var("SystemRoot").unwrap_or_else(|_| r"C:\Windows".into());
                        let helper = std::process::Command::new(format!(r"{helper}\System32\ping.exe"))
                            .args(["-n", "15", "127.0.0.1"])
                            .stdout(std::process::Stdio::null())
                            .spawn();
                        let _ = writeln!(out, "loaded={}", page.url());
                        let _ = writeln!(out, "helper_started={}", helper.is_ok());
                        let _ = writeln!(out, "closing");
                        // `out` drops here: the window's only writer closes while the web view stays open.
                    })
                    .build()?;
                let handle = app.handle().clone();
                std::thread::spawn(move || {
                    std::thread::sleep(Duration::from_secs(45));
                    handle.exit(0);
                });
                Ok(())
            })
            .run(tauri::generate_context!())
            .expect("window");
    }
}
