//! Bounded sign-in notices. The Bun reader never performs file I/O.
use crate::{json::Value, store};
use std::io;
use std::path::{Path, PathBuf};
use std::sync::Mutex;

struct Change {
    provider: String,
    slot: String,
    expired: bool,
}

#[derive(Clone)]
struct Settings {
    dir: PathBuf,
    names: Vec<(String, String)>,
}

#[derive(Default)]
pub struct Notices {
    settings: Mutex<Option<Settings>>,
    pending: Mutex<Vec<Change>>,
    writer: Mutex<()>,
}

impl Notices {
    pub fn observe(&self, value: Value<'_>) {
        if value.text(c"event") != Some("signIn") { return; }
        let (Some(provider), Some(slot), Some(said)) = (value.text(c"provider"), value.text(c"account"), value.text(c"said")) else { return; };
        if !matches!(provider, "fakeco" | "renewco") || !(slot == provider || slot == format!("{provider}#2")) { return; }
        let expired = match said { "expired" => true, "renewed" => false, _ => return };
        let mut pending = self.pending.lock().unwrap();
        if let Some(change) = pending.iter_mut().find(|change| change.provider == provider && change.slot == slot) {
            change.expired = expired;
        } else {
            // Only two providers with two canonical slots are admitted.
            debug_assert!(pending.len() < 4);
            pending.push(Change { provider: provider.into(), slot: slot.into(), expired });
        }
    }

    pub fn configure(&self, dir: &Path, names: Vec<(String, String)>) {
        *self.settings.lock().unwrap() = Some(Settings { dir: dir.into(), names });
        self.flush();
    }

    fn apply(&self, provider: &str, slot: &str, expired: bool) -> io::Result<()> {
        let Some(settings) = self.settings.lock().unwrap().clone() else { return Ok(()); };
        let Some((_, name)) = settings.names.iter().find(|(id, _)| id == provider) else { return Ok(()); };
        store::sign_in(&settings.dir, provider, slot, name, expired)
    }

    pub fn flush(&self) {
        if self.pending.lock().unwrap().is_empty() || self.settings.lock().unwrap().is_none() { return; }
        let _writer = self.writer.lock().unwrap();
        let changes = std::mem::take(&mut *self.pending.lock().unwrap());
        for change in changes {
            if let Err(error) = self.apply(&change.provider, &change.slot, change.expired) {
                eprintln!("fixture sign-in state could not be saved: {error}");
            }
        }
    }

    pub fn response(&self, provider: &str, slot: &str, status: u16, said: Option<&str>) {
        self.flush();
        // As Go notePluginSaid: an explicit header wins over HTTP success.
        // Ordinary authentication-401 fallback is applied after its error
        // body is read, below. Model-only401 classification is out of scope.
        let expired = match said {
            Some("expired") => Some(true),
            Some("renewed") => Some(false),
            Some("kept") => None,
            _ if (200..300).contains(&status) => Some(false),
            _ => None,
        };
        if let Some(expired) = expired {
            let _writer = self.writer.lock().unwrap();
            if let Err(error) = self.apply(provider, slot, expired) {
                eprintln!("fixture response sign-in state could not be saved: {error}");
            }
        }
    }

    pub fn authentication_refused(&self, provider: &str, slot: &str) {
        let _writer = self.writer.lock().unwrap();
        if let Err(error) = self.apply(provider, slot, true) {
            eprintln!("fixture refused sign-in state could not be saved: {error}");
        }
    }
}
