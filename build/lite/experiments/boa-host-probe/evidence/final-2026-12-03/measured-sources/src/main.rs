//! Bare Boa component probe. This supplies no Node, Bun, fetch or process shim.
use boa_engine::builtins::promise::PromiseState;
use boa_engine::module::SimpleModuleLoader;
use boa_engine::{Context, JsValue, Module, Source, js_string};
use serde_json::{Value, json};
use std::env;
use std::io::{self, Read};
use std::path::{Path, PathBuf};
use std::rc::Rc;

fn setup(context: &mut Context) {
    #[cfg(feature = "official-runtime")]
    boa_runtime::register(
        (
            boa_runtime::extensions::ConsoleExtension::default(),
            boa_runtime::extensions::FetchExtension(boa_runtime::fetch::BlockingReqwestFetcher::default()),
        ),
        None,
        context,
    ).unwrap();
    #[cfg(not(feature = "official-runtime"))]
    let _ = context;
}

fn text(value: &JsValue, context: &mut Context) -> String {
    value.to_string(context).map(|s| s.to_std_string_escaped())
        .unwrap_or_else(|e| format!("error while describing value: {e}"))
}

fn error(value: &JsValue, context: &mut Context, depth: usize) -> Value {
    let description = text(value, context);
    let cause = if depth < 8 {
        value.as_object().and_then(|o| o.get(js_string!("cause"), context).ok())
            .filter(|v| !v.is_undefined()).map(|v| error(&v, context, depth + 1))
    } else { None };
    json!({"message": description, "cause": cause})
}

fn capabilities(context: &mut Context) -> Value {
    let source = r#"JSON.stringify(Object.fromEntries([
      'Promise','Symbol','BigInt','Uint8Array','TextEncoder','TextDecoder',
      'ReadableStream','Request','Response','Headers','AbortController',
      'AbortSignal','fetch','process','Bun','WebAssembly','Intl','structuredClone',
      'URL','URLSearchParams','setTimeout','queueMicrotask','console','Buffer'
    ].map(name => [name, typeof globalThis[name]])))"#;
    match context.eval(Source::from_bytes(source)) {
        Ok(v) => serde_json::from_str(&text(&v, context)).unwrap(),
        Err(e) => json!({"probe_error": e.to_string()}),
    }
}

fn module(path: PathBuf) -> Value {
    let path = path.canonicalize().unwrap();
    let loader = Rc::new(SimpleModuleLoader::new(path.parent().unwrap()).unwrap());
    let mut context = Context::builder().module_loader(loader.clone()).build().unwrap();
    setup(&mut context);
    let globals = capabilities(&mut context);
    let source = Source::from_filepath(&path).unwrap();
    let parsed = match Module::parse(source, None, &mut context) {
        Ok(module) => module,
        Err(e) => return json!({"file":path,"parse":"rejected","parse_error":e.to_string(),"globals":globals}),
    };
    loader.insert(path.clone(), parsed.clone());
    let loading = parsed.load(&mut context);
    let load_jobs = context.run_jobs();
    let loaded = match loading.state() {
        PromiseState::Pending => json!({"state":"pending"}),
        PromiseState::Rejected(value) => json!({"state":"rejected","error":error(&value,&mut context,0)}),
        PromiseState::Fulfilled(_) => json!({"state":"fulfilled"}),
    };
    if loaded["state"] != "fulfilled" {
        return json!({"file":path,"parse":"accepted","loading":loaded,"link":"not_attempted",
                      "execution":{"state":"not_attempted"},"globals":globals,
                      "job_runner_error":load_jobs.err().map(|e|e.to_string())});
    }
    if let Err(e) = parsed.link(&mut context) {
        return json!({"file":path,"parse":"accepted","loading":loaded,"link":"rejected",
                      "link_error":e.to_string(),"execution":{"state":"not_attempted"},"globals":globals});
    }
    let promise = parsed.evaluate(&mut context);
    let jobs = context.run_jobs();
    let execution = match promise.state() {
        PromiseState::Pending => json!({"state":"pending"}),
        PromiseState::Rejected(value) => json!({"state":"rejected","error":error(&value,&mut context,0)}),
        PromiseState::Fulfilled(value) => {
            let default = parsed.namespace(&mut context).get(js_string!("default"), &mut context).unwrap();
            json!({"state":"fulfilled","result":text(&value,&mut context),"default":text(&default,&mut context)})
        }
    };
    json!({"file":path,"parse":"accepted","loading":loaded,"link":"accepted","execution":execution,
           "job_runner_error":jobs.err().map(|e|e.to_string()),"globals":globals})
}

fn web(url: &str) -> Value {
    assert!(url.starts_with("http://127.0.0.1:"), "the web component must use a loopback fixture");
    let mut context = Context::default();
    setup(&mut context);
    let globals = capabilities(&mut context);
    let script = format!(r#"fetch({}).then(async response => JSON.stringify({{
      status: response.status,
      bodyType: typeof response.body,
      getReaderType: typeof response.body?.getReader,
      readableStreamType: typeof ReadableStream,
      cloneType: typeof response.clone,
      text: await response.text()
    }}))"#, serde_json::to_string(url).unwrap());
    let value = match context.eval(Source::from_bytes(&script)) {
        Ok(value) => value,
        Err(e) => return json!({"globals":globals,"evaluation":"rejected","error":e.to_string()}),
    };
    let promise = value.as_promise().unwrap();
    let jobs = context.run_jobs();
    let outcome = match promise.state() {
        PromiseState::Pending => json!({"state":"pending"}),
        PromiseState::Rejected(value) => json!({"state":"rejected","error":error(&value,&mut context,0)}),
        PromiseState::Fulfilled(value) => json!({"state":"fulfilled","response":serde_json::from_str::<Value>(&text(&value,&mut context)).unwrap()}),
    };
    json!({"globals":globals,"outcome":outcome,"job_runner_error":jobs.err().map(|e|e.to_string())})
}

fn main() {
    let args = env::args().skip(1).collect::<Vec<_>>();
    let result = match args.as_slice() {
        [command, path] if command == "module" => module(Path::new(path).to_owned()),
        [command, url] if command == "web" => web(url),
        [command] if command == "capabilities" || command == "idle" => {
            let mut context = Context::default();
            setup(&mut context);
            let value = json!({"engine":"boa_engine","version":"0.21.0","root_engine_dependency_default_features":false,
                               "official_runtime":cfg!(feature="official-runtime"),"globals":capabilities(&mut context),
                               "scope":"component only; no compatible Magpie host"});
            if command == "idle" {
                println!("{value}");
                let mut release = [0_u8;1];
                let _ = io::stdin().read(&mut release);
                std::hint::black_box(&context);
                return;
            }
            value
        }
        _ => { eprintln!("usage: boa-host-probe capabilities | idle | module FILE | web LOOPBACK_URL"); std::process::exit(2); }
    };
    println!("{result}");
}
