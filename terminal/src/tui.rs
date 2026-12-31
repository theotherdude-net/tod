#[path = "charts.rs"]
mod charts;
#[path = "checks.rs"]
mod checks;
#[path = "evidence.rs"]
mod evidence;
#[path = "flows.rs"]
mod flows;
#[path = "logs.rs"]
mod logs;
#[path = "panels.rs"]
mod panels;
use anyhow::{ensure, Result};
use crossterm::{
    cursor::{Hide, MoveTo, Show},
    event::{self, Event, KeyCode, KeyEventKind, KeyModifiers},
    execute, queue,
    style::{Color, Print, ResetColor, SetForegroundColor},
    terminal::{self, Clear, ClearType, EnterAlternateScreen, LeaveAlternateScreen},
};
use reqwest::{
    blocking::{Client, Response},
    redirect::Policy,
    Url,
};
use serde::Deserialize;
use std::{
    io::{self, IsTerminal, Write},
    time::{Duration, Instant},
};
use uuid::Uuid;

#[derive(clap::Args)]
pub struct Options {
    #[arg(long)]
    server: Url,
    #[arg(long)]
    tenant: Uuid,
    #[arg(long)]
    key_file: std::path::PathBuf,
    /// Use the bundled gateway’s local API socket.
    #[arg(long)]
    bundled: bool,
    /// Use Beacon colors on a light terminal (default Sonar).
    #[arg(long)]
    beacon: bool,
    /// Enable confirmed acknowledgement and one-hour silence (requires alerts:write).
    #[arg(long)]
    allow_alert_actions: bool,
    #[arg(long, default_value_t=30, value_parser=clap::value_parser!(u64).range(10..=3600))]
    refresh_seconds: u64,
}

#[derive(Deserialize)]
struct Page {
    items: Vec<Row>,
    total: usize,
    #[serde(skip)]
    totals: Option<String>,
}

#[derive(Deserialize)]
struct Row {
    device_id: Option<String>,
    id: String,
    tenant_id: String,
    uptime_seconds: Option<u64>,
    last_cpu_load: Option<i32>,
    last_memory_used_pct: Option<i32>,
    acknowledged_at: Option<String>,
    silenced_until: Option<String>,
    #[serde(alias = "device_hostname")]
    hostname: Option<String>,
    ip_address: Option<String>,
    status: String,
    model: Option<String>,
    device_type: Option<String>,
    site_name: Option<String>,
    #[serde(default)]
    unifi_linked: bool,
    upstream_id: Option<String>,
    relationship: Option<String>,
    last_seen: Option<String>,
    severity: Option<String>,
    message: Option<String>,
}

impl Row {
    fn platform(&self) -> &str {
        if self.unifi_linked {
            return "UniFi";
        }
        match self.device_type.as_deref() {
            Some("routeros") => "MikroTik",
            Some("proxmox") => "Proxmox VE",
            Some("snmp") => "SNMP",
            _ => "Other",
        }
    }

    fn line(&self, selected: bool, width: u16) -> String {
        let name = self.hostname.as_deref().unwrap_or("Unknown");
        let state = self.severity.as_ref().unwrap_or(&self.status);
        let ip = self.ip_address.as_deref().unwrap_or("");
        let marker = if selected { ">" } else { " " };
        if width < 65 || ip.is_empty() {
            format!("{marker} {state:8} {name}")
        } else {
            format!("{marker} {state:12} {ip:16} {name}")
        }
    }
}

// Match the web workspace's default last-contact threshold.
fn mark_stale(rows: &mut [Row], now: i64) {
    for row in rows {
        if row.status == "online"
            && !row
                .last_seen
                .as_deref()
                .and_then(|s| chrono::DateTime::parse_from_rfc3339(s).ok())
                .is_some_and(|seen| seen.timestamp() >= now - 600)
        {
            row.status = "stale".into();
        }
    }
}

fn fleet(client: &Client, opts: &Options) -> Result<Vec<Row>> {
    let url = opts
        .server
        .join(&format!("/api/tenants/{}/fleet/summary", opts.tenant))?;
    let mut rows: Vec<Row> = get(client, opts, url)?;
    let tenant = opts.tenant.to_string();
    ensure!(
        rows.iter().all(|r| r.tenant_id == tenant),
        "Unexpected fleet organization"
    );
    mark_stale(
        &mut rows,
        chrono::DateTime::<chrono::Utc>::from(std::time::SystemTime::now()).timestamp(),
    );
    Ok(rows)
}

fn inventory(rows: Vec<Row>, page: usize, filter: &str, review: bool) -> Page {
    let online = rows.iter().filter(|r| r.status == "online").count();
    let offline = rows.iter().filter(|r| r.status == "offline").count();
    let totals = Some(format!(
        "Fleet {}   Online {online}   Offline {offline}   Other {}",
        rows.len(),
        rows.len() - online - offline
    ));
    let search = filter.to_lowercase();
    let mut items: Vec<_> = rows
        .into_iter()
        .filter(|r| {
            if review && r.status == "online" {
                return false;
            }
            search.is_empty()
                || [
                    &r.hostname,
                    &r.ip_address,
                    &r.model,
                    &r.site_name,
                    &r.device_type,
                ]
                .into_iter()
                .flatten()
                .any(|field| field.to_lowercase().contains(&search))
                || r.status.to_lowercase().contains(&search)
                || r.platform().to_lowercase().contains(&search)
        })
        .collect();
    let total = items.len();
    items = items.into_iter().skip((page - 1) * 25).take(25).collect();
    Page {
        items,
        total,
        totals,
    }
}

fn send(client: &Client, url: Url, key: &str) -> Result<Response> {
    client
        .get(url)
        .bearer_auth(key)
        .send()
        .map_err(|_| anyhow::anyhow!("Cannot reach TOD. Check address and TLS."))
}

fn get<T: serde::de::DeserializeOwned>(client: &Client, opts: &Options, url: Url) -> Result<T> {
    got(client, url, &crate::ssh::gateway_key(&opts.key_file)?)
}

fn got<T: serde::de::DeserializeOwned>(client: &Client, url: Url, key: &str) -> Result<T> {
    let response = send(client, url, key)?;
    ensure!(
        response.status().is_success(),
        "TOD returned HTTP {}",
        response.status()
    );
    body(response)
}

fn body<T: serde::de::DeserializeOwned>(response: Response) -> Result<T> {
    use std::io::Read;
    let mut bytes = Vec::new();
    const LIMIT: u64 = 8 * 1024 * 1024;
    response.take(LIMIT + 1).read_to_end(&mut bytes)?;
    ensure!(bytes.len() as u64 <= LIMIT, "Response too large");
    Ok(serde_json::from_slice(&bytes)?)
}

fn fetch(
    client: &Client,
    opts: &Options,
    alerts: bool,
    page: usize,
    filter: &str,
    review: bool,
) -> Result<Page> {
    if !alerts {
        return Ok(inventory(fleet(client, opts)?, page, filter, review));
    }
    let url = opts.server.join(&format!(
        "/api/tenants/{}/alerts?status=firing&per_page=25&page={page}",
        opts.tenant
    ))?;
    let tenant = opts.tenant.to_string();
    let data: Page = get(client, opts, url)?;
    ensure!(
        data.items.iter().all(|r| r.tenant_id == tenant),
        "Unexpected alert organization"
    );
    Ok(data)
}

#[derive(Clone, Copy)]
enum Action {
    Acknowledge,
    Silence,
}
impl Action {
    fn label(self) -> &'static str {
        match self {
            Self::Acknowledge => "Acknowledge",
            Self::Silence => "Silence for 60 min",
        }
    }
    fn apply(self, client: &Client, opts: &Options, id: Uuid) -> Result<&'static str> {
        ensure!(opts.allow_alert_actions, "Read-only gateway");
        let path = match self {
            Self::Acknowledge => "acknowledge",
            Self::Silence => "silence",
        };
        let url = opts
            .server
            .join(&format!("/api/tenants/{}/alerts/{id}/{path}", opts.tenant))?;
        let request = client
            .post(url)
            .bearer_auth(crate::ssh::gateway_key(&opts.key_file)?);
        let request = match self {
            Self::Acknowledge => request,
            Self::Silence => request.json(&serde_json::json!({"duration_minutes":60})),
        };
        Ok(match request.send() {
            Ok(r) if r.status().is_success() => "Alert updated",
            Ok(r) if r.status().as_u16() == 403 => "Denied. Check alerts:write scope",
            Ok(r) if r.status().is_client_error() => "Request rejected. Check current alert",
            _ => "Update uncertain. Verify before retrying",
        })
    }
}

fn percent(v: Option<i32>) -> String {
    v.map_or_else(|| "—".into(), |n| format!("{n}%"))
}
fn selection(data: &Page, previous: Option<&str>) -> usize {
    data.items
        .iter()
        .position(|r| Some(r.id.as_str()) == previous)
        .unwrap_or(0)
}

struct Screen;
impl Drop for Screen {
    fn drop(&mut self) {
        let _ = execute!(io::stdout(), ResetColor, Show, LeaveAlternateScreen);
        let _ = terminal::disable_raw_mode();
    }
}

// Never interpret terminal controls or text direction overrides from inventory or notification fields.
fn clean(text: &str, width: u16) -> String {
    text.chars()
        .filter(|c| {
            !c.is_control()
                && !matches!(c, '\u{202a}'..='\u{202e}' | '\u{2066}'..='\u{2069}'
                    | '\u{2028}' | '\u{2029}' | '\u{feff}')
        })
        .take(width.saturating_sub(1) as usize)
        .collect()
}

pub fn run(opts: Options) -> Result<()> {
    ensure!(
        if opts.bundled {
            opts.server.as_str() == "http://localhost/"
        } else {
            opts.server.scheme() == "https"
        } && opts.server.username().is_empty()
            && opts.server.password().is_none()
            && opts.server.path() == "/"
            && opts.server.query().is_none()
            && opts.server.fragment().is_none(),
        "Use an HTTPS origin without credentials or path"
    );
    let mut builder = Client::builder();
    if opts.bundled {
        #[cfg(unix)]
        {
            builder = builder.no_proxy().unix_socket("/run/tod-terminal/api.sock");
        }
        #[cfg(not(unix))]
        anyhow::bail!("Bundled gateway requires Unix");
    }
    let client = builder
        .timeout(Duration::from_secs(10))
        .redirect(Policy::none())
        .build()?;
    let mut out = io::stdout();
    ensure!(
        out.is_terminal() && io::stdin().is_terminal(),
        "Interactive terminal required"
    );
    let mut beacon = opts.beacon;
    let (mut alerts, mut page, mut selected) = (false, 1, 0usize);
    let mut filter = String::new();
    let mut review = false;
    let mut editing: Option<String> = None;
    let mut data = fetch(&client, &opts, alerts, page, &filter, review)?;
    let interval = Duration::from_secs(opts.refresh_seconds);
    let mut next = Instant::now() + interval;
    let mut pending: Option<(Action, Uuid)> = None;
    let mut notice = "";
    terminal::enable_raw_mode()?;
    let _screen = Screen;
    execute!(out, EnterAlternateScreen, Hide)?;
    loop {
        let paused = pending.is_some() || editing.is_some();
        if !paused && Instant::now() >= next {
            let previous = data.items.get(selected).map(|r| r.id.clone());
            let mut updated = fetch(&client, &opts, alerts, page, &filter, review)?;
            if page > 1 && updated.items.is_empty() {
                page = 1;
                updated = fetch(&client, &opts, alerts, page, &filter, review)?;
            }
            selected = selection(&updated, previous.as_deref());
            data = updated;
            next = Instant::now() + interval;
        }
        let (w, h) = terminal::size()?;
        let accent = if beacon { Color::DarkBlue } else { Color::Cyan };
        let count = usize::from(h.saturating_sub(9)).max(1);
        let start = (selected / count) * count;
        queue!(
            out,
            MoveTo(0, 0),
            Clear(ClearType::All),
            SetForegroundColor(accent)
        )?;
        let compact = w < 65;
        let title = if alerts {
            "Alerts"
        } else if review {
            "Review"
        } else {
            "Devices"
        };
        let theme = if beacon { "Beacon" } else { "Sonar" };
        queue!(
            out,
            Print(clean(
                &format!(
                    "TOD {theme} · {title} {} · {page}/{}",
                    data.total,
                    data.total.div_ceil(25).max(1)
                ),
                w
            )),
            ResetColor,
            MoveTo(0, 1),
            Print(clean(
                &if !alerts && !filter.is_empty() {
                    format!("Filter {filter} · Org {}", opts.tenant)
                } else if compact {
                    format!("Org {:.8} · ! Needs review", opts.tenant.to_string())
                } else {
                    format!("Organization {}", opts.tenant)
                },
                w
            ))
        )?;
        let summary = data
            .totals
            .as_deref()
            .unwrap_or(if opts.allow_alert_actions {
                "a Ack   s Silence 60m   Y confirm"
            } else {
                "Read-only · includes silenced events"
            });
        let refresh = if paused {
            "Paused".into()
        } else {
            format!("Refresh {}s", opts.refresh_seconds)
        };
        queue!(
            out,
            MoveTo(0, 2),
            Print(clean(&format!("{summary}   {refresh}"), w))
        )?;
        for (i, row) in data.items.iter().enumerate().skip(start).take(count) {
            if i == selected {
                queue!(out, SetForegroundColor(accent))?;
            }
            queue!(
                out,
                MoveTo(0, 4 + (i - start) as u16),
                Print(clean(&row.line(i == selected, w), w)),
                ResetColor
            )?;
        }
        let detail = match data.items.get(selected) {
            Some(row) if alerts => row.message.clone().unwrap_or_default(),
            Some(row) if compact => format!(
                "{} · {}",
                row.ip_address.as_deref().unwrap_or("—"),
                row.model.as_deref().unwrap_or(row.platform())
            ),
            Some(row) => format!(
                "{} · Last seen {}",
                row.model.as_deref().unwrap_or("Unknown model"),
                row.last_seen.as_deref().unwrap_or("never")
            ),
            None if alerts => "No firing alerts".into(),
            None if review => "No matches · ! show all".into(),
            None => "No results · / change search".into(),
        };
        let metrics = match data.items.get(selected) {
            Some(row) if alerts => format!(
                "{} · Silence until {}",
                if row.acknowledged_at.is_some() {
                    "Acknowledged"
                } else {
                    "Unacknowledged"
                },
                row.silenced_until.as_deref().unwrap_or("—")
            ),
            Some(row) if compact => format!(
                "CPU {}  RAM {}  {}",
                percent(row.last_cpu_load),
                percent(row.last_memory_used_pct),
                row.uptime_seconds.map_or_else(
                    || "—".into(),
                    |s| format!("{}d {}h", s / 86400, s / 3600 % 24)
                )
            ),
            Some(row) => format!(
                "Last CPU {}   Memory {}   Uptime {}",
                percent(row.last_cpu_load),
                percent(row.last_memory_used_pct),
                row.uptime_seconds.map_or_else(
                    || "—".into(),
                    |s| format!("{}d {}h {}m", s / 86400, s / 3600 % 24, s / 60 % 60)
                )
            ),
            None => String::new(),
        };
        let footer = editing
            .as_ref()
            .map(|s| format!("Find device: {s}_"))
            .unwrap_or_else(|| {
                if compact { "? Menu  / Find  Enter Info  q Quit" }
                else { "? Menu  / Find  Enter Details  g Traffic  1 Devices  2 Alerts  3 History  q Quit" }.into()
            });
        let footer = if let Some((action, id)) = pending {
            format!("{}? Y yes / Esc cancel · {id}", action.label())
        } else {
            footer
        };
        queue!(
            out,
            MoveTo(0, h.saturating_sub(4)),
            Print(clean(&metrics, w)),
            MoveTo(0, h.saturating_sub(3)),
            Print(clean(&detail, w)),
            MoveTo(0, h.saturating_sub(2)),
            Print(clean(
                if notice.is_empty() {
                    if compact {
                        "↑↓ Pick  ←→ Page  ! Review  t Theme"
                    } else {
                        "↑↓ Select  ←→ Page  ! Review  h History  c Health  n Network  t Theme  r Reload"
                    }
                } else {
                    notice
                },
                w
            )),
            MoveTo(0, h.saturating_sub(1)),
            SetForegroundColor(accent),
            Print(clean(&footer, w)),
            ResetColor
        )?;
        out.flush()?;
        if !paused && !event::poll(next.saturating_duration_since(Instant::now()))? {
            continue;
        }
        let Event::Key(key) = event::read()? else {
            continue;
        };
        if key.kind == KeyEventKind::Release {
            continue;
        }
        if key.code == KeyCode::Char('c') && key.modifiers.contains(KeyModifiers::CONTROL) {
            break;
        }
        notice = "";
        if let Some((action, id)) = pending.take() {
            if key.code == KeyCode::Char('Y') {
                notice = action.apply(&client, &opts, id)?;
                next = Instant::now();
            }
            continue;
        }
        if let Some(s) = editing.as_mut() {
            match key.code {
                KeyCode::Enter => {
                    filter = editing.take().unwrap();
                    alerts = false;
                    page = 1;
                }
                KeyCode::Esc => {
                    editing = None;
                    continue;
                }
                KeyCode::Backspace => {
                    s.pop();
                    continue;
                }
                KeyCode::Char(c) if s.len() < 120 => {
                    s.push(c);
                    continue;
                }
                _ => continue,
            }
        } else {
            match key.code {
                KeyCode::Char('q') | KeyCode::Esc => break,
                KeyCode::PageDown if page * 25 < data.total => page += 1,
                KeyCode::PageUp if page > 1 => page -= 1,
                KeyCode::Home => {
                    selected = 0;
                    continue;
                }
                KeyCode::End => {
                    selected = data.items.len().saturating_sub(1);
                    continue;
                }
                code if panels::shortcut(code) => {
                    let row = data.items.get(selected);
                    let id = row
                        .and_then(|r| {
                            if alerts {
                                r.device_id.as_deref()
                            } else {
                                Some(&r.id)
                            }
                        })
                        .and_then(|s| Uuid::parse_str(s).ok());
                    let host = row.and_then(|r| r.hostname.as_deref()).unwrap_or("Device");
                    if let Err(error) =
                        panels::open(&client, &opts, id, host, key.code, &mut beacon)
                    {
                        notice = if error.to_string().contains("403") {
                            "Access denied · check gateway scopes"
                        } else {
                            "View unavailable · check connection, device and permissions"
                        };
                    }
                    next = Instant::now();
                    continue;
                }
                KeyCode::Char('3' | 'h') => {
                    let device = if key.code == KeyCode::Char('h') {
                        let Some(row) = data.items.get(selected) else {
                            continue;
                        };
                        if alerts && row.device_id.is_none() {
                            notice = "No device for this alert";
                            continue;
                        }
                        if alerts {
                            row.device_id.as_deref()
                        } else {
                            Some(row.id.as_str())
                        }
                    } else {
                        None
                    };
                    if evidence::browse(&client, &opts, device, accent).is_err() {
                        notice =
                            "History unavailable. Check RKS, device access and both read scopes.";
                    }
                    next = Instant::now();
                    continue;
                }
                KeyCode::Char('!') => {
                    review = alerts || !review;
                    alerts = false;
                    page = 1;
                }
                KeyCode::Char('1' | '2') => {
                    review = false;
                    alerts = key.code == KeyCode::Char('2');
                    page = 1;
                    filter.clear();
                }
                KeyCode::Char('/') => {
                    editing = Some(String::new());
                    continue;
                }
                KeyCode::Char('t') => {
                    beacon = !beacon;
                    continue;
                }
                KeyCode::Down => {
                    selected = (selected + 1).min(data.items.len().saturating_sub(1));
                    continue;
                }
                KeyCode::Up => {
                    selected = selected.saturating_sub(1);
                    continue;
                }
                KeyCode::Left if page > 1 => page -= 1,
                KeyCode::Right if page * 25 < data.total => page += 1,
                KeyCode::Char('a' | 's') if alerts && opts.allow_alert_actions => {
                    if let Some(row) = data.items.get(selected) {
                        let action = if key.code == KeyCode::Char('a') {
                            Action::Acknowledge
                        } else {
                            Action::Silence
                        };
                        pending = Some((action, Uuid::parse_str(&row.id)?));
                    }
                    continue;
                }
                KeyCode::Char('r') => {
                    next = Instant::now();
                    continue;
                }
                _ => continue,
            }
        }
        selected = 0;
        data = fetch(&client, &opts, alerts, page, &filter, review)?;
        next = Instant::now() + interval;
    }
    Ok(())
}

/// A loopback HTTP server for view tests. `reply` gets the request line and headers and
/// returns the status, any extra header lines and the JSON body.
#[cfg(test)]
fn loopback(
    reply: impl Fn(&str, &[String]) -> (&'static str, &'static str, serde_json::Value) + Send + 'static,
) -> Url {
    use std::io::{BufRead, BufReader};
    let listener = std::net::TcpListener::bind("127.0.0.1:0").unwrap();
    let server = Url::parse(&format!("http://{}/", listener.local_addr().unwrap())).unwrap();
    std::thread::spawn(move || {
        for stream in listener.incoming() {
            let mut stream = stream.unwrap();
            let mut lines = BufReader::new(stream.try_clone().unwrap()).lines();
            let first = lines.next().unwrap().unwrap();
            let headers: Vec<String> = lines
                .map(|line| line.unwrap())
                .take_while(|line| !line.is_empty())
                .collect();
            let (status, extra, body) = reply(&first, &headers);
            let body = body.to_string();
            write!(
                stream,
                "HTTP/1.1 {status}\r\n{extra}Connection: close\r\nContent-Length: {}\r\n\r\n{body}",
                body.len()
            )
            .unwrap();
        }
    });
    server
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn provider_inventory_and_platform_filter() {
        let cases: Vec<serde_json::Value> =
            serde_json::from_str(include_str!("../../backend/tests/fixtures/providers.json"))
                .unwrap();
        for case in cases {
            let row: Row = serde_json::from_value(serde_json::json!({
                "id": "device", "tenant_id": "org", "status": "online",
                "device_type": case["device_type"], "unifi_linked": case["unifi_linked"]
            }))
            .unwrap();
            let platform = case["platform"].as_str().unwrap();
            assert_eq!(row.platform(), platform);
            let visible = inventory(vec![row], 1, platform, false).total == 1;
            let capabilities = case["capabilities"].as_array().unwrap();
            assert_eq!(visible, capabilities.iter().any(|v| v == "inventory"));
        }
    }

    #[test]
    fn whole_fleet_totals_and_stable_selection() {
        let rows=(0..27).map(|i|serde_json::from_value(serde_json::json!({"id":i.to_string(),"tenant_id":"x","hostname":format!("AP{i}"),"status":if i==0{"offline"}else{"online"}})).unwrap()).collect();
        let data = inventory(rows, 1, "ap2", false);
        assert_eq!(data.total, 8);
        assert_eq!(selection(&data, Some("21")), 2);
        assert_eq!(selection(&data, Some("gone")), 0);
        assert_eq!(
            data.totals.unwrap(),
            "Fleet 27   Online 26   Offline 1   Other 0"
        );
    }
    #[test]
    fn review_matches_default_contact_window_and_platform() {
        let mut rows:Vec<Row>=serde_json::from_value(serde_json::json!([
            {"id":"a","tenant_id":"x","status":"online","last_seen":"1970-01-01T00:00:01Z"},
            {"id":"b","tenant_id":"x","status":"online","last_seen":"1970-01-01T00:00:00Z","device_type":"routeros","hostname":"Branch gateway","ip_address":"192.0.2.1"},
            {"id":"c","tenant_id":"x","status":"online"},
            {"id":"d","tenant_id":"x","status":"offline"}
        ])).unwrap();
        mark_stale(&mut rows, 601);
        assert_eq!(
            rows.iter().map(|r| r.status.as_str()).collect::<Vec<_>>(),
            ["online", "stale", "stale", "offline"]
        );
        assert!(clean(&rows[1].line(true, 36), 36).contains("Branch gateway"));
        assert!(rows[1].line(true, 80).contains("192.0.2.1"));
        assert_eq!(inventory(rows, 1, "mikrotik", true).total, 1);
    }
    #[test]
    fn strips_terminal_controls() {
        assert_eq!(clean("AP\x1b[2J\r\n\u{009b}", 30), "AP[2J");
        assert_eq!(clean("long", 3), "lo");
    }
    #[test]
    fn strips_direction_and_line_overrides() {
        let marks = ('\u{202a}'..='\u{202e}').chain('\u{2066}'..='\u{2069}');
        let text: String = marks.chain("a\u{2028}\u{2029}\u{feff}é".chars()).collect();
        assert_eq!(clean(&text, 30), "aé");
        // Letters of right-to-left scripts and joiners inside emoji are kept.
        let kept = "שלום مرحبا 👨\u{200d}👩";
        assert_eq!(clean(kept, 30), kept);
    }
}
