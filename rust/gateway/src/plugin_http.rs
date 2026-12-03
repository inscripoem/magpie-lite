//! Connect the blocking plugin host to the asynchronous HTTP transport.

use crate::plugin_host::{Cancellation, HostClient, HostError};
use crate::server::{plugin_body, ResponseBody};
use serde_json::Value;
use std::collections::BTreeMap;
use std::error::Error;
use std::fmt;
use std::time::Duration;

pub struct PluginReply {
    pub status: u16,
    pub headers: BTreeMap<String, String>,
    pub body: ResponseBody,
}

#[derive(Debug)]
pub enum ForwardError {
    Host(HostError),
    Worker(tokio::task::JoinError),
}

impl fmt::Display for ForwardError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Self::Host(error) => error.fmt(f),
            Self::Worker(error) => write!(f, "plugin request worker failed: {error}"),
        }
    }
}

impl Error for ForwardError {
    fn source(&self) -> Option<&(dyn Error + 'static)> {
        match self {
            Self::Host(error) => Some(error),
            Self::Worker(error) => Some(error),
        }
    }
}

struct CancelOnDrop(Option<Cancellation>);

impl Drop for CancelOnDrop {
    fn drop(&mut self) {
        if let Some(cancellation) = self.0.take() {
            cancellation.cancel();
        }
    }
}

/// Begin a host fetch without blocking the HTTP executor. Dropping this future
/// cancels admission or a pending response; after the head arrives, dropping
/// the returned body cancels an unfinished response stream.
pub async fn fetch(
    client: HostClient,
    params: Value,
    timeout: Duration,
) -> Result<PluginReply, ForwardError> {
    let cancellation = client.request_cancellation();
    let mut guard = CancelOnDrop(Some(cancellation.clone()));
    let response = tokio::task::spawn_blocking(move || {
        client
            .begin_fetch_cancellable(params, timeout, cancellation)?
            .wait_head()
    })
    .await
    .map_err(ForwardError::Worker)?
    .map_err(ForwardError::Host)?;

    let reply = PluginReply {
        status: response.status,
        headers: response.headers,
        body: plugin_body(response.body),
    };
    guard.0.take();
    Ok(reply)
}
