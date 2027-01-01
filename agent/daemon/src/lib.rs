//! `docketd`: the always-on local service. It supervises the Python worker and
//! exposes a small JSON API on a Unix domain socket (no TCP listener).

pub mod api;
pub mod config;
pub mod effective_config;
pub mod health;
pub mod imports;
pub mod inference;
pub mod ingest;
pub mod kernel;
pub mod library_backup;
pub mod library_reads;
mod library_writes;
mod lines;
pub mod models_api;
pub mod provider_env;
pub mod query;
#[cfg(unix)]
pub mod socket;
#[cfg(windows)]
#[path = "socket_windows.rs"]
pub mod socket;
pub mod tasks;
pub mod worker;

use std::future::Future;
use tokio::sync::watch;
use tracing::info;

/// Bind the socket, run the API and the worker supervisor until `shutdown`
/// completes, then stop the worker and remove the socket.
pub async fn serve(
    cfg: config::Config,
    shutdown: impl Future<Output = ()> + Send + 'static,
) -> std::io::Result<()> {
    let kernel = kernel::KernelConfig::from_env().map_err(std::io::Error::other)?;
    serve_with(cfg, kernel, shutdown).await
}

/// `serve` with the experimental kernel chosen by the caller instead of the environment.
pub async fn serve_with(
    cfg: config::Config,
    kernel: Option<kernel::KernelConfig>,
    shutdown: impl Future<Output = ()> + Send + 'static,
) -> std::io::Result<()> {
    serve_with_execution(cfg, kernel, None, shutdown).await
}

/// `serve_with`, with the document engine chosen by the caller too (end-to-end tests give it an in-memory library).
pub async fn serve_with_execution(
    cfg: config::Config,
    kernel: Option<kernel::KernelConfig>,
    execution: Option<query::QueryExecution>,
    shutdown: impl Future<Output = ()> + Send + 'static,
) -> std::io::Result<()> {
    let listener = socket::bind(&cfg.socket, cfg.socket_is_default)?;
    let (stop_tx, stop_rx) = watch::channel(false);
    let (handle, sup) = worker::WorkerHandle::spawn(&cfg, stop_rx.clone());
    let mut state = api::AppState::new(&cfg, handle);
    if let Some(execution) = execution {
        state = state.with_execution(execution);
    }
    if let Some(k) = kernel {
        state = state.with_kernel(k)?;
        info!(target: "docketd", "experimental agent kernel enabled");
    }
    let health = state.spawn_health(&cfg, stop_rx.clone());
    let registry = state.registry();
    let imports = state.imports();
    {
        let recover = imports.clone();
        // Taken here, before the first request can be served.
        let held = recover.hold_for_recovery();
        tokio::spawn(async move {
            recover.recover_on_start().await;
            drop(held);
        });
    }
    let app = api::router(state);
    info!(target: "docketd", socket = %cfg.socket.display(), "listening");
    // On shutdown, cancel running tasks first (the worker is still supervised,
    // so it is terminated cleanly), wait briefly for them to finish, and only
    // then let the server drain its connections.
    let shutdown = async move {
        shutdown.await;
        registry.cancel_all(docket_proto::task::CancelSource::Shutdown);
        imports.shutdown(std::time::Duration::from_secs(10)).await;
        registry
            .wait_all_finished(std::time::Duration::from_secs(10))
            .await;
    };
    let result = axum::serve(socket::OwnerOnly::new(listener), app)
        .with_graceful_shutdown(shutdown)
        .await;
    let _ = stop_tx.send(true);
    let _ = health.await;
    let _ = sup.await;
    let _ = std::fs::remove_file(&cfg.socket);
    info!(target: "docketd", "stopped");
    result
}
