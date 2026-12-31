#![cfg_attr(windows, windows_subsystem = "windows")]

#[cfg(windows)]
mod dialog;
#[cfg(windows)]
mod host;
#[cfg(windows)]
mod manager;
#[cfg(any(test, windows))]
#[path = "../../src/setup.rs"]
mod template;
#[cfg(test)]
mod tests;

#[cfg(any(test, windows))]
use anyhow::{Result, ensure};

#[cfg(any(test, windows))]
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
enum Action {
    Enroll,
    Update,
}

// Service Control Manager takes a double-NUL-terminated list of privilege names.
#[cfg(any(test, windows))]
fn service_privileges() -> Vec<u16> {
    "SeChangeNotifyPrivilege\0\0".encode_utf16().collect()
}

#[cfg(any(test, windows))]
fn plan(paired: Option<bool>, selected: Option<uuid::Uuid>, code: &str) -> Result<Action> {
    if paired == Some(true) {
        ensure!(
            selected.is_none() && code.is_empty(),
            "This agent is paired. Keep its configuration when updating."
        );
        return Ok(Action::Update);
    }
    ensure!(
        selected.is_some(),
        "Choose the agent.json downloaded for Windows."
    );
    ensure!(
        (32..=128).contains(&code.len())
            && code
                .bytes()
                .all(|b| b.is_ascii_alphanumeric() || matches!(b, b'-' | b'_')),
        "Paste the full pairing code from Connected services."
    );
    Ok(Action::Enroll)
}

#[cfg(any(test, windows))]
fn command(exe: &std::path::Path, config: &std::path::Path) -> Result<String> {
    let path = |p: &std::path::Path| {
        p.to_str()
            .filter(|s| !s.contains(['"', '\0']))
            .map(str::to_owned)
            .ok_or_else(|| anyhow::anyhow!("Invalid installation path"))
    };
    Ok(format!(
        "\"{}\" \"{}\" --service",
        path(exe)?,
        path(config)?
    ))
}

fn main() {
    #[cfg(windows)]
    dialog::show();
    #[cfg(not(windows))]
    eprintln!("Build this installer for Windows x64.");
}
