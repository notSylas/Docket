//! Start and stop the service where the bash launcher does not run: Windows and macOS (it works on Linux too).
//!
//! Only the base application: documents, questions and the read-only assistant, on a model server on this computer.
//! Voice, the browser, computer control and actions are not started here.

use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};
use std::time::{Duration, Instant};

use docket_platform::{ipc, places};

#[derive(Default)]
pub struct Options {
    pub data: Option<PathBuf>,
    pub python: Option<PathBuf>,
    pub root: Option<PathBuf>,
}

impl Options {
    fn data(&self) -> Result<PathBuf, String> {
        let data = self
            .data
            .clone()
            .or_else(|| std::env::var_os("DOCKET_DATA_DIR").map(PathBuf::from))
            .or_else(|| places::library_dir(&|name| std::env::var_os(name)))
            .ok_or("no home folder; name the library with --data")?;
        std::path::absolute(&data).map_err(|e| format!("{}: {e}", data.display()))
    }

    /// Where the service of this library listens.
    pub fn socket(&self) -> Option<String> {
        let path = self.data().ok()?.join(".kernel").join("d.sock");
        path.to_str().map(String::from)
    }

    /// The folder holding `config/` and the Python sources: named, or above this program.
    fn root(&self) -> Result<PathBuf, String> {
        let named = self
            .root
            .clone()
            .or_else(|| std::env::var_os("DOCKET_ROOT").map(PathBuf::from));
        let found = named.or_else(|| {
            let exe = std::env::current_exe().ok()?;
            exe.ancestors()
                .find(|d| d.join("config/kernel-settings.json").is_file())
                .map(Path::to_path_buf)
        });
        let root = found.ok_or("cannot find the Docket files; name their folder with --root")?;
        std::path::absolute(&root).map_err(|e| format!("{}: {e}", root.display()))
    }

    /// The worker's interpreter. Never one found on PATH.
    fn python(&self, root: &Path) -> Result<PathBuf, String> {
        let named = self
            .python
            .clone()
            .or_else(|| std::env::var_os("DOCKET_WORKER_PYTHON").map(PathBuf::from));
        let candidates = match named {
            Some(path) => vec![path],
            None if cfg!(windows) => vec![
                root.join("python/python.exe"),
                root.join(".venv-docket/Scripts/python.exe"),
            ],
            None => vec![
                root.join("python/bin/python3"),
                root.join(".venv-docket/bin/python"),
            ],
        };
        candidates
            .into_iter()
            .find(|p| p.is_file())
            .ok_or_else(|| "no Python for the document worker; name it with --python".into())
    }
}

/// The model server's address, which this launcher requires to be this computer.
fn model_server() -> Result<(String, String), String> {
    let url = ["DOCKET_INFERENCE_HOST", "OLLAMA_HOST"]
        .iter()
        .find_map(|name| std::env::var(name).ok().filter(|v| !v.trim().is_empty()))
        .unwrap_or_else(|| "http://127.0.0.1:11434".into());
    let address = url
        .trim()
        .trim_start_matches("http://")
        .trim_end_matches('/')
        .to_string();
    let host = address.rsplit_once(':').map_or("", |(host, _)| host);
    if host != "127.0.0.1" && host != "localhost" {
        return Err(format!(
            "the model server {url} is not this computer. This launcher only uses a local one, such as Ollama on \
             127.0.0.1:11434 or a tunnel to it"
        ));
    }
    let address = address.replacen("localhost", "127.0.0.1", 1);
    Ok((format!("http://{address}"), address))
}

fn answering(socket: &Path) -> bool {
    docket_proto::client::get(socket, "/v1/status", Duration::from_secs(2))
        .is_ok_and(|r| r.status == 200)
}

pub fn start(options: &Options) -> Result<(), String> {
    let (root, data) = (options.root()?, options.data()?);
    let python = options.python(&root)?;
    let daemon = std::env::current_exe()
        .map_err(|e| e.to_string())?
        .with_file_name(format!("docketd{}", std::env::consts::EXE_SUFFIX));
    if !daemon.is_file() {
        return Err(format!("the service is missing: {}", daemon.display()));
    }
    let (url, address) = model_server()?;
    let run = data.join(".kernel");
    let socket = run.join("d.sock");
    // A Unix socket path has a fixed limit.
    if cfg!(unix) && socket.as_os_str().len() > 103 {
        return Err("the library path is too long for a socket; use a shorter --data".into());
    }
    if ipc::answers(&socket) {
        println!("already running for {}", data.display());
        return Ok(());
    }
    let fail = |e: std::io::Error| format!("{}: {e}", run.display());
    // A new library is private to its owner.
    if !data.exists() {
        std::fs::create_dir_all(&data).map_err(fail)?;
        docket_platform::fsx::protect_dir(&data).map_err(fail)?;
    }
    std::fs::create_dir_all(&run).map_err(fail)?;
    docket_platform::fsx::protect_dir(&run).map_err(fail)?;

    let log_path = run.join("docketd.log");
    // Keep the log of the previous run: a restart must not erase what explains a crash.
    let _ = std::fs::rename(&log_path, run.join("docketd.log.1"));
    let log = std::fs::File::create(&log_path).map_err(fail)?;

    let mut command = Command::new(&daemon);
    for (name, _) in std::env::vars_os() {
        if name.to_string_lossy().starts_with("DOCKET_") {
            command.env_remove(name);
        }
    }
    let settings = root.join("config/kernel-settings.json");
    command.envs(crate::settings::environment(&settings.to_string_lossy())?);
    let words = |rest: &[&str]| {
        let mut words = vec![python.display().to_string()];
        words.extend(rest.iter().map(|w| w.to_string()));
        serde_json::to_string(&words).map_err(|e| e.to_string())
    };
    let worker = root.join("scripts/alpha/worker.py");
    let sources = std::env::join_paths([root.join("agent/python/src"), root.join("scripts/alpha")])
        .map_err(|e| e.to_string())?;
    command
        .env("DOCKET_DATA_DIR", &data)
        .env("DOCKET_SOCKET", &socket)
        .env("DOCKET_NO_HISTORY", "1")
        .env("DOCKET_EMBED_TOKENIZER", "heuristic")
        .env("HF_HUB_OFFLINE", "1")
        .env("TRANSFORMERS_OFFLINE", "1")
        .env("PYTHONPATH", sources)
        .env("PYTHONUTF8", "1")
        .env("OLLAMA_HOST", &url)
        .env("DOCKET_INFERENCE_HOST", &url)
        .env("DOCKET_ALLOW_REMOTE_INFERENCE", "false")
        .env("DOCKET_ALLOW_INSECURE_REMOTE_INFERENCE", "false")
        .env("DOCKET_ALLOW_REMOTE_PLANNER", "false")
        .env("DOCKET_KERNEL", "on")
        .env("DOCKET_KERNEL_DIR", run.join("records"))
        .env("DOCKET_KERNEL_INTERPRET", "on")
        .env("DOCKET_KERNEL_MODEL_ADDR", &address)
        .env("DOCKET_KERNEL_EMBED_ADDR", &address)
        .env("DOCKET_QUERY_EXECUTION", "rust")
        .env("DOCKET_WORKER_LIFECYCLE", "on_demand")
        .env("DOCKET_WORKER_CMD", words(&[&worker.to_string_lossy()])?)
        .env("DOCKET_IMPORT_CMD", words(&["-m", "docket", "import-run"])?)
        .env("ALPHA_GEN_LOG", run.join("generations.jsonl"))
        .current_dir(&data)
        .stdin(Stdio::null())
        .stdout(log.try_clone().map_err(fail)?)
        .stderr(log);
    // Its own group: closing this terminal or pressing Ctrl-C here does not stop the service.
    #[cfg(unix)]
    {
        use std::os::unix::process::CommandExt;
        command.process_group(0);
    }
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        const CREATE_NEW_PROCESS_GROUP: u32 = 0x0000_0200;
        const CREATE_NO_WINDOW: u32 = 0x0800_0000;
        command.creation_flags(CREATE_NEW_PROCESS_GROUP | CREATE_NO_WINDOW);
    }
    let mut child = command
        .spawn()
        .map_err(|e| format!("{}: {e}", daemon.display()))?;
    let began = Instant::now();
    while !answering(&socket) {
        let ended = child.try_wait().ok().flatten().is_some();
        if ended || began.elapsed() > Duration::from_secs(60) {
            let _ = child.kill();
            let log = std::fs::read_to_string(&log_path).unwrap_or_default();
            let tail: Vec<&str> = log.lines().rev().take(8).collect();
            return Err(format!(
                "the service did not start (log: {}):\n{}",
                log_path.display(),
                tail.into_iter().rev().collect::<Vec<_>>().join("\n")
            ));
        }
        std::thread::sleep(Duration::from_millis(100));
    }
    println!("running for {}", data.display());
    Ok(())
}

pub fn stop(options: &Options) -> Result<(), String> {
    let socket = PathBuf::from(options.socket().ok_or("no library is named")?);
    let Some(pid) = ipc::server_pid(&socket) else {
        println!("not running");
        return Ok(());
    };
    // Windows has no polite signal for a program without a console. The library survives this: its database and
    // journals are written to be interrupted, and everything the service started ends with it.
    if cfg!(windows) {
        docket_platform::process::kill(pid);
    } else {
        docket_platform::process::terminate(pid);
    }
    let began = Instant::now();
    while ipc::answers(&socket) {
        if began.elapsed() > Duration::from_secs(15) {
            return Err(format!("the service did not exit (process {pid})"));
        }
        std::thread::sleep(Duration::from_millis(100));
    }
    println!("stopped");
    Ok(())
}
