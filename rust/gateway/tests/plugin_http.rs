use base64::{engine::general_purpose::STANDARD, Engine as _};
use http_body_util::BodyExt;
use hyper::Response;
use magpie_lite_gateway::plugin_host::{HostOptions, PluginHost};
use magpie_lite_gateway::{plugin_http, server};
use serde_json::json;
use std::fs;
use std::io::{self, BufRead, BufReader, Read, Write};
use std::net::TcpListener as StdTcpListener;
use std::path::PathBuf;
use std::process::Command;
use std::sync::mpsc;
use std::thread;
use std::time::{Duration, SystemTime, UNIX_EPOCH};
use tokio::io::{AsyncReadExt, AsyncWriteExt};
use tokio::net::{TcpListener, TcpStream};
use tokio::sync::oneshot;

struct TempDir(PathBuf);

impl TempDir {
    fn new() -> Self {
        let stamp = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .unwrap()
            .as_nanos();
        let path =
            std::env::temp_dir().join(format!("magpie-rust-http-{}-{stamp}", std::process::id()));
        fs::create_dir(&path).unwrap();
        Self(path)
    }
}

impl Drop for TempDir {
    fn drop(&mut self) {
        let _ = fs::remove_dir_all(&self.0);
    }
}

fn read_vendor_request(socket: &std::net::TcpStream) -> (String, Vec<u8>) {
    let mut reader = BufReader::new(socket.try_clone().unwrap());
    let mut headers = String::new();
    loop {
        let mut line = String::new();
        reader.read_line(&mut line).unwrap();
        assert!(!line.is_empty());
        if line == "\r\n" {
            break;
        }
        headers.push_str(&line);
    }
    let length = headers
        .lines()
        .find_map(|line| {
            line.to_ascii_lowercase()
                .strip_prefix("content-length: ")
                .map(|value| value.parse::<usize>().unwrap())
        })
        .unwrap();
    let mut body = vec![0; length];
    reader.read_exact(&mut body).unwrap();
    (headers, body)
}

/// Explicit integration gate with the unchanged upstream host and plugin.
#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
#[ignore = "requires the pinned real Bun binary and unchanged upstream host/plugin"]
async fn real_plugin_streams_over_http_and_disconnect_cancels_before_head() {
    let bun = std::env::var_os("MAGPIE_TEST_BUN").expect("set MAGPIE_TEST_BUN");
    let root = PathBuf::from(std::env::var_os("MAGPIE_TEST_ROOT").expect("set MAGPIE_TEST_ROOT"));
    let home = TempDir::new();
    let auth = home.0.join("plugin-auth.json");
    fs::write(
        &auth,
        br#"{"fakeco":{"type":"api","key":"synthetic-test-key"}}"#,
    )
    .unwrap();
    let catalog = home.0.join("catalog.json");
    fs::write(&catalog, b"{}").unwrap();

    let vendor_listener = StdTcpListener::bind("127.0.0.1:0").unwrap();
    let origin = format!("http://{}", vendor_listener.local_addr().unwrap());
    let (release, released) = mpsc::channel();
    let (before_head, vendor_started) = oneshot::channel();
    let (vendor_closed, closed) = oneshot::channel();
    let vendor = thread::spawn(move || {
        let (mut first, _) = vendor_listener.accept().unwrap();
        first
            .set_read_timeout(Some(Duration::from_secs(8)))
            .unwrap();
        let (headers, body) = read_vendor_request(&first);
        assert!(headers
            .to_ascii_lowercase()
            .contains("authorization: bearer synthetic-test-key"));
        assert_eq!(body, b"stream\0\xff");
        first.write_all(b"HTTP/1.1 200 OK\r\nContent-Type: text/plain\r\nX-Preserved: yes\r\nContent-Length: 12\r\nConnection: close\r\n\r\nfirst-").unwrap();
        released.recv_timeout(Duration::from_secs(8)).unwrap();
        first.write_all(b"second").unwrap();
        drop(first);

        let (mut second, _) = vendor_listener.accept().unwrap();
        second
            .set_read_timeout(Some(Duration::from_secs(8)))
            .unwrap();
        let (_, body) = read_vendor_request(&second);
        assert_eq!(body, b"cancel-before-head");
        let _ = before_head.send(());
        let result = second.read(&mut [0; 1]);
        let was_closed = matches!(result, Ok(0))
            || matches!(result, Err(ref e) if matches!(e.kind(), io::ErrorKind::ConnectionReset | io::ErrorKind::ConnectionAborted));
        let _ = vendor_closed.send(was_closed);
    });

    let mut command = Command::new(bun);
    command
        .arg(root.join("internal/plugin/host.js"))
        .env_clear()
        .env("HOME", &home.0)
        .env("XDG_CONFIG_HOME", &home.0)
        .env("XDG_DATA_HOME", &home.0)
        .env("FAKE_BASE", format!("{origin}/v1"));
    let mut host = PluginHost::spawn(command, HostOptions::default()).unwrap();
    let client = host.client();
    let initialized = client.rpc("init", json!({
        "authPath": auth, "directory": home.0, "modelsDevPath": catalog,
        "config": {}, "prefer": {}, "options": {},
        "plugins": [{"spec":"upstream-fake", "target":root.join("internal/plugin/testdata/fake/index.js")}]
    }), Duration::from_secs(30)).unwrap();
    assert!(initialized["plugins"][0].get("error").is_none());

    let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
    let address = listener.local_addr().unwrap();
    let (stop, stopped) = oneshot::channel();
    let server = tokio::spawn(server::serve(
        listener,
        move |request| {
            let client = client.clone();
            let origin = origin.clone();
            async move {
                let body = request.into_body().collect().await.unwrap().to_bytes();
                let reply = plugin_http::fetch(client, json!({
                "provider":"fakeco", "account":"fakeco", "model":"fake-1",
                "npm":"@ai-sdk/openai-compatible", "url":format!("{origin}/v1/chat/completions"),
                "method":"POST", "headers":{"content-type":"application/octet-stream"},
                "body":STANDARD.encode(body)
            }), Duration::from_secs(10)).await.unwrap();
                let mut response = Response::builder().status(reply.status);
                for (name, value) in reply.headers {
                    response = response.header(name, value);
                }
                response.body(reply.body).unwrap()
            }
        },
        async move {
            let _ = stopped.await;
        },
        Duration::from_secs(3),
    ));

    let mut first = TcpStream::connect(address).await.unwrap();
    first.write_all(b"POST /v1/chat/completions HTTP/1.1\r\nHost: localhost\r\nContent-Length: 8\r\nConnection: close\r\n\r\nstream\0\xff").await.unwrap();
    let mut answer = Vec::new();
    tokio::time::timeout(Duration::from_secs(8), async {
        while !answer.windows(6).any(|part| part == b"first-") {
            let mut buffer = [0; 1024];
            let n = first.read(&mut buffer).await.unwrap();
            assert_ne!(n, 0);
            answer.extend_from_slice(&buffer[..n]);
        }
    })
    .await
    .unwrap();
    assert!(String::from_utf8_lossy(&answer)
        .to_ascii_lowercase()
        .contains("x-preserved: yes"));
    release.send(()).unwrap();
    tokio::time::timeout(Duration::from_secs(8), first.read_to_end(&mut answer))
        .await
        .unwrap()
        .unwrap();
    assert!(answer.windows(6).any(|part| part == b"second"));

    let mut second = TcpStream::connect(address).await.unwrap();
    second.write_all(b"POST /v1/chat/completions HTTP/1.1\r\nHost: localhost\r\nContent-Length: 18\r\nConnection: close\r\n\r\ncancel-before-head").await.unwrap();
    tokio::time::timeout(Duration::from_secs(8), vendor_started)
        .await
        .unwrap()
        .unwrap();
    drop(second);
    assert!(tokio::time::timeout(Duration::from_secs(8), closed)
        .await
        .unwrap()
        .unwrap());
    let _ = stop.send(());
    server.await.unwrap().unwrap();
    host.close().unwrap();
    vendor.join().unwrap();
}
