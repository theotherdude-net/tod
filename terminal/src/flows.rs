//! Top talkers for one exporter in the last hour, or one total per exporter.
//! Read on opening, on a change of grouping and on reload only. Nothing is kept after leaving.
use super::logs::{answer, cell, gaps, scrolled, short, Gap, Refusal, UNREAD};
use super::*;
use std::collections::HashMap;

const LIMIT: usize = 25;
const SLOW: &str = "Flows took too long to read. Press r to try again.";
const OFFLOAD: &str = "Traffic forwarded in hardware may be missing.";
/// The API's `by` value, the name on screen and the key that selects it.
const GROUPS: [(&str, &str, char); 4] = [
    ("source", "Sources", 's'),
    ("destination", "Destinations", 'd'),
    ("conversation", "Conversations", 'c'),
    ("application", "Applications", 'a'),
];

#[derive(Deserialize)]
struct Item {
    device_id: Option<String>,
    src: Option<String>,
    dst: Option<String>,
    proto: Option<u8>,
    service_port: Option<u16>,
    app: Option<String>,
    app_source: Option<String>,
    bytes: u64,
    packets: u64,
    bytes_estimated: Option<u64>,
    time_estimated: Option<bool>,
}

#[derive(Deserialize)]
struct Compared {
    ratio: Option<f64>,
    reason: String,
}

#[derive(Deserialize)]
struct Coverage {
    exporter: String,
    first: Option<String>,
    last: Option<String>,
    other_bytes: u64,
    rate: Option<f64>,
    rate_source: Option<String>,
    missing_packets: u64,
    missing_flows: u64,
    awaiting_template: u64,
    compared_with_interface_counter: Compared,
}

#[derive(Deserialize)]
struct Reply {
    items: Vec<Item>,
    coverage: Option<Coverage>,
    gaps: Option<serde_json::Value>,
    /// Hostnames for the exporter list, by device ID.
    #[serde(skip)]
    names: HashMap<String, String>,
}

struct Query {
    device: Option<Uuid>,
    by: &'static str,
}

pub(super) fn count(n: u64) -> String {
    let digits = n.to_string();
    let mut out = String::new();
    for (i, digit) in digits.chars().enumerate() {
        if i > 0 && (digits.len() - i).is_multiple_of(3) {
            out.push(',');
        }
        out.push(digit);
    }
    out
}

fn size(bytes: u64) -> String {
    const UNITS: [&str; 4] = ["KiB", "MiB", "GiB", "TiB"];
    let mut value = bytes as f64;
    let mut unit = None;
    for name in UNITS {
        if value < 1024.0 {
            break;
        }
        value /= 1024.0;
        unit = Some(name);
    }
    unit.map_or_else(|| format!("{bytes} B"), |unit| format!("{value:.1} {unit}"))
}

fn service(proto: Option<u8>, port: Option<u16>) -> String {
    let proto = match proto {
        Some(1) => "icmp".into(),
        Some(6) => "tcp".into(),
        Some(17) => "udp".into(),
        Some(58) => "icmpv6".into(),
        Some(n) => n.to_string(),
        None => "—".into(),
    };
    format!("{proto}/{}", port.map_or("—".into(), |p| p.to_string()))
}

/// How complete the answer is, in sentences built only from the reply.
fn coverage(found: Option<&Coverage>) -> Vec<String> {
    let Some(c) = found else {
        let silent = "This device sent no flows in this hour. That is different from zero traffic.";
        return vec![silent.into(), OFFLOAD.into()];
    };
    let mut lines = vec![match (c.rate_source.as_deref(), c.rate) {
        (Some("unsampled"), _) => "The exporter reports no sampling.".into(),
        (_, Some(rate)) if rate.fract() == 0.0 && rate < 1e15 => {
            format!("Estimated from 1 in {} sampling.", count(rate as u64))
        }
        (_, Some(rate)) => format!("Estimated from 1 in {rate} sampling."),
        _ => "Sampling rate unknown. Bytes are as sent.".into(),
    }];
    if let (Some(first), Some(last)) = (&c.first, &c.last) {
        lines.push(format!(
            "Flows stored from {} to {}.",
            short(first),
            short(last)
        ));
    }
    let lost: Vec<String> = [
        (c.missing_packets, "export packets"),
        (c.missing_flows, "flow records"),
        (c.awaiting_template, "data sets before their template"),
    ]
    .into_iter()
    .filter(|(n, _)| *n > 0)
    .map(|(n, unit)| format!("{} {unit}", count(n)))
    .collect();
    if !lost.is_empty() {
        lines.push(format!("Lost in this hour: {}.", lost.join(", ")));
    }
    if c.other_bytes > 0 {
        lines.push(format!(
            "{} in smaller conversations not listed.",
            size(c.other_bytes)
        ));
    }
    let compared = &c.compared_with_interface_counter;
    match compared.ratio {
        Some(ratio) => lines.push(format!(
            "Flow bytes are {ratio:.2} of the interface counter."
        )),
        None if !compared.reason.is_empty() => lines.push(compared.reason.clone()),
        None => {}
    }
    lines.push(OFFLOAD.into());
    lines
}

/// The loss lines of the flow screen: the web's heading and five periods.
fn discarded(lost: Option<Vec<Gap>>) -> Vec<String> {
    let Some(gaps) = lost else {
        return vec![UNREAD.into()];
    };
    let told = gaps.iter().take(5).map(|g| {
        let n = g.dropped.map_or("An unknown number".into(), count);
        g.line(&n, "exporter")
    });
    let heading = "TOD discarded flow detail in this window.".to_string();
    let heading = (!gaps.is_empty()).then_some(heading);
    heading.into_iter().chain(told).collect()
}

fn read(
    client: &Client,
    server: &Url,
    tenant: Uuid,
    key: &str,
    query: &Query,
) -> Result<Reply, Refusal> {
    let path = |end: &str| {
        server
            .join(&format!("/api/tenants/{tenant}/{end}"))
            .map_err(Refusal::keep)
    };
    let mut url = path("flows/top")?;
    url.query_pairs_mut()
        .append_pair("limit", &LIMIT.to_string());
    if let Some(id) = query.device {
        url.query_pairs_mut()
            .append_pair("device_id", &id.to_string())
            .append_pair("by", query.by);
    }
    let response = send(client, url, key).map_err(Refusal::keep)?;
    if response.status().as_u16() == 422 {
        return Err(Refusal::keep("TOD rejected this request (422)"));
    }
    let mut reply: Reply = answer(response, "flows:read", SLOW)?;
    if query.device.is_none() && !reply.items.is_empty() {
        // Names are a convenience. Without them the list shows device IDs.
        let fleet = send(client, path("fleet/summary")?, key)
            .ok()
            .filter(|r| r.status().is_success())
            .and_then(|r| body::<Vec<Row>>(r).ok());
        let ours = tenant.to_string();
        reply.names = fleet
            .into_iter()
            .flatten()
            .filter(|row| row.tenant_id == ours)
            .filter_map(|row| Some((row.id, row.hostname?)))
            .collect();
    }
    Ok(reply)
}

#[derive(Debug, PartialEq)]
enum Step {
    Stay,
    Leave,
    Theme,
    Load,
}

#[derive(Default)]
struct View {
    host: String,
    device: Option<Uuid>,
    by: usize,
    rows: Vec<Item>,
    names: HashMap<String, String>,
    notes: Vec<String>,
    refused: Option<String>,
    hint: &'static str,
    selected: usize,
    offset: usize,
}

impl View {
    fn new(device: Option<Uuid>, host: &str) -> Self {
        let host = if device.is_some() {
            host
        } else {
            "Organization"
        };
        Self {
            host: host.into(),
            device,
            ..Self::default()
        }
    }

    /// Replaces everything on screen. A refusal leaves no rows and no coverage.
    fn load(&mut self, read: impl FnOnce(&Query) -> Result<Reply, Refusal>) {
        let query = Query {
            device: self.device,
            by: GROUPS[self.by].0,
        };
        let id = self.device.map(|id| id.to_string());
        let result = read(&query).and_then(|mut reply| {
            let lost = gaps(reply.gaps.take());
            let told = lost
                .iter()
                .flatten()
                .all(|g| g.ours(id.as_ref(), &["flow"]));
            let ours = match (&id, &reply.coverage) {
                (Some(id), Some(found)) => &found.exporter == id,
                // No coverage means the exporter was silent, so there is nothing to list.
                (Some(_), None) => reply.items.is_empty(),
                (None, found) => {
                    found.is_none() && reply.items.iter().all(|i| i.device_id.is_some())
                }
            };
            if ours && told && reply.items.len() <= LIMIT {
                Ok((reply, lost))
            } else {
                Err(Refusal::denied("Unexpected device or page size"))
            }
        });
        *self = Self {
            host: std::mem::take(&mut self.host),
            device: self.device,
            by: self.by,
            ..Self::default()
        };
        match result {
            Ok((reply, lost)) if self.device.is_some() => {
                self.notes = coverage(reply.coverage.as_ref());
                self.notes.extend(discarded(lost));
                self.rows = reply.items;
            }
            Ok((reply, lost)) => {
                self.notes = vec![
                    "One total per exporter, never added together.".into(),
                    "Two exporters on one path report the same traffic.".into(),
                    OFFLOAD.into(),
                ];
                self.notes.extend(discarded(lost));
                self.rows = reply.items;
                self.names = reply.names;
            }
            Err(refusal) => self.refused = Some(refusal.text),
        }
    }

    fn name(&self, id: &str) -> String {
        self.names.get(id).map_or(id, |name| name).to_string()
    }

    fn key(&mut self, code: KeyCode, count: usize) -> Step {
        self.hint = "";
        let last = self.rows.len().saturating_sub(1);
        match code {
            KeyCode::Esc | KeyCode::Char('q') => return Step::Leave,
            KeyCode::Char('t') => return Step::Theme,
            KeyCode::Char('r') => return Step::Load,
            KeyCode::Char('e') => {
                self.device = None;
                self.host = "Organization".into();
                return Step::Load;
            }
            KeyCode::Char(c) if GROUPS.iter().any(|g| g.2 == c) => {
                if self.device.is_none() {
                    self.hint = "Press Enter on an exporter to group its flows";
                    return Step::Stay;
                }
                self.by = GROUPS.iter().position(|g| g.2 == c).unwrap_or(0);
                return Step::Load;
            }
            KeyCode::Enter if self.device.is_none() => {
                let id = self
                    .rows
                    .get(self.selected)
                    .and_then(|r| r.device_id.as_ref());
                if let Some((id, device)) = id.and_then(|id| Some((id, Uuid::parse_str(id).ok()?)))
                {
                    self.host = self.name(id);
                    self.device = Some(device);
                    return Step::Load;
                }
            }
            KeyCode::Up => self.selected = self.selected.saturating_sub(1),
            KeyCode::Down => self.selected = (self.selected + 1).min(last),
            KeyCode::PageUp => self.selected = self.selected.saturating_sub(count),
            KeyCode::PageDown => self.selected = (self.selected + count).min(last),
            KeyCode::Home => self.selected = 0,
            KeyCode::End => self.selected = last,
            KeyCode::Left => self.offset = self.offset.saturating_sub(12),
            KeyCode::Right => {
                let texts = self.lines().into_iter().chain(self.notes.iter().cloned());
                let widest = texts.map(|s| s.chars().count()).max().unwrap_or(0);
                self.offset = (self.offset + 12).min(widest.saturating_sub(1));
            }
            _ => {}
        }
        Step::Stay
    }

    /// The column heading, then one line per row.
    fn lines(&self) -> Vec<String> {
        let (heads, by): (&[&str], _) = match self.device.map(|_| self.by) {
            None => (&["Exporter"], usize::MAX),
            Some(0) => (&["Source"], 0),
            Some(1) => (&["Destination"], 1),
            Some(2) => (&["Source", "Destination", "Service"], 2),
            Some(by) => (&["Application", "Service"], by),
        };
        let estimated = self.rows.iter().any(|r| r.bytes_estimated.is_some());
        let placed = self.rows.iter().any(|r| r.time_estimated == Some(true));
        let mut table = vec![heads.iter().map(|h| h.to_string()).collect::<Vec<_>>()];
        table[0].extend(["Bytes".into(), "Packets".into()]);
        table[0].extend(estimated.then(|| "Estimated bytes".into()));
        table[0].extend(placed.then(|| "Flow time".into()));
        let text = |value: &Option<String>| cell(value.as_deref().unwrap_or("—"), 64);
        for r in &self.rows {
            let service = service(r.proto, r.service_port);
            let mut row = match by {
                0 => vec![text(&r.src)],
                1 => vec![text(&r.dst)],
                2 => vec![text(&r.src), text(&r.dst), service],
                3 => {
                    // A name taken from the port number is a guess.
                    let guess = if r.app_source.as_deref() == Some("port") {
                        " (by port)"
                    } else {
                        ""
                    };
                    let name = text(&r.app.clone().filter(|app| !app.is_empty()));
                    vec![format!("{name}{guess}"), service]
                }
                _ => vec![cell(&self.name(r.device_id.as_deref().unwrap_or("—")), 64)],
            };
            row.extend([size(r.bytes), count(r.packets)]);
            if estimated {
                row.push(r.bytes_estimated.map_or("—".into(), size));
            }
            if placed {
                let mark = if r.time_estimated == Some(true) {
                    "estimated"
                } else {
                    "—"
                };
                row.push(mark.into());
            }
            table.push(row);
        }
        let widths: Vec<usize> = (0..table[0].len())
            .map(|i| {
                table
                    .iter()
                    .map(|r| r[i].chars().count())
                    .max()
                    .unwrap_or(0)
            })
            .collect();
        let line = |row: &Vec<String>| {
            let cells: Vec<String> = row
                .iter()
                .zip(&widths)
                .map(|(text, width)| format!("{text:width$}"))
                .collect();
            cells.join("  ").trim_end().to_string()
        };
        table.iter().map(line).collect()
    }

    fn page(&self, height: u16) -> usize {
        usize::from(height)
            .saturating_sub(self.notes.len() + 7)
            .max(1)
    }

    fn draw(&self, out: &mut impl Write, w: u16, h: u16, accent: Color) -> io::Result<()> {
        let count = self.page(h);
        let start = self.selected / count * count;
        let group = if self.device.is_some() {
            GROUPS[self.by].1
        } else {
            "Exporters"
        };
        let title = format!(
            "Traffic flows · {} · {group} · top {LIMIT} · last hour",
            self.host
        );
        queue!(
            out,
            MoveTo(0, 0),
            Clear(ClearType::All),
            SetForegroundColor(accent),
            Print(clean(&title, w)),
            ResetColor
        )?;
        let mut y = 1;
        for note in &self.notes {
            queue!(out, MoveTo(0, y), Print(scrolled(note, self.offset, w)))?;
            y += 1;
        }
        y += 1;
        let lines = self.lines();
        let empty = match &self.refused {
            Some(refusal) => refusal,
            None if !self.rows.is_empty() => "",
            None if self.device.is_some() => "Nothing to list for this hour.",
            None => "No exporter sent flows in this hour.",
        };
        if empty.is_empty() {
            let heading = scrolled(&lines[0], self.offset, w.saturating_sub(2));
            queue!(out, MoveTo(2, y), Print(heading))?;
        } else {
            queue!(out, MoveTo(0, y), Print(clean(empty, w)))?;
        }
        for (n, line) in lines[1..].iter().enumerate().skip(start).take(count) {
            let marker = if n == self.selected {
                queue!(out, SetForegroundColor(accent))?;
                "> "
            } else {
                "  "
            };
            let part = scrolled(line, self.offset, w.saturating_sub(2));
            queue!(
                out,
                MoveTo(0, y + 1 + (n - start) as u16),
                Print(clean(&format!("{marker}{part}"), w)),
                ResetColor
            )?;
        }
        let position = if !self.hint.is_empty() {
            self.hint.into()
        } else if self.rows.is_empty() {
            String::new()
        } else if self.rows.len() == LIMIT {
            format!(
                "{} of {LIMIT} · the {LIMIT} largest, there may be more",
                self.selected + 1
            )
        } else {
            format!("{} of {}", self.selected + 1, self.rows.len())
        };
        let groups = if self.device.is_some() {
            "s Sources  d Destinations  c Conversations  a Applications  e Exporters"
        } else {
            "Enter Group this exporter's flows"
        };
        queue!(
            out,
            MoveTo(0, h.saturating_sub(3)),
            Print(clean(&position, w)),
            MoveTo(0, h.saturating_sub(2)),
            Print(clean(groups, w)),
            MoveTo(0, h.saturating_sub(1)),
            SetForegroundColor(accent),
            Print(clean(
                "r Reload  Esc Back  ↑↓ Select  ←→ Scroll  t Theme",
                w
            )),
            ResetColor
        )
    }
}

pub(super) fn show(
    client: &Client,
    opts: &Options,
    device: Option<Uuid>,
    host: &str,
    beacon: &mut bool,
) -> Result<()> {
    let mut out = io::stdout();
    let mut view = View::new(device, host);
    let mut step = Step::Load;
    loop {
        match step {
            Step::Load => {
                execute!(out, MoveTo(0, 0), Clear(ClearType::All), Print("Loading…"))?;
                view.load(|query| {
                    let key = crate::ssh::gateway_key(&opts.key_file).map_err(Refusal::denied)?;
                    read(client, &opts.server, opts.tenant, &key, query)
                });
            }
            Step::Theme => *beacon = !*beacon,
            Step::Leave => return Ok(()),
            Step::Stay => {}
        }
        let (w, h) = terminal::size()?;
        let accent = if *beacon {
            Color::DarkBlue
        } else {
            Color::Cyan
        };
        view.draw(&mut out, w, h, accent)?;
        out.flush()?;
        step = match event::read()? {
            Event::Key(k) if k.kind == KeyEventKind::Release => Step::Stay,
            Event::Key(k)
                if k.code == KeyCode::Char('c') && k.modifiers.contains(KeyModifiers::CONTROL) =>
            {
                Step::Leave
            }
            Event::Key(k) => view.key(k.code, view.page(h)),
            _ => Step::Stay,
        };
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::{json, Value};
    use std::sync::{Arc, Mutex};

    const READER: &str = "mktp_reader";
    const UNLINKED: &str = "Interface names are not linked to flow interface numbers.";
    /// Devices the fake API answers with 503, 422 and a reply of the wrong shape.
    const SLOW_DEVICE: usize = 5000;
    const BAD_DEVICE: usize = 5001;
    const GARBLED_DEVICE: usize = 5002;
    type Seen = Vec<(String, HashMap<String, String>)>;

    fn device(i: usize) -> Uuid {
        Uuid::from_u128(i as u128 + 1)
    }

    /// Three conversations from each of 1,000 exporters. Every exporter has a different total.
    fn flows() -> Vec<Value> {
        (0..3000u64)
            .map(|n| {
                let (i, k) = (n / 3, n % 3);
                let unit = i * 37 % 1000 + 1;
                json!({
                    "device_id": device(i as usize).to_string(),
                    "src": format!("198.51.100.{}", k + 1), "dst": format!("203.0.113.{}", k % 2 + 1),
                    "proto": if k == 2 { 17 } else { 6 }, "service_port": if k == 2 { 53 } else { 443 },
                    "app": if k == 2 { "dns" } else { "https" }, "app_source": "port",
                    "bytes": unit * (k + 1) * 1000, "packets": unit * (k + 1),
                })
            })
            .collect()
    }

    fn cover(exporter: Uuid) -> Value {
        json!({
            "exporter": exporter.to_string(), "first": "2026-11-18T09:02:00+00:00",
            "last": "2026-11-18T09:58:00+00:00", "total_bytes": 6000, "other_bytes": 0,
            "version": "ipfix", "rate": null, "rate_source": "", "missing_packets": 0,
            "missing_flows": 0, "awaiting_template": 0, "unusable": 0, "datagrams": 20,
            "last_seen": "2026-11-18T09:58:30+00:00", "interface": null,
            "compared_with_interface_counter": {"ratio": null, "reason": UNLINKED},
        })
    }

    /// The API contract: one exporter's largest groups, or one total per exporter.
    fn top(flows: &[Value], q: &HashMap<String, String>) -> Value {
        let device = q.get("device_id");
        let keys: &[&str] = match q.get("by").map(String::as_str) {
            _ if device.is_none() => &["device_id"],
            Some("destination") => &["dst"],
            Some("conversation") => &["src", "dst", "proto", "service_port"],
            Some("application") => &["app", "app_source", "proto", "service_port"],
            _ => &["src"],
        };
        let mut index = HashMap::new();
        let mut groups: Vec<(String, Value)> = Vec::new();
        for flow in flows
            .iter()
            .filter(|f| device.is_none_or(|d| f["device_id"] == **d))
        {
            let name: String = keys.iter().map(|k| flow[*k].to_string() + "|").collect();
            let at = *index.entry(name.clone()).or_insert(groups.len());
            if at == groups.len() {
                let mut group = json!({"bytes": 0, "packets": 0, "bytes_estimated": null, "time_estimated": false});
                for key in keys {
                    group[*key] = flow[*key].clone();
                }
                groups.push((name, group));
            }
            for sum in ["bytes", "packets"] {
                let total = groups[at].1[sum].as_u64().unwrap() + flow[sum].as_u64().unwrap();
                groups[at].1[sum] = json!(total);
            }
        }
        groups.sort_by_key(|(name, g)| (std::cmp::Reverse(g["bytes"].as_u64()), name.clone()));
        groups.truncate(q["limit"].parse().unwrap());
        let coverage = device
            .filter(|_| !groups.is_empty())
            .map(|d| cover(Uuid::parse_str(d).unwrap()));
        let items: Vec<&Value> = groups.iter().map(|g| &g.1).collect();
        json!({"items": items, "coverage": coverage, "gaps": []})
    }

    struct Api {
        server: Url,
        client: Client,
        seen: Arc<Mutex<Seen>>,
    }

    impl Api {
        fn start() -> Self {
            let flows = flows();
            let seen = Arc::new(Mutex::new(Vec::new()));
            let log = seen.clone();
            let server = loopback(move |first, headers| {
                let path = first.split(' ').nth(1).unwrap();
                let url = Url::parse("http://api").unwrap().join(path).unwrap();
                let base = format!("/api/tenants/{}/", Uuid::nil());
                let route = url.path().strip_prefix(&base).unwrap().to_string();
                assert!(first.starts_with("GET "));
                let q: HashMap<String, String> = url.query_pairs().into_owned().collect();
                let key = headers.iter().find_map(|h| {
                    let (name, value) = h.split_once(": ")?;
                    (name.eq_ignore_ascii_case("authorization")).then(|| value.to_string())
                });
                let device = q.get("device_id").map(String::as_str);
                let is = |i: usize| device == Some(device_id(i).as_str());
                let reader = key == Some(format!("Bearer {READER}"));
                let reply = if key == Some("Bearer mktp_revoked".into()) {
                    ("401 Unauthorized", "", json!({}))
                } else if reader && route == "fleet/summary" {
                    let rows: Vec<Value> = (0..1000)
                        .map(|i| json!({"id": device_id(i), "tenant_id": Uuid::nil().to_string(), "hostname": format!("edge-{i}"), "status": "online"}))
                        .collect();
                    ("200 OK", "", json!(rows))
                } else if !reader || route != "flows/top" {
                    ("403 Forbidden", "", json!({"detail": "Missing scope"}))
                } else if is(SLOW_DEVICE) {
                    ("503 Service Unavailable", "Retry-After: 30\r\n", json!({}))
                } else if is(BAD_DEVICE) || (device.is_none() && q.contains_key("by")) {
                    ("422 Unprocessable Entity", "", json!({}))
                } else if is(GARBLED_DEVICE) {
                    ("200 OK", "", json!({"items": "none"}))
                } else {
                    ("200 OK", "", top(&flows, &q))
                };
                log.lock().unwrap().push((route, q));
                reply
            });
            Self {
                server,
                client: Client::builder().no_proxy().build().unwrap(),
                seen,
            }
        }

        fn load(&self, view: &mut View, key: &str) {
            view.load(|q| read(&self.client, &self.server, Uuid::nil(), key, q));
        }

        fn press(&self, view: &mut View, code: KeyCode) -> Step {
            let step = view.key(code, 10);
            if step == Step::Load {
                self.load(view, READER);
            }
            step
        }

        /// What the API itself answers, read without the view.
        fn raw(&self, query: &[(&str, &str)]) -> Vec<Value> {
            let mut url = self
                .server
                .join(&format!("/api/tenants/{}/flows/top?limit=25", Uuid::nil()))
                .unwrap();
            url.query_pairs_mut().extend_pairs(query);
            let reply: Value = send(&self.client, url, READER).unwrap().json().unwrap();
            self.seen.lock().unwrap().pop();
            reply["items"].as_array().unwrap().clone()
        }

        fn requests(&self) -> Seen {
            self.seen.lock().unwrap().clone()
        }
    }

    fn device_id(i: usize) -> String {
        device(i).to_string()
    }

    fn asked(pairs: &[(&str, &str)]) -> HashMap<String, String> {
        pairs
            .iter()
            .map(|(k, v)| (k.to_string(), v.to_string()))
            .collect()
    }

    fn frame(view: &View, width: u16) -> String {
        let mut out = Vec::new();
        view.draw(&mut out, width, 24, Color::Cyan).unwrap();
        String::from_utf8(out).unwrap()
    }

    fn showing(device: Option<Uuid>, by: usize, reply: Value) -> View {
        let mut view = View::new(device, "Edge");
        view.by = by;
        view.load(|_| Ok(serde_json::from_value(reply).unwrap()));
        view
    }

    /// Every row the view holds is the API's row, in the API's order, and is drawn.
    fn same(view: &View, api: &[Value]) {
        assert_eq!(view.rows.len(), api.len());
        let lines = view.lines();
        for ((row, item), line) in view.rows.iter().zip(api).zip(&lines[1..]) {
            assert_eq!(json!(row.device_id), item["device_id"]);
            assert_eq!(json!(row.src), item["src"]);
            assert_eq!(json!(row.dst), item["dst"]);
            assert_eq!(json!(row.proto), item["proto"]);
            assert_eq!(json!(row.service_port), item["service_port"]);
            assert_eq!(json!(row.app), item["app"]);
            assert_eq!(json!(row.bytes), item["bytes"]);
            assert_eq!(json!(row.packets), item["packets"]);
            let bytes = size(item["bytes"].as_u64().unwrap());
            let packets = count(item["packets"].as_u64().unwrap());
            assert!(line.contains(&bytes) && line.ends_with(&packets), "{line}");
            for key in ["src", "dst", "app"] {
                assert!(line.contains(item[key].as_str().unwrap_or("")), "{line}");
            }
        }
    }

    #[test]
    fn x_opens_the_device_or_every_exporter_and_nothing_is_read_before() {
        assert!(panels::shortcut(KeyCode::Char('x')));
        let api = Api::start();
        let mut one = View::new(Some(device(812)), "Branch gateway");
        let mut all = View::new(None, "");
        assert!(api.requests().is_empty());

        api.load(&mut one, READER);
        api.load(&mut all, READER);
        // The last hour is the API's default, so no time is sent. Names come from the fleet.
        let id = device_id(812);
        let expected = vec![
            (
                "flows/top".to_string(),
                asked(&[("limit", "25"), ("device_id", &id), ("by", "source")]),
            ),
            ("flows/top".to_string(), asked(&[("limit", "25")])),
            ("fleet/summary".to_string(), asked(&[])),
        ];
        assert_eq!(api.requests(), expected);
        assert_eq!((one.rows.len(), all.rows.len()), (3, 25));
        let shown = frame(&one, 120);
        assert!(shown.contains("Traffic flows · Branch gateway · Sources · top 25 · last hour"));
        let shown = frame(&all, 120);
        assert!(shown.contains("Traffic flows · Organization · Exporters · top 25 · last hour"));
        // Exporter 27 sent the most.
        assert!(shown.contains("> edge-27 "));
        let first = &all.lines()[1];
        assert!(
            first.starts_with("edge-27 ") && first.contains("5.7 MiB") && first.ends_with("6,000")
        );
    }

    #[test]
    fn same_rows_and_denials_as_the_api_for_a_thousand_devices() {
        let api = Api::start();
        let mut all = View::new(None, "");
        api.load(&mut all, READER);
        let exporters = api.raw(&[]);
        assert_eq!(exporters.len(), 25);
        assert_eq!(exporters[0]["device_id"], device_id(27));
        same(&all, &exporters);
        // One total per exporter and no sum of them.
        let shown = frame(&all, 120);
        assert!(shown.contains("One total per exporter, never added together."));
        assert!(shown.contains("the 25 largest, there may be more"));
        let sum: u64 = exporters.iter().map(|e| e["bytes"].as_u64().unwrap()).sum();
        assert!(!shown.contains(&size(sum)) && !shown.contains(&count(sum)));

        let id = device_id(812);
        for (by, group) in GROUPS.iter().enumerate() {
            let mut one = View::new(Some(device(812)), "Branch gateway");
            one.by = by;
            api.load(&mut one, READER);
            let expected = api.raw(&[("device_id", &id), ("by", group.0)]);
            assert_eq!(expected.len(), [3, 2, 3, 2][by]);
            same(&one, &expected);
            assert!(!frame(&one, 120).contains("there may be more"));
        }

        for (key, shown) in [
            (
                "mktp_devices",
                "Access denied (403) · this key lacks flows:read",
            ),
            ("mktp_revoked", "Access denied (401) · key not accepted"),
        ] {
            for device in [None, Some(device(812))] {
                let mut denied = View::new(device, "Branch gateway");
                api.load(&mut denied, key);
                assert!(denied.rows.is_empty());
                let frame = frame(&denied, 80);
                assert!(frame.contains(shown), "{key}");
                // A refusal says nothing about traffic.
                assert!(!frame.contains("no flows") && !frame.contains("No exporter"));
            }
        }
    }

    #[test]
    fn groupings_reload_and_exporters_are_chosen_by_key() {
        let api = Api::start();
        let mut view = View::new(Some(device(812)), "Branch gateway");
        api.load(&mut view, READER);
        let id = device_id(812);
        for (key, by, name) in [
            ('d', "destination", "Destinations"),
            ('c', "conversation", "Conversations"),
            ('a', "application", "Applications"),
            ('s', "source", "Sources"),
        ] {
            assert_eq!(api.press(&mut view, KeyCode::Char(key)), Step::Load);
            let sent = api.requests().pop().unwrap().1;
            assert_eq!(
                sent,
                asked(&[("limit", "25"), ("device_id", &id), ("by", by)])
            );
            assert!(frame(&view, 120).contains(&format!("Branch gateway · {name} ·")));
            same(&view, &api.raw(&[("device_id", &id), ("by", by)]));
        }
        api.press(&mut view, KeyCode::Down);
        assert_eq!(view.selected, 1);
        api.press(&mut view, KeyCode::End);
        assert_eq!(view.selected, 2);
        // Reload asks the same question again and starts at the top.
        let before = api.requests().len();
        assert_eq!(api.press(&mut view, KeyCode::Char('r')), Step::Load);
        let seen = api.requests();
        assert_eq!((seen.len(), &seen[before]), (before + 1, &seen[before - 1]));
        assert_eq!((view.rows.len(), view.selected), (3, 0));

        // e lists the exporters. Grouping needs one of them.
        assert_eq!(api.press(&mut view, KeyCode::Char('e')), Step::Load);
        assert_eq!((view.device, view.rows.len()), (None, 25));
        let before = api.requests().len();
        assert_eq!(api.press(&mut view, KeyCode::Char('c')), Step::Stay);
        assert!(frame(&view, 120).contains("Press Enter on an exporter to group its flows"));
        assert_eq!(api.requests().len(), before);
        // Enter opens the selected exporter under its name.
        api.press(&mut view, KeyCode::Down);
        assert_eq!(api.press(&mut view, KeyCode::Enter), Step::Load);
        let sent = api.requests().pop().unwrap().1;
        let second = device_id(54);
        assert_eq!(
            sent,
            asked(&[("limit", "25"), ("device_id", &second), ("by", "source")])
        );
        assert!(frame(&view, 120).contains("Traffic flows · edge-54 · Sources"));
        assert_eq!(api.press(&mut view, KeyCode::Enter), Step::Stay);
        assert_eq!(api.press(&mut view, KeyCode::Char('t')), Step::Theme);
        for leave in [KeyCode::Esc, KeyCode::Char('q')] {
            assert_eq!(api.press(&mut view, leave), Step::Leave);
        }
    }

    #[test]
    fn coverage_is_built_only_from_the_reply() {
        let covered = |change: Value| {
            let mut found = cover(device(1));
            for (key, value) in change.as_object().unwrap() {
                found[key.as_str()] = value.clone();
            }
            coverage(Some(&serde_json::from_value(found).unwrap()))
        };
        assert_eq!(
            covered(json!({})),
            [
                "Sampling rate unknown. Bytes are as sent.",
                "Flows stored from 11-18 09:02:00Z to 11-18 09:58:00Z.",
                UNLINKED,
                OFFLOAD
            ]
        );
        for (change, first) in [
            (
                json!({"rate": 10.0, "rate_source": "exporter"}),
                "Estimated from 1 in 10 sampling.",
            ),
            (
                json!({"rate": 1000, "rate_source": "operator"}),
                "Estimated from 1 in 1,000 sampling.",
            ),
            (
                json!({"rate": 2.5, "rate_source": "exporter"}),
                "Estimated from 1 in 2.5 sampling.",
            ),
            (
                json!({"rate_source": "unsampled"}),
                "The exporter reports no sampling.",
            ),
            (
                json!({"rate": 1.0, "rate_source": "unsampled"}),
                "The exporter reports no sampling.",
            ),
            // Flow rows without an exporter report carry no statement at all.
            (
                json!({"rate_source": null, "version": null}),
                "Sampling rate unknown. Bytes are as sent.",
            ),
        ] {
            assert_eq!(covered(change.clone())[0], first, "{change}");
        }

        for (change, loss) in [
            (
                json!({"missing_packets": 2}),
                "Lost in this hour: 2 export packets.",
            ),
            (
                json!({"missing_flows": 1200}),
                "Lost in this hour: 1,200 flow records.",
            ),
            (
                json!({"awaiting_template": 3}),
                "Lost in this hour: 3 data sets before their template.",
            ),
            (
                json!({"missing_packets": 2, "missing_flows": 12, "awaiting_template": 3}),
                "Lost in this hour: 2 export packets, 12 flow records, 3 data sets before their template.",
            ),
        ] {
            assert!(covered(change.clone()).contains(&loss.to_string()), "{change}");
        }
        let quiet = covered(json!({"unusable": 9, "datagrams": 0}));
        assert!(!quiet.iter().any(|line| line.contains("Lost")));

        let other = covered(json!({"other_bytes": 2048}));
        assert!(other.contains(&"2.0 KiB in smaller conversations not listed.".to_string()));
        assert!(!quiet.iter().any(|line| line.contains("not listed")));

        // No ratio is printed until the API has one, and the reason is the API's own text.
        assert!(!quiet
            .iter()
            .any(|line| line.contains("of the interface counter")));
        let silent =
            covered(json!({"compared_with_interface_counter": {"ratio": null, "reason": ""}}));
        assert_eq!(silent.len(), 3);
        let ratio = covered(
            json!({"compared_with_interface_counter": {"ratio": 0.974, "reason": "ignored"}}),
        );
        assert!(ratio.contains(&"Flow bytes are 0.97 of the interface counter.".to_string()));
        assert!(!ratio.iter().any(|line| line.contains("ignored")));
        // Minutes with exporter reports and no stored flows have no first or last.
        let empty = covered(json!({"first": null, "last": null}));
        assert!(!empty.iter().any(|line| line.contains("Flows stored")));

        assert_eq!(
            coverage(None),
            [
                "This device sent no flows in this hour. That is different from zero traffic.",
                OFFLOAD
            ]
        );
        // On screen: every line, and silence is not drawn as zero traffic.
        let id = device(1);
        let mut found = cover(id);
        found["missing_flows"] = json!(12);
        let view = showing(Some(id), 0, json!({"items": [], "coverage": found}));
        let shown = frame(&view, 100);
        for line in coverage(Some(&serde_json::from_value(found).unwrap())) {
            assert!(shown.contains(&line), "{line}");
        }
        assert!(shown.contains("Nothing to list for this hour."));
        let view = showing(Some(id), 0, json!({"items": [], "coverage": null}));
        let shown = frame(&view, 100);
        assert!(
            shown.contains("This device sent no flows in this hour.") && shown.contains(OFFLOAD)
        );
        let view = showing(None, 0, json!({"items": [], "coverage": null}));
        let shown = frame(&view, 100);
        assert!(shown.contains("No exporter sent flows in this hour.") && shown.contains(OFFLOAD));
        assert!(!shown.contains("This device"));
    }

    #[test]
    fn estimates_port_guesses_and_estimated_times_are_labelled() {
        let id = device(1);
        let item = |app: &str, source: &str, proto: u8, port: u16, bytes: u64| {
            json!({
                "app": app, "app_source": source, "proto": proto, "service_port": port,
                "bytes": bytes, "packets": bytes / 100, "bytes_estimated": null, "time_estimated": false,
            })
        };
        let mut items = vec![
            item("https", "port", 6, 443, 1400),
            item("dns", "exporter", 17, 53, 300),
            item("", "", 47, 40000, 200),
        ];
        let reply = |items: &Vec<Value>| json!({"items": items, "coverage": cover(id)});
        let lines = showing(Some(id), 3, reply(&items)).lines();
        assert_eq!(lines[0], "Application      Service   Bytes    Packets");
        assert_eq!(lines[1], "https (by port)  tcp/443   1.4 KiB  14");
        assert_eq!(lines[2], "dns              udp/53    300 B    3");
        assert_eq!(lines[3], "—                47/40000  200 B    2");

        items[0]["bytes_estimated"] = json!(14000);
        items[1]["time_estimated"] = json!(true);
        let lines = showing(Some(id), 3, reply(&items)).lines();
        assert!(lines[0].ends_with("Packets  Estimated bytes  Flow time"));
        assert!(lines[1].ends_with("1.4 KiB  14       13.7 KiB         —"));
        assert!(lines[2].ends_with("300 B    3        —                estimated"));
        assert!(lines[3].ends_with("200 B    2        —                —"));

        let talk = json!({
            "src": "2001:db8::7", "dst": "203.0.113.1", "proto": 58, "service_port": 0,
            "bytes": 5 * 1024 * 1024 * 1024u64, "packets": 1_234_567, "bytes_estimated": null,
            "time_estimated": false,
        });
        let lines = showing(Some(id), 2, reply(&vec![talk])).lines();
        assert_eq!(
            lines[0],
            "Source       Destination  Service   Bytes    Packets"
        );
        assert_eq!(
            lines[1],
            "2001:db8::7  203.0.113.1  icmpv6/0  5.0 GiB  1,234,567"
        );
    }

    #[test]
    fn sizes_and_counts_are_exact_below_their_first_unit() {
        for (bytes, shown) in [
            (0, "0 B"),
            (1023, "1023 B"),
            (1024, "1.0 KiB"),
            (1_048_576, "1.0 MiB"),
            (u64::MAX, "16777216.0 TiB"),
        ] {
            assert_eq!(size(bytes), shown);
        }
        for (n, shown) in [
            (0, "0"),
            (999, "999"),
            (1000, "1,000"),
            (1_234_567, "1,234,567"),
        ] {
            assert_eq!(count(n), shown);
        }
    }

    #[test]
    fn refusals_are_plain_and_leave_the_view_usable() {
        let api = Api::start();
        let gone = Url::parse("http://127.0.0.1:1/").unwrap();
        let good = |view: &mut View| {
            view.device = Some(device(812));
            assert_eq!(api.press(view, KeyCode::Char('r')), Step::Load);
            assert!(view.rows.len() == 3 && view.refused.is_none());
            assert!(frame(view, 80).contains("198.51.100.3"));
        };
        let mut view = View::new(Some(device(812)), "Branch gateway");
        good(&mut view);
        for (id, shown) in [
            (SLOW_DEVICE, SLOW),
            (BAD_DEVICE, "TOD rejected this request (422)"),
            (GARBLED_DEVICE, "Unexpected response from TOD"),
        ] {
            view.device = Some(device(id));
            api.load(&mut view, READER);
            let frame = frame(&view, 80);
            assert!(view.rows.is_empty() && frame.contains(shown), "{shown}");
            assert!(!frame.contains("no flows") && !frame.contains(OFFLOAD));
            for code in [KeyCode::Down, KeyCode::End, KeyCode::Right, KeyCode::Enter] {
                assert_eq!(view.key(code, 10), Step::Stay);
            }
            good(&mut view);
        }
        // Nothing answers on this address.
        view.load(|q| read(&api.client, &gone, Uuid::nil(), READER, q));
        assert!(view.rows.is_empty());
        assert!(frame(&view, 80).contains("Cannot reach TOD. Check address and TLS."));
        good(&mut view);

        // A reply about another exporter, or with rows and no coverage, is not shown.
        let row = json!({"src": "198.51.100.7", "bytes": 1, "packets": 1, "bytes_estimated": null, "time_estimated": false});
        for coverage in [cover(device(2)), Value::Null] {
            let reply = json!({"items": [row], "coverage": coverage});
            let view = showing(Some(device(1)), 0, reply);
            assert!(view.rows.is_empty());
            assert!(frame(&view, 80).contains("Unexpected device or page size"));
        }
        let many: Vec<Value> = (0..26).map(|_| row.clone()).collect();
        let view = showing(
            Some(device(1)),
            0,
            json!({"items": many, "coverage": cover(device(1))}),
        );
        assert!(view.rows.is_empty() && view.refused.is_some());
        // Exporter totals without a device ID cannot be told apart.
        let view = showing(None, 0, json!({"items": [row], "coverage": null}));
        assert!(view.rows.is_empty() && view.refused.is_some());
    }

    #[test]
    fn exporters_without_names_are_listed_by_device_id() {
        let api = Api::start();
        // A key that reads flows and not the fleet still gets the list, by device ID.
        let mut view = View::new(None, "");
        let reply: Reply =
            serde_json::from_value(json!({"items": api.raw(&[]), "coverage": null})).unwrap();
        view.load(|_| Ok(reply));
        assert!(frame(&view, 120).contains(&format!("> {}  ", device_id(27))));
        view.key(KeyCode::Enter, 10);
        assert_eq!((view.device, view.host), (Some(device(27)), device_id(27)));
    }

    #[test]
    fn hostile_text_never_reaches_the_terminal() {
        let mut hostile =
            String::from("\x1b[2J\x1b]0;owned\x07\x1b]8;;http://192.0.2.9\x1b\\\x1bP1$r\x1b\\");
        hostile.extend((0u8..0x20).chain(0x7f..=0x9f).map(char::from));
        hostile.extend('\u{202a}'..='\u{202e}');
        hostile.extend('\u{2066}'..='\u{2069}');
        hostile.extend(['\u{2028}', '\u{2029}', '\u{feff}']);
        let banned = |c: char| c.is_control() || hostile.chars().any(|h| h == c && !h.is_ascii());
        let id = device(1);
        let build = |text: &str, by: usize, offset: usize| {
            let mut found = cover(id);
            found["compared_with_interface_counter"]["reason"] = json!(format!("r{text}"));
            found["first"] = json!(format!("f{text}"));
            let row = json!({
                "src": format!("s{text}"), "dst": format!("d{text}"), "app": format!("a{text}"),
                "app_source": format!("p{text}"), "proto": 6, "service_port": 443, "bytes": 1,
                "packets": 1, "bytes_estimated": 2, "time_estimated": true,
            });
            let mut view = showing(Some(id), by, json!({"items": [row], "coverage": found}));
            view.host = format!("h{text}");
            view.offset = offset;
            view
        };
        let own = |s: &str| s.matches('\x1b').count();
        for by in 0..GROUPS.len() {
            for (width, offset) in [(4000, 0), (80, 0), (80, 12)] {
                let shown = frame(&build(&hostile, by, offset), width);
                // Everything left after the program's own cursor and color codes is plain text.
                assert_eq!(
                    own(&shown),
                    own(&frame(&build("", by, offset), width)),
                    "{by} {width}"
                );
                assert!(!shown.chars().any(|c| c != '\x1b' && banned(c)));
            }
        }
        // Device names in the exporter list are cleaned too.
        let named = |name: String| {
            let total = json!({"device_id": id.to_string(), "bytes": 1, "packets": 1});
            let mut reply: Reply =
                serde_json::from_value(json!({"items": [total], "coverage": null})).unwrap();
            reply.names.insert(id.to_string(), name);
            let mut view = View::new(None, "");
            view.load(|_| Ok(reply));
            frame(&view, 4000)
        };
        let shown = named(format!("n{hostile}"));
        assert!(!shown.chars().any(|c| c != '\x1b' && banned(c)));
        assert_eq!(own(&shown), own(&named("n".into())));
    }
    fn gap(scope: &str, device: Option<Uuid>, dropped: Value) -> Value {
        json!({
            "source": "flow", "dropped": dropped, "reason": "key_share", "scope": scope,
            "device_id": device.map(|d| d.to_string()),
            "from": "2026-11-18T09:10:00+00:00", "to": "2026-11-18T09:20:00+00:00"
        })
    }

    /// One exporter's answer, or the exporter list, with what it says about loss.
    fn with_loss(device: Option<Uuid>, gaps: Option<Value>) -> View {
        let mut reply = match device {
            Some(id) => json!({"items": [], "coverage": cover(id)}),
            None => json!({"items": [], "coverage": null}),
        };
        if let Some(gaps) = gaps {
            reply["gaps"] = gaps;
        }
        showing(device, 0, reply)
    }

    #[test]
    fn flow_loss_for_the_shown_exporter_is_told_in_the_same_words_as_the_web() {
        let mine = device(7);
        let mut whole = gap("organization", None, json!(null));
        whole["reason"] = json!("storage_limit");
        whole["to"] = json!(null);
        let mut once = gap("exporter", Some(mine), json!(1));
        once["reason"] = json!("a_new_code\x1b]0;owned\x07");
        once["to"] = once["from"].clone();
        let mut gaps = vec![gap("exporter", Some(mine), json!(1250)), whole, once];
        gaps.extend((0..4).map(|n| gap("organization", None, json!(9000 + n))));
        let shown = frame(&with_loss(Some(mine), Some(json!(gaps))), 200);
        for line in [
            "TOD discarded flow detail in this window.",
            "1,250 dropped, 11-18 09:10:00Z to 11-18 09:20:00Z (Detail dropped: this exporter reached its share of conversations) · from this exporter",
            "An unknown number dropped, 11-18 09:10:00Z onward (Removed at the storage limit) · for the whole organization",
            "1 dropped, 11-18 09:10:00Z (a_new_code]0;owned) · from this exporter",
            "9,001 dropped",
            // What the answer says about coverage is still there.
            OFFLOAD,
        ] {
            assert!(shown.contains(line), "{line}\n{shown:?}");
        }
        // Five periods are listed, as on the web.
        assert!(!shown.contains("9,002 dropped") && !shown.contains("\x1b]0"));
        assert!(!shown.contains("could not be read"));
        // The exporter list tells the organization's loss the same way.
        let whole = gap("organization", None, json!(2));
        let all = frame(&with_loss(None, Some(json!([whole]))), 200);
        assert!(all.contains("2 dropped, 11-18 09:10:00Z to 11-18 09:20:00Z"));
        assert!(all.contains("· for the whole organization"));
    }

    #[test]
    fn no_flow_loss_and_unreadable_flow_loss_never_look_alike() {
        let mine = device(7);
        let none = frame(&with_loss(Some(mine), Some(json!([]))), 200);
        assert!(!none.contains("discarded") && !none.contains("could not be read"));
        let broken = gap("exporter", Some(mine), json!("many"));
        for unreadable in [
            None,
            Some(json!(null)),
            Some(json!("none")),
            Some(json!([{"source": "flow"}])),
            Some(json!([broken])),
        ] {
            let shown = frame(&with_loss(Some(mine), unreadable.clone()), 200);
            assert!(shown.contains("Loss could not be read."), "{unreadable:?}");
            assert!(!shown.contains("discarded flow detail"), "{unreadable:?}");
            assert!(shown.contains(OFFLOAD), "{unreadable:?}");
        }
    }

    #[test]
    fn flow_loss_of_another_exporter_or_another_kind_is_refused() {
        let mine = device(7);
        let mut logs = gap("exporter", Some(mine), json!(5));
        logs["source"] = json!("syslog");
        for wrong in [
            gap("exporter", Some(device(8)), json!(5)),
            gap("exporter", None, json!(5)),
            gap("organization", Some(device(8)), json!(5)),
            logs,
        ] {
            let view = with_loss(Some(mine), Some(json!([wrong])));
            let refused = view.refused.as_deref();
            assert_eq!(refused, Some("Unexpected device or page size"), "{wrong}");
            assert!(view.notes.is_empty() && !frame(&view, 200).contains("dropped"));
        }
        let one = gap("exporter", Some(mine), json!(5));
        assert!(with_loss(None, Some(json!([one]))).refused.is_some());
    }

    #[test]
    fn flow_loss_arrives_in_the_answer_already_asked_for() {
        let api = Api::start();
        let mut view = View::new(Some(device(0)), "Edge");
        api.load(&mut view, READER);
        assert_eq!(api.requests().len(), 1);
        let shown = frame(&view, 200);
        assert!(!shown.contains("could not be read") && !shown.contains("discarded"));
    }
}
