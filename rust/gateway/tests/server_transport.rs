use bytes::Bytes;
use http_body_util::{BodyExt, Full};
use hyper::body::{Body, Frame};
use hyper::Response;
use magpie_lite_gateway::server::{body_from_reader, serve, BodyError, ResponseBody};
use std::convert::Infallible;
use std::io::{self, Read};
use std::pin::Pin;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use std::task::{Context, Poll};
use std::time::Duration;
use tokio::io::{AsyncReadExt, AsyncWriteExt};
use tokio::net::{TcpListener, TcpStream};
use tokio::sync::{mpsc, oneshot};

fn full(bytes: impl Into<Bytes>) -> ResponseBody {
    Full::new(bytes.into())
        .map_err(|never: Infallible| -> BodyError { match never {} })
        .boxed_unsync()
}

#[tokio::test]
async fn receives_chunked_request_without_rewriting_the_body() {
    let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
    let address = listener.local_addr().unwrap();
    let (stop, stopped) = oneshot::channel();
    let server = tokio::spawn(serve(
        listener,
        |request| async move {
            let body = request.into_body().collect().await.unwrap().to_bytes();
            Response::new(full(body))
        },
        async move {
            let _ = stopped.await;
        },
        Duration::from_secs(2),
    ));
    let mut client = TcpStream::connect(address).await.unwrap();
    client.write_all(b"POST /v1/chat/completions HTTP/1.1\r\nHost: localhost\r\nTransfer-Encoding: chunked\r\nConnection: close\r\n\r\n5\r\nhello\r\n6\r\n world\r\n0\r\n\r\n").await.unwrap();
    let mut response = Vec::new();
    client.read_to_end(&mut response).await.unwrap();
    assert!(response.starts_with(b"HTTP/1.1 200"));
    assert!(response.ends_with(b"hello world"));
    let _ = stop.send(());
    server.await.unwrap().unwrap();
}

struct ChannelBody(mpsc::Receiver<Bytes>);

impl Body for ChannelBody {
    type Data = Bytes;
    type Error = Infallible;

    fn poll_frame(
        mut self: Pin<&mut Self>,
        cx: &mut Context<'_>,
    ) -> Poll<Option<Result<Frame<Bytes>, Infallible>>> {
        self.0
            .poll_recv(cx)
            .map(|chunk| chunk.map(|value| Ok(Frame::data(value))))
    }
}

#[tokio::test]
async fn streams_before_completion_and_drops_body_on_disconnect() {
    let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
    let address = listener.local_addr().unwrap();
    let (stop, stopped) = oneshot::channel();
    let (sender, receiver) = mpsc::channel(1);
    let receiver = Arc::new(Mutex::new(Some(receiver)));
    let server = tokio::spawn(serve(
        listener,
        move |_| {
            let receiver = receiver.lock().unwrap().take().unwrap();
            async move {
                let body = ChannelBody(receiver)
                    .map_err(|never: Infallible| -> BodyError { match never {} })
                    .boxed_unsync();
                Response::new(body)
            }
        },
        async move {
            let _ = stopped.await;
        },
        Duration::from_secs(2),
    ));
    let mut client = TcpStream::connect(address).await.unwrap();
    client
        .write_all(b"GET /stream HTTP/1.1\r\nHost: localhost\r\n\r\n")
        .await
        .unwrap();
    sender
        .send(Bytes::from_static(b"first-event\n"))
        .await
        .unwrap();
    let mut received = Vec::new();
    tokio::time::timeout(Duration::from_secs(2), async {
        while !received
            .windows(b"first-event\n".len())
            .any(|part| part == b"first-event\n")
        {
            let mut buffer = [0; 1024];
            let count = client.read(&mut buffer).await.unwrap();
            assert_ne!(count, 0);
            received.extend_from_slice(&buffer[..count]);
        }
    })
    .await
    .unwrap();
    drop(client);
    tokio::time::timeout(Duration::from_secs(2), sender.closed())
        .await
        .unwrap();
    let _ = stop.send(());
    server.await.unwrap().unwrap();
}

struct BlockingReader(std::sync::mpsc::Receiver<Option<Vec<u8>>>);

impl Read for BlockingReader {
    fn read(&mut self, destination: &mut [u8]) -> io::Result<usize> {
        match self.0.recv().unwrap_or(None) {
            Some(bytes) => {
                destination[..bytes.len()].copy_from_slice(&bytes);
                Ok(bytes.len())
            }
            None => Ok(0),
        }
    }
}

#[tokio::test]
async fn disconnect_cancels_a_blocked_plugin_reader() {
    let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
    let address = listener.local_addr().unwrap();
    let (stop, stopped) = oneshot::channel();
    let (events, reader) = std::sync::mpsc::channel();
    let reader = Arc::new(Mutex::new(Some(reader)));
    let canceled = Arc::new(AtomicBool::new(false));
    let observed = Arc::clone(&canceled);
    let server = tokio::spawn(serve(
        listener,
        move |_| {
            let reader = reader.lock().unwrap().take().unwrap();
            let events = events.clone();
            let canceled = Arc::clone(&canceled);
            async move {
                Response::new(body_from_reader(BlockingReader(reader), move || {
                    canceled.store(true, Ordering::Release);
                    let _ = events.send(None);
                }))
            }
        },
        async move {
            let _ = stopped.await;
        },
        Duration::from_secs(2),
    ));
    let mut client = TcpStream::connect(address).await.unwrap();
    client
        .write_all(b"GET /stream HTTP/1.1\r\nHost: localhost\r\n\r\n")
        .await
        .unwrap();
    // The headers arrive while the plugin reader is blocked waiting for data.
    let mut headers = [0; 1024];
    let count = tokio::time::timeout(Duration::from_secs(2), client.read(&mut headers))
        .await
        .unwrap()
        .unwrap();
    assert!(headers[..count].starts_with(b"HTTP/1.1 200"));
    drop(client);
    tokio::time::timeout(Duration::from_secs(2), async {
        while !observed.load(Ordering::Acquire) {
            tokio::time::sleep(Duration::from_millis(10)).await;
        }
    })
    .await
    .unwrap();
    let _ = stop.send(());
    server.await.unwrap().unwrap();
}

struct OnDrop(Arc<AtomicBool>);

impl Drop for OnDrop {
    fn drop(&mut self) {
        self.0.store(true, Ordering::Release);
    }
}

#[tokio::test]
async fn disconnect_before_response_drops_the_pending_handler() {
    let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
    let address = listener.local_addr().unwrap();
    let (stop, stopped) = oneshot::channel();
    let started = Arc::new(AtomicBool::new(false));
    let dropped = Arc::new(AtomicBool::new(false));
    let handler_started = Arc::clone(&started);
    let handler_dropped = Arc::clone(&dropped);
    let server = tokio::spawn(serve(
        listener,
        move |_| {
            let started = Arc::clone(&handler_started);
            let dropped = Arc::clone(&handler_dropped);
            async move {
                let _guard = OnDrop(dropped);
                started.store(true, Ordering::Release);
                std::future::pending::<Response<ResponseBody>>().await
            }
        },
        async move {
            let _ = stopped.await;
        },
        Duration::from_secs(2),
    ));
    let mut client = TcpStream::connect(address).await.unwrap();
    client
        .write_all(b"GET /stream HTTP/1.1\r\nHost: localhost\r\n\r\n")
        .await
        .unwrap();
    tokio::time::timeout(Duration::from_secs(2), async {
        while !started.load(Ordering::Acquire) {
            tokio::time::sleep(Duration::from_millis(10)).await;
        }
    })
    .await
    .unwrap();
    drop(client);
    tokio::time::timeout(Duration::from_secs(2), async {
        while !dropped.load(Ordering::Acquire) {
            tokio::time::sleep(Duration::from_millis(10)).await;
        }
    })
    .await
    .unwrap();
    let _ = stop.send(());
    server.await.unwrap().unwrap();
}

#[tokio::test]
async fn shutdown_drains_an_idle_keep_alive_connection() {
    let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
    let address = listener.local_addr().unwrap();
    let (stop, stopped) = oneshot::channel();
    let server = tokio::spawn(serve(
        listener,
        |_| async { Response::new(full("ok")) },
        async move {
            let _ = stopped.await;
        },
        Duration::from_secs(2),
    ));
    let mut client = TcpStream::connect(address).await.unwrap();
    client
        .write_all(b"GET / HTTP/1.1\r\nHost: localhost\r\n\r\n")
        .await
        .unwrap();
    let mut received = Vec::new();
    tokio::time::timeout(Duration::from_secs(2), async {
        while !received.windows(2).any(|part| part == b"ok") {
            let mut buffer = [0; 1024];
            let count = client.read(&mut buffer).await.unwrap();
            assert_ne!(count, 0);
            received.extend_from_slice(&buffer[..count]);
        }
    })
    .await
    .unwrap();
    stop.send(()).unwrap();
    tokio::time::timeout(Duration::from_secs(3), server)
        .await
        .unwrap()
        .unwrap()
        .unwrap();
}
