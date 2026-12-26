use docketd::{config::Config, provider_env, serve};
use tokio::signal::unix::{signal, SignalKind};

/// glibc gives each busy thread its own heap (up to eight per core) and keeps what a question freed: after questions over
/// 8,000 passages the service held 262 MiB of anonymous memory, 140 MiB with these limits, at the same latency
/// (`docs/development/RUST_PERFORMANCE.md`). Set before any thread starts; the `MALLOC_*` variables still take precedence.
#[cfg(target_env = "gnu")]
fn bound_allocator() {
    const THRESHOLD: libc::c_int = 128 * 1024;
    for (variable, option, value) in [
        ("MALLOC_ARENA_MAX", libc::M_ARENA_MAX, 2),
        ("MALLOC_TRIM_THRESHOLD_", libc::M_TRIM_THRESHOLD, THRESHOLD),
        ("MALLOC_MMAP_THRESHOLD_", libc::M_MMAP_THRESHOLD, THRESHOLD),
    ] {
        if std::env::var_os(variable).is_none() {
            // SAFETY: mallopt only changes allocator settings, and no other thread exists yet.
            unsafe { libc::mallopt(option, value) };
        }
    }
}

#[cfg(not(target_env = "gnu"))]
fn bound_allocator() {}

fn main() {
    // `docketd pdf-check`: the isolated reader of one untrusted PDF, started in a sandbox by this service itself. No
    // configuration, storage or threads.
    if std::env::args().nth(1).as_deref() == Some("pdf-check") {
        docket_knowledge::pdf_helper_main();
        return;
    }
    // `docketd library-backup|library-restore --data DIR`: snapshots of the library the caller names; no service.
    if let Some(name @ ("library-backup" | "library-restore")) = std::env::args().nth(1).as_deref()
    {
        // SAFETY: umask(2) only sets this process's file creation mask.
        unsafe { libc::umask(0o077) };
        std::process::exit(docketd::library_backup::command(
            name,
            std::env::args_os().skip(2),
        ));
    }
    // The service takes no options. Anything unrecognised ends here: starting anyway once opened, and upgraded, a real
    // library for someone who only asked which version this was.
    if let Some(other) = std::env::args_os().nth(1).filter(|a| a != "execute") {
        if other == "--version" || other == "-V" {
            println!("docketd {}", env!("CARGO_PKG_VERSION"));
            return;
        }
        eprintln!("docketd takes no options; it is started by ./docket or the desktop launcher.");
        std::process::exit(2);
    }
    if let Ok(program) = std::env::current_exe() {
        docket_knowledge::use_pdf_helper(program);
    }
    // The library, its database, indexes and copies, the logs and the socket are their owner's alone, whatever umask
    // the service was started with. Children (the worker, imports, helpers) inherit it.
    // SAFETY: umask(2) only sets this process's file creation mask.
    unsafe { libc::umask(0o077) };
    bound_allocator();
    // Before the runtime: nothing else may be reading the environment while it is written. `execute` is a child of the
    // worker, which was given these settings already.
    if std::env::args_os().nth(1).is_none() {
        provider_env::load();
    }
    run();
}

/// The deepest turns (a web lookup, in a debug build) overflow tokio's 2 MB thread stacks and abort the service.
const THREAD_STACK: usize = 8 << 20;

fn run() {
    tokio::runtime::Builder::new_multi_thread()
        .enable_all()
        .thread_stack_size(THREAD_STACK)
        .build()
        .expect("the async runtime")
        .block_on(service());
}

async fn service() {
    // `docketd execute`: the Rust execution core over stdin/stdout, started by the Python worker. No daemon, no storage.
    if std::env::args().nth(1).as_deref() == Some("execute") {
        if let Err(e) = docket_core::serve::run(std::io::stdin().lock(), std::io::stdout().lock()) {
            eprintln!("docketd execute: {e}");
            std::process::exit(1);
        }
        return;
    }
    tracing_subscriber::fmt()
        .with_env_filter(
            tracing_subscriber::EnvFilter::try_from_env("DOCKET_LOG")
                .unwrap_or_else(|_| tracing_subscriber::EnvFilter::new("info,lance=warn")),
        )
        .with_writer(std::io::stderr)
        .init();
    let cfg = match Config::from_env() {
        Ok(c) => c,
        Err(e) => {
            eprintln!("docketd: {e}");
            std::process::exit(2);
        }
    };
    let shutdown = async {
        let (Ok(mut term), Ok(mut int)) = (
            signal(SignalKind::terminate()),
            signal(SignalKind::interrupt()),
        ) else {
            std::future::pending::<()>().await;
            return;
        };
        tokio::select! { _ = term.recv() => {}, _ = int.recv() => {} }
    };
    if let Err(e) = serve(cfg, shutdown).await {
        eprintln!("docketd: {e}");
        std::process::exit(1);
    }
}
