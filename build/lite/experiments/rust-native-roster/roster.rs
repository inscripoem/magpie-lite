//! Session-scoped API for a visible Providers roster on the synthetic fixture.
use crate::{array, invalid, json::{quote, Value}};
use std::io::{self, Write};
use std::net::{SocketAddrV4, TcpStream};
use std::sync::atomic::{AtomicUsize, Ordering};

struct Login {
    slot: String,
    label: String,
}

pub struct Accounts {
    logins: Vec<Login>,
    selected: AtomicUsize,
}

impl Accounts {
    pub fn from_bun(rows: Value<'_>, expected: &[&str]) -> io::Result<Self> {
        let rows = array(rows)?;
        if rows.len() != expected.len() {
            return Err(invalid("fixture account count changed"));
        }
        let mut logins = Vec::new();
        for (row, expected_slot) in rows.into_iter().zip(expected) {
            let kind = row.text(c"type");
            let slot = row.text(c"key").filter(|slot| slot == expected_slot)
                .ok_or_else(|| invalid("Bun fixture slot changed"))?;
            if kind != Some("api") {
                return Err(invalid("unexpected Bun fixture account type"));
            }
            let label = if let Some(id) = row.text(c"accountId").filter(|id| !id.is_empty()) {
                id.to_owned()
            } else if let Some(hint) = row.text(c"hint").filter(|hint| !hint.is_empty()) {
                format!("API key …{hint}")
            } else {
                "API key".into()
            };
            if logins.iter().any(|other: &Login| other.label.eq_ignore_ascii_case(&label)) {
                return Err(invalid("fixture labels are ambiguous within a provider"));
            }
            logins.push(Login { slot: slot.into(), label });
        }
        Ok(Self { logins, selected: AtomicUsize::new(0) })
    }

    pub fn slot(&self) -> &str {
        &self.logins[self.selected.load(Ordering::Acquire)].slot
    }

    pub fn select(&self, label: &str) -> bool {
        let Some(i) = self.logins.iter().position(|login| login.label == label) else {
            return false;
        };
        self.selected.store(i, Ordering::Release);
        true
    }

    pub fn snapshot(&self, agent: &str) -> String {
        let selected = self.selected.load(Ordering::Acquire);
        let logins: Vec<_> = self.logins.iter().enumerate().map(|(i, login)| {
            format!(r#"{{"user":{},"active":{},"on":true,"lapsed":false}}"#,
                quote(&login.label), i == selected)
        }).collect();
        format!(r#"{{"agent":{},"user":{},"logins":[{}]}}"#,
            quote(agent), quote(&self.logins[selected].label), logins.join(","))
    }
}

pub fn models(rows: Value<'_>) -> io::Result<String> {
    let rows = array(rows)?;
    let entries: Vec<_> = rows.into_iter().map(|row| {
        let id = row.text(c"id").ok_or_else(|| invalid("Bun roster model id missing"))?;
        Ok(format!(r#"{{"id":{},"on":true}}"#, quote(id)))
    }).collect::<io::Result<_>>()?;
    Ok(format!("[{}]", entries.join(",")))
}

pub struct Session {
    host: String,
    origin: String,
    key: String,
    cookie: String,
}

impl Session {
    pub fn new(address: SocketAddrV4, key: String, nonce: String) -> io::Result<Self> {
        let valid = |token: &str| token.len() == 32 && token.bytes().all(|c| c.is_ascii_hexdigit());
        if !valid(&key) || !valid(&nonce) || key == nonce {
            return Err(invalid("expected distinct synthetic roster credentials"));
        }
        let host = address.to_string();
        Ok(Self { origin: format!("http://{host}"), host, key,
            cookie: format!("magpie_roster_fixture={nonce}") })
    }

    fn same_origin(&self, head: &str) -> bool {
        header(head, "host") == Some(&self.host) && header(head, "origin") == Some(&self.origin)
    }

    pub fn allows(&self, head: &str) -> bool {
        self.same_origin(head) && header(head, "cookie").is_some_and(|values| {
            values.split(';').any(|value| value.trim() == self.cookie)
        })
    }

    pub fn login(&self, mut stream: &TcpStream, line: &str, head: &str) -> io::Result<()> {
        if self.same_origin(head) && line.strip_prefix("GET /?k=")
            .and_then(|tail| tail.strip_suffix(" HTTP/1.1")) == Some(&self.key)
        {
            write!(stream, "HTTP/1.1 200 Fixture\r\nSet-Cookie: {}; Path=/; HttpOnly; SameSite=Strict\r\nContent-Type: application/json\r\nContent-Length: 2\r\nConnection: close\r\n\r\n{{}}", self.cookie)
        } else {
            crate::reply(stream, 403, r#"{"error":"fixture sign-in rejected"}"#)
        }
    }
}

fn header<'a>(head: &'a str, key: &str) -> Option<&'a str> {
    let mut fields = head.split("\r\n").skip(1).take_while(|line| !line.is_empty())
        .filter_map(|line| line.split_once(':'))
        .filter_map(|(name, value)| name.eq_ignore_ascii_case(key).then(|| value.trim()));
    let value = fields.next()?;
    fields.next().is_none().then_some(value)
}
