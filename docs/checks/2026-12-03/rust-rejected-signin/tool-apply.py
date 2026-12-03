#!/usr/bin/env python3
"""Prepare a fresh, bounded refused-sign-in overlay over measured 3a09 inputs."""
import argparse
import hashlib
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[4]
BASE_BINARY = '3a09ef59312a71529033a72437b2a429bb853baf780b1a4f61d3e870910817ff'
BASE_MANIFEST = '395401bd46002d178db5a6bcc8253293b2fe5ae3398b95294f36189bb2972ae1'


def sha(data):
    return hashlib.sha256(data).hexdigest()


def edit(text, before, after):
    if text.count(before) != 1:
        raise ValueError('a measured source anchor changed: ' + before[:70])
    return text.replace(before, after)


ERROR_REPLY = '''
fn kept_error_reply(stream: &TcpStream, state: &State, route: &ChatTarget<'_>,
                    head: host::ResponseHead, mut call: Call, permit: Option<&upload::Permit>) -> io::Result<()> {
    let mut body = Vec::new();
    let mut uploaded = false;
    let mut append = |bytes: &[u8]| {
        if bytes.len() > kept_error::LIMIT - body.len() { return Err(invalid("fixture JSON error exceeds its limit")); }
        body.extend_from_slice(bytes);
        Ok(())
    };
    loop {
        match next_event(stream, &call)? {
            Event::Chunk(bytes) if !uploaded => { append(&bytes)?; call.credit(bytes.len())?; }
            Event::Upload if !uploaded => {
                let end = permit.ok_or_else(|| invalid("ungranted fixture error upload"))?.take(stream)?.relay(&mut append)?;
                if matches!(end, upload::End::SourceCut) { return Err(invalid("truncated fixture JSON error")); }
                uploaded = true;
            }
            Event::Result(None) => { call.finish(); break; }
            Event::Error(error) => { call.finish(); return Err(invalid(&error)); }
            _ => return Err(invalid("unexpected Bun JSON error event")),
        }
    }
    if state.providers.is_some() && head.status == 401 && head.sign_in.as_deref() != Some("kept")
        && kept_error::authentication(&body) {
        state.wire.notices.authentication_refused(route.provider, route.slot);
    }
    let body = kept_error::qualify(&body, route.name, head.status,
        head.request_id.as_deref().or(head.x_request_id.as_deref())).unwrap_or(body);
    let mut stream = stream;
    write!(stream, "HTTP/1.1 {} Fixture\\r\\nContent-Type: {}\\r\\nContent-Length: {}\\r\\nConnection: close\\r\\n\\r\\n",
        head.status, head.mime, body.len())?;
    stream.write_all(&body)
}

'''


def prepare(inputs):
    text = inputs['host.rs'].decode()
    text = edit(text, 'pub struct ResponseHead {\n', 'pub struct ResponseHead {\n    pub sign_in: Option<String>,\n')
    text = edit(text, 'pub struct Wire {\n', 'pub struct Wire {\n    pub notices: crate::notices::Notices,\n')
    text = edit(text, 'Ok(Event::Result(Some(value))) => { call.finish(); Ok(value) }',
                'Ok(Event::Result(Some(value))) => { call.finish(); self.notices.flush(); Ok(value) }')
    text = edit(text, '                continue; // The pinned host also emits auth, log, and other notifications.',
                '                if self.unicode_provider_metadata { self.notices.observe(value); }\n                continue; // Auth.again alone does not mark or clear a lapse.')
    text = edit(text, 'let request_id = if status < 400 { selected_header(headers, c"request-id") } else { None };',
                'let request_id = selected_header(headers, c"request-id");')
    text = edit(text, 'let x_request_id = if status < 400 { selected_header(headers, c"x-request-id") } else { None };',
                'let x_request_id = selected_header(headers, c"x-request-id");\n                let sign_in = selected_header(headers, c"x-magpie-sign-in").map(|s| s.trim().to_ascii_lowercase());')
    text = edit(text, 'ResponseHead { status: status as u16, mime: mime.to_owned(), request_id, x_request_id }',
                'ResponseHead { status: status as u16, mime: mime.to_owned(), request_id, x_request_id, sign_in }')
    text = edit(text, '            unicode_provider_metadata,\n            state:',
                '            unicode_provider_metadata,\n            notices: crate::notices::Notices::default(),\n            state:')
    inputs['host.rs'] = text.encode()
    text = inputs['providers.rs'].decode()
    text = edit(text, '        let catalog = Catalog::from_bun(&wire.rpc("providers", "{}")?, api, None)?;',
                '        let catalog = Catalog::from_bun(&wire.rpc("providers", "{}")?, api, None)?;\n'
                '        wire.notices.configure(dir, catalog.providers.iter().map(|p| (p.id.clone(), p.name.clone())).collect());')
    inputs['providers.rs'] = text.encode()
    text = inputs['pins.rs'].decode()
    text = edit(text, '            || row.text(c"lapsed").is_some_and(|value| !value.is_empty())\n', '')
    inputs['pins.rs'] = text.encode()
    inputs['store.rs'] += b'\ninclude!("lapse_store.rs");\n'
    text = inputs['main.rs'].decode()
    text = edit(text, 'mod account_id;\n', 'mod account_id;\nmod notices;\nmod kept_error;\n')
    text = edit(text, '    if whole { return unary_reply(stream, &route, head, call, permit.as_ref()); }', '''    if state.providers.is_some() {
        state.wire.notices.response(route.provider, route.slot, head.status, head.sign_in.as_deref());
    }
    if head.status >= 400 && head.mime.split(';').next().is_some_and(|s| s.contains("json")) {
        return kept_error_reply(stream, state, &route, head, call, permit.as_ref());
    }
    if whole { return unary_reply(stream, &route, head, call, permit.as_ref()); }''')
    text = edit(text, 'fn consume_unary(', ERROR_REPLY + 'fn consume_unary(')
    inputs['main.rs'] = text.encode()
    for name in ['notices.rs', 'lapse_store.rs', 'kept_error.rs']:
        inputs[name] = (HERE / name).read_bytes()
    return inputs


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path)
    parser.add_argument('out', type=Path)
    args = parser.parse_args()
    source, out = args.source.resolve(strict=True), args.out.resolve()
    if out.exists() or out.is_relative_to(source):
        raise ValueError('use a new separate source directory')
    manifest = (source / 'multiple-installed-sources.json').read_bytes()
    if sha(manifest) != BASE_MANIFEST:
        raise ValueError('the measured 3a09 source manifest changed')
    inputs = {}
    for name, expected in json.loads(manifest)['generated'].items():
        body = (source / name).read_bytes()
        if sha(body) != expected:
            raise ValueError(name + ' is not the measured 3a09 source')
        inputs[name] = body
    old_lock = REPO / 'build/lite/experiments/rust-multiple-installed/source-lock.json'
    for name, expected in json.loads(old_lock.read_bytes())['externalIncludes'].items():
        if sha((REPO / name).read_bytes()) != expected:
            raise ValueError('inherited external include changed: ' + name)
    inputs = prepare(inputs)
    out.mkdir()
    for name, body in inputs.items():
        (out / name).write_bytes(body)
    report = {'baselineBinarySHA256': BASE_BINARY, 'baselineSourceManifestSHA256': BASE_MANIFEST,
              'generated': {name: sha(body) for name, body in inputs.items()},
              'moduleIdentity': 'B6 fake/renew/host/opens/pi and both response carriers unchanged',
              'capability': 'bounded signIn expiry/renewal state and OpenAI JSON authentication refusal message'}
    (out / 'rejected-signin-sources.json').write_text(json.dumps(report, indent=2) + '\n')
    print(out / 'rejected-signin-sources.json')


if __name__ == '__main__':
    main()
