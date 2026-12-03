#!/usr/bin/env python3
"""Add persisted account selection to an exact generated Rust Providers fixture."""
from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path


INPUTS = {
    'main.rs': 'b639b4c8293b8bc0f5cc891db514705b1e7ce8c0ce46495824e33c6258b8783a',
    'roster.rs': 'cc20fabaca367f166b0d215495ed2a74d88e7e39eecd9d65b45c24d275b8369f',
    'json.rs': 'a233516fab9c3ffdd6cc1a840803a04766373d0ad092f8da3381b10ba8a6d060',
    'host.rs': '7e0b0c436946f55b292ca91008dc8aa0e2d21d7e973b5d646c2ff96fa85a892a',
    'chat_tail.rs': 'fe9555bb79d1e7c9b1916361918d0aa047e3057c23d97590f8c8ea19e8c0a0ee',
    'upload.rs': '10f410c0052fea699092959fb173a5473a3728cf691fc13cb286f7dc87f33aef',
    'socket-host.js': '3b4ded79b8a0debd63d8d8315062ea4bf8d4e62598d39f83334127d146b7e812',
}
CHANGES = {
    'main.rs': (
        ('mod roster;\n', 'mod roster;\nmod store;\n'),
        ('''        if prefs.value().entries() != Some(1) || prefs.value().get(c"noStats").and_then(|v| v.boolean()).is_none() {
''', '''        let persisted = env::var("MAGPIE_LITE_RUST_PERSIST_ACCOUNTS").as_deref() == Ok("1");
        let go_settings = [c"currency", c"dockNever", c"dockSettled", c"lang", c"noStats", c"otel",
            c"sessionReads", c"textSize", c"theme", c"tray", c"trayUsageEvery", c"updateEvery"];
        let seeded_by_go = persisted && prefs.value().entries() == Some(go_settings.len())
            && go_settings.into_iter().all(|key| prefs.value().get(key).is_some());
        if (prefs.value().entries() != Some(1) && !seeded_by_go)
            || prefs.value().get(c"noStats").and_then(|v| v.boolean()).is_none() {
'''),
        ('    session: Option<roster::Session>,\n}\n\nimpl Fixture',
         '    session: Option<roster::Session>,\n    persist_accounts: bool,\n}\n\nimpl Fixture'),
        ('        let scripts = dir.join("rust-gateway-fixture");', '''        let persist_accounts = match env::var("MAGPIE_LITE_RUST_PERSIST_ACCOUNTS").as_deref() {
            Ok("1") if session.is_some() => true,
            Ok("") | Err(env::VarError::NotPresent) => false,
            _ => return Err(invalid("persistent selection requires the authenticated fixture roster")),
        };
        let scripts = dir.join("rust-gateway-fixture");'''),
        ('socket, session })', 'socket, session, persist_accounts })'),
        ('let accounts = roster::Accounts::from_bun(accounts, &expected)?;',
         '''let mut accounts = roster::Accounts::from_bun(accounts, &expected)?;
            if self.persist_accounts {
                accounts.keep_selection(&self.dir, provider)?;
            }'''),
        ('''                let route = body.value().text(c"agent")
                    .and_then(|agent| state.routes.iter().find(|r| r.provider == agent));
                let selected = body.value().entries() == Some(2)
                    && body.value().text(c"user").zip(route)
                        .is_some_and(|(label, route)| route.accounts.select(label));
                if !selected {''',
         '''                let route = body.value().text(c"agent")
                    .map(|agent| agent.strip_prefix("plugin:").unwrap_or(agent))
                    .and_then(|agent| state.routes.iter().find(|r| r.provider == agent));
                let Some((label, route)) = body.value().text(c"user").zip(route)
                    .filter(|_| body.value().entries() == Some(2)) else {
                    return reply(stream, 400, r#"{"error":"unknown synthetic provider account"}"#);
                };
                let selected = match route.accounts.select(label) {
                    Ok(value) => value,
                    Err(_) => return reply(stream, 409, r#"{"error":"synthetic account selection could not be saved"}"#),
                };
                if !selected {'''),
    ),
    'roster.rs': (
        ('use std::net::{SocketAddrV4, TcpStream};',
         'use std::net::{SocketAddrV4, TcpStream};\nuse std::path::Path;\nuse crate::store::Choice;'),
        ('    selected: AtomicUsize,\n}', '    selected: AtomicUsize,\n    choice: Option<Choice>,\n}'),
        ('            if logins.iter().any(|other: &Login| other.label.eq_ignore_ascii_case(&label)) {',
         '''            if label.len() > 256
                || logins.iter().any(|other: &Login| other.label.eq_ignore_ascii_case(&label)) {
'''.rstrip()),
        ('Ok(Self { logins, selected: AtomicUsize::new(0) })',
         'Ok(Self { logins, selected: AtomicUsize::new(0), choice: None })'),
        ('''    pub fn select(&self, label: &str) -> bool {
        let Some(i) = self.logins.iter().position(|login| login.label == label) else {
            return false;
        };
        self.selected.store(i, Ordering::Release);
        true
    }''',
         '''    fn members(&self) -> Vec<(&str, &str)> {
        self.logins.iter().map(|login| (login.slot.as_str(), login.label.as_str())).collect()
    }

    pub fn keep_selection(&mut self, dir: &Path, provider: &str) -> io::Result<()> {
        let choice = Choice::new(dir, provider);
        self.selected.store(choice.active(&self.members())?, Ordering::Release);
        self.choice = Some(choice);
        Ok(())
    }

    pub fn select(&self, label: &str) -> io::Result<bool> {
        let Some(i) = self.logins.iter().position(|login| login.label.eq_ignore_ascii_case(label)) else {
            return Ok(false);
        };
        if let Some(choice) = &self.choice {
            choice.store(&self.members(), i, &self.selected)?;
        } else {
            self.selected.store(i, Ordering::Release);
        }
        Ok(true)
    }'''),
    ),
}


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path)
    parser.add_argument('destination', type=Path)
    args = parser.parse_args()
    source, destination = args.source.resolve(), args.destination.resolve()
    destination.mkdir()
    hashes = {}
    for name, digest in INPUTS.items():
        body = (source / name).read_bytes()
        if sha256(body).hexdigest() != digest:
            raise ValueError(f'{name}: unexpected generated fixture source')
        if name in CHANGES:
            text = body.decode()
            for before, after in CHANGES[name]:
                if text.count(before) != 1:
                    raise ValueError(f'{name}: could not locate exact persistence edit')
                text = text.replace(before, after)
            body = text.encode()
        (destination / name).write_bytes(body)
        hashes[name] = {'before': digest, 'after': sha256(body).hexdigest()}
    store = Path(__file__).with_name('store.rs').read_bytes()
    (destination / 'store.rs').write_bytes(store)
    hashes['store.rs'] = {'after': sha256(store).hexdigest()}
    (destination / 'source-hashes.json').write_text(json.dumps(hashes, indent=2) + '\n')


if __name__ == '__main__':
    main()
