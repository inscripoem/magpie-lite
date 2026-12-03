#!/usr/bin/env python3
"""Place the account-pin differential on an exact generated provider candidate."""
import argparse
from hashlib import sha256
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent

ROUTE_BEFORE = r'''fn serve_stream(mut stream: &TcpStream, state: &State, mut data: Document) -> io::Result<()> {
    let value = data.value();
    let model = value.text(c"model").ok_or_else(|| invalid("fixture missing model"))?;
    let Some(route) = state.routes.iter().find(|r| r.id == model) else {
        return reply(stream, 404, "{\"error\":\"fixture model unavailable\"}");
    };'''
ROUTE_AFTER = r'''struct ChatTarget<'a> {
    id: &'a str,
    provider: &'a str,
    api_id: &'a str,
    npm: &'a str,
    slot: &'a str,
    url: Cow<'a, str>,
    name: &'a str,
}

fn serve_stream(mut stream: &TcpStream, state: &State, mut data: Document, request_head: &str) -> io::Result<()> {
    let value = data.value();
    let model = value.text(c"model").ok_or_else(|| invalid("fixture missing model"))?;
    let model_missing = r#"{"error":"fixture model unavailable"}"#;
    let snapshot = state.providers.as_ref().map(|provider| (provider, provider.snapshot()));
    let route = if let Some((runtime, catalog)) = &snapshot {
        let Some((provider, model)) = catalog.route(model) else {
            return reply(stream, 404, model_missing);
        };
        let slot = match pins::slot(&runtime.dir, provider, model, request_head) {
            Ok(slot) => slot,
            Err(e) => return reply(stream, e.status, &e.body()),
        };
        ChatTarget { id: &model.public_id, provider: &provider.id,
            api_id: &model.api_id, npm: &model.npm, slot,
            url: Cow::Owned(format!("{}/chat/completions", model.url)), name: &provider.name }
    } else {
        let Some(route) = state.routes.iter().find(|r| r.id == model) else {
            return reply(stream, 404, model_missing);
        };
        ChatTarget { id: &route.id, provider: route.provider, api_id: route.model,
            npm: &route.npm, slot: route.accounts.slot(), url: Cow::Borrowed(&state.upstream), name: &route.name }
    };'''
REQUEST_LINE = r'''    let line = head.split("\r\n").next().ok_or_else(|| invalid("missing fixture request line"))?;'''
ACCOUNTS_HANDLER = '''
    if let Some((provider, query)) = state.providers.as_ref().zip(pins::accounts_query(line)) {
        return match pins::list_accounts(query, &provider.snapshot(), &provider.dir) {
            Ok(body) => reply(stream, 200, &body),
            Err(e) => reply(stream, e.status, &e.body()),
        };
    }'''

CHANGES = {
    'main.rs': (
        ('mod providers;\n', 'mod providers;\nmod pins;\nmod chat_model;\nmod account_id;\n'),
        ('use std::env;', 'use std::borrow::Cow;\nuse std::env;'),
        (ROUTE_BEFORE, ROUTE_AFTER),
        ('    let key = route.accounts.slot();\n    data.replace_string(c"model", route.model)?;',
         '    data.replace_string(c"model", route.api_id)?;'),
        ('state.wire.fetch(route.provider, key, route.model, &route.npm,\n        &state.upstream,',
         'state.wire.fetch(route.provider, route.slot, route.api_id, route.npm,\n        &route.url,'),
        ('unary_reply(stream, route, head, call, permit.as_ref())', 'unary_reply(stream, &route, head, call, permit.as_ref())'),
        ('fn unary_reply(mut stream: &TcpStream, route: &Route, head:',
         "fn unary_reply(mut stream: &TcpStream, route: &ChatTarget<'_>, head:"),
        ('    let mut output = chat_tail::Output::new(stream, mime);',
         '''    let mut output = chat_tail::Output::new(stream, mime);
    if snapshot.is_some() { output.use_public_model(route.id); }'''),
        (REQUEST_LINE, REQUEST_LINE + ACCOUNTS_HANDLER),
        ('serve_stream(stream, state, chat_unary::parse_chat_json(&bytes)?)',
         'serve_stream(stream, state, chat_unary::parse_chat_json(&bytes)?, &head)'),
    ),
    'chat_tail.rs': (
        ('    held: Vec<u8>,', '    held: Vec<u8>,\n    public_model: Option<String>,\n    rewritten: Vec<u8>,'),
        ('held: Vec::new() }', 'held: Vec::new(), public_model: None, rewritten: Vec::new() }'),
        ('    pub fn push(&mut self, data:', """    pub fn use_public_model(&mut self, id: &str) {
        self.public_model = Some(quote(id));
    }

    pub fn push(&mut self, data:"""),
        ('            chunk(self.downstream, &self.held, &data[..complete])?;', """            if let Some(model) = &self.public_model {
                let raw = if self.held.is_empty() {
                    &data[..complete]
                } else {
                    self.held.extend_from_slice(&data[..complete]);
                    &self.held
                };
                chunk(self.downstream, &[], crate::chat_model::rewrite(raw, model.as_bytes(), &mut self.rewritten))?;
            } else {
                chunk(self.downstream, &self.held, &data[..complete])?;
            }"""),
        ('    pub fn finish(self)', '    pub fn finish(mut self)'),
        ('        chunk(wire, &[], &self.held)?;', """        let raw = match self.public_model {
            Some(model) => crate::chat_model::rewrite(&self.held, model.as_bytes(), &mut self.rewritten),
            None => &self.held,
        };
        chunk(wire, &[], raw)?;"""),
    ),
    'store.rs': (('fn read(path: &Path) -> io::Result<Vec<u8>> {',
                  'pub(crate) fn read(path: &Path) -> io::Result<Vec<u8>> {'),),
}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path)
    parser.add_argument('out', type=Path)
    parser.add_argument('--expected-manifest', required=True)
    args = parser.parse_args()
    manifest = (args.source / 'source-hashes.json').read_bytes()
    digest = sha256(manifest).hexdigest()
    if digest != args.expected_manifest:
        raise ValueError(f'unexpected provider source manifest: {digest}')
    expected = json.loads(manifest)['generated']
    output = {}
    for name, wanted in expected.items():
        if Path(name).name != name:
            raise ValueError(f'invalid source name: {name}')
        body = (args.source / name).read_bytes()
        if sha256(body).hexdigest() != wanted:
            raise ValueError(f'provider source changed: {name}')
        if name in CHANGES:
            code = body.decode('utf-8')
            for before, after in CHANGES[name]:
                if code.count(before) != 1:
                    raise ValueError(f'expected one pin anchor in {name}: {before[:80]!r}')
                code = code.replace(before, after, 1)
            body = code.encode('utf-8')
        output[name] = body
    if not CHANGES.keys() <= output.keys() or 'pins.rs' in output:
        raise ValueError('the provider source set changed')
    for name in ('pins.rs', 'chat_model.rs', 'account_id.rs'):
        output[name] = (HERE / name).read_bytes()
    args.out.mkdir()
    for name, body in output.items():
        (args.out / name).write_bytes(body)
    hashes = {'provider_manifest_sha256': digest,
              'generated': {name: sha256(body).hexdigest() for name, body in sorted(output.items())}}
    (args.out / 'source-hashes.json').write_text(json.dumps(hashes, indent=2) + '\n', encoding='utf-8')


if __name__ == '__main__':
    main()
