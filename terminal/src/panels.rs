//! Read-only views. Keep web-only administration outside the SSH gateway.
use super::*;
use serde_json::Value;
use std::collections::HashMap;

const MENU: &[(char, &str)] = &[
    ('0', "Fleet overview"),
    ('n', "Network dependencies"),
    ('4', "Recent events"),
    ('5', "Wireless issues"),
    ('6', "Sites"),
    ('7', "Alert rules"),
    ('8', "Resolved alerts"),
    ('9', "Device groups"),
    ('v', "Device tags"),
    ('p', "Templates · config:read"),
    ('i', "Device details"),
    ('g', "Traffic charts"),
    ('c', "CPU and memory charts"),
    ('w', "Wireless readings"),
    ('l', "Device alerts"),
    ('k', "Service checks"),
    ('o', "Stored logs · logs:read"),
    ('x', "Traffic flows · flows:read"),
    ('m', "SNMP metrics"),
    ('b', "Backup timeline · config:read"),
    ('f', "Configuration changes · config:read"),
];
pub(super) fn shortcut(key: KeyCode) -> bool {
    match key {
        KeyCode::Enter | KeyCode::Char('?') => true,
        KeyCode::Char(c) => MENU.iter().any(|m| m.0 == c),
        _ => false,
    }
}

fn text(v: &Value) -> String {
    match v {
        Value::String(s) => s.clone(),
        Value::Number(n) => n.to_string(),
        Value::Bool(b) => if *b { "yes" } else { "no" }.into(),
        _ => "—".into(),
    }
}

fn table(data: &[Value], tenant: Uuid, fields: &str) -> Result<Vec<String>> {
    let expected = tenant.to_string();
    data.iter()
        .map(|row| {
            ensure!(
                row.is_object() && row.get("tenant_id").is_none_or(|id| id == &expected),
                "Unexpected organization"
            );
            Ok(fields
                .split_whitespace()
                .map(|field| text(&row[field]))
                .collect::<Vec<_>>()
                .join("  "))
        })
        .collect()
}

fn summary(rows: &[Row], network: bool) -> Vec<String> {
    let hosts: HashMap<_, _> = rows
        .iter()
        .map(|r| (r.id.as_str(), r.hostname.as_deref().unwrap_or("—")))
        .collect();
    if network {
        return rows
            .iter()
            .map(|r| {
                let parent = r.upstream_id.as_deref().and_then(|i| hosts.get(i));
                let host = hosts[r.id.as_str()];
                match parent {
                    Some(p) => format!(
                        "{p} → {host} · {} · {}",
                        r.relationship.as_deref().unwrap_or("Upstream"),
                        r.status
                    ),
                    None => format!("{host} · {} · no recorded parent", r.status),
                }
            })
            .collect();
    }
    let mut counts = std::collections::BTreeMap::new();
    let mut issues = Vec::new();
    for r in rows {
        let family = r.platform();
        let pair = counts.entry(family).or_insert((0, 0));
        pair.1 += 1;
        if r.status == "online" {
            pair.0 += 1
        } else {
            issues.push(format!(
                "{}  {}  {}",
                r.status,
                hosts[r.id.as_str()],
                r.last_seen.as_deref().unwrap_or("never")
            ));
        }
    }
    let mut lines = vec![format!(
        "{} devices · {} need review",
        rows.len(),
        issues.len()
    )];
    lines.extend(
        counts
            .into_iter()
            .map(|(k, (online, total))| format!("{k}  {online}/{total} online")),
    );
    lines.extend(issues);
    lines
}

fn load(client: &Client, opts: &Options, device: Option<Uuid>, key: char) -> Result<Vec<String>> {
    let read = |path: &str| -> Result<Value> {
        get(
            client,
            opts,
            opts.server
                .join(&format!("/api/tenants/{}/{path}", opts.tenant))?,
        )
    };
    if matches!(key, '0' | 'n') {
        return Ok(summary(&fleet(client, opts)?, key == 'n'));
    }
    let (path, fields) = match key {
        '4' => (
            "events?limit=200",
            "timestamp device_hostname severity title",
        ),
        '5' => (
            "fleet/wireless-issues",
            "hostname interface issue client_count",
        ),
        '6' => ("sites", "name online_count device_count alert_count"),
        '7' => (
            "alert-rules",
            "name enabled metric operator threshold severity",
        ),
        '8' => (
            "alerts?status=resolved&per_page=200",
            "resolved_at device_hostname severity metric",
        ),
        '9' => ("device-groups", "name device_count description"),
        'v' => ("device-tags", "name color"),
        'p' => ("templates", "name updated_at description"),
        _ => {
            let Some(id) = device else {
                return Ok(Vec::new());
            };
            let (suffix, cols) = match key {
                'i' => (
                    "",
                    concat!(
                        "hostname status ip_address device_type model firmware_version ",
                        "routeros_version site_name sector_name last_seen poll_error_kind"
                    ),
                ),
                'g' => ("/metrics/interfaces/list", ""),
                'w' => (
                    "/metrics/wireless/latest",
                    "interface client_count avg_signal ccq frequency time",
                ),
                'k' => return checks::lines(read("checks")?, id),
                'l' => (
                    "/alerts?per_page=100",
                    "fired_at status severity metric message",
                ),
                'm' => ("/metrics/snmp/names", "metric_group metric_name"),
                'f' => (
                    "/config-history?limit=200",
                    "created_at component lines_added lines_removed",
                ),
                'b' => (
                    "/config/backups",
                    "created_at trigger_type lines_added lines_removed commit_sha",
                ),
                _ => anyhow::bail!("Unknown page"),
            };
            let result = read(&format!("devices/{id}{suffix}"))?;
            if key == 'i' {
                ensure!(result["id"] == id.to_string(), "Unexpected device");
                let mut lines: Vec<_> = cols
                    .split_whitespace()
                    .map(|f| format!("{:20} {}", f.replace('_', " "), text(&result[f])))
                    .collect();
                for field in ["groups", "tags"] {
                    let names = result[field]
                        .as_array()
                        .into_iter()
                        .flatten()
                        .map(|v| text(&v["name"]))
                        .collect::<Vec<_>>();
                    if !names.is_empty() {
                        lines.push(format!("{field:20} {}", names.join(", ")))
                    }
                }
                return Ok(lines);
            }
            if key == 'g' {
                let mut names: Vec<String> = serde_json::from_value(result)?;
                names.retain(|s| !s.trim().is_empty() && !s.contains(char::is_control));
                return Ok(names);
            }
            let items = if key == 'l' {
                &result["items"]
            } else {
                &result
            };
            let rows = items
                .as_array()
                .ok_or_else(|| anyhow::anyhow!("Expected list"))?;
            ensure!(
                rows.iter()
                    .all(|r| r.get("device_id").is_none_or(|d| d == &id.to_string())),
                "Unexpected device"
            );
            return table(rows, opts.tenant, cols);
        }
    };
    let result = read(path)?;
    let values = match key {
        '6' => &result["sites"],
        '8' => &result["items"],
        _ => &result,
    };
    table(
        values
            .as_array()
            .ok_or_else(|| anyhow::anyhow!("Expected list"))?,
        opts.tenant,
        fields,
    )
}

fn heading(key: char) -> &'static str {
    match key {
        '4' => "Latest 200 · Time / Device / Severity / Event",
        '5' => "AP / Interface / Issue / Clients · top 10",
        '6' => "Site / Online / Total / Alerts",
        '7' => "Rule / Enabled / Metric / Operator / Threshold / Severity",
        '8' => "Latest 200 · Resolved / Device / Severity / Metric",
        '9' => "Group / Devices / Description",
        'w' => "Interface / Clients / Signal dBm / CCQ / Frequency / Sample",
        'f' => "Latest 200 · Date / Component / Lines added / Removed",
        'b' => "Date / Trigger / Lines added / Removed / Commit",
        'l' => "Latest 100 · Time / State / Severity / Metric / Message",
        'g' => "Select an interface and press Enter to graph traffic",
        'i' => "g Traffic  c Health  w Wireless  l Alerts  k Checks  b Backups  m SNMP",
        'k' => "State / Check / Kind and target / From / Last result · each place below its check",
        '?' => "Choose a view · h for device history from the main list",
        _ => "Snapshot · r refresh",
    }
}

pub(super) fn open(
    client: &Client,
    opts: &Options,
    device: Option<Uuid>,
    host: &str,
    code: KeyCode,
    beacon: &mut bool,
) -> Result<()> {
    let mut key = if let KeyCode::Char(c) = code { c } else { 'i' };
    let mut out = io::stdout();
    let mut selected = 0usize;
    let mut offset = 0usize;
    let mut term = String::new();
    let mut editing = false;
    let mut previous = key;
    'view: loop {
        let menu = key == '?';
        let title = MENU.iter().find(|m| m.0 == key).map_or("Views", |m| m.1);
        let device_view = "igcwblmfk".contains(key);
        if let ('c', Some(id)) = (key, device) {
            return charts::show(client, opts, id, host, None, beacon);
        }
        if key == 'o' {
            return logs::show(client, opts, device, host, beacon);
        }
        if key == 'x' {
            return flows::show(client, opts, device, host, beacon);
        }
        let rows = if menu {
            MENU.iter().map(|(k, t)| format!("{k}   {t}")).collect()
        } else {
            execute!(out, MoveTo(0, 0), Clear(ClearType::All), Print("Loading…"))?;
            load(client, opts, device, key)?
        };
        if previous != key {
            previous = key;
            selected = 0;
            offset = 0;
            term.clear();
            editing = false;
        }
        let expires = Instant::now() + Duration::from_secs(opts.refresh_seconds);
        loop {
            let (w, h) = terminal::size()?;
            let accent = if *beacon {
                Color::DarkBlue
            } else {
                Color::Cyan
            };
            let count = usize::from(h.saturating_sub(6)).max(1);
            let needle = term.to_lowercase();
            let visible: Vec<_> = rows
                .iter()
                .enumerate()
                .filter(|(_, s)| s.to_lowercase().contains(&needle))
                .collect();
            let last = visible.len().saturating_sub(1);
            selected = selected.min(last);
            let start = selected / count * count;
            let name = if device_view { host } else { "Organization" };
            let status = if editing {
                format!("Find: {term}_")
            } else {
                format!(
                    "{} of {}  / Find  Esc Back  ←→ Scroll  t Theme",
                    if visible.is_empty() { 0 } else { selected + 1 },
                    visible.len()
                )
            };
            queue!(
                out,
                MoveTo(0, 0),
                Clear(ClearType::All),
                SetForegroundColor(accent),
                Print(clean(&format!("{title} · {name}"), w)),
                ResetColor,
                MoveTo(0, 1),
                Print(clean(heading(key), w))
            )?;
            if visible.is_empty() {
                queue!(
                    out,
                    MoveTo(0, 3),
                    Print(clean(
                        if device_view && device.is_none() {
                            "Select a device first"
                        } else {
                            "No results in this view"
                        },
                        w
                    ))
                )?;
            }
            for (n, (_, line)) in visible.iter().enumerate().skip(start).take(count) {
                let marker = if n == selected {
                    queue!(out, SetForegroundColor(accent))?;
                    "> "
                } else {
                    "  "
                };
                let part: String = line.chars().skip(offset).take(w.into()).collect();
                queue!(
                    out,
                    MoveTo(0, (n - start + 3) as u16),
                    Print(clean(&format!("{marker}{part}"), w)),
                    ResetColor
                )?;
            }
            queue!(
                out,
                MoveTo(0, h.saturating_sub(1)),
                Print(clean(&status, w))
            )?;
            out.flush()?;
            if !menu && !event::poll(expires.saturating_duration_since(Instant::now()))? {
                continue 'view;
            }
            let Event::Key(k) = event::read()? else {
                continue;
            };
            if k.kind == KeyEventKind::Release {
                continue;
            }
            if k.code == KeyCode::Char('c') && k.modifiers.contains(KeyModifiers::CONTROL) {
                return Ok(());
            }
            if editing {
                match k.code {
                    KeyCode::Esc => {
                        term.clear();
                        editing = false;
                    }
                    KeyCode::Enter => editing = false,
                    KeyCode::Backspace => {
                        term.pop();
                    }
                    KeyCode::Char(c) if !c.is_control() && term.len() < 120 => term.push(c),
                    _ => {}
                }
                selected = 0;
                continue;
            }
            match k.code {
                KeyCode::Esc | KeyCode::Char('q') => return Ok(()),
                KeyCode::Up => selected = selected.saturating_sub(1),
                KeyCode::Down => selected = (selected + 1).min(last),
                KeyCode::PageUp => selected = selected.saturating_sub(count),
                KeyCode::PageDown => selected = (selected + count).min(last),
                KeyCode::Left => offset = offset.saturating_sub(12),
                KeyCode::Right => {
                    offset = (offset + 12).min(
                        rows.iter()
                            .map(|s| s.chars().count())
                            .max()
                            .unwrap_or(0)
                            .saturating_sub(1),
                    )
                }
                KeyCode::Home => selected = 0,
                KeyCode::End => selected = last,
                KeyCode::Char('t') => *beacon = !*beacon,
                KeyCode::Char('r') => continue 'view,
                KeyCode::Char('/') => {
                    term.clear();
                    editing = true;
                    offset = 0;
                }
                KeyCode::Enter if menu => {
                    if let Some((i, _)) = visible.get(selected) {
                        key = MENU[*i].0;
                        continue 'view;
                    }
                }
                KeyCode::Enter if key == 'g' => {
                    if let (Some(id), Some((_, interface))) = (device, visible.get(selected)) {
                        charts::show(client, opts, id, host, Some(interface), beacon)?;
                    }
                }
                KeyCode::Char(c) if MENU.iter().any(|m| m.0 == c) => {
                    key = c;
                    continue 'view;
                }
                _ => {}
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn display_only_selected_columns_from_one_tenant() {
        let id = Uuid::nil();
        let row = json!({"tenant_id":id.to_string(),"name":"test","enabled":false,"value":0,"other":"omit"});
        assert_eq!(
            table(&[row], id, "name enabled value missing").unwrap(),
            ["test  no  0  —"]
        );
        assert!(table(&[json!({"tenant_id":"other"})], id, "name").is_err());
    }

    #[test]
    fn dependencies_are_recorded_not_inferred() {
        let rows:Vec<Row>=serde_json::from_value(json!([
            {"id":"a","hostname":"Core","tenant_id":"t","status":"online","unifi_linked":true},
            {"id":"b","hostname":"Edge","tenant_id":"t","status":"offline","upstream_id":"a","relationship":"Uplink"},
            {"id":"c","hostname":"Other","tenant_id":"t","status":"unknown","upstream_id":"missing"}
        ])).unwrap();
        let links = summary(&rows, true);
        assert_eq!(links[1], "Core → Edge · Uplink · offline");
        assert!(links[2].contains("no recorded parent"));
        let lines = summary(&rows, false);
        assert!(lines[0].contains("2 need review"));
        assert!(lines.iter().any(|line| line == "UniFi  1/1 online"));
    }
}
