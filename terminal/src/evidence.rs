use super::*;

#[derive(Deserialize)]
struct Window {
    tenant_id: String,
    items: Vec<Item>,
    matches: Vec<usize>,
    more: bool,
}

#[derive(Deserialize)]
struct Item {
    id: String,
    device_id: String,
    hostname: Option<String>,
    kind: String,
    at: String,
    facts: serde_json::Value,
}

impl Item {
    fn incident(&self) -> &str {
        self.facts["incident_id"].as_str().unwrap_or(&self.id)
    }
}

fn read(client: &Client, opts: &Options, device: Option<&str>, term: &str) -> Result<Window> {
    let url = opts
        .server
        .join(&format!("/api/tenants/{}/evidence/search", opts.tenant))?;
    let response = client
        .post(url)
        .bearer_auth(crate::ssh::gateway_key(&opts.key_file)?)
        .json(&serde_json::json!({"device_id": device, "term":term}))
        .send()?;
    ensure!(response.status().is_success(), "Search unavailable");
    validate(response.json()?, &opts.tenant.to_string(), device)
}

fn validate(window: Window, tenant: &str, device: Option<&str>) -> Result<Window> {
    ensure!(
        window.tenant_id == tenant
            && window.items.len() <= 200
            && window
                .items
                .iter()
                .all(|e| device.is_none_or(|id| e.device_id == id))
            && window.matches.iter().all(|&i| i < window.items.len()),
        "Unexpected organization or device"
    );
    Ok(window)
}

pub(super) fn browse(
    client: &Client,
    opts: &Options,
    device: Option<&str>,
    accent: Color,
) -> Result<()> {
    display(device, accent, opts.refresh_seconds, |term| {
        read(client, opts, device, term)
    })
}

fn display(
    device: Option<&str>,
    accent: Color,
    refresh_seconds: u64,
    load: impl Fn(&str) -> Result<Window>,
) -> Result<()> {
    let mut out = io::stdout();
    let mut term = String::from("kind");
    let mut editing: Option<String> = None;
    let mut selected = 0usize;
    let mut window = load(&term)?;
    let mut scroll = 0;
    loop {
        let (w, h) = terminal::size()?;
        let count = usize::from(h.saturating_sub(7)).max(1);
        let start = selected / count * count;
        let scope = device.unwrap_or("organization");
        let label = if term == "kind" { "all events" } else { &term };
        let older = if window.more {
            " · older events excluded"
        } else {
            ""
        };
        queue!(
            out,
            Clear(ClearType::All),
            MoveTo(0, 0),
            SetForegroundColor(accent),
            Print(clean(
                &format!(
                    "History · {scope} · {label} · {} matches · last 30 days{older}",
                    window.matches.len()
                ),
                w
            )),
            ResetColor
        )?;
        for (n, &i) in window.matches.iter().enumerate().skip(start).take(count) {
            let item = &window.items[i];
            if n == selected {
                queue!(out, SetForegroundColor(accent))?;
            }
            let at = item.at.chars().take(19).collect::<String>();
            let host = item.hostname.as_deref().unwrap_or("—");
            let metric = item.facts["metric"].as_str().unwrap_or("");
            queue!(
                out,
                MoveTo(0, (n - start + 2) as u16),
                Print(clean(&format!("{at}  {:16} {host} {metric}", item.kind), w)),
                ResetColor
            )?;
        }
        let item = window.matches.get(selected).map(|&i| &window.items[i]);
        let detail = item
            .map(|e| format!("{} · {} · {}", e.at, e.id, e.facts))
            .unwrap_or_else(|| "No matches in this window".into());
        let footer = editing
            .as_ref()
            .map(|s| format!("Search: {s}_"))
            .unwrap_or_else(|| {
                "↑↓ Select  ←→ Detail  / Search  Enter Linked  A All  R Refresh  Esc Back".into()
            });
        queue!(
            out,
            MoveTo(0, h.saturating_sub(3)),
            Print(clean(&detail.chars().skip(scroll).collect::<String>(), w)),
            MoveTo(0, h.saturating_sub(1)),
            SetForegroundColor(accent),
            Print(clean(&footer, w)),
            ResetColor
        )?;
        out.flush()?;
        if !event::poll(Duration::from_secs(refresh_seconds))? {
            window = load(&term)?;
            selected = selected.min(window.matches.len().saturating_sub(1));
            continue;
        }
        let Event::Key(k) = event::read()? else {
            continue;
        };
        if k.kind == KeyEventKind::Release {
            continue;
        }
        if k.code == KeyCode::Char('c') && k.modifiers.contains(KeyModifiers::CONTROL) {
            break;
        }
        if let Some(s) = editing.as_mut() {
            match k.code {
                KeyCode::Esc => {
                    editing = None;
                    continue;
                }
                KeyCode::Backspace => {
                    s.pop();
                    continue;
                }
                KeyCode::Enter if !s.trim().is_empty() => {
                    term = s.trim().into();
                    editing = None
                }
                KeyCode::Char(c) if !c.is_control() && c != '%' && s.chars().count() < 80 => {
                    s.push(c);
                    continue;
                }
                _ => continue,
            }
        } else {
            match k.code {
                KeyCode::Esc | KeyCode::Char('q') => break,
                KeyCode::Up => {
                    selected = selected.saturating_sub(1);
                    scroll = 0;
                    continue;
                }
                KeyCode::Down => {
                    selected = (selected + 1).min(window.matches.len().saturating_sub(1));
                    scroll = 0;
                    continue;
                }
                KeyCode::Right => {
                    scroll = (scroll + 20).min(detail.chars().count().saturating_sub(1));
                    continue;
                }
                KeyCode::Left => {
                    scroll = scroll.saturating_sub(20);
                    continue;
                }
                KeyCode::Char('/') => {
                    editing = Some(String::new());
                    continue;
                }
                KeyCode::Enter => {
                    if let Some(e) = item {
                        term = e.incident().into()
                    } else {
                        continue;
                    }
                }
                KeyCode::Char('a') => term = "kind".into(),
                KeyCode::Char('r') => {}
                _ => continue,
            }
        }
        window = load(&term)?;
        selected = 0;
        scroll = 0;
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    fn fixture(index: usize) -> Window {
        serde_json::from_value(serde_json::json!({
          "tenant_id":"org","matches":[index],"more":false,
          "items":[{"id":"note","device_id":"r1","kind":"team_resolution","at":"now","facts":{"incident_id":"incident"}}]
        })).unwrap()
    }

    #[test]
    fn validates_scope_before_display() {
        assert!(validate(fixture(0), "other", None).is_err());
        assert!(validate(fixture(0), "org", Some("r2")).is_err());
        assert!(validate(fixture(1), "org", None).is_err());
        let w = validate(fixture(0), "org", Some("r1")).unwrap();
        assert_eq!(w.items[0].incident(), "incident");
    }
}
