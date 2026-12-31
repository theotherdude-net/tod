//! Stored syslog and trap text. Devices wrote it, so every field is cleaned again before drawing.
use super::*;
use chrono::DateTime;
use serde_json::Value;

const PAGE: usize = 50;
/// Rows kept in memory. Reading further back drops the newest of them.
const HELD: usize = 200;
const SEARCH: std::ops::RangeInclusive<usize> = 2..=80;
const SLOW: &str = "Search took too long, narrow it";
const SEVERITY: [&str; 8] = [
    "emergency",
    "alert",
    "critical",
    "error",
    "warning",
    "notice",
    "info",
    "debug",
];

#[derive(Deserialize)]
struct Entry {
    received_at: String,
    device_id: Option<String>,
    source: String,
    source_address: Option<String>,
    device_time: Option<String>,
    device_time_text: Option<String>,
    drift_seconds: Option<i64>,
    severity: Option<usize>,
    program: Option<String>,
    message: String,
    truncated: bool,
    attributes: Value,
    #[serde(default)]
    oid_names: Value,
}

impl Entry {
    fn device_time(&self) -> String {
        let Some(at) = &self.device_time else {
            return cell(self.device_time_text.as_deref().unwrap_or("not sent"), 24);
        };
        let drift = self.drift_seconds.map_or_else(String::new, drift);
        format!("{}{drift}", short(at))
    }

    fn severity(&self) -> &'static str {
        self.severity
            .and_then(|n| SEVERITY.get(n).copied())
            .unwrap_or("—")
    }

    fn program(&self) -> String {
        cell(self.program.as_deref().unwrap_or("—"), 20)
    }

    /// Everything the list shortens, for the selected row.
    fn detail(&self) -> String {
        let mut parts = vec![
            format!(
                "{} {}",
                self.source,
                self.source_address.as_deref().unwrap_or("—")
            ),
            self.message.clone(),
            format!("received {}", self.received_at),
        ];
        if let Some(at) = self.device_time.as_ref().or(self.device_time_text.as_ref()) {
            parts.push(format!("device time {at}"));
        }
        parts.extend(self.program.clone());
        if self.truncated {
            parts.push("cut by the collector".into());
        }
        for extra in [&self.attributes, &self.oid_names] {
            if extra.as_object().is_some_and(|o| !o.is_empty()) {
                parts.push(extra.to_string());
            }
        }
        parts.join(" · ")
    }
}

pub(super) fn short(at: &str) -> String {
    DateTime::parse_from_rfc3339(at).map_or_else(
        |_| cell(at, 24),
        |t| t.to_utc().format("%m-%d %H:%M:%SZ").to_string(),
    )
}

fn drift(seconds: i64) -> String {
    let s = seconds.unsigned_abs();
    let size = match s {
        0..60 => return String::new(),
        60..3600 => format!("{}m {}s", s / 60, s % 60),
        3600..86400 => format!("{}h {}m", s / 3600, s / 60 % 60),
        _ => format!("{}d {}h", s / 86400, s / 3600 % 24),
    };
    let side = if seconds < 0 { "behind" } else { "ahead" };
    format!(" ({size} {side})")
}

pub(super) fn cell(text: &str, max: usize) -> String {
    let mut text = clean(text, u16::MAX);
    if text.chars().count() > max {
        text = text.chars().take(max - 1).chain(['…']).collect();
    }
    text
}

pub(super) fn scrolled(text: &str, offset: usize, width: u16) -> String {
    let text: String = clean(text, u16::MAX).chars().skip(offset).collect();
    clean(&text, width)
}

/// A period in which TOD counted loss, as the events and flows answers list it.
#[derive(Deserialize)]
pub(super) struct Gap {
    source: String,
    pub(super) dropped: Option<u64>,
    reason: String,
    scope: String,
    device_id: Option<String>,
    from: String,
    to: Option<String>,
}

pub(super) const UNREAD: &str = "Loss could not be read.";

impl Gap {
    /// Whether this may be shown beside `device`: its own loss or the organization's.
    pub(super) fn ours(&self, device: Option<&String>, sources: &[&str]) -> bool {
        sources.contains(&self.source.as_str())
            && match self.scope.as_str() {
                "exporter" => device.is_some() && self.device_id.as_ref() == device,
                _ => self.device_id.is_none(),
            }
    }

    /// The web's sentence for one period, after `what` was dropped.
    pub(super) fn line(&self, what: &str, sender: &str) -> String {
        let until = match &self.to {
            Some(to) if *to == self.from => String::new(),
            Some(to) => format!(" to {}", short(to)),
            None => " onward".into(),
        };
        let why = match self.reason.as_str() {
            "rate_limit" => "This sender went over its rate limit",
            "byte_limit" => "Too much data a second from this organization",
            "overload" => "The collector was busy",
            "invalid" => "Could not be read",
            "unsupported_inform" => "SNMP informs are not supported",
            "key_share" => "Detail dropped: this exporter reached its share of conversations",
            "key_table" => "Detail dropped: the collector's conversation table was full",
            "stale" => "Arrived after the assignment changed",
            "publish_failed" => "Could not be passed on for storage",
            "storage_limit" => "Removed at the storage limit",
            // A code without words is shown as it is.
            code => code,
        };
        let whose = match self.scope.as_str() {
            "exporter" => format!(" · from this {sender}"),
            "organization" => " · for the whole organization".into(),
            _ => String::new(),
        };
        let from = short(&self.from);
        format!("{what} dropped, {from}{until} ({why}){whose}")
    }
}

/// The loss an answer lists. None when it does not say, or not in a way this program reads:
/// that is never shown as no loss.
pub(super) fn gaps(raw: Option<Value>) -> Option<Vec<Gap>> {
    serde_json::from_value(raw?).ok()
}

#[derive(Deserialize)]
struct Batch {
    items: Vec<Entry>,
    gaps: Option<Value>,
    /// Older rows remain unexamined, even when `items` is short or empty.
    next: Option<String>,
    /// How far back this request looked.
    searched_to: Option<String>,
    as_of: String,
}

#[derive(Default)]
struct Query {
    device: Option<String>,
    text: String,
    to: Option<String>,
    cursor: Option<String>,
}

pub(super) struct Refusal {
    pub(super) text: String,
    /// Access is gone, so rows already read are removed too.
    denied: bool,
}

impl Refusal {
    pub(super) fn keep(text: impl ToString) -> Self {
        Self {
            text: text.to_string(),
            denied: false,
        }
    }

    pub(super) fn denied(text: impl ToString) -> Self {
        Self {
            text: text.to_string(),
            denied: true,
        }
    }
}

fn read(
    client: &Client,
    server: &Url,
    tenant: Uuid,
    key: &str,
    query: &Query,
) -> Result<Batch, Refusal> {
    let mut url = server
        .join(&format!("/api/tenants/{tenant}/telemetry/events"))
        .map_err(Refusal::keep)?;
    url.query_pairs_mut()
        .append_pair("limit", &PAGE.to_string())
        .extend_pairs(
            [
                ("device_id", query.device.as_deref()),
                ("text", Some(query.text.as_str()).filter(|t| !t.is_empty())),
                ("to", query.to.as_deref()),
                ("cursor", query.cursor.as_deref()),
            ]
            .into_iter()
            .filter_map(|(name, value)| Some((name, value?))),
        );
    answer(
        send(client, url, key).map_err(Refusal::keep)?,
        "logs:read",
        SLOW,
    )
}

/// One reply read as `T`, or what to show in its place. `scope` is what the route asks of a key.
pub(super) fn answer<T: serde::de::DeserializeOwned>(
    response: Response,
    scope: &str,
    slow: &str,
) -> Result<T, Refusal> {
    let limited = response.headers().contains_key("retry-after");
    match response.status().as_u16() {
        200 => body(response).map_err(|_| Refusal::keep("Unexpected response from TOD")),
        401 => Err(Refusal::denied("Access denied (401) · key not accepted")),
        403 => Err(Refusal::denied(format!(
            "Access denied (403) · this key lacks {scope}"
        ))),
        422 => Err(Refusal::keep("TOD rejected this search (422)")),
        503 if limited => Err(Refusal::keep(slow)),
        status => Err(Refusal::keep(format!("TOD returned HTTP {status}"))),
    }
}

/// The loss block of the log screen: the web's heading, three periods and how many more.
fn missing(gaps: &[Gap]) -> Vec<String> {
    const SHOWN: usize = 3;
    if gaps.is_empty() {
        return vec![];
    }
    let mut lines = vec!["Events may be missing.".to_string()];
    lines.extend(gaps.iter().take(SHOWN).map(|g| {
        let name = if g.source == "trap" {
            "SNMP traps"
        } else {
            "Syslog"
        };
        let n = g.dropped.map_or("unknown number of".into(), flows::count);
        let unit = if g.dropped == Some(1) {
            "event"
        } else {
            "events"
        };
        g.line(&format!("{name}: {n} {unit}"), "device")
    }));
    if gaps.len() > SHOWN {
        lines.push(format!("{} more in this time range.", gaps.len() - SHOWN));
    }
    lines
}

#[derive(Debug, PartialEq)]
enum Step {
    Stay,
    Leave,
    Theme,
    Load { older: bool },
}

#[derive(Default)]
struct View {
    host: String,
    query: Query,
    rows: Vec<Entry>,
    next: Option<String>,
    searched_to: Option<String>,
    as_of: String,
    refused: Option<String>,
    editing: Option<String>,
    hint: &'static str,
    selected: usize,
    offset: usize,
    dropped: bool,
    /// What the first page said about loss in the window, as lines to show.
    loss: Vec<String>,
}

impl View {
    fn new(device: Option<Uuid>, host: &str) -> Self {
        Self {
            host: if device.is_some() {
                host
            } else {
                "Organization"
            }
            .into(),
            query: Query {
                device: device.map(|id| id.to_string()),
                ..Query::default()
            },
            ..Self::default()
        }
    }

    fn load(&mut self, older: bool, read: impl FnOnce(&Query) -> Result<Batch, Refusal>) {
        // Older pages end at the first page's time, so the 24-hour window stays put.
        (self.query.cursor, self.query.to) = if older {
            (self.next.clone(), Some(self.as_of.clone()))
        } else {
            (None, None)
        };
        let device = self.query.device.as_ref();
        let result = read(&self.query).and_then(|mut batch| {
            let ours = |e: &Entry| device.is_none() || e.device_id.as_ref() == device;
            let lost = gaps(batch.gaps.take());
            let told = |g: &Gap| g.ours(device, &["syslog", "trap"]);
            if batch.items.len() <= PAGE
                && batch.items.iter().all(ours)
                && lost.iter().flatten().all(told)
            {
                Ok((batch, lost))
            } else {
                Err(Refusal::denied("Unexpected device or page size"))
            }
        });
        if !older || result.as_ref().is_err_and(|r| r.denied) {
            self.rows.clear();
            self.next = None;
            self.searched_to = None;
            self.selected = 0;
            self.offset = 0;
            self.dropped = false;
            self.loss.clear();
        }
        self.refused = None;
        match result {
            Ok((batch, lost)) => {
                if older {
                    self.selected = self.rows.len();
                } else {
                    self.as_of = batch.as_of;
                    self.loss = lost.map_or(vec![UNREAD.into()], |gaps| missing(&gaps));
                }
                self.rows.extend(batch.items);
                self.next = batch.next;
                self.searched_to = batch.searched_to;
                let excess = self.rows.len().saturating_sub(HELD);
                self.rows.drain(..excess);
                self.dropped |= excess > 0;
                self.selected = self.selected.saturating_sub(excess).min(self.last());
            }
            Err(refusal) => self.refused = Some(refusal.text),
        }
    }

    fn last(&self) -> usize {
        self.rows.len().saturating_sub(1)
    }

    /// Rows that fit between the heading and the detail line.
    fn page(&self, height: u16) -> usize {
        usize::from(height)
            .saturating_sub(6 + self.loss.len())
            .max(1)
    }

    fn searched(&self) -> String {
        self.searched_to.as_deref().map_or_else(
            || "older rows not searched".into(),
            |at| format!("searched back to {}", short(at)),
        )
    }

    fn key(&mut self, code: KeyCode, count: usize) -> Step {
        self.hint = "";
        if let Some(text) = self.editing.as_mut() {
            match code {
                KeyCode::Esc => self.editing = None,
                KeyCode::Backspace => {
                    text.pop();
                }
                KeyCode::Enter if text.is_empty() || SEARCH.contains(&text.chars().count()) => {
                    self.query.text = std::mem::take(text);
                    self.editing = None;
                    return Step::Load { older: false };
                }
                KeyCode::Enter => self.hint = "Search needs 2 to 80 characters",
                KeyCode::Char(c) if !c.is_control() && text.chars().count() < *SEARCH.end() => {
                    text.push(c)
                }
                _ => {}
            }
            return Step::Stay;
        }
        let last = self.last();
        match code {
            KeyCode::Esc | KeyCode::Char('q') => return Step::Leave,
            KeyCode::Char('t') => return Step::Theme,
            KeyCode::Char('r') => return Step::Load { older: false },
            KeyCode::Char('/') => self.editing = Some(String::new()),
            KeyCode::Down | KeyCode::PageDown if self.selected == last && self.next.is_some() => {
                return Step::Load { older: true }
            }
            KeyCode::Up => self.selected = self.selected.saturating_sub(1),
            KeyCode::Down => self.selected = (self.selected + 1).min(last),
            KeyCode::PageUp => self.selected = self.selected.saturating_sub(count),
            KeyCode::PageDown => self.selected = (self.selected + count).min(last),
            KeyCode::Home => self.selected = 0,
            KeyCode::End => self.selected = last,
            KeyCode::Left => self.offset = self.offset.saturating_sub(12),
            KeyCode::Right => {
                let lines = self.lines();
                let all = lines.iter().chain(&self.loss);
                let widest = all.map(|s| s.chars().count()).max();
                let detail = self.rows.get(self.selected).map(|e| e.detail());
                let detail = detail.map_or(0, |d| d.chars().count());
                let end = widest.unwrap_or(0).max(detail).saturating_sub(1);
                self.offset = (self.offset + 12).min(end);
            }
            _ => {}
        }
        Step::Stay
    }

    /// The column heading, then one line per held row.
    fn lines(&self) -> Vec<String> {
        let cells: Vec<_> = self
            .rows
            .iter()
            .map(|e| (short(&e.received_at), e.device_time(), e.program()))
            .collect();
        let width = |heading: &str, pick: fn(&(String, String, String)) -> &String| {
            let widest = cells.iter().map(|c| pick(c).chars().count()).max();
            widest.unwrap_or(0).max(heading.len())
        };
        let (at, sent) = (width("Received", |c| &c.0), width("Device time", |c| &c.1));
        let program = width("Program", |c| &c.2);
        let line = |a: &str, b: &str, c: &str, d: &str, e: &str| {
            format!("{a:at$}  {b:sent$}  {c:9}  {d:program$}  {e}")
        };
        let mut lines = vec![line(
            "Received",
            "Device time",
            "Severity",
            "Program",
            "Message",
        )];
        lines.extend(self.rows.iter().zip(&cells).map(|(e, c)| {
            let cut = if e.truncated { "[cut] " } else { "" };
            let message = format!("{cut}{}", clean(&e.message, u16::MAX));
            line(&c.0, &c.1, e.severity(), &c.2, &message)
        }));
        lines
    }

    fn draw(&self, out: &mut impl Write, w: u16, h: u16, accent: Color) -> io::Result<()> {
        let count = self.page(h);
        let start = self.selected / count * count;
        // Rows move down by the lines that tell of loss.
        let top = self.loss.len() as u16;
        let mut title = format!("Stored logs · {} · last 24 h", self.host);
        if !self.as_of.is_empty() {
            title += &format!(" to {}", short(&self.as_of));
        }
        if !self.query.text.is_empty() {
            title += &format!(" · search \"{}\"", self.query.text);
        }
        let lines = self.lines();
        queue!(
            out,
            MoveTo(0, 0),
            Clear(ClearType::All),
            SetForegroundColor(accent),
            Print(clean(&title, w)),
            ResetColor
        )?;
        for (y, line) in self.loss.iter().enumerate() {
            let line = scrolled(line, self.offset, w);
            queue!(out, MoveTo(0, y as u16 + 1), Print(line))?;
        }
        let heading = scrolled(&lines[0], self.offset, w.saturating_sub(2));
        queue!(out, MoveTo(2, top + 1), Print(heading))?;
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
                MoveTo(0, top + (n - start + 3) as u16),
                Print(clean(&format!("{marker}{part}"), w)),
                ResetColor
            )?;
        }
        let refused = self.refused.as_deref().unwrap_or("");
        if let Some(entry) = self.rows.get(self.selected) {
            queue!(
                out,
                MoveTo(0, h.saturating_sub(3)),
                Print(scrolled(&entry.detail(), self.offset, w))
            )?;
        } else {
            let empty = if self.refused.is_some() {
                refused.into()
            } else if self.next.is_some() {
                format!("Nothing yet, {}, press ↓ to search older", self.searched())
            } else if self.query.text.is_empty() {
                "No stored events in the last 24 hours".into()
            } else {
                "No stored events match in the last 24 hours".into()
            };
            queue!(out, MoveTo(0, top + 3), Print(clean(&empty, w)))?;
        }
        let position = if !self.hint.is_empty() {
            self.hint.into()
        } else if self.rows.is_empty() {
            String::new()
        } else if self.refused.is_some() {
            refused.into()
        } else {
            let older = match self.next {
                Some(_) => format!("{}, End ↓ older", self.searched()),
                None => "oldest reached".into(),
            };
            let dropped = if self.dropped {
                " · newer dropped"
            } else {
                ""
            };
            format!(
                "{} of {} read · {older}{dropped}",
                self.selected + 1,
                self.rows.len()
            )
        };
        let footer = self.editing.as_ref().map_or_else(
            || "/ Search  Esc Back  r Reload  ↑↓ Select  ←→ Scroll  t Theme".into(),
            |s| format!("Search messages: {s}_"),
        );
        queue!(
            out,
            MoveTo(0, h.saturating_sub(2)),
            Print(clean(&position, w)),
            MoveTo(0, h.saturating_sub(1)),
            SetForegroundColor(accent),
            Print(clean(&footer, w)),
            ResetColor
        )
    }
}

/// Reads on opening, search, paging and reload only. A search can cost seconds of database time.
pub(super) fn show(
    client: &Client,
    opts: &Options,
    device: Option<Uuid>,
    host: &str,
    beacon: &mut bool,
) -> Result<()> {
    let mut out = io::stdout();
    let mut view = View::new(device, host);
    let mut step = Step::Load { older: false };
    loop {
        match step {
            Step::Load { older } => {
                execute!(out, MoveTo(0, 0), Clear(ClearType::All), Print("Loading…"))?;
                view.load(older, |query| {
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
    use serde_json::json;
    use std::{
        collections::HashMap,
        sync::{Arc, Mutex},
    };

    const READER: &str = "mktp_reader";
    const REVOKED: &str = "mktp_revoked";
    const AS_OF: &str = "2026-11-18T10:00:00+00:00";

    fn device(i: usize) -> Uuid {
        Uuid::from_u128(i as u128 + 1)
    }

    fn event(i: usize) -> Value {
        json!({
            "id": Uuid::from_u128(i as u128).to_string(), "received_at": "2026-11-18T09:58:07.5+00:00",
            "device_id": device(i % 1000).to_string(), "site_id": null, "source": "syslog", "match": "bound",
            "device_time": null, "device_time_text": null, "drift_seconds": null, "severity": i % 8,
            "facility": 3, "program": "system,info", "message": format!("line {i} 100%"),
            "truncated": false, "attributes": {}, "source_address": "192.0.2.21"
        })
    }

    /// The API contract over loopback: scope, filters, order, cursor and limit.
    struct Api {
        server: Url,
        client: Client,
        seen: Arc<Mutex<Vec<HashMap<String, String>>>>,
    }

    impl Api {
        fn start(events: Vec<Value>) -> Self {
            let seen = Arc::new(Mutex::new(Vec::new()));
            let log = seen.clone();
            let server = loopback(move |first, headers| {
                let path = first.split(' ').nth(1).unwrap();
                let url = Url::parse("http://api").unwrap().join(path).unwrap();
                let wanted = format!("/api/tenants/{}/telemetry/events", Uuid::nil());
                assert!(first.starts_with("GET ") && url.path() == wanted);
                let q: HashMap<String, String> = url.query_pairs().into_owned().collect();
                let allowed = headers
                    .iter()
                    .any(|h| h.eq_ignore_ascii_case(&format!("authorization: Bearer {READER}")));
                let revoked = headers
                    .iter()
                    .any(|h| h.eq_ignore_ascii_case(&format!("authorization: Bearer {REVOKED}")));
                let text = q.get("text").map(|t| t.to_lowercase());
                let reply = if revoked {
                    let detail = "Invalid, expired, or revoked API key";
                    ("401 Unauthorized", "", json!({"detail": detail}))
                } else if !allowed {
                    ("403 Forbidden", "", json!({"detail": "Missing scope"}))
                } else if text.as_deref() == Some("slow") {
                    ("503 Service Unavailable", "Retry-After: 30\r\n", json!({}))
                } else if text.as_deref() == Some("bad") {
                    ("422 Unprocessable Entity", "", json!({}))
                } else {
                    let start: usize = q.get("cursor").map_or(0, |c| c.parse().unwrap());
                    let limit: usize = q["limit"].parse().unwrap();
                    let found: Vec<_> = events
                        .iter()
                        .filter(|e| q.get("device_id").is_none_or(|d| e["device_id"] == **d))
                        .filter(|e| {
                            let message = e["message"].as_str().unwrap().to_lowercase();
                            text.as_ref().is_none_or(|t| message.contains(t))
                        })
                        .collect();
                    let end = (start + limit).min(found.len());
                    let next = (end < found.len()).then(|| end.to_string());
                    let page = json!({"items": found[start..end], "next": next, "as_of": AS_OF, "searched_to": AS_OF, "gaps": []});
                    ("200 OK", "", page)
                };
                log.lock().unwrap().push(q);
                reply
            });
            Self {
                server,
                client: Client::builder().no_proxy().build().unwrap(),
                seen,
            }
        }

        fn load(&self, view: &mut View, older: bool, key: &str) {
            view.load(older, |q| {
                read(&self.client, &self.server, Uuid::nil(), key, q)
            });
        }

        fn press(&self, view: &mut View, code: KeyCode) -> Step {
            let step = view.key(code, 10);
            if let Step::Load { older } = step {
                self.load(view, older, READER);
            }
            step
        }

        fn search(&self, view: &mut View, text: &str) -> Step {
            self.press(view, KeyCode::Char('/'));
            for c in text.chars() {
                self.press(view, KeyCode::Char(c));
            }
            self.press(view, KeyCode::Enter)
        }

        fn requests(&self) -> Vec<HashMap<String, String>> {
            self.seen.lock().unwrap().clone()
        }
    }

    fn frame(view: &View, width: u16) -> String {
        let mut out = Vec::new();
        view.draw(&mut out, width, 24, Color::Cyan).unwrap();
        String::from_utf8(out).unwrap()
    }

    fn showing(row: Value) -> View {
        let mut view = View::new(None, "");
        view.load(false, |_| {
            Ok(
                serde_json::from_value(json!({"items": [row], "next": null, "as_of": AS_OF}))
                    .unwrap(),
            )
        });
        view
    }

    #[test]
    fn o_opens_the_device_or_organization_and_nothing_is_read_before() {
        assert!(panels::shortcut(KeyCode::Char('o')));
        let api = Api::start((0..1000).map(event).collect());
        let mut one = View::new(Some(device(812)), "Branch gateway");
        let mut all = View::new(None, "");
        assert!(api.requests().is_empty());

        api.load(&mut one, false, READER);
        api.load(&mut all, false, READER);
        let seen = api.requests();
        assert_eq!(seen[0]["device_id"], device(812).to_string());
        assert!(!seen[1].contains_key("device_id"));
        for q in &seen {
            assert_eq!(q["limit"], "50");
            assert!(!q.contains_key("text") && !q.contains_key("cursor"));
        }
        assert_eq!((one.rows.len(), all.rows.len()), (1, 50));
        assert!(frame(&one, 120).contains("Branch gateway"));
        assert!(frame(&all, 120).contains("Organization"));
    }

    #[test]
    fn same_rows_and_denials_as_the_api_for_a_thousand_devices() {
        let events: Vec<Value> = (0..1000).map(event).collect();
        let api = Api::start(events.clone());
        let mut view = View::new(None, "");
        api.load(&mut view, false, READER);
        let mut shown: Vec<String> = view.rows.iter().map(|r| r.message.clone()).collect();
        while view.next.is_some() {
            api.press(&mut view, KeyCode::End);
            assert_eq!(
                api.press(&mut view, KeyCode::Down),
                Step::Load { older: true }
            );
            assert!(view.rows.len() <= HELD);
            shown.extend(view.rows[view.selected..].iter().map(|r| r.message.clone()));
        }
        let expected: Vec<_> = events
            .iter()
            .map(|e| e["message"].as_str().unwrap())
            .collect();
        assert_eq!(shown, expected);
        assert_eq!(api.requests().len(), 20);
        assert!(frame(&view, 120).contains("newer dropped"));
        // At the oldest row there is nothing more to ask for.
        api.press(&mut view, KeyCode::End);
        assert_eq!(api.press(&mut view, KeyCode::Down), Step::Stay);

        let mut denied = View::new(None, "");
        api.load(&mut denied, false, "mktp_devices");
        assert!(denied.rows.is_empty());
        assert!(frame(&denied, 80).contains("logs:read"));
    }

    /// A stored link-down trap as the API gives it: no severity, facility or program.
    fn trap(i: usize) -> Value {
        let mut row = event(i);
        row["source"] = json!("trap");
        for absent in ["severity", "facility", "program"] {
            row[absent] = Value::Null;
        }
        row["message"] = json!(format!("linkDown {i}"));
        row["attributes"] = json!({
            "version": "2c", "trap_oid": "1.3.6.1.6.3.1.1.5.3", "varbind_count": 1,
            "varbinds": [["1.3.6.1.2.1.2.2.1.8.7", "integer", "2"]]
        });
        row["oid_names"] = json!({"1.3.6.1.6.3.1.1.5.3": "linkDown"});
        row
    }

    #[test]
    fn trap_rows_and_a_revoked_key_for_a_thousand_devices() {
        // Every third stored event is a trap. The 1,000 events come from 1,000 devices.
        let mixed = |i| if i % 3 == 0 { trap(i) } else { event(i) };
        let events: Vec<Value> = (0..1000).map(mixed).collect();
        let api = Api::start(events.clone());
        let mut view = View::new(None, "");
        api.load(&mut view, false, READER);
        let told = |r: &Entry| (r.source.clone(), r.device_id.clone(), r.message.clone());
        let mut shown: Vec<_> = view.rows.iter().map(told).collect();
        // The newest row is a trap, drawn with what the API named it.
        let first = frame(&view, 120);
        assert!(first.contains("linkDown 0") && first.contains("trap"));
        while view.next.is_some() {
            api.press(&mut view, KeyCode::End);
            api.press(&mut view, KeyCode::Down);
            shown.extend(view.rows[view.selected..].iter().map(told));
        }
        let expected: Vec<_> = events
            .iter()
            .map(|e| {
                let text = |name: &str| e[name].as_str().unwrap().to_string();
                (text("source"), Some(text("device_id")), text("message"))
            })
            .collect();
        // The API's rows, in the API's order, traps and log lines alike.
        assert_eq!(shown, expected);
        assert_eq!(shown.iter().filter(|r| r.0 == "trap").count(), 334);

        // The key is revoked between two pages: the next page is refused with 401.
        let mut lost = View::new(None, "");
        api.load(&mut lost, false, READER);
        assert!(lost.rows.iter().any(|r| r.source == "trap"));
        lost.key(KeyCode::End, 10);
        assert_eq!(lost.key(KeyCode::Down, 10), Step::Load { older: true });
        let asked = api.requests().len();
        api.load(&mut lost, true, REVOKED);
        // Nothing read with the key stays on screen, and nothing more is asked for.
        assert!(lost.rows.is_empty() && lost.next.is_none());
        let refused = frame(&lost, 120);
        assert!(refused.contains("Access denied (401)") && !refused.contains("linkDown"));
        assert!(!refused.contains("No stored events"));
        for code in [KeyCode::Down, KeyCode::End, KeyCode::PageDown] {
            assert_eq!(lost.key(code, 10), Step::Stay);
        }
        assert_eq!(api.requests().len(), asked + 1);
        // A key that was never accepted shows nothing either.
        let mut never = View::new(None, "");
        api.load(&mut never, false, REVOKED);
        assert!(never.rows.is_empty() && frame(&never, 120).contains("Access denied (401)"));
    }

    /// The answers the API's own test holds equal to what the API says.
    fn recorded() -> Value {
        serde_json::from_str(include_str!(
            "../../backend/tests/fixtures/terminal/events.json"
        ))
        .unwrap()
    }

    fn id(name: &str) -> Uuid {
        recorded()["ids"][name].as_str().unwrap().parse().unwrap()
    }

    /// A server that answers the terminal's own requests with the recorded answers.
    /// The key says who is asking, as it would to TOD.
    fn replay() -> (Client, Url) {
        let file = recorded();
        let server = loopback(move |first, headers| {
            let path = first.split(' ').nth(1).unwrap();
            let url = Url::parse("http://api").unwrap().join(path).unwrap();
            let ours = format!("/api/tenants/{}/telemetry/events", id("tenant"));
            assert!(first.starts_with("GET ") && url.path().ends_with("/telemetry/events"));
            let q: HashMap<String, String> = url.query_pairs().into_owned().collect();
            assert_eq!(q["limit"], "50");
            let key = |name: &str| {
                let wanted = format!("authorization: Bearer {name}");
                headers.iter().any(|h| h.eq_ignore_ascii_case(&wanted))
            };
            let case = if url.path() != ours {
                "other_organization"
            } else if key("revoked") {
                "revoked"
            } else if key("devices") {
                "missing_scope"
            } else if let Some(cursor) = q.get("cursor") {
                assert_eq!(*cursor, file["cases"]["list"]["body"]["next"]);
                assert_eq!(q["to"], file["cases"]["list"]["body"]["as_of"]);
                "older"
            } else if let Some(text) = q.get("text") {
                assert_eq!(text, "LINK DOWN");
                "search"
            } else if let Some(device) = q.get("device_id") {
                if *device == id("second").to_string() {
                    "device"
                } else {
                    "other_organizations_device"
                }
            } else {
                "list"
            };
            assert!(key("terminal") || key("revoked") || key("devices"));
            let status = match file["cases"][case]["status"].as_u64().unwrap() {
                200 => "200 OK",
                401 => "401 Unauthorized",
                403 => "403 Forbidden",
                other => panic!("{other}"),
            };
            (status, "", file["cases"][case]["body"].clone())
        });
        (Client::builder().no_proxy().build().unwrap(), server)
    }

    /// What the file says a case's rows are, as the view holds them.
    fn rows_of(case: &str) -> Vec<(String, Option<String>, String)> {
        recorded()["cases"][case]["body"]["items"]
            .as_array()
            .unwrap()
            .iter()
            .map(|e| {
                let text = |name: &str| e[name].as_str().unwrap().to_string();
                (text("source"), Some(text("device_id")), text("message"))
            })
            .collect()
    }

    #[test]
    fn the_recorded_answers_are_shown_row_for_row() {
        let (client, server) = replay();
        let ask = |view: &mut View, older: bool| {
            view.load(older, |q| {
                read(&client, &server, id("tenant"), "terminal", q)
            })
        };
        let held = |view: &View| -> Vec<_> {
            let told = |r: &Entry| (r.source.clone(), r.device_id.clone(), r.message.clone());
            view.rows.iter().map(told).collect()
        };
        // The organization's newest page, then the older one from the cursor it gave.
        let mut view = View::new(None, "");
        ask(&mut view, false);
        assert_eq!(held(&view), rows_of("list"));
        assert_eq!(held(&view).len(), 3);
        let first = frame(&view, 120);
        assert!(first.contains("login failure for user admin") && first.contains("linkDown"));
        view.key(KeyCode::End, 10);
        assert_eq!(view.key(KeyCode::Down, 10), Step::Load { older: true });
        ask(&mut view, true);
        let both: Vec<_> = rows_of("list")
            .into_iter()
            .chain(rows_of("older"))
            .collect();
        assert_eq!(held(&view), both);
        assert!(view.next.is_none() && both.len() == 5);
        // A line that a device filled with control codes is stored as it came and drawn without them.
        assert!(
            rows_of("older")[0].2.contains("\x1b[31m") && rows_of("older")[0].2.contains('\x07')
        );
        view.key(KeyCode::End, 10);
        let last = frame(&view, 120);
        assert!(last.contains("note ") && last.contains("bell") && last.contains("Unknown trap"));
        assert!(!last.contains("\x1b[31m") && !last.contains('\x07'));

        // One device's lines, and a search, each as the API answered that request.
        let mut one = View::new(Some(id("second")), "Second");
        ask(&mut one, false);
        assert_eq!(held(&one), rows_of("device"));
        assert_eq!(held(&one).len(), 1);
        let mut found = View::new(None, "");
        found.key(KeyCode::Char('/'), 10);
        for c in "LINK DOWN".chars() {
            found.key(KeyCode::Char(c), 10);
        }
        assert_eq!(found.key(KeyCode::Enter, 10), Step::Load { older: false });
        ask(&mut found, false);
        assert_eq!(held(&found), rows_of("search"));
        assert_eq!(held(&found).len(), 1);
        // Another organization's device has no lines here. That is an empty answer, not a refusal.
        let mut theirs = View::new(Some(Uuid::from_u128(9)), "Elsewhere");
        ask(&mut theirs, false);
        assert!(theirs.rows.is_empty() && frame(&theirs, 120).contains("No stored events"));
    }

    #[test]
    fn the_recorded_denials_are_shown_as_denials() {
        let (client, server) = replay();
        for (case, key, tenant, said) in [
            (
                "missing_scope",
                "devices",
                id("tenant"),
                "Access denied (403) · this key lacks logs:read",
            ),
            (
                "revoked",
                "revoked",
                id("tenant"),
                "Access denied (401) · key not accepted",
            ),
            (
                "other_organization",
                "terminal",
                Uuid::from_u128(9),
                "Access denied (401) · key not accepted",
            ),
        ] {
            let status = recorded()["cases"][case]["status"].as_u64().unwrap();
            assert!(said.contains(&format!("({status})")), "{case}");
            // Rows read while access was good leave the screen when it is refused.
            let mut view = View::new(None, "");
            view.load(false, |q| {
                read(&client, &server, id("tenant"), "terminal", q)
            });
            assert_eq!(view.rows.len(), 3);
            // The refusal comes on the way to the older page, as when a key is revoked meanwhile.
            view.key(KeyCode::End, 10);
            assert_eq!(view.key(KeyCode::Down, 10), Step::Load { older: true });
            view.load(true, |q| read(&client, &server, tenant, key, q));
            let shown = frame(&view, 120);
            assert!(
                view.rows.is_empty() && shown.contains(said),
                "{case}: {shown}"
            );
            assert!(!shown.contains("No stored events") && !shown.contains("linkDown"));
        }
    }

    #[test]
    fn older_pages_keep_the_window_and_search() {
        let api = Api::start((0..1000).map(event).collect());
        let mut view = View::new(None, "");
        assert_eq!(
            api.search(&mut view, "LINE % &x"),
            Step::Load { older: false }
        );
        assert!(view.rows.is_empty() && frame(&view, 80).contains("No stored events"));
        api.search(&mut view, "Line");
        api.press(&mut view, KeyCode::End);
        api.press(&mut view, KeyCode::PageDown);
        assert_eq!(view.selected, 50);
        let seen = api.requests();
        assert_eq!(seen[0]["text"], "LINE % &x");
        assert!(!seen[1].contains_key("cursor") && !seen[1].contains_key("to"));
        assert_eq!(seen[2]["cursor"], "50");
        assert_eq!(seen[2]["to"], AS_OF);
        assert_eq!(seen[2]["text"], "Line");
        // Reload starts again at the newest rows with the same search.
        api.press(&mut view, KeyCode::Char('r'));
        let last = api.requests().pop().unwrap();
        assert!(!last.contains_key("cursor") && last["text"] == "Line");
        assert_eq!((view.rows.len(), view.selected), (50, 0));
        // An empty search clears it.
        api.search(&mut view, "");
        assert!(!api.requests().pop().unwrap().contains_key("text"));
    }

    #[test]
    fn partial_pages_wait_for_a_key_and_only_the_end_is_empty() {
        let mut view = View::new(None, "");
        let reply = |items: Vec<Value>, next: Option<&str>, back: &str| {
            let page = json!({"items": items, "next": next, "as_of": AS_OF, "searched_to": back});
            serde_json::from_value::<Batch>(page).ok().unwrap()
        };
        // Nothing found yet, but older rows have not been examined.
        view.load(false, |_| {
            Ok(reply(vec![], Some("c1"), "2026-11-18T08:05:00Z"))
        });
        let shown = frame(&view, 80);
        assert!(!shown.contains("No stored events"));
        assert!(shown.contains("searched back to 11-18 08:05:00Z, press ↓ to search older"));

        // One key press is one request, even when that page is empty too.
        for code in [KeyCode::Down, KeyCode::PageDown] {
            assert_eq!(view.key(code, 10), Step::Load { older: true });
        }
        let mut requests = 0;
        view.load(true, |q| {
            requests += 1;
            assert_eq!(q.cursor.as_deref(), Some("c1"));
            assert_eq!(q.to.as_deref(), Some(AS_OF));
            Ok(reply(vec![], Some("c2"), "2026-11-18T06:00:00Z"))
        });
        assert_eq!(requests, 1);
        assert!(frame(&view, 80).contains("searched back to 11-18 06:00:00Z"));

        // A short page also says how far it looked.
        view.load(true, |q| {
            assert_eq!(q.cursor.as_deref(), Some("c2"));
            Ok(reply(
                vec![event(1), event(2)],
                Some("c3"),
                "2026-11-18T03:00:00Z",
            ))
        });
        assert_eq!((view.rows.len(), view.selected), (2, 0));
        let shown = frame(&view, 80);
        assert!(shown.contains("1 of 2 read · searched back to 11-18 03:00:00Z, End ↓ older"));

        // An empty last page keeps the rows and ends the range.
        view.key(KeyCode::End, 10);
        assert_eq!(view.key(KeyCode::Down, 10), Step::Load { older: true });
        view.load(true, |_| Ok(reply(vec![], None, "2026-11-17T10:00:00Z")));
        assert_eq!((view.rows.len(), view.selected), (2, 1));
        assert!(frame(&view, 80).contains("oldest reached"));
        assert_eq!(view.key(KeyCode::Down, 10), Step::Stay);

        // The whole range was examined and nothing matched.
        view.load(false, |_| Ok(reply(vec![], None, "2026-11-17T10:00:00Z")));
        let shown = frame(&view, 80);
        assert!(shown.contains("No stored events") && !shown.contains("search older"));
        assert_eq!(view.key(KeyCode::Down, 10), Step::Stay);
    }

    #[test]
    fn search_length_is_two_to_eighty_characters() {
        let api = Api::start(vec![]);
        let mut view = View::new(None, "");
        assert_eq!(api.search(&mut view, "é"), Step::Stay);
        assert!(frame(&view, 80).contains("2 to 80 characters"));
        assert!(api.requests().is_empty());
        api.press(&mut view, KeyCode::Esc);
        api.search(&mut view, &"é".repeat(90));
        assert_eq!(api.requests()[0]["text"], "é".repeat(80));
    }

    #[test]
    fn refusals_are_named_and_never_retried() {
        let api = Api::start((0..100).map(event).collect());
        let mut view = View::new(None, "");
        api.load(&mut view, false, READER);
        // Access lost between pages removes what was already on screen.
        view.key(KeyCode::End, 10);
        assert_eq!(view.key(KeyCode::Down, 10), Step::Load { older: true });
        api.load(&mut view, true, "mktp_devices");
        assert!(view.rows.is_empty() && view.next.is_none());
        for code in [KeyCode::Down, KeyCode::End, KeyCode::PageDown] {
            assert_eq!(view.key(code, 10), Step::Stay);
        }
        let shown = frame(&view, 80);
        assert!(shown.contains("logs:read") && !shown.contains("No stored events"));
        assert_eq!(api.requests().len(), 2);

        api.search(&mut view, "slow");
        assert!(frame(&view, 80).contains("Search took too long, narrow it"));
        api.search(&mut view, "bad");
        assert!(frame(&view, 80).contains("rejected"));
        assert!(!frame(&view, 80).contains("No stored events"));
        assert_eq!(api.requests().len(), 4);

        // A slow older page keeps the rows already read.
        api.search(&mut view, "line");
        view.load(true, |_| {
            Err(Refusal::keep("Search took too long, narrow it"))
        });
        assert_eq!(view.rows.len(), 50);
        assert!(view.next.is_some() && frame(&view, 80).contains("narrow it"));
    }

    #[test]
    fn rejects_rows_from_another_device() {
        let mut view = View::new(Some(device(1)), "Edge");
        let page = json!({"items": [event(2)], "next": null, "as_of": AS_OF});
        view.load(false, |_| Ok(serde_json::from_value(page).unwrap()));
        assert!(view.rows.is_empty() && frame(&view, 80).contains("Unexpected device"));
    }

    #[test]
    fn columns_name_time_severity_and_missing_values() {
        let shown = frame(&showing(event(6)), 120);
        for heading in ["Received", "Device time", "Severity", "Program", "Message"] {
            assert!(shown.contains(heading), "{heading}");
        }
        assert!(shown.contains("11-18 09:58:07Z  not sent"));
        assert!(shown.contains("info       system,info  line 6 100%"));

        let words = [
            "emergency",
            "alert",
            "critical",
            "error",
            "warning",
            "notice",
            "info",
            "debug",
        ];
        for (i, word) in words.into_iter().enumerate() {
            assert!(
                frame(&showing(event(i)), 120).contains(&format!("  {word} ")),
                "{word}"
            );
        }

        let mut row = event(0);
        row["severity"] = Value::Null;
        row["program"] = Value::Null;
        row["device_time_text"] = json!("Nov 18 09:58:07");
        row["truncated"] = json!(true);
        let shown = frame(&showing(row.clone()), 120);
        assert!(shown.contains("Nov 18 09:58:07  —"));
        assert!(shown.contains("[cut] line 0"));

        row["device_time"] = json!("2026-11-18T12:03:17+02:00");
        for (seconds, beside) in [
            (59, ""),
            (-59, ""),
            (60, " (1m 0s ahead)"),
            (-7500, " (2h 5m behind)"),
            (273_600, " (3d 4h ahead)"),
        ] {
            row["drift_seconds"] = json!(seconds);
            let shown = frame(&showing(row.clone()), 120);
            assert!(
                shown.contains(&format!("11-18 10:03:17Z{beside}  —")),
                "{seconds}"
            );
        }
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
        let inert: String = hostile.chars().filter(|&c| !banned(c)).collect();
        let row = |text: &str| {
            let mut row = event(6);
            for field in [
                "message",
                "program",
                "device_time_text",
                "source_address",
                "source",
            ] {
                row[field] = json!(format!("a{text}b"));
            }
            row["attributes"] = json!({format!("k{text}"): format!("v{text}")});
            row["oid_names"] = json!({"1.3": format!("n{text}")});
            row
        };
        // Wide enough to draw every field in full.
        for (width, offset) in [(4000, 0), (80, 0), (80, 36)] {
            let mut view = showing(row(&hostile));
            view.host = format!("h{hostile}");
            view.offset = offset;
            let shown = frame(&view, width);
            // Everything left after the program's own cursor and color codes is plain text.
            let mut plain = showing(event(6));
            plain.host = "h".into();
            plain.offset = offset;
            let own = |s: &str| s.matches('\x1b').count();
            assert_eq!(own(&shown), own(&frame(&plain, width)), "{width} {offset}");
            assert!(!shown.chars().any(|c| c != '\x1b' && banned(c)));
            if width == 4000 {
                // Nothing is hidden: the printable remainder stays visible as text.
                assert!(shown.contains(&format!("a{inert}b")));
            }
        }
    }
    /// One page as the API gives it: `rows` events of one device and what it says about loss.
    fn with_loss(device: Option<Uuid>, rows: usize, gaps: Option<Value>) -> View {
        let mut view = View::new(device, "Branch gateway");
        let id = device.unwrap_or(Uuid::nil()).to_string();
        let items: Vec<Value> = (0..rows)
            .map(|i| {
                let mut row = event(i);
                row["device_id"] = json!(id);
                row
            })
            .collect();
        let mut page = json!({"items": items, "next": null, "as_of": AS_OF});
        if let Some(gaps) = gaps {
            page["gaps"] = gaps;
        }
        view.load(false, |_| Ok(serde_json::from_value(page).unwrap()));
        view
    }

    fn gap(source: &str, scope: &str, device: Option<Uuid>, dropped: Value) -> Value {
        json!({
            "source": source, "dropped": dropped, "reason": "rate_limit", "scope": scope,
            "device_id": device.map(|d| d.to_string()),
            "from": "2026-11-18T09:10:00+00:00", "to": "2026-11-18T09:20:00+00:00"
        })
    }

    #[test]
    fn loss_for_the_shown_device_is_told_in_the_same_words_as_the_web() {
        let mine = device(7);
        let mut whole = gap("trap", "organization", None, json!(null));
        whole["reason"] = json!("storage_limit");
        whole["to"] = json!(null);
        let mut once = gap("syslog", "exporter", Some(mine), json!(1));
        once["reason"] = json!("a_new_code\x1b]0;owned\x07");
        once["to"] = once["from"].clone();
        let fourth = gap("syslog", "organization", None, json!(2));
        let first = gap("syslog", "exporter", Some(mine), json!(1250));
        let view = with_loss(Some(mine), 1, Some(json!([first, whole, once, fourth])));
        let shown = frame(&view, 200);
        for line in [
            "Events may be missing.",
            "Syslog: 1,250 events dropped, 11-18 09:10:00Z to 11-18 09:20:00Z (This sender went over its rate limit) · from this device",
            "SNMP traps: unknown number of events dropped, 11-18 09:10:00Z onward (Removed at the storage limit) · for the whole organization",
            "Syslog: 1 event dropped, 11-18 09:10:00Z (a_new_code]0;owned) · from this device",
            "1 more in this time range.",
            // The events themselves are still listed.
            "line 0 100%",
        ] {
            assert!(shown.contains(line), "{line}\n{shown:?}");
        }
        assert!(!shown.contains("\x1b]0") && !shown.contains("could not be read"));
        // The organization's view tells the organization's loss the same way.
        let whole = gap("syslog", "organization", None, json!(2));
        let all = frame(&with_loss(None, 1, Some(json!([whole]))), 200);
        assert!(all.contains("Syslog: 2 events dropped, 11-18 09:10:00Z to 11-18 09:20:00Z"));
        assert!(all.contains("· for the whole organization"));
    }

    #[test]
    fn no_loss_and_unreadable_loss_never_look_alike() {
        let mine = device(7);
        let none = frame(&with_loss(Some(mine), 1, Some(json!([]))), 200);
        assert!(!none.contains("missing") && !none.contains("could not be read"));
        // An answer that does not say, or says it in a way this program cannot read.
        let broken = gap("syslog", "exporter", Some(mine), json!("many"));
        for unreadable in [
            None,
            Some(json!(null)),
            Some(json!("none")),
            Some(json!([{"source": "syslog"}])),
            Some(json!([broken])),
        ] {
            let shown = frame(&with_loss(Some(mine), 1, unreadable.clone()), 200);
            assert!(shown.contains("Loss could not be read."), "{unreadable:?}");
            assert!(!shown.contains("Events may be missing."), "{unreadable:?}");
            assert!(shown.contains("line 0 100%"), "{unreadable:?}");
        }
    }

    #[test]
    fn loss_of_another_device_or_another_kind_is_refused() {
        let mine = device(7);
        for wrong in [
            gap("syslog", "exporter", Some(device(8)), json!(5)),
            gap("syslog", "exporter", None, json!(5)),
            gap("flow", "exporter", Some(mine), json!(5)),
            gap("syslog", "organization", Some(device(8)), json!(5)),
        ] {
            let view = with_loss(Some(mine), 1, Some(json!([wrong])));
            let refused = view.refused.as_deref();
            assert_eq!(refused, Some("Unexpected device or page size"), "{wrong}");
            assert!(view.rows.is_empty() && !frame(&view, 200).contains("dropped"));
        }
        // With no device shown, nothing from any one device belongs on screen.
        let one = gap("syslog", "exporter", Some(mine), json!(5));
        let view = with_loss(None, 1, Some(json!([one])));
        assert!(view.refused.is_some() && view.rows.is_empty());
    }

    #[test]
    fn loss_takes_its_lines_from_the_rows_and_asks_for_nothing_more() {
        let mine = device(7);
        let gaps = json!([
            gap("syslog", "exporter", Some(mine), json!(5)),
            gap("trap", "organization", None, json!(6)),
        ]);
        let mut view = with_loss(Some(mine), 40, Some(gaps));
        let listed = |view: &View| {
            let shown = frame(view, 200);
            assert!(shown.contains("Events may be missing.") && shown.contains("6 events dropped"));
            // The selected row is drawn once more above the footer: each row counts once.
            let row = |i: &usize| shown.contains(&format!("line {i} 100%"));
            (0..40).filter(row).count()
        };
        // 24 lines: title, three of loss, heading, blank, rows, detail and two footers.
        assert_eq!(listed(&view), 24 - 6 - 3);
        // Each part on its own line: loss under the title, then the heading, then the rows.
        let shown = frame(&view, 200);
        for placed in [
            "\x1b[2;1HEvents may be missing.",
            "\x1b[5;3HReceived",
            "\x1b[7;1H> ",
            "\x1b[21;1H  ",
        ] {
            assert!(shown.contains(placed), "{placed:?}\n{shown:?}");
        }
        for _ in 0..3 {
            view.key(KeyCode::PageDown, view.page(24));
        }
        assert_eq!((view.selected, listed(&view)), (39, 40 - 2 * 15));

        // An older page is the same window: what the first page said about loss stays.
        let mut view = with_loss(
            Some(mine),
            1,
            Some(json!([gap("trap", "organization", None, json!(6))])),
        );
        view.next = Some("1".into());
        view.load(true, |_| {
            let page = json!({"items": [], "next": null, "as_of": AS_OF, "gaps": []});
            Ok(serde_json::from_value(page).unwrap())
        });
        assert!(view.refused.is_none() && frame(&view, 200).contains("6 events dropped"));

        // The loss arrives in the answer the screen already asks for.
        let api = Api::start((0..3).map(event).collect());
        let mut view = View::new(None, "");
        api.load(&mut view, false, READER);
        assert_eq!(api.requests().len(), 1);
        let shown = frame(&view, 200);
        assert!(!shown.contains("could not be read") && !shown.contains("missing"));
    }
}
