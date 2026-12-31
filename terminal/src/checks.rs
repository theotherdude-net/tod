//! Service checks that name one device. Read-only: the server decides every verdict.
use super::logs::{cell, short};
use super::*;
use serde_json::Value;

/// The web's words, worst first.
const STATES: &[(&str, &str)] = &[
    ("failing", "Failing"),
    ("partial", "Partial"),
    ("unknown", "Unknown"),
    ("passing", "Passing"),
    ("off", "Off"),
];
const NONE: &str = "No check names this device.";
/// Places listed under one check before the rest are counted.
const PLACES: usize = 20;

#[derive(Deserialize)]
struct Place {
    name: String,
    state: String,
    latest: Option<String>,
    at: Option<String>,
    latency_ms: Option<f64>,
    failures: u64,
}

#[derive(Deserialize)]
struct Verdict {
    state: String,
    since: Option<String>,
    places: Vec<Place>,
}

#[derive(Deserialize)]
struct Check {
    id: String,
    name: String,
    kind: String,
    target: String,
    port: Option<u16>,
    options: Value,
    device_id: Option<String>,
    verdict: Option<Verdict>,
}

#[derive(Deserialize)]
struct Reply {
    items: Vec<Check>,
}

fn ms(n: Option<f64>) -> String {
    n.map_or("—".into(), |n| format!("{} ms", n.round()))
}

impl Check {
    fn rank(&self) -> Result<usize> {
        let state = self.verdict.as_ref().map_or("off", |v| &v.state);
        STATES
            .iter()
            .position(|s| s.0 == state)
            .ok_or_else(|| anyhow::anyhow!("Unexpected check state"))
    }

    fn target(&self) -> String {
        let host = match self.port {
            Some(port) if self.target.contains(':') => format!("[{}]:{port}", self.target),
            Some(port) => format!("{}:{port}", self.target),
            None => self.target.clone(),
        };
        let kind = match self.kind.as_str() {
            "dns" => {
                let option = |key| self.options[key].as_str();
                return format!(
                    "DNS {} · {host} via {}",
                    option("record").unwrap_or("A"),
                    option("server").unwrap_or("—")
                );
            }
            "ping" => "Ping",
            "traceroute" => "Traceroute",
            "http" => "HTTP",
            "tcp" => "TCP",
            "certificate" => "Certificate",
            other => other,
        };
        format!("{kind} · {host}")
    }
}

impl Place {
    /// A silent place says nothing about the target, so its words never say it failed.
    fn words(&self) -> Result<String> {
        Ok(match (self.state.as_str(), self.latest.as_deref()) {
            ("failing", _) => format!(
                "Failing · {} {} in a row",
                self.failures,
                if self.failures == 1 {
                    "failure"
                } else {
                    "failures"
                }
            ),
            ("passing", _) => "Passing".into(),
            ("silent", Some("error")) => "Could not run from here".into(),
            ("silent", Some("unsupported")) => "This place cannot run this kind".into(),
            ("silent", _) => self.at.as_ref().map_or("No result yet".into(), |at| {
                format!("No result since {}", short(at))
            }),
            _ => anyhow::bail!("Unexpected check state"),
        })
    }
}

/// One line per check that names the device, then one per place it runs from.
pub(super) fn lines(reply: Value, device: Uuid) -> Result<Vec<String>> {
    let reply: Reply =
        serde_json::from_value(reply).map_err(|_| anyhow::anyhow!("Unexpected check list"))?;
    let (device, mut ours) = (device.to_string(), Vec::new());
    for check in reply.items {
        if check.device_id.as_ref() == Some(&device) {
            ours.push((check.rank()?, check));
        }
    }
    ours.sort_by(|a, b| (a.0, &a.1.name, &a.1.id).cmp(&(b.0, &b.1.name, &b.1.id)));
    let mut lines = Vec::new();
    for (rank, check) in &ours {
        let places = check.verdict.as_ref().map_or(&[][..], |v| &v.places);
        let failing: Vec<_> = places.iter().filter(|p| p.state == "failing").collect();
        let names = |places: &[&Place]| {
            let names: Vec<_> = places.iter().map(|p| cell(&p.name, 40)).collect();
            names.join(", ")
        };
        let from = if !failing.is_empty() {
            format!("Failing from {}", names(&failing))
        } else if places.len() > 3 {
            format!("{} places", places.len())
        } else {
            names(&places.iter().collect::<Vec<_>>())
        };
        let last = places
            .iter()
            .filter_map(|p| Some((p.at.as_ref()?, p.latency_ms)))
            // The newest, and the first listed of two equally new, as the web has it.
            .min_by(|a, b| b.0.cmp(a.0));
        let last = last.map_or("No result yet".into(), |(at, latency)| {
            let latency = latency.map_or(String::new(), |n| format!(" · {}", ms(Some(n))));
            format!("{}{latency}", short(at))
        });
        let since = check.verdict.as_ref().and_then(|v| v.since.as_ref());
        let since = since.map_or(String::new(), |at| format!(" since {}", short(at)));
        let mut line = format!(
            "{}{since}  {}  {}",
            STATES[*rank].1,
            cell(&check.name, 40),
            cell(&check.target(), 80)
        );
        if check.verdict.is_some() {
            line += &format!("  {from}  {last}");
        }
        lines.push(line);
        for place in places.iter().take(PLACES) {
            let seen = place.at.as_ref().map_or("—".into(), |at| short(at));
            lines.push(format!(
                "    {}  {}  {seen}  {}",
                cell(&place.name, 40),
                place.words()?,
                ms(place.latency_ms)
            ));
        }
        if places.len() > PLACES {
            lines.push(format!("    {} more places.", places.len() - PLACES));
        }
    }
    if lines.is_empty() {
        lines.push(NONE.into());
    }
    Ok(lines)
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    /// The answers the API's own test holds equal to what the API says.
    fn recorded() -> Value {
        serde_json::from_str(include_str!(
            "../../backend/tests/fixtures/terminal/checks.json"
        ))
        .unwrap()
    }

    fn id(name: &str) -> Uuid {
        recorded()["ids"][name].as_str().unwrap().parse().unwrap()
    }

    /// The terminal's own request against a server that gives one recorded answer.
    fn told(case: &str, device: Uuid) -> Result<Vec<String>> {
        let case = recorded()["cases"][case].clone();
        let wanted = format!("GET /api/tenants/{}/checks HTTP/1.1", id("tenant"));
        let server = loopback(move |first, headers| {
            assert_eq!(first, wanted);
            assert!(headers
                .iter()
                .any(|h| h.eq_ignore_ascii_case("authorization: Bearer key")));
            let status = match case["status"].as_u64().unwrap() {
                200 => "200 OK",
                401 => "401 Unauthorized",
                403 => "403 Forbidden",
                other => panic!("{other}"),
            };
            (status, "", case["body"].clone())
        });
        let client = Client::builder().no_proxy().build().unwrap();
        let url = server.join(&format!("/api/tenants/{}/checks", id("tenant")))?;
        lines(got(&client, url, "key")?, device)
    }

    #[test]
    fn the_recorded_answer_is_shown_in_the_words_of_the_web() {
        assert_eq!(
            told("list", id("device")).unwrap(),
            [
                "Partial since 01-05 11:58:55Z  gateway  Ping · 192.0.2.1  Failing from TOD server  01-05 11:59:55Z · 13 ms",
                "    TOD server  Failing · 2 failures in a row  01-05 11:59:55Z  13 ms",
                "    mine  Passing  01-05 11:59:55Z  31 ms",
                "Passing  dns name  DNS AAAA · svc.example.net via 192.0.2.53  TOD server  01-05 11:59:55Z · 2 ms",
                "    TOD server  Passing  01-05 11:59:55Z  2 ms",
                "Off  off  Ping · 192.0.2.1",
            ]
        );
        // Another device of the same organization has its own check and none of these.
        assert_eq!(
            told("list", id("second")).unwrap(),
            [
                "Unknown  quiet  Ping · 192.0.2.1  TOD server  No result yet",
                "    TOD server  No result yet  —  —",
            ]
        );
        // A device the list does not name, such as another organization's, shows nothing.
        assert_eq!(told("list", Uuid::from_u128(9)).unwrap(), [NONE]);
    }

    #[test]
    fn a_denial_is_shown_as_a_denial_and_never_as_an_empty_list() {
        for (case, status) in [
            ("missing_scope", "403 Forbidden"),
            ("revoked", "401 Unauthorized"),
            ("other_organization", "401 Unauthorized"),
        ] {
            let shown = told(case, id("device")).unwrap_err().to_string();
            assert_eq!(shown, format!("TOD returned HTTP {status}"), "{case}");
        }
    }

    fn check(i: usize, state: Value, device: usize) -> Value {
        let place = json!({"id": null, "name": "TOD server", "state": "passing", "latest": "ok",
            "at": "2026-01-05T11:59:55.250000+00:00", "latency_ms": 4.0, "failures": 0});
        json!({"id": Uuid::from_u128(i as u128).to_string(), "name": format!("check {i:03}"), "kind": "tcp",
            "target": "2001:db8::7", "port": 443, "options": {},
            "device_id": Uuid::from_u128(device as u128).to_string(),
            "verdict": {"state": state, "since": null, "places": [place]}})
    }

    #[test]
    fn one_device_of_1000_shows_only_its_own_checks_worst_first() {
        // The most checks one organization can have, spread over 1,000 devices.
        let mut items: Vec<Value> = (0..200)
            .map(|i| check(i, json!("passing"), i * 37 % 1000))
            .collect();
        let mut worst = check(900, json!("failing"), 37);
        worst["verdict"]["places"][0]["state"] = json!("failing");
        worst["verdict"]["places"][0]["failures"] = json!(1);
        items.push(worst);
        items[1]["verdict"]["state"] = json!("unknown");
        let shown = lines(json!({"items": items}), Uuid::from_u128(37)).unwrap();
        assert_eq!(shown.len(), 4, "{shown:?}");
        assert!(shown[0].starts_with("Failing  check 900  TCP · [2001:db8::7]:443  "));
        assert_eq!(
            shown[1],
            "    TOD server  Failing · 1 failure in a row  01-05 11:59:55Z  4 ms"
        );
        assert!(shown[2].starts_with("Unknown  check 001  "));
        let all: usize = (0..1000)
            .map(|d| lines(json!({"items": items}), Uuid::from_u128(d)).unwrap())
            .filter(|l| l[0] != NONE)
            .map(|l| l.len() / 2)
            .sum();
        assert_eq!(all, 201);
    }

    #[test]
    fn a_place_that_could_not_run_the_check_never_reads_as_a_failure() {
        let mut item = check(1, json!("unknown"), 1);
        let place = |latest: Value, at: Value| {
            json!({"id": Uuid::from_u128(5).to_string(), "name": "branch\u{1b}[2J", "state": "silent",
                "latest": latest, "at": at, "latency_ms": null, "failures": 3})
        };
        let at = json!("2026-01-05T11:00:00.250000+00:00");
        item["verdict"]["places"] = json!([
            place(json!("error"), at.clone()),
            place(json!("unsupported"), at.clone()),
            place(json!("fail"), json!("2026-01-05T11:30:00.250000+00:00")),
            place(json!(null), json!(null)),
        ]);
        let shown = lines(json!({"items": [item]}), Uuid::from_u128(1)).unwrap();
        assert_eq!(
            shown,
            [
                "Unknown  check 001  TCP · [2001:db8::7]:443  4 places  01-05 11:30:00Z",
                "    branch[2J  Could not run from here  01-05 11:00:00Z  —",
                "    branch[2J  This place cannot run this kind  01-05 11:00:00Z  —",
                "    branch[2J  No result since 01-05 11:30:00Z  01-05 11:30:00Z  —",
                "    branch[2J  No result yet  —  —",
            ]
        );
    }

    #[test]
    fn an_answer_the_terminal_does_not_understand_is_refused_whole() {
        let device = Uuid::from_u128(1);
        let refused = |reply: Value| lines(reply, device).unwrap_err().to_string();
        assert_eq!(refused(json!({"items": {}})), "Unexpected check list");
        assert_eq!(refused(json!([])), "Unexpected check list");
        // A state with no word here is never guessed at.
        let odd = check(1, json!("degraded"), 1);
        assert_eq!(refused(json!({"items": [odd]})), "Unexpected check state");
        let mut odd = check(1, json!("passing"), 1);
        odd["verdict"]["places"][0]["state"] = json!("late");
        assert_eq!(refused(json!({"items": [odd]})), "Unexpected check state");
        // More places than are listed are counted, not dropped in silence.
        let mut many = check(1, json!("passing"), 1);
        let place = many["verdict"]["places"][0].clone();
        many["verdict"]["places"] = json!(vec![place; 23]);
        let shown = lines(json!({"items": [many]}), device).unwrap();
        assert_eq!(
            (shown.len(), shown[21].as_str()),
            (22, "    3 more places.")
        );
    }
}
