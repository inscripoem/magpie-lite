//! HTTP/1 transport for the gateway. Request and response bodies stay streamed.

use bytes::Bytes;
use http_body_util::combinators::UnsyncBoxBody;
use hyper::body::{Body, Frame, Incoming};
use hyper::server::conn::http1;
use hyper::service::service_fn;
use hyper::{Request, Response};
use hyper_util::rt::TokioIo;
use std::convert::Infallible;
use std::error::Error;
use std::future::Future;
use std::io;
use std::pin::Pin;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Arc;
use std::task::{Context, Poll};
use std::time::Duration;
use tokio::net::TcpListener;
use tokio::sync::{mpsc, watch};
use tokio::task::JoinSet;

pub type BodyError = Box<dyn Error + Send + Sync>;
pub type ResponseBody = UnsyncBoxBody<Bytes, BodyError>;

struct ReaderBody {
    chunks: mpsc::Receiver<io::Result<Bytes>>,
    finished: Arc<AtomicBool>,
    cancel: Option<Box<dyn FnOnce() + Send>>,
}

impl Body for ReaderBody {
    type Data = Bytes;
    type Error = BodyError;

    fn poll_frame(
        mut self: Pin<&mut Self>,
        cx: &mut Context<'_>,
    ) -> Poll<Option<Result<Frame<Bytes>, BodyError>>> {
        self.chunks.poll_recv(cx).map(|item| {
            item.map(|result| {
                result
                    .map(Frame::data)
                    .map_err(|error| Box::new(error) as BodyError)
            })
        })
    }
}

impl Drop for ReaderBody {
    fn drop(&mut self) {
        if !self.finished.load(Ordering::Acquire) {
            if let Some(cancel) = self.cancel.take() {
                cancel();
            }
        }
    }
}

/// Bridge a blocking plugin stream into HTTP with at most two queued chunks.
/// `cancel` must wake a pending read, so a disconnected client does not leave
/// the plugin request or its reader thread running.
pub fn body_from_reader<R, C>(mut reader: R, cancel: C) -> ResponseBody
where
    R: io::Read + Send + 'static,
    C: FnOnce() + Send + 'static,
{
    use http_body_util::BodyExt;

    let (sender, chunks) = mpsc::channel(2);
    let finished = Arc::new(AtomicBool::new(false));
    let reader_finished = Arc::clone(&finished);
    tokio::task::spawn_blocking(move || {
        let mut buffer = vec![0; 16 << 10];
        loop {
            match reader.read(&mut buffer) {
                Ok(0) => break,
                Ok(n) => {
                    if sender
                        .blocking_send(Ok(Bytes::copy_from_slice(&buffer[..n])))
                        .is_err()
                    {
                        break;
                    }
                }
                Err(error) if error.kind() == io::ErrorKind::Interrupted => continue,
                Err(error) => {
                    let _ = sender.blocking_send(Err(error));
                    break;
                }
            }
        }
        reader_finished.store(true, Ordering::Release);
    });
    ReaderBody {
        chunks,
        finished,
        cancel: Some(Box::new(cancel)),
    }
    .boxed_unsync()
}

/// Forward a Bun-host response without collecting it in the gateway. If the
/// HTTP client disconnects, cancel the matching host call and wake its reader.
pub fn plugin_body(body: crate::plugin_host::FetchBody) -> ResponseBody {
    let cancellation = body.cancellation();
    body_from_reader(body, move || cancellation.cancel())
}

/// Serve requests until `shutdown` resolves, then allow in-flight responses to
/// finish for at most `drain`. Dropping a disconnected response drops its body
/// so the producer can cancel the corresponding plugin call.
pub async fn serve<H, F, S>(
    listener: TcpListener,
    handler: H,
    shutdown: S,
    drain: Duration,
) -> io::Result<()>
where
    H: Fn(Request<Incoming>) -> F + Send + Sync + 'static,
    F: Future<Output = Response<ResponseBody>> + Send + 'static,
    S: Future<Output = ()>,
{
    let handler = Arc::new(handler);
    let (stop, _) = watch::channel(false);
    let mut connections = JoinSet::new();
    tokio::pin!(shutdown);
    let accept_result = loop {
        tokio::select! {
            _ = &mut shutdown => break Ok(()),
            accepted = listener.accept() => {
                let (socket, _) = match accepted {
                    Ok(value) => value,
                    Err(error) => break Err(error),
                };
                let handler = Arc::clone(&handler);
                let mut stopping = stop.subscribe();
                connections.spawn(async move {
                    let service = service_fn(move |request| {
                        let handler = Arc::clone(&handler);
                        async move { Ok::<_, Infallible>(handler(request).await) }
                    });
                    let connection = http1::Builder::new()
                        .serve_connection(TokioIo::new(socket), service)
                        .with_upgrades();
                    tokio::pin!(connection);
                    tokio::select! {
                        _ = &mut connection => {},
                        _ = stopping.changed() => {
                            connection.as_mut().graceful_shutdown();
                            let _ = connection.await;
                        }
                    }
                });
            }
            _ = connections.join_next(), if !connections.is_empty() => {},
        }
    };
    drop(listener);
    let _ = stop.send(true);
    if tokio::time::timeout(drain, async {
        while connections.join_next().await.is_some() {}
    })
    .await
    .is_err()
    {
        connections.abort_all();
        while connections.join_next().await.is_some() {}
        return Err(io::Error::new(
            io::ErrorKind::TimedOut,
            "gateway drain timed out",
        ));
    }
    accept_result
}
