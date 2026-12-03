//! Store-only fixture driver. No server or plugin host is started.
mod json;
mod store;

use std::io::{self, Write};
use std::path::PathBuf;
use std::sync::atomic::{AtomicUsize, Ordering};

fn invalid(message: &str) -> io::Error {
    io::Error::new(io::ErrorKind::InvalidData, message.to_owned())
}

fn main() -> io::Result<()> {
    let args: Vec<_> = std::env::args_os().skip(1).collect();
    if args.len() != 2 {
        return Err(invalid("supply the synthetic directory and read/select action"));
    }
    let profile = PathBuf::from(&args[0]).canonicalize()?;
    if profile.file_name().and_then(|name| name.to_str()).is_none_or(|name| !name.starts_with("magpie-lite-account-platform-")) {
        return Err(invalid("the probe requires its own synthetic account directory"));
    }
    let accounts = [("fakeco", "First Fixture"), ("fakeco#second", "Second Fixture")];
    let choice = store::Choice::new(&profile, "fakeco");
    let active = choice.active(&accounts)?;
    match args[1].to_str() {
        Some("read") => println!("{active}"),
        Some("select") => {
            let selected = AtomicUsize::new(active);
            println!("starting");
            io::stdout().flush()?;
            choice.store(&accounts, 1, &selected)?;
            println!("{}", selected.load(Ordering::Acquire));
        }
        _ => return Err(invalid("expected read or select action")),
    }
    Ok(())
}
