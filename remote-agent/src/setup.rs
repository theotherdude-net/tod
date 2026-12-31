//! Only the unmodified, empty enrollment template can bootstrap a service.
//! Additional local permissions belong in the administrator's later review.
use anyhow::{Result, ensure};
use serde::Deserialize;
use std::{collections::BTreeMap, fs::File, io::Read, path::Path};
use uuid::Uuid;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Template {
    managed: bool,
    pub id: Uuid,
    pub origin: String,
    state_dir: String,
    token_file: String,
    snmp: BTreeMap<String, serde_json::Value>,
    checks: BTreeMap<String, serde_json::Value>,
}

pub const WINDOWS: &str = r"%LOCALAPPDATA%\TOD-Agent";

pub fn read(path: &Path, state: &str) -> Result<Template> {
    let mut bytes = Vec::new();
    let file = File::open(path)?;
    ensure!(file.metadata()?.is_file(), "Choose a regular file");
    file.take(8193).read_to_end(&mut bytes)?;
    ensure!(bytes.len() <= 8192, "Choose a downloaded agent.json");
    let t: Template = serde_json::from_slice(&bytes)
        .map_err(|_| anyhow::anyhow!("Choose the original agent.json from Connected services"))?;
    let sep = if state == WINDOWS { '\\' } else { '/' };
    let expected = format!("{state}{sep}{}.token", t.id);
    ensure!(
        t.managed
            && !t.id.is_nil()
            && t.checks.is_empty()
            && t.snmp.is_empty()
            && t.state_dir == state
            && expected == t.token_file,
        "Download a new file for this operating system. Add local checks after setup."
    );
    let url = reqwest::Url::parse(&t.origin).map_err(|_| anyhow::anyhow!("Invalid TOD origin"))?;
    ensure!(
        url.scheme() == "https"
            && url.host_str().is_some()
            && t.origin == url.origin().ascii_serialization(),
        "Use a bare HTTPS origin"
    );
    Ok(t)
}
