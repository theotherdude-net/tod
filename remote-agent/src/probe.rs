//! Service checks run from this host. Nothing is contacted unless this host's
//! own file approves it under `check_targets`. The server can name a check but
//! can never add a target.
//!
//! How a target is covered:
//! - A literal address must be inside one of `networks`.
//! - A name must be listed in `names`, compared whole and without regard to
//!   case or a trailing dot. No wildcards. An unlisted name is never looked up.
//! - A listed name is resolved once. When any network is listed, every address
//!   it resolves to must be inside one, or the check is refused. With no
//!   network listed the name alone is the approval.
//! - This host itself, its link, multicast, broadcast, reserved IPv4 space and
//!   cloud metadata addresses are never reached through a name or a wide
//!   network. Each needs a listed network of its own (see `INWARD`).
//! - The address checked is the address dialled. The name is kept only for the
//!   TLS server name and the Host header.
//! - Each redirect and the server of a DNS check pass the same test.
//!
//! A refused check reports `error`: this place could not run it, which says
//! nothing about the target.
//!
//! What approval gives away: whoever may edit checks in TOD can ask for any
//! path on an approved web host and learn its status and whether a chosen
//! text appears in the first 64 KB. The page itself never leaves this host.
//!
//! Replies from the network are read here by hand, so this module may not
//! contain unsafe code. The compiler refuses it.
#![forbid(unsafe_code)]
use anyhow::{Context, Result, ensure};
use reqwest::{Client, Method, Url, header::LOCATION, redirect::Policy};
use serde::{Deserialize, Serialize};
use serde_json::{Map, Value, json};
use socket2::{Domain, Protocol, Socket, Type};
use std::{
    collections::{BTreeMap, BTreeSet},
    io::ErrorKind,
    net::{IpAddr, SocketAddr, TcpStream, ToSocketAddrs, UdpSocket},
    sync::{
        Arc, Mutex, OnceLock,
        atomic::{AtomicU64, Ordering::Relaxed},
        mpsc::{self, Receiver, SyncSender},
    },
    time::{Duration, Instant},
};
use tokio::task::{JoinHandle, spawn_blocking};
use uuid::Uuid;

const PINGS: u16 = 5;
pub const MAX_PROBES: usize = 100;
const REDIRECTS: usize = 3;
const BODY: usize = 64 * 1024;
const ANSWERS: usize = 16;
/// Results waiting for the polling loop to store them.
const WAITING: usize = 1000;
/// Checks in flight at once. A check that finds no room is skipped and counted.
const IN_FLIGHT: usize = 32;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Listed {
    #[serde(default)]
    networks: Vec<String>,
    #[serde(default)]
    names: Vec<String>,
}

/// What this host allows checks to contact. Empty means nothing.
#[derive(Clone, Default, Deserialize)]
#[serde(try_from = "Listed")]
pub struct Approved {
    networks: Vec<(IpAddr, u8)>,
    names: BTreeSet<String>,
    /// Fixed answers in place of the system resolver.
    #[cfg(test)]
    hosts: BTreeMap<String, Vec<IpAddr>>,
}

fn bits(ip: IpAddr) -> u128 {
    match ip {
        IpAddr::V4(a) => u32::from(a).into(),
        IpAddr::V6(a) => a.into(),
    }
}
fn width(ip: IpAddr) -> u8 {
    if ip.is_ipv4() { 32 } else { 128 }
}
fn inside(ip: IpAddr, (net, len): (IpAddr, u8)) -> bool {
    let shift = u32::from(width(net) - len);
    ip.is_ipv4() == net.is_ipv4() && (len == 0 || bits(ip) >> shift == bits(net) >> shift)
}
fn network(text: &str) -> Result<(IpAddr, u8)> {
    let (addr, len) = text
        .split_once('/')
        .map_or((text, None), |(a, l)| (a, Some(l)));
    let addr: IpAddr = addr.parse().context("Invalid check network")?;
    let len = match len {
        Some(l) => l.parse().context("Invalid check network")?,
        None => width(addr),
    };
    ensure!(len <= width(addr), "Invalid check network");
    let host = u32::from(width(addr) - len);
    let spare = if host == 0 {
        0
    } else {
        bits(addr) & (u128::MAX >> (128 - host))
    };
    ensure!(
        addr.to_canonical() == addr && spare == 0,
        "Write a check network as its first address and a prefix, such as 192.0.2.0/24"
    );
    Ok((addr, len))
}
/// This host, its own link, multicast, broadcast, reserved IPv4 space and the
/// cloud metadata services. A name can never lead here and neither can a wide
/// network: whoever answers DNS for an approved name must not be able to turn
/// the agent on its own host. Only a listed network that lies wholly inside
/// one of these opens it.
const INWARD: [&str; 14] = [
    "127.0.0.0/8",
    "::1/128",
    "0.0.0.0/8",
    "::/128",
    "169.254.0.0/16",
    "fe80::/10",
    "224.0.0.0/4",
    "ff00::/8",
    "fd00:ec2::254/128",
    "100.100.100.200/32",
    "192.0.0.192/32",
    "168.63.129.16/32",
    "255.255.255.255/32",
    "240.0.0.0/4",
];
/// The inward block an address belongs to. An IPv6 address that carries an
/// inward IPv4 address in any transition form is a block of its own.
fn inward(ip: IpAddr) -> Option<(IpAddr, u8)> {
    let block = |ip| {
        INWARD
            .iter()
            .filter_map(|text| network(text).ok())
            .find(|net| inside(ip, *net))
    };
    if let IpAddr::V6(v6) = ip {
        let o = v6.octets();
        let last = [o[12], o[13], o[14], o[15]];
        let mut carried = Vec::new();
        match v6.segments() {
            // Compatible, translated and well-known NAT64: the last four bytes.
            [0, 0, 0, 0, 0, 0, _, _]
            | [0, 0, 0, 0, 0xffff, 0, _, _]
            | [0x64, 0xff9b, 0, 0, 0, 0, _, _] => carried.push(last),
            // The local NAT64 prefix can carry an address in several places.
            [0x64, 0xff9b, 1, ..] => return Some((ip, 128)),
            [0x2002, ..] => carried.push([o[2], o[3], o[4], o[5]]),
            // Teredo: the server, then the client with every bit inverted.
            [0x2001, 0, ..] => carried.extend([[o[4], o[5], o[6], o[7]], last.map(|b| !b)]),
            _ => {}
        }
        // ISATAP: 0000:5efe or 0200:5efe, then the address.
        if matches!(o[8..12], [0 | 2, 0, 0x5e, 0xfe]) {
            carried.push(last);
        }
        if block(ip).is_none() && carried.iter().any(|v4| block(IpAddr::from(*v4)).is_some()) {
            return Some((ip, 128));
        }
    }
    block(ip)
}
fn spelled(name: &str) -> String {
    name.trim_end_matches('.').to_ascii_lowercase()
}

impl TryFrom<Listed> for Approved {
    type Error = anyhow::Error;
    fn try_from(listed: Listed) -> Result<Self> {
        ensure!(
            listed.networks.len() <= 100 && listed.names.len() <= 100,
            "Too many check targets"
        );
        let mut approved = Approved::default();
        for text in &listed.networks {
            approved.networks.push(network(text)?);
        }
        for name in listed.names.iter().map(|n| spelled(n)) {
            ensure!(
                (1..=253).contains(&name.len())
                    && name.parse::<IpAddr>().is_err()
                    && name
                        .bytes()
                        .all(|b| b.is_ascii_alphanumeric() || matches!(b, b'-' | b'.' | b'_')),
                "Write a check name in full, such as router.example.net. Put addresses under networks."
            );
            approved.names.insert(name);
        }
        Ok(approved)
    }
}

/// Why a check stopped: this place would not or could not run it, or the target failed it.
#[derive(Debug)]
enum Stop {
    Refused(String),
    Failed(String),
    /// This build or this host has no means to run the kind at all.
    Unsupported(String),
}
use Stop::{Failed, Refused, Unsupported};

/// Only an answer that the name is unknown is the target's failure. Anything
/// else is this host's resolver, which says nothing about the target. The
/// system reports the difference as text alone.
fn unresolved(text: &str) -> Stop {
    let text = text.to_ascii_lowercase();
    if ["not known", "does not resolve", "no address associated"]
        .iter()
        .any(|gone| text.contains(gone))
    {
        Failed("The name does not exist.".into())
    } else {
        Refused("The resolver on this agent did not answer.".into())
    }
}

fn broken() -> Stop {
    Refused("This agent could not run the check.".into())
}

impl Approved {
    pub fn is_empty(&self) -> bool {
        self.networks.is_empty() && self.names.is_empty()
    }
    /// Kinds that really run here. None until the host approves a target, and
    /// ping only where the host gives the agent a socket for it. Traceroute and
    /// certificate checks run from the server only.
    pub fn capabilities(&self) -> Vec<&'static str> {
        if self.is_empty() {
            return vec![];
        }
        let mut kinds = vec!["dns", "http", "tcp"];
        if ping_socket(true).is_ok() {
            kinds.insert(2, "ping");
        }
        kinds
    }
    fn address(&self, ip: IpAddr) -> Result<IpAddr, Stop> {
        let ip = ip.to_canonical();
        let floor = inward(ip);
        let opens = |net: &(IpAddr, u8)| {
            inside(ip, *net) && floor.is_none_or(|block| net.1 >= block.1 && inside(net.0, block))
        };
        if self.networks.iter().any(opens) {
            Ok(ip)
        } else {
            Err(Refused(format!("{ip} is not approved on this agent.")))
        }
    }
    fn name(&self, host: &str) -> Result<String, Stop> {
        let name = spelled(host);
        if self.names.contains(&name) {
            Ok(name)
        } else {
            Err(Refused(format!("{name} is not approved on this agent.")))
        }
    }
    fn lookup(&self, name: &str) -> std::io::Result<Vec<IpAddr>> {
        #[cfg(test)]
        if let Some(found) = self.hosts.get(name) {
            return Ok(found.clone());
        }
        Ok((name, 0).to_socket_addrs()?.map(|a| a.ip()).collect())
    }
    /// The one address to dial for a host, after every address it has passed.
    async fn resolve(&self, host: &str) -> Result<IpAddr, Stop> {
        if let Ok(ip) = host.parse() {
            return self.address(ip);
        }
        let name = self.name(host)?;
        let me = self.clone();
        let found = spawn_blocking(move || me.lookup(&name))
            .await
            .map_err(|_| broken())?
            .map_err(|e| unresolved(&e.to_string()))?;
        let first = *found
            .first()
            .ok_or_else(|| Failed("The name has no address.".into()))?;
        for ip in &found {
            if !self.networks.is_empty() || inward(ip.to_canonical()).is_some() {
                self.address(*ip)?;
            }
        }
        Ok(first.to_canonical())
    }
}

/// One assigned check, as the server describes it.
#[derive(Clone, Debug, Deserialize, Serialize)]
pub struct Probe {
    pub id: Uuid,
    pub kind: String,
    pub target: String,
    #[serde(default)]
    pub port: Option<u16>,
    #[serde(default)]
    pub options: Value,
    pub interval_s: u64,
    pub timeout_s: u64,
}
impl Probe {
    pub fn valid(&self) -> bool {
        (30..=3600).contains(&self.interval_s)
            && (1..=10).contains(&self.timeout_s)
            && (1..=2048).contains(&self.target.len())
            && self.kind.len() <= 32
            && self.options.to_string().len() <= 2048
    }
}

fn ms(since: Instant) -> f64 {
    (since.elapsed().as_secs_f64() * 1e6).round() / 1e3
}
/// Text from outside is shown as text: no control characters, bounded length.
fn plain(text: &str) -> String {
    text.chars().filter(|c| !c.is_control()).take(200).collect()
}

async fn tcp(
    a: &Approved,
    p: &Probe,
    limit: Duration,
    detail: &mut Map<String, Value>,
) -> Result<f64, Stop> {
    let port = p
        .port
        .ok_or_else(|| Refused("A TCP check needs a port.".into()))?;
    let ip = a.resolve(&p.target).await?;
    detail.insert("address".into(), json!(ip));
    let started = Instant::now();
    let dialled = spawn_blocking(move || {
        let address = SocketAddr::new(ip, port);
        #[cfg(windows)]
        if ip.is_loopback() {
            return crate::windows::local_tcp(address, limit);
        }
        TcpStream::connect_timeout(&address, limit)
    })
    .await
    .map_err(|_| broken())?;
    match dialled {
        Ok(_) => Ok(ms(started)),
        Err(e) => Err(match e.kind() {
            // No way out of this host says nothing about the target.
            ErrorKind::NetworkUnreachable => Refused("There is no route from this agent.".into()),
            ErrorKind::PermissionDenied => {
                Refused("This agent is not permitted to connect.".into())
            }
            ErrorKind::ConnectionRefused => Failed("The connection was refused.".into()),
            ErrorKind::HostUnreachable => Failed("The host is unreachable.".into()),
            ErrorKind::TimedOut | ErrorKind::WouldBlock => Failed("The check timed out.".into()),
            _ => Failed("The connection failed.".into()),
        }),
    }
}

/// An echo socket that needs no privilege, where the host offers one. The
/// agent never asks for more and changes no host setting to get it.
fn ping_socket(v4: bool) -> std::io::Result<Socket> {
    if v4 {
        Socket::new(Domain::IPV4, Type::DGRAM, Some(Protocol::ICMPV4))
    } else {
        Socket::new(Domain::IPV6, Type::DGRAM, Some(Protocol::ICMPV6))
    }
}
/// An echo request. The system sets the identifier, and the IPv6 checksum.
fn echo(v4: bool, seq: u16, token: [u8; 8]) -> [u8; 16] {
    let mut packet = [0u8; 16];
    packet[0] = if v4 { 8 } else { 128 };
    packet[6..8].copy_from_slice(&seq.to_be_bytes());
    packet[8..].copy_from_slice(&token);
    let sum: u32 = packet
        .chunks(2)
        .map(|pair| u32::from(u16::from_be_bytes([pair[0], pair[1]])))
        .sum();
    let sum = (sum & 0xffff) + (sum >> 16);
    packet[2..4].copy_from_slice(&(!((sum & 0xffff) + (sum >> 16)) as u16).to_be_bytes());
    packet
}
/// Whether a datagram is the reply to that request and nobody else's.
fn echoed(v4: bool, mut packet: &[u8], seq: u16, token: [u8; 8]) -> bool {
    // Some systems hand back the IPv4 header as well.
    if v4 && packet.first().is_some_and(|b| b >> 4 == 4) {
        packet = packet
            .get(usize::from(packet[0] & 15) * 4..)
            .unwrap_or_default();
    }
    packet.len() >= 16
        && packet[0] == if v4 { 0 } else { 129 }
        && packet[6..8] == seq.to_be_bytes()
        && packet[8..16] == token
}
/// Five requests, each given a fifth of the time. Replies and their total wait.
fn pings(ip: IpAddr, limit: Duration) -> Result<(u16, Duration), Stop> {
    let socket = ping_socket(ip.is_ipv4())
        .map_err(|_| Unsupported("This host gives the agent no socket for ping.".into()))?;
    socket
        .connect(&SocketAddr::new(ip, 0).into())
        .map_err(|_| Refused("There is no route from this agent.".into()))?;
    let socket = UdpSocket::from(socket);
    let mut token = [0u8; 8];
    getrandom::fill(&mut token).map_err(|_| broken())?;
    let each = limit.mul_f64(0.9) / u32::from(PINGS);
    let (mut received, mut waited, mut buf) = (0, Duration::ZERO, [0u8; 256]);
    for seq in 0..PINGS {
        let sent = Instant::now();
        match socket.send(&echo(ip.is_ipv4(), seq, token)) {
            Err(e) if e.kind() == ErrorKind::NetworkUnreachable => {
                return Err(Refused("There is no route from this agent.".into()));
            }
            Err(_) => continue,
            Ok(_) => (),
        }
        loop {
            let left = each.saturating_sub(sent.elapsed());
            if left.is_zero() || socket.set_read_timeout(Some(left)).is_err() {
                break;
            }
            match socket.recv(&mut buf) {
                Ok(n) if echoed(ip.is_ipv4(), &buf[..n], seq, token) => {
                    received += 1;
                    waited += sent.elapsed();
                    break;
                }
                Ok(_) => continue,
                Err(_) => break,
            }
        }
    }
    Ok((received, waited))
}
/// Loss in percent and the verdict: any reply passes, none fails.
fn pinged(received: u16, waited: Duration, detail: &mut Map<String, Value>) -> Result<f64, Stop> {
    let loss = f64::from(PINGS - received) * 100.0 / f64::from(PINGS);
    detail.insert("loss_pct".into(), json!(loss));
    if received == 0 {
        // Counts change from run to run, so only a failing result carries them.
        detail.insert("sent".into(), json!(PINGS));
        detail.insert("received".into(), json!(received));
        return Err(Failed(format!("No reply to {PINGS} pings.")));
    }
    let mean = waited.as_secs_f64() * 1e3 / f64::from(received);
    Ok((mean * 1e3).round() / 1e3)
}
async fn ping(
    a: &Approved,
    p: &Probe,
    limit: Duration,
    detail: &mut Map<String, Value>,
) -> Result<f64, Stop> {
    let ip = a.resolve(&p.target).await?;
    detail.insert("address".into(), json!(ip));
    let (received, waited) = spawn_blocking(move || pings(ip, limit))
        .await
        .map_err(|_| broken())??;
    pinged(received, waited, detail)
}

fn http_failure(e: &reqwest::Error) -> Stop {
    let mut cause: Option<&dyn std::error::Error> = Some(e);
    while let Some(inner) = cause {
        if inner
            .to_string()
            .to_ascii_lowercase()
            .contains("certificate")
        {
            return Failed("The TLS certificate was not accepted.".into());
        }
        cause = inner.source();
    }
    Failed(
        if e.is_timeout() {
            "The check timed out."
        } else if e.is_connect() {
            "The connection failed."
        } else {
            "The HTTP exchange failed."
        }
        .into(),
    )
}

/// The one HTTP client and the address each name was last checked at. The
/// client can reach a name only through this table, so it never looks one up
/// itself: a name with no entry does not connect. Every entry is an address
/// this host approved for that name.
struct Web {
    client: Client,
    pins: Arc<Pins>,
}
#[derive(Default)]
struct Pins(Mutex<BTreeMap<String, IpAddr>>);
impl reqwest::dns::Resolve for Pins {
    fn resolve(&self, name: reqwest::dns::Name) -> reqwest::dns::Resolving {
        let pinned = self
            .0
            .lock()
            .ok()
            .and_then(|pins| pins.get(name.as_str()).copied());
        Box::pin(async move {
            let ip = pinned.ok_or("This agent resolves a name once.")?;
            let found: reqwest::dns::Addrs = Box::new(std::iter::once(SocketAddr::new(ip, 0)));
            Ok(found)
        })
    }
}
/// Built once: reading the system's trusted certificates is slow.
fn web() -> Option<&'static Web> {
    static WEB: OnceLock<Option<Web>> = OnceLock::new();
    WEB.get_or_init(|| {
        let pins = Arc::new(Pins::default());
        let client = Client::builder()
            .no_proxy()
            .redirect(Policy::none())
            .pool_max_idle_per_host(0)
            .dns_resolver(pins.clone())
            .build()
            .ok()?;
        Some(Web { client, pins })
    })
    .as_ref()
}

/// No proxy, cookies or stored credentials. Redirects are followed here, one
/// approved address at a time. The body is read to look for the match and dropped.
async fn http(
    a: &Approved,
    p: &Probe,
    limit: Duration,
    detail: &mut Map<String, Value>,
) -> Result<f64, Stop> {
    let method = match p.options["method"].as_str() {
        None | Some("GET") => Method::GET,
        Some("HEAD") => Method::HEAD,
        Some(_) => return Err(Refused("Only GET or HEAD is sent.".into())),
    };
    let mut url = Url::parse(&p.target).map_err(|_| Refused("The target is not a URL.".into()))?;
    let web = web().ok_or_else(broken)?;
    let started = Instant::now();
    for hop in 0..=REDIRECTS {
        if !matches!(url.scheme(), "http" | "https")
            || !url.username().is_empty()
            || url.password().is_some()
        {
            return Err(Refused(
                "Only http and https URLs without a user name are checked.".into(),
            ));
        }
        let host = url
            .host_str()
            .map(|h| h.trim_matches(['[', ']']).to_string())
            .ok_or_else(|| Refused("The URL names no host.".into()))?;
        let ip = a.resolve(&host).await?;
        detail.insert("address".into(), json!(ip));
        if host.parse::<IpAddr>().is_err() {
            let mut pins = web.pins.0.lock().map_err(|_| broken())?;
            pins.insert(host, ip);
        }
        let mut response = web
            .client
            .request(method.clone(), url.clone())
            .timeout(limit)
            .send()
            .await
            .map_err(|e| http_failure(&e))?;
        // Two checks of one name can overlap. Report the address this one reached.
        if let Some(reached) = response.remote_addr() {
            detail.insert("address".into(), json!(reached.ip().to_canonical()));
        }
        let status = response.status().as_u16();
        if matches!(status, 301 | 302 | 303 | 307 | 308)
            && let Some(next) = response.headers().get(LOCATION)
        {
            detail.insert("redirects".into(), json!(hop + 1));
            if hop == REDIRECTS {
                return Err(Failed(format!("More than {REDIRECTS} redirects.")));
            }
            url = next
                .to_str()
                .ok()
                .and_then(|to| url.join(to).ok())
                .ok_or_else(|| Failed("A redirect named no usable location.".into()))?;
            continue;
        }
        detail.insert("status".into(), json!(status));
        let mut body = Vec::new();
        while body.len() < BODY
            && let Some(chunk) = response.chunk().await.map_err(|e| http_failure(&e))?
        {
            body.extend_from_slice(&chunk[..chunk.len().min(BODY - body.len())]);
        }
        let found = p.options["match"]
            .as_str()
            .map(|needle| String::from_utf8_lossy(&body).contains(needle));
        if let Some(found) = found {
            detail.insert("match".into(), json!(found));
        }
        let wanted = match p.options["status"].as_u64() {
            Some(code) => u64::from(status) == code,
            None => (200..400).contains(&status),
        };
        // A passing result keeps nothing that changes from run to run.
        return if !wanted {
            detail.insert("bytes".into(), json!(body.len()));
            Err(Failed(format!("The status was {status}.")))
        } else if found == Some(false) {
            detail.insert("bytes".into(), json!(body.len()));
            Err(Failed("The expected text was not in the response.".into()))
        } else {
            Ok(ms(started))
        };
    }
    Err(broken())
}

const RECORDS: [(&str, u16); 8] = [
    ("A", 1),
    ("NS", 2),
    ("CNAME", 5),
    ("SOA", 6),
    ("PTR", 12),
    ("MX", 15),
    ("TXT", 16),
    ("AAAA", 28),
];
const RCODES: [&str; 6] = [
    "NOERROR", "FORMERR", "SERVFAIL", "NXDOMAIN", "NOTIMP", "REFUSED",
];

fn question(name: &str, qtype: u16, id: u16) -> Option<Vec<u8>> {
    let name = name.trim_end_matches('.');
    if name.is_empty() || name.len() > 253 {
        return None;
    }
    // Recursion desired, one question.
    let mut out = vec![(id >> 8) as u8, id as u8, 1, 0, 0, 1, 0, 0, 0, 0, 0, 0];
    for label in name.split('.') {
        if !(1..=63).contains(&label.len()) || !label.bytes().all(|b| b.is_ascii_graphic()) {
            return None;
        }
        out.push(label.len() as u8);
        out.extend_from_slice(label.as_bytes());
    }
    out.extend_from_slice(&[0, (qtype >> 8) as u8, qtype as u8, 0, 1]);
    Some(out)
}

/// A possibly compressed name and the offset just past it. Bounded in length and jumps.
fn dns_name(msg: &[u8], mut at: usize) -> Option<(String, usize)> {
    let (mut out, mut end, mut jumps) = (String::new(), None, 0);
    loop {
        let len = usize::from(*msg.get(at)?);
        match len {
            0 => break,
            1..=63 => {
                for b in msg.get(at + 1..at + 1 + len)? {
                    out.push(if b.is_ascii_alphanumeric() || matches!(b, b'-' | b'_') {
                        char::from(*b)
                    } else {
                        '?'
                    });
                }
                out.push('.');
                at += 1 + len;
                if out.len() > 254 {
                    return None;
                }
            }
            192.. => {
                end.get_or_insert(at + 2);
                jumps += 1;
                if jumps > 16 {
                    return None;
                }
                at = (len & 63) << 8 | usize::from(*msg.get(at + 1)?);
            }
            _ => return None,
        }
    }
    out.pop();
    Some((out, end.unwrap_or(at + 1)))
}

fn u16_at(msg: &[u8], at: usize) -> Option<u16> {
    Some(u16::from_be_bytes(msg.get(at..at + 2)?.try_into().ok()?))
}

/// One record as text, such as `MX 10 mail.example.net`.
fn rdata(msg: &[u8], rtype: u16, at: usize, len: usize) -> Option<String> {
    let data = msg.get(at..at + len)?;
    let kind = RECORDS.iter().find(|(_, code)| *code == rtype)?.0;
    let value = match rtype {
        1 => IpAddr::from(<[u8; 4]>::try_from(data).ok()?).to_string(),
        28 => IpAddr::from(<[u8; 16]>::try_from(data).ok()?).to_string(),
        // A name may point back into the message but must end inside its own record.
        2 | 5 | 12 => {
            let (name, end) = dns_name(msg, at)?;
            (end <= at + len).then_some(name)?
        }
        15 => {
            let (name, end) = dns_name(msg, at + 2)?;
            (end <= at + len).then_some(format!("{} {name}", u16_at(msg, at)?))?
        }
        6 => {
            let (primary, next) = dns_name(msg, at)?;
            let (mailbox, next) = dns_name(msg, next)?;
            let serial = u32::from_be_bytes(msg.get(next..next + 4)?.try_into().ok()?);
            (next + 20 <= at + len).then_some(format!("{primary} {mailbox} {serial}"))?
        }
        _ => {
            let (mut parts, mut rest) = (vec![], data);
            while let Some((n, tail)) = rest.split_first() {
                let part = tail.get(..usize::from(*n))?;
                // Printable ASCII only, and nothing that needs escaping when stored.
                let text: String = part
                    .iter()
                    .map(|b| match b {
                        b'"' | b'\\' => '?',
                        0x20..=0x7e => char::from(*b),
                        _ => '?',
                    })
                    .collect();
                parts.push(format!("\"{text}\""));
                rest = &tail[usize::from(*n)..];
            }
            parts.join(" ")
        }
    };
    Some(plain(&format!("{kind} {value}")))
}

struct Reply {
    rcode: u8,
    truncated: bool,
    /// Records of the type asked for.
    answers: Vec<String>,
}

/// None when the datagram is not a well-formed reply to the question sent in
/// `ask`: same identifier, marked as a reply, and echoing that one question,
/// name (in any case) and type.
fn parse(msg: &[u8], ask: &[u8]) -> Option<Reply> {
    let asked = ask.get(12..)?;
    let qtype = u16_at(asked, asked.len().checked_sub(4)?)?;
    if msg.get(..2)? != ask.get(..2)?
        || msg.get(2)? & 0x80 == 0
        || u16_at(msg, 4)? != 1
        || !msg.get(12..ask.len())?.eq_ignore_ascii_case(asked)
    {
        return None;
    }
    let mut reply = Reply {
        rcode: msg.get(3)? & 15,
        truncated: msg[2] & 2 != 0,
        answers: vec![],
    };
    let mut at = ask.len();
    // Counted as the server will store it, with each quote escaped.
    let mut room = 2000usize;
    for _ in 0..u16_at(msg, 6)?.min(64) {
        at = dns_name(msg, at)?.1;
        let (rtype, len) = (u16_at(msg, at)?, usize::from(u16_at(msg, at + 8)?));
        msg.get(at + 10..at + 10 + len)?;
        if rtype == qtype && reply.answers.len() < ANSWERS {
            let text = rdata(msg, rtype, at + 10, len)?;
            let stored = text.len() + text.matches('"').count();
            if stored <= room {
                room -= stored;
                reply.answers.push(text);
            }
        }
        at += 10 + len;
    }
    Some(reply)
}

/// One question to one server over UDP. Datagrams that do not answer it are ignored.
fn exchange(server: SocketAddr, name: &str, qtype: u16, limit: Duration) -> Result<Reply, Stop> {
    let silent = || Failed("The DNS server did not answer.".into());
    let mut id = [0u8; 2];
    getrandom::fill(&mut id).map_err(|_| broken())?;
    let id = u16::from_be_bytes(id);
    let ask =
        question(name, qtype, id).ok_or_else(|| Refused("The target is not a DNS name.".into()))?;
    let local: SocketAddr = if server.is_ipv4() {
        ([0, 0, 0, 0], 0).into()
    } else {
        ([0u16; 8], 0).into()
    };
    let socket = UdpSocket::bind(local).map_err(|_| broken())?;
    socket.connect(server).map_err(|_| broken())?;
    socket.send(&ask).map_err(|_| silent())?;
    let deadline = Instant::now() + limit;
    let mut buf = [0u8; 1500];
    loop {
        let left = deadline.saturating_duration_since(Instant::now());
        if left.is_zero() {
            return Err(silent());
        }
        socket.set_read_timeout(Some(left)).map_err(|_| broken())?;
        let n = socket.recv(&mut buf).map_err(|_| silent())?;
        if let Some(reply) = parse(&buf[..n], &ask) {
            return Ok(reply);
        }
    }
}

fn reverse(ip: IpAddr) -> String {
    match ip {
        IpAddr::V4(a) => {
            let [a, b, c, d] = a.octets();
            format!("{d}.{c}.{b}.{a}.in-addr.arpa")
        }
        IpAddr::V6(a) => {
            let nibbles: Vec<_> = a
                .octets()
                .iter()
                .rev()
                .map(|b| format!("{:x}.{:x}", b & 15, b >> 4))
                .collect();
            format!("{}.ip6.arpa", nibbles.join("."))
        }
    }
}

async fn dns(
    a: &Approved,
    p: &Probe,
    limit: Duration,
    detail: &mut Map<String, Value>,
    port: u16,
) -> Result<f64, Stop> {
    let server = p.options["server"]
        .as_str()
        .and_then(|s| s.parse().ok())
        .ok_or_else(|| Refused("A DNS check needs a server address.".into()))?;
    let server = a.address(server)?;
    let record = p.options["record"].as_str().unwrap_or("A");
    let qtype = RECORDS
        .iter()
        .find(|(name, _)| *name == record)
        .ok_or_else(|| Refused("This agent does not know that record type.".into()))?
        .1;
    // The name is asked about, not contacted. The host approves it all the same.
    let name = match p.target.parse::<IpAddr>() {
        Ok(ip) if record == "PTR" => reverse(a.address(ip)?),
        Ok(_) => return Err(Refused("The target is not a DNS name.".into())),
        Err(_) => a.name(&p.target)?,
    };
    detail.insert("server".into(), json!(server));
    detail.insert("record".into(), json!(record));
    let started = Instant::now();
    let reply =
        spawn_blocking(move || exchange(SocketAddr::new(server, port), &name, qtype, limit))
            .await
            .map_err(|_| broken())??;
    let took = ms(started);
    let rcode = RCODES
        .get(usize::from(reply.rcode))
        .map_or_else(|| format!("RCODE{}", reply.rcode), |s| s.to_string());
    detail.insert("rcode".into(), json!(rcode));
    detail.insert("answers".into(), json!(reply.answers));
    if reply.truncated {
        detail.insert("truncated".into(), json!(true));
    }
    if reply.rcode != 0 {
        Err(Failed(format!("The DNS server answered {rcode}.")))
    } else if reply.answers.is_empty() {
        Err(Failed(format!(
            "The DNS server returned no {record} record."
        )))
    } else {
        Ok(took)
    }
}

/// Run one check now. The reply is the stored result: never a response body,
/// header or credential, and a detail well under 4 KB.
pub async fn run(a: &Approved, p: &Probe) -> Value {
    run_at(a, p, 53).await
}
async fn run_at(a: &Approved, p: &Probe, dns_port: u16) -> Value {
    let at = chrono::Utc::now().to_rfc3339_opts(chrono::SecondsFormat::Micros, true);
    let limit = Duration::from_secs(p.timeout_s.clamp(1, 10));
    let mut detail = Map::new();
    let work = async {
        match p.kind.as_str() {
            "tcp" => tcp(a, p, limit, &mut detail).await,
            "http" => http(a, p, limit, &mut detail).await,
            "dns" => dns(a, p, limit, &mut detail, dns_port).await,
            "ping" => ping(a, p, limit, &mut detail).await,
            kind => Err(Unsupported(format!("This agent cannot run {kind} checks."))),
        }
    };
    let outcome = tokio::time::timeout(limit, work)
        .await
        .unwrap_or_else(|_| Err(Failed("The check timed out.".into())));
    let (state, latency, reason) = match outcome {
        Ok(latency) => ("ok", Some(latency), None),
        Err(Failed(reason)) => ("fail", None, Some(reason)),
        Err(Refused(reason)) => ("error", None, Some(reason)),
        Err(Unsupported(reason)) => ("unsupported", None, Some(reason)),
    };
    if let Some(reason) = reason {
        detail.insert("reason".into(), json!(plain(&reason)));
    }
    // One order from run to run, however a server rotates its answers.
    if let Some(Value::Array(answers)) = detail.get_mut("answers") {
        answers.sort_by(|x, y| x.as_str().cmp(&y.as_str()));
    }
    // Loss is a measurement, kept beside latency and out of the detail.
    let loss = detail.remove("loss_pct");
    json!({"check_id":p.id,"at":at,"state":state,"latency_ms":latency,"loss_pct":loss,"detail":detail})
}

/// When each check next runs. Time is an argument, so the same calls give the same answer.
#[derive(Default)]
struct Schedule {
    next: BTreeMap<Uuid, Instant>,
    skipped: BTreeMap<Uuid, u64>,
}
impl Schedule {
    /// Checks to start now, each with the runs it skipped since it last started.
    /// A check whose previous run is still going is skipped and counted.
    fn due(
        &mut self,
        probes: &[Probe],
        now: Instant,
        busy: impl Fn(&Uuid) -> bool,
    ) -> Vec<(Probe, u64)> {
        let known: BTreeSet<_> = probes.iter().map(|p| p.id).collect();
        self.next.retain(|id, _| known.contains(id));
        self.skipped.retain(|id, _| known.contains(id));
        let mut start = vec![];
        for p in probes {
            // A stable offset from the identity spreads checks that share an interval.
            let offset = (p.id.as_u128() % u128::from(p.interval_s.clamp(1, 60))) as u64;
            let next = self
                .next
                .entry(p.id)
                .or_insert(now + Duration::from_secs(offset));
            if now < *next {
                continue;
            }
            *next = now + Duration::from_secs(p.interval_s);
            if busy(&p.id) || start.len() >= IN_FLIGHT {
                *self.skipped.entry(p.id).or_default() += 1;
            } else {
                start.push((p.clone(), self.skipped.remove(&p.id).unwrap_or(0)));
            }
        }
        start
    }
}

async fn watch(
    approved: Approved,
    assigned: Arc<Mutex<Vec<Probe>>>,
    results: SyncSender<Value>,
    lost: Arc<AtomicU64>,
) {
    let approved = Arc::new(approved);
    // Prepare the HTTP client before the first check is timed.
    let _ = spawn_blocking(|| web().is_some()).await;
    let mut schedule = Schedule::default();
    let mut running: BTreeMap<Uuid, JoinHandle<()>> = BTreeMap::new();
    loop {
        running.retain(|_, task| !task.is_finished());
        let probes = assigned.lock().map(|p| p.clone()).unwrap_or_default();
        let due = schedule.due(&probes, Instant::now(), |id| {
            running.contains_key(id) || running.len() >= IN_FLIGHT
        });
        for (p, skipped) in due {
            let (approved, results, lost) = (approved.clone(), results.clone(), lost.clone());
            let id = p.id;
            let task = tokio::spawn(async move {
                let mut result = run(&approved, &p).await;
                if skipped > 0 {
                    result["detail"]["skipped"] = json!(skipped);
                }
                if results.try_send(result).is_err() {
                    lost.fetch_add(1, Relaxed);
                }
            });
            running.insert(id, task);
        }
        tokio::time::sleep(Duration::from_secs(1)).await;
    }
}

/// Owns the task that runs assigned checks. With none assigned there is no task and no timer.
pub struct Runner {
    approved: Approved,
    enabled: bool,
    assigned: Arc<Mutex<Vec<Probe>>>,
    results: (SyncSender<Value>, Receiver<Value>),
    lost: Arc<AtomicU64>,
    task: Option<JoinHandle<()>>,
}
impl Runner {
    pub fn new(approved: Approved, enabled: bool) -> Self {
        Self {
            approved,
            enabled,
            assigned: Arc::default(),
            results: mpsc::sync_channel(WAITING),
            lost: Arc::default(),
            task: None,
        }
    }
    /// Replace the assigned checks. Call from inside the runtime.
    pub fn assign(&mut self, probes: &[Probe]) {
        if !self.enabled {
            return;
        }
        if let Ok(mut assigned) = self.assigned.lock() {
            *assigned = probes.to_vec();
        }
        if probes.is_empty() {
            if let Some(task) = self.task.take() {
                task.abort();
            }
        } else if self.task.is_none() {
            self.task = Some(tokio::spawn(watch(
                self.approved.clone(),
                self.assigned.clone(),
                self.results.0.clone(),
                self.lost.clone(),
            )));
        }
    }
    pub fn active(&self) -> bool {
        self.task.is_some()
    }
    /// Finished results, and how many were dropped because too many were waiting.
    pub fn take(&mut self) -> (Vec<Value>, u64) {
        (
            self.results.1.try_iter().collect(),
            self.lost.swap(0, Relaxed),
        )
    }
}
impl Drop for Runner {
    fn drop(&mut self) {
        if let Some(task) = self.task.take() {
            task.abort();
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::{
        io::{Read, Write},
        net::TcpListener,
        sync::atomic::AtomicUsize,
        thread,
    };

    fn approved(networks: &[&str], names: &[&str]) -> Approved {
        serde_json::from_value(json!({"networks":networks,"names":names})).unwrap()
    }
    fn with_hosts(mut a: Approved, hosts: &[(&str, &[&str])]) -> Approved {
        for (name, addresses) in hosts {
            let found = addresses.iter().map(|ip| ip.parse().unwrap()).collect();
            a.hosts.insert(name.to_string(), found);
        }
        a
    }
    fn probe(kind: &str, target: &str, port: Option<u16>, options: Value) -> Probe {
        Probe {
            id: Uuid::from_u128(7),
            kind: kind.into(),
            target: target.into(),
            port,
            options,
            interval_s: 60,
            timeout_s: 2,
        }
    }

    /// A loopback server that counts connections and answers each with the next
    /// canned reply, repeating the last. With no reply it accepts and stays silent.
    fn serve(replies: Vec<Vec<u8>>) -> (SocketAddr, Arc<AtomicUsize>) {
        let listener = TcpListener::bind("127.0.0.1:0").unwrap();
        let addr = listener.local_addr().unwrap();
        let hits = Arc::new(AtomicUsize::new(0));
        let seen = hits.clone();
        thread::spawn(move || {
            let mut held = vec![];
            for stream in listener.incoming() {
                let Ok(mut stream) = stream else { continue };
                let n = seen.fetch_add(1, Relaxed);
                let Some(reply) = replies.get(n).or(replies.last()) else {
                    held.push(stream);
                    continue;
                };
                stream
                    .set_read_timeout(Some(Duration::from_secs(2)))
                    .unwrap();
                let (mut request, mut buf) = (vec![], [0u8; 1024]);
                while !request.windows(4).any(|w| w == b"\r\n\r\n") {
                    match stream.read(&mut buf) {
                        Ok(n) if n > 0 => request.extend_from_slice(&buf[..n]),
                        _ => break,
                    }
                }
                let _ = stream.write_all(reply);
            }
        });
        (addr, hits)
    }
    fn hits(counter: &AtomicUsize, expected: usize) -> usize {
        // The accepting thread runs a moment behind the client.
        for _ in 0..40 {
            if counter.load(Relaxed) >= expected.max(1) {
                break;
            }
            thread::sleep(Duration::from_millis(5));
        }
        counter.load(Relaxed)
    }
    fn page(status: &str, headers: &str, body: &[u8]) -> Vec<u8> {
        let mut out = format!(
            "HTTP/1.1 {status}\r\n{headers}Content-Length: {}\r\nConnection: close\r\n\r\n",
            body.len()
        )
        .into_bytes();
        out.extend_from_slice(body);
        out
    }
    fn redirect(to: &str) -> Vec<u8> {
        page("302 Found", &format!("Location: {to}\r\n"), b"")
    }

    #[test]
    fn host_file_lists_networks_and_names() {
        let a = approved(
            &["192.0.2.0/24", "2001:db8::/32", "198.51.100.7"],
            &["Router.Example.NET."],
        );
        assert!(a.address("192.0.2.200".parse().unwrap()).is_ok());
        assert!(a.address("2001:db8::1".parse().unwrap()).is_ok());
        assert!(a.address("198.51.100.7".parse().unwrap()).is_ok());
        assert!(a.address("198.51.100.8".parse().unwrap()).is_err());
        assert!(a.address("192.0.3.1".parse().unwrap()).is_err());
        assert!(a.address("2001:db9::1".parse().unwrap()).is_err());
        assert!(a.name("router.example.net").is_ok());
        assert!(a.name("ROUTER.example.net.").is_ok());
        // Whole names only: no suffix, prefix or wildcard match.
        assert!(a.name("example.net").is_err());
        assert!(a.name("x.router.example.net").is_err());
        // Ping is listed only where this host gives the agent a socket for it.
        let mut kinds = vec!["dns", "http", "tcp"];
        if ping_socket(true).is_ok() {
            kinds.insert(2, "ping");
        }
        assert_eq!(a.capabilities(), kinds);
        for server_only in ["traceroute", "certificate"] {
            assert!(!a.capabilities().contains(&server_only));
        }

        let nothing = Approved::default();
        assert!(nothing.is_empty() && nothing.capabilities().is_empty());
        assert!(nothing.address("192.0.2.1".parse().unwrap()).is_err());
        assert!(
            approved(&["0.0.0.0/0"], &[])
                .address("203.0.113.9".parse().unwrap())
                .is_ok()
        );
        assert!(
            approved(&["0.0.0.0/0"], &[])
                .address("2001:db8::1".parse().unwrap())
                .is_err()
        );

        for bad in [
            json!({"networks":["192.0.2.1/24"]}),
            json!({"networks":["192.0.2.0/33"]}),
            json!({"networks":["router.example.net"]}),
            json!({"networks":["::ffff:192.0.2.0/120"]}),
            json!({"names":["*.example.net"]}),
            json!({"names":["192.0.2.1"]}),
            json!({"names":[""]}),
            json!({"hosts":["router.example.net"]}),
            json!({"networks":vec!["192.0.2.0/24";101]}),
        ] {
            assert!(
                serde_json::from_value::<Approved>(bad.clone()).is_err(),
                "{bad}"
            );
        }
    }

    #[test]
    fn mapped_ipv6_is_judged_as_the_ipv4_address_it_reaches() {
        let mapped: IpAddr = "::ffff:127.0.0.1".parse().unwrap();
        let loopback = approved(&["127.0.0.0/8"], &[]);
        assert_eq!(loopback.address(mapped).unwrap().to_string(), "127.0.0.1");
        assert!(
            approved(&["192.0.2.0/24", "::/1"], &[])
                .address(mapped)
                .is_err()
        );
    }

    /// Whoever answers DNS for an approved name must not be able to point the
    /// agent at its own host or at a cloud metadata service.
    #[tokio::test]
    async fn this_host_and_metadata_addresses_need_their_own_exact_network() {
        let inward = [
            "127.0.0.1",
            "127.8.9.10",
            "::1",
            "0.0.0.0",
            "::",
            "169.254.169.254",
            "169.254.1.1",
            "fe80::1",
            "224.0.0.1",
            "ff02::1",
            "fd00:ec2::254",
            "100.100.100.200",
            "192.0.0.192",
            "168.63.129.16",
            "::ffff:169.254.169.254",
            "::ffff:127.0.0.1",
            "::169.254.169.254",
            "64:ff9b::a9fe:a9fe",
            "64:ff9b::7f00:1",
            "2002:a9fe:a9fe::1",
            "255.255.255.255",
            // Every other IPv6 form that carries an IPv4 address.
            "::ffff:0:127.0.0.1",
            "::ffff:0:169.254.169.254",
            "64:ff9b:1::7f00:1",
            "64:ff9b:1::a9fe:a9fe",
            "2001:0:7f00:1::1",
            "2001:0:a9fe:a9fe::1",
            "2001:0:cb00:710a::80ff:fffe",
            "2001:0:cb00:710a::5601:5601",
            "2001:db8::5efe:7f00:1",
            "2001:db8::200:5efe:a9fe:a9fe",
            "2001:db8::5efe:ffff:ffff",
            "240.0.0.1",
            "::ffff:0:240.0.0.1",
            // The local NAT64 prefix can carry an address in more than one place.
            "64:ff9b:1::cb00:7105",
            "64:ff9b:1:7f00:1::",
            "64:ff9b:1:a9fe:a9:fe00::",
        ];
        for ip in inward {
            // A name alone, and networks that merely happen to cover it, are not enough.
            let hosts: &[(&str, &[&str])] = &[("svc.example.net", &[ip])];
            let by_name = with_hosts(approved(&[], &["svc.example.net"]), hosts);
            assert!(
                matches!(by_name.resolve("svc.example.net").await, Err(Refused(_))),
                "{ip}"
            );
            let wide = with_hosts(
                approved(
                    &["0.0.0.0/0", "::/0", "100.64.0.0/10", "168.0.0.0/8"],
                    &["svc.example.net"],
                ),
                hosts,
            );
            assert!(
                matches!(wide.resolve("svc.example.net").await, Err(Refused(_))),
                "{ip}"
            );
            assert!(wide.address(ip.parse().unwrap()).is_err(), "{ip}");
            let r = run(&wide, &probe("tcp", "svc.example.net", Some(9), json!({}))).await;
            assert_eq!(r["state"], "error", "{ip} {r}");
        }
        // The host may still approve one of them by writing that network itself.
        for (network, ip) in [
            ("127.0.0.0/8", "127.8.9.10"),
            ("127.0.0.1/32", "::ffff:127.0.0.1"),
            ("::1/128", "::1"),
            ("169.254.0.0/16", "169.254.1.1"),
            ("169.254.169.254", "169.254.169.254"),
            ("fe80::/10", "fe80::1"),
            ("fd00:ec2::254", "fd00:ec2::254"),
            ("100.100.100.200/32", "100.100.100.200"),
            ("64:ff9b::7f00:1/128", "64:ff9b::7f00:1"),
            ("2001:db8::5efe:7f00:1/128", "2001:db8::5efe:7f00:1"),
            // The same forms around an ordinary address are ordinary addresses.
            ("2001:db8::/32", "2001:db8::5efe:cb00:7105"),
            ("2001::/32", "2001:0:cb00:710a::34ff:8ef5"),
            ("64:ff9b:1::cb00:7105", "64:ff9b:1::cb00:7105"),
            ("240.0.0.0/4", "240.0.0.1"),
            ("::ffff:0:0:0/96", "::ffff:0:203.0.113.5"),
        ] {
            let a = approved(&[network], &[]);
            assert!(a.address(ip.parse().unwrap()).is_ok(), "{network} {ip}");
        }
        // Inside the local NAT64 prefix only the exact address opens anything.
        let prefix = approved(&["64:ff9b:1::/48"], &[]);
        assert!(
            prefix
                .address("64:ff9b:1::cb00:7105".parse().unwrap())
                .is_err()
        );
        let reserved = approved(&["240.0.0.0/4"], &[]);
        assert!(
            reserved
                .address("255.255.255.255".parse().unwrap())
                .is_err()
        );
        // A wider network around a single metadata address does not approve it.
        assert!(
            approved(&["192.0.0.0/24"], &[])
                .address("192.0.0.192".parse().unwrap())
                .is_err()
        );
        assert!(
            approved(&["192.0.0.0/24"], &[])
                .address("192.0.0.9".parse().unwrap())
                .is_ok()
        );
        // Ordinary addresses are untouched.
        let wide = approved(&["0.0.0.0/0", "::/0"], &[]);
        for ip in [
            "192.0.2.7",
            "2001:db8::7",
            "10.1.2.3",
            "100.100.100.201",
            "64:ff9b::c000:207",
        ] {
            assert!(wide.address(ip.parse().unwrap()).is_ok(), "{ip}");
        }
    }

    #[tokio::test]
    async fn unapproved_target_is_refused_here_and_never_dialled() {
        let (addr, count) = serve(vec![]);
        let p = probe("tcp", "127.0.0.1", Some(addr.port()), json!({}));
        for a in [
            Approved::default(),
            approved(&["192.0.2.0/24"], &["router.example.net"]),
        ] {
            let r = run(&a, &p).await;
            assert_eq!(r["state"], "error", "{r}");
            assert_eq!(
                r["detail"]["reason"],
                "127.0.0.1 is not approved on this agent."
            );
            assert_eq!(r["latency_ms"], Value::Null);
        }
        let mapped = probe("tcp", "::ffff:127.0.0.1", Some(addr.port()), json!({}));
        assert_eq!(
            run(&approved(&["192.0.2.0/24"], &[]), &mapped).await["state"],
            "error"
        );
        assert_eq!(hits(&count, 0), 0);

        let r = run(&approved(&["127.0.0.1/32"], &[]), &p).await;
        assert_eq!(r["state"], "ok", "{r}");
        assert_eq!(r["check_id"], json!(p.id));
        assert_eq!(r["detail"]["address"], "127.0.0.1");
        assert!(r["latency_ms"].as_f64().unwrap() >= 0.0);
        assert_eq!(hits(&count, 1), 1);
    }

    #[tokio::test]
    async fn approved_name_is_refused_when_any_address_is_outside_the_networks() {
        let (addr, count) = serve(vec![]);
        let port = Some(addr.port());
        let p = probe("tcp", "svc.example.net", port, json!({}));
        let hosts: &[(&str, &[&str])] = &[
            ("svc.example.net", &["127.0.0.1"]),
            ("mixed.example.net", &["192.0.2.7", "127.0.0.1"]),
            ("late.example.net", &["127.0.0.1", "203.0.113.5"]),
            ("unlisted.example.net", &["127.0.0.1"]),
        ];
        // The name is approved, the address it resolves to is not.
        let names = ["svc.example.net", "mixed.example.net", "late.example.net"];
        let strict = with_hosts(approved(&["192.0.2.0/24"], &names), hosts);
        let r = run(&strict, &p).await;
        assert_eq!(r["state"], "error", "{r}");
        assert_eq!(
            r["detail"]["reason"],
            "127.0.0.1 is not approved on this agent."
        );
        // One address outside is enough, wherever it sits in the answer.
        let r = run(&strict, &probe("tcp", "mixed.example.net", port, json!({}))).await;
        assert_eq!(r["state"], "error", "{r}");
        let loopback = with_hosts(approved(&["127.0.0.0/8"], &names), hosts);
        let r = run(
            &loopback,
            &probe("tcp", "late.example.net", port, json!({})),
        )
        .await;
        assert_eq!(r["state"], "error", "{r}");
        assert_eq!(
            r["detail"]["reason"],
            "203.0.113.5 is not approved on this agent."
        );
        // A name the host did not list is refused before any lookup, even
        // though it would resolve inside an approved network.
        let r = run(
            &loopback,
            &probe("tcp", "unlisted.example.net", port, json!({})),
        )
        .await;
        assert_eq!(r["state"], "error", "{r}");
        assert_eq!(
            r["detail"]["reason"],
            "unlisted.example.net is not approved on this agent."
        );
        assert_eq!(hits(&count, 0), 0);

        // Name and address both approved: the checked address is the one dialled.
        let r = run(
            &loopback,
            &probe("tcp", "SVC.example.net.", port, json!({})),
        )
        .await;
        assert_eq!(r["state"], "ok", "{r}");
        assert_eq!(r["detail"]["address"], "127.0.0.1");
        assert_eq!(hits(&count, 1), 1);
        // With no network listed, the approved name alone is the approval,
        // except for this host itself and the other addresses no name may reach.
        let elsewhere: &[(&str, &[&str])] = &[("svc.example.net", &["192.0.2.7", "2001:db8::7"])];
        let by_name = with_hosts(approved(&[], &["svc.example.net"]), elsewhere);
        let found = by_name.resolve("svc.example.net").await.unwrap();
        assert_eq!(found.to_string(), "192.0.2.7");
        let by_name = with_hosts(approved(&[], &["svc.example.net"]), hosts);
        let r = run(&by_name, &p).await;
        assert_eq!(r["state"], "error", "{r}");
        assert_eq!(
            r["detail"]["reason"],
            "127.0.0.1 is not approved on this agent."
        );
        assert_eq!(hits(&count, 1), 1);
        // So is a name the resolver says is unknown, in each system's wording.
        // A resolver that gives no answer says nothing about the target.
        for (text, failed) in [
            ("nodename nor servname provided, or not known", true),
            ("Name or service not known", true),
            ("Name does not resolve", true),
            ("No address associated with hostname", true),
            ("Temporary failure in name resolution", false),
            ("Try again", false),
            ("anything else", false),
        ] {
            let text = format!("failed to lookup address information: {text}");
            assert_eq!(matches!(unresolved(&text), Failed(_)), failed, "{text}");
        }
        // An approved name with no address is the target's failure.
        let gone = with_hosts(
            approved(&[], &["gone.example.net"]),
            &[("gone.example.net", &[])],
        );
        let r = run(&gone, &probe("tcp", "gone.example.net", port, json!({}))).await;
        assert_eq!(r["state"], "fail", "{r}");
    }

    #[tokio::test]
    async fn redirect_to_an_unapproved_host_is_refused_and_never_dialled() {
        let (other, other_hits) = serve(vec![page("200 OK", "", b"reached")]);
        let hosts: &[(&str, &[&str])] = &[("other.example.net", &["127.0.0.1"])];
        let a = with_hosts(approved(&["127.0.0.1/32"], &[]), hosts);
        for to in [
            format!("http://other.example.net:{}/", other.port()),
            format!("http://[::1]:{}/", other.port()),
            format!("http://127.0.0.2:{}/", other.port()),
            "ftp://127.0.0.1/".to_string(),
        ] {
            let (first, first_hits) = serve(vec![redirect(&to)]);
            let r = run(
                &a,
                &probe("http", &format!("http://{first}/start"), None, json!({})),
            )
            .await;
            assert_eq!(r["state"], "error", "{to} {r}");
            assert_eq!(r["detail"]["redirects"], 1);
            assert_eq!(hits(&first_hits, 1), 1);
        }
        assert_eq!(hits(&other_hits, 0), 0);

        // A name the client was not given an address for is never looked up by it.
        let url = format!("http://unpinned.example.net:{}/", other.port());
        let lost = web().unwrap().client.get(url).send().await.unwrap_err();
        assert!(lost.is_connect(), "{lost:?}");
        assert_eq!(hits(&other_hits, 0), 0);

        // The same redirect is followed once the host approves the name.
        let (first, _) = serve(vec![redirect(&format!(
            "http://other.example.net:{}/",
            other.port()
        ))]);
        let a = with_hosts(approved(&["127.0.0.1/32"], &["other.example.net"]), hosts);
        let r = run(
            &a,
            &probe(
                "http",
                &format!("http://{first}/"),
                None,
                json!({"match":"reached"}),
            ),
        )
        .await;
        assert_eq!(r["state"], "ok", "{r}");
        assert_eq!(r["detail"]["match"], true);
        assert_eq!(hits(&other_hits, 1), 1);
        // However the name is spelled, the address dialled is the one that was checked.
        let spelled = format!("http://OTHER.example.net.:{}/", other.port());
        let r = run(&a, &probe("http", &spelled, None, json!({}))).await;
        assert_eq!(r["state"], "ok", "{r}");
        assert_eq!(r["detail"]["address"], "127.0.0.1");
        assert_eq!(hits(&other_hits, 2), 2);
    }

    #[tokio::test]
    async fn http_follows_three_redirects_and_no_more() {
        let a = approved(&["127.0.0.1/32"], &[]);
        for (redirects, state) in [(3, "ok"), (4, "fail")] {
            let mut replies = vec![redirect("/next"); redirects];
            replies.push(page("200 OK", "", b"done"));
            let (addr, count) = serve(replies);
            let r = run(
                &a,
                &probe("http", &format!("http://{addr}/"), None, json!({})),
            )
            .await;
            assert_eq!(r["state"], state, "{r}");
            assert_eq!(r["detail"]["redirects"], redirects);
            assert_eq!(hits(&count, 4), 4);
        }
    }

    #[tokio::test]
    async fn http_reads_64_kb_and_keeps_status_timings_and_match_only() {
        let mut body = b"needle-early ".to_vec();
        body.resize(65536, b'x');
        body.extend_from_slice(b"needle-late");
        let secret = "Set-Cookie: session=fixture-secret\r\n";
        let (addr, _) = serve(vec![page("200 OK", secret, &body)]);
        let a = approved(&["127.0.0.1/32"], &[]);
        let url = format!("http://{addr}/");
        let r = run(
            &a,
            &probe("http", &url, None, json!({"match":"needle-early"})),
        )
        .await;
        assert_eq!(r["state"], "ok", "{r}");
        assert_eq!(r["detail"]["status"], 200);
        // What is kept for a passing check is the same on every run: no timings, no counters.
        assert_eq!(
            r["detail"],
            json!({"address":"127.0.0.1","status":200,"match":true})
        );
        assert_eq!(
            run(
                &a,
                &probe("http", &url, None, json!({"match":"needle-early"}))
            )
            .await["detail"],
            r["detail"]
        );
        assert_eq!(r["detail"]["match"], true);
        assert!(r["latency_ms"].as_f64().unwrap() > 0.0);
        let stored = r.to_string();
        assert!(stored.len() < 1024, "{stored}");
        assert!(
            !stored.contains("needle")
                && !stored.contains("xxxx")
                && !stored.contains("fixture-secret")
        );

        // Text past the limit is never read.
        let r = run(
            &a,
            &probe("http", &url, None, json!({"match":"needle-late"})),
        )
        .await;
        assert_eq!(r["state"], "fail", "{r}");
        assert_eq!(r["detail"]["match"], false);
        assert_eq!(r["detail"]["bytes"], 65536);
        assert!(!r.to_string().contains("needle"));

        let (addr, _) = serve(vec![page("503 Service Unavailable", "", b"")]);
        let url = format!("http://{addr}/");
        let r = run(&a, &probe("http", &url, None, json!({}))).await;
        assert_eq!(
            (&r["state"], &r["detail"]["status"]),
            (&json!("fail"), &json!(503))
        );
        let r = run(
            &a,
            &probe("http", &url, None, json!({"status":503,"method":"HEAD"})),
        )
        .await;
        assert_eq!(r["state"], "ok", "{r}");
        let r = run(&a, &probe("http", &url, None, json!({"method":"POST"}))).await;
        assert_eq!(r["state"], "error", "{r}");
        // A URL that carries a user name is refused, not sent.
        let (addr, count) = serve(vec![page("200 OK", "", b"")]);
        let r = run(
            &a,
            &probe("http", &format!("http://user:pw@{addr}/"), None, json!({})),
        )
        .await;
        assert_eq!(r["state"], "error", "{r}");
        assert_eq!(hits(&count, 0), 0);
    }

    #[cfg(windows)]
    #[tokio::test]
    async fn local_ipv6_service_can_accept_and_then_refuse() {
        let listener = TcpListener::bind("[::1]:0").unwrap();
        let port = listener.local_addr().unwrap().port();
        let a = approved(&["::1/128"], &[]);
        let check = probe("tcp", "::1", Some(port), json!({}));
        let denied = run(&Approved::default(), &check).await;
        assert_eq!(denied["state"], "error", "{denied}");
        let up = run(&a, &check).await;
        assert_eq!(up["state"], "ok", "{up}");
        drop(listener);
        let closed = run(&a, &check).await;
        assert_eq!(closed["state"], "fail", "{closed}");
        assert_eq!(closed["detail"]["reason"], "The connection was refused.");
    }

    #[tokio::test]
    async fn a_closed_port_or_a_silent_target_fails_within_the_timeout() {
        let a = approved(&["127.0.0.1/32"], &[]);
        let closed = TcpListener::bind("127.0.0.1:0")
            .unwrap()
            .local_addr()
            .unwrap();
        let r = run(
            &a,
            &probe("tcp", "127.0.0.1", Some(closed.port()), json!({})),
        )
        .await;
        assert_eq!(r["state"], "fail", "{r}");
        assert_eq!(r["detail"]["reason"], "The connection was refused.");

        let (silent, _) = serve(vec![]);
        let mut p = probe("http", &format!("http://{silent}/"), None, json!({}));
        p.timeout_s = 1;
        let started = Instant::now();
        let r = run(&a, &p).await;
        assert_eq!(r["state"], "fail", "{r}");
        assert_eq!(r["detail"]["reason"], "The check timed out.");
        assert!(
            started.elapsed() < Duration::from_millis(1800),
            "{:?}",
            started.elapsed()
        );
    }

    #[test]
    fn ping_packets_are_built_and_recognised() {
        let token = *b"fixture!";
        let request = echo(true, 3, token);
        assert_eq!(
            (request[0], request[1], &request[6..8]),
            (8, 0, &[0u8, 3][..])
        );
        let sum: u32 = request
            .chunks(2)
            .map(|pair| u32::from(u16::from_be_bytes([pair[0], pair[1]])))
            .sum();
        assert_eq!((sum & 0xffff) + (sum >> 16), 0xffff);
        assert_eq!(echo(false, 3, token)[0], 128);

        let mut reply = request;
        reply[0] = 0;
        assert!(echoed(true, &reply, 3, token));
        // With the IPv4 header in front, as some systems deliver it.
        let mut framed = vec![0x45; 20];
        framed.extend_from_slice(&reply);
        assert!(echoed(true, &framed, 3, token));
        let mut six = reply;
        six[0] = 129;
        assert!(echoed(false, &six, 3, token) && !echoed(false, &reply, 3, token));
        // Another sequence number, somebody else's reply, a request, and short packets.
        assert!(!echoed(true, &reply, 4, token));
        assert!(!echoed(true, &reply, 3, *b"notmine!"));
        assert!(!echoed(true, &request, 3, token));
        for cut in 0..16 {
            assert!(!echoed(true, &reply[..cut], 3, token));
            assert!(!echoed(true, &framed[..20 + cut], 3, token));
        }
        assert!(!echoed(true, &[0x4f; 20], 3, token));

        // Any reply passes and the loss is still told. No reply fails.
        // A passing result tells the loss and nothing that changes from run to run.
        let mut detail = Map::new();
        let verdict = pinged(5, Duration::from_millis(10), &mut detail);
        assert_eq!(verdict.unwrap(), 2.0);
        assert_eq!(Value::Object(detail), json!({"loss_pct":0.0}));
        let mut detail = Map::new();
        let verdict = pinged(3, Duration::from_millis(9), &mut detail);
        assert_eq!(verdict.unwrap(), 3.0);
        assert_eq!(Value::Object(detail), json!({"loss_pct":40.0}));
        // A failing one also says how many were sent and how many came back.
        let mut detail = Map::new();
        let verdict = pinged(0, Duration::ZERO, &mut detail);
        assert!(matches!(verdict, Err(Failed(_))));
        assert_eq!(
            Value::Object(detail),
            json!({"loss_pct":100.0,"sent":5,"received":0})
        );
    }

    #[tokio::test]
    async fn ping_runs_only_where_the_host_gives_a_socket() {
        let p = probe("ping", "127.0.0.1", None, json!({}));
        let r = run(&approved(&["192.0.2.0/24"], &[]), &p).await;
        assert_eq!(
            (&r["state"], &r["loss_pct"]),
            (&json!("error"), &Value::Null),
            "{r}"
        );

        let a = approved(&["127.0.0.1/32"], &[]);
        let r = run(&a, &p).await;
        if ping_socket(true).is_ok() {
            assert_eq!(r["state"], "ok", "{r}");
            assert_eq!(r["loss_pct"], 0.0);
            assert_eq!(r["detail"], json!({"address":"127.0.0.1"}));
            assert!(r["latency_ms"].as_f64().unwrap() >= 0.0);
            assert!(a.capabilities().contains(&"ping"));
        } else {
            // No socket: the kind is not offered and says nothing about the target.
            assert_eq!(r["state"], "unsupported", "{r}");
            assert_eq!(
                (&r["loss_pct"], &r["latency_ms"]),
                (&Value::Null, &Value::Null)
            );
            assert!(r["detail"]["reason"].as_str().unwrap().contains("ping"));
            assert!(!a.capabilities().contains(&"ping"));
        }
    }

    #[tokio::test]
    async fn kinds_this_build_cannot_run_are_unsupported_and_never_dialled() {
        let (addr, count) = serve(vec![]);
        let a = approved(&["127.0.0.1/32"], &[]);
        for kind in ["traceroute", "certificate", "later\u{7}kind"] {
            let r = run(&a, &probe(kind, "127.0.0.1", Some(addr.port()), json!({}))).await;
            assert_eq!(r["state"], "unsupported", "{r}");
            assert!(!a.capabilities().contains(&kind));
            assert!(!r["detail"]["reason"].as_str().unwrap().contains('\u{7}'));
        }
        assert_eq!(hits(&count, 0), 0);
    }

    /// Read a datagram as the reply to a question about svc.example.net.
    fn read(msg: &[u8], id: u16, qtype: u16) -> Option<Reply> {
        parse(msg, &question("svc.example.net", qtype, id).unwrap())
    }
    /// The same reply with the question it echoes changed to another type.
    fn asking(qtype: u16, msg: &[u8]) -> Vec<u8> {
        let mut msg = msg.to_vec();
        msg[29..31].copy_from_slice(&qtype.to_be_bytes());
        msg
    }
    fn answer(id: u16, flags: [u8; 2], records: &[(u16, &[u8])]) -> Vec<u8> {
        answer_to("svc.example.net", id, flags, records)
    }
    fn answer_to(name: &str, id: u16, flags: [u8; 2], records: &[(u16, &[u8])]) -> Vec<u8> {
        let mut msg = question(name, 1, id).unwrap();
        msg[2..4].copy_from_slice(&flags);
        msg[7] = records.len() as u8;
        for (rtype, data) in records {
            // The owner is a pointer to the question name.
            msg.extend_from_slice(&[
                0xc0,
                12,
                (rtype >> 8) as u8,
                *rtype as u8,
                0,
                1,
                0,
                0,
                0,
                60,
            ]);
            msg.extend_from_slice(&(data.len() as u16).to_be_bytes());
            msg.extend_from_slice(data);
        }
        msg
    }

    #[test]
    fn dns_replies_are_read_within_bounds() {
        let ok = answer(
            9,
            [0x81, 0x80],
            &[(5, &[0xc0, 12]), (1, &[192, 0, 2, 7]), (1, &[192, 0, 2, 8])],
        );
        let reply = read(&ok, 9, 1).unwrap();
        assert_eq!((reply.rcode, reply.truncated), (0, false));
        assert_eq!(reply.answers, ["A 192.0.2.7", "A 192.0.2.8"]);
        assert_eq!(
            read(&asking(5, &ok), 9, 5).unwrap().answers,
            ["CNAME svc.example.net"]
        );
        // Another question's reply, a query, and every truncation are not answers.
        assert!(read(&ok, 10, 1).is_none());
        assert!(read(&answer(9, [0x01, 0x00], &[]), 9, 1).is_none());
        for cut in 0..ok.len() {
            assert!(read(&ok[..cut], 9, 1).is_none(), "{cut}");
        }
        let gone = read(&answer(9, [0x83, 0x83], &[]), 9, 1).unwrap();
        assert_eq!(
            (gone.rcode, gone.truncated, gone.answers.len()),
            (3, true, 0)
        );

        // A pointer that points at itself ends the parse instead of looping.
        let mut looped = answer(9, [0x81, 0x80], &[(5, &[0xc0, 0])]);
        let at = looped.len() - 2;
        looped[at + 1] = at as u8;
        assert!(read(&asking(5, &looped), 9, 5).is_none());

        let mx = answer(
            9,
            [0x81, 0x80],
            &[(15, &[0, 10, 4, b'm', b'a', b'i', b'l', 0xc0, 16])],
        );
        assert_eq!(
            read(&asking(15, &mx), 9, 15).unwrap().answers,
            ["MX 10 mail.example.net"]
        );
        let txt = answer(9, [0x81, 0x80], &[(16, &[1, b'a', 1, b'b', 2, b'c', b'd'])]);
        assert_eq!(
            read(&asking(16, &txt), 9, 16).unwrap().answers,
            [r#"TXT "a" "b" "cd""#]
        );
        let soa = answer(
            9,
            [0x81, 0x80],
            &[(
                6,
                &[
                    0xc0, 12, 0xc0, 16, 0, 0, 0, 42, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0,
                ],
            )],
        );
        assert_eq!(
            read(&asking(6, &soa), 9, 6).unwrap().answers,
            ["SOA svc.example.net example.net 42"]
        );
        // Many large records stay inside the stored bound.
        let big = [&[255u8][..], &[b'x'; 255]].concat();
        let many = answer(9, [0x81, 0x80], &vec![(16, &big[..]); 40]);
        let kept = read(&asking(16, &many), 9, 16).unwrap().answers;
        assert!(
            kept.len() <= ANSWERS && kept.concat().len() <= 2000,
            "{}",
            kept.len()
        );

        // A reply must echo the question that was asked: the name, whatever its case, and the type.
        assert!(read(&ok, 9, 28).is_none());
        let other = answer_to("svc.example.org", 9, [0x81, 0x80], &[(1, &[192, 0, 2, 7])]);
        assert!(read(&other, 9, 1).is_none());
        let mut shouting = ok.clone();
        shouting[13..16].make_ascii_uppercase();
        assert_eq!(read(&shouting, 9, 1).unwrap().answers.len(), 2);
        for questions in [0, 2] {
            let mut odd = ok.clone();
            odd[5] = questions;
            assert!(read(&odd, 9, 1).is_none());
        }

        // Text is shown in printable ASCII only: nothing that can redraw a terminal or a page.
        let hostile = "a\u{202e}b\u{0}c\u{1b}[31m\\\"\u{e9}".as_bytes();
        let record = [&[hostile.len() as u8][..], hostile].concat();
        let reply = asking(16, &answer(9, [0x81, 0x80], &[(16, &record)]));
        assert_eq!(
            read(&reply, 9, 16).unwrap().answers,
            [r#"TXT "a???b?c?[31m????""#]
        );

        // A name inside a record may not run past the record's own length.
        let a_record: (u16, &[u8]) = (1, &[192, 0, 2, 7]);
        let long = answer(9, [0x81, 0x80], &[(5, &[3, b'w', b'w', b'w']), a_record]);
        assert!(read(&asking(5, &long), 9, 5).is_none());
        let short_mx = answer(9, [0x81, 0x80], &[(15, &[0, 10, 4, b'm', b'a']), a_record]);
        assert!(read(&asking(15, &short_mx), 9, 15).is_none());

        // The most that can be kept fits the server's limit as the server counts it:
        // 3,500 bytes of JSON with ", " between items and every quote escaped.
        let quotes = vec![0u8; 255];
        let worst = answer(9, [0x83, 0x80], &vec![(16, &quotes[..]); 60]);
        let kept = read(&asking(16, &worst), 9, 16).unwrap().answers;
        assert!(
            kept.len() > 1 && kept[0].matches('"').count() > 100,
            "{kept:?}"
        );
        let detail = json!({"server":"2001:db8:ffff:ffff:ffff:ffff:ffff:ffff","record":"CNAME",
            "rcode":"NXDOMAIN","truncated":true,"skipped":u64::MAX,"reason":"x".repeat(200),"answers":kept});
        let counted = detail.to_string().len() + kept.len() + 8;
        assert!(counted < 3500, "{counted}");

        assert!(question("bad name.example.net", 1, 1).is_none());
        assert!(question(&"a".repeat(64), 1, 1).is_none());
        assert_eq!(
            reverse("192.0.2.7".parse().unwrap()),
            "7.2.0.192.in-addr.arpa"
        );
        assert!(reverse("2001:db8::1".parse().unwrap()).starts_with("1.0.0.0."));
    }

    /// A loopback DNS server that answers each question with fixed records.
    fn name_server(flags: [u8; 2], records: Vec<(u16, Vec<u8>)>) -> (SocketAddr, Arc<AtomicUsize>) {
        name_server_about("svc.example.net", flags, records)
    }
    /// The same, replying about a name of its own choosing.
    fn name_server_about(
        about: &'static str,
        flags: [u8; 2],
        records: Vec<(u16, Vec<u8>)>,
    ) -> (SocketAddr, Arc<AtomicUsize>) {
        let socket = UdpSocket::bind("127.0.0.1:0").unwrap();
        let addr = socket.local_addr().unwrap();
        let asked = Arc::new(AtomicUsize::new(0));
        let seen = asked.clone();
        thread::spawn(move || {
            let mut buf = [0u8; 512];
            while let Ok((n, peer)) = socket.recv_from(&mut buf) {
                seen.fetch_add(1, Relaxed);
                let records: Vec<_> = records.iter().map(|(t, d)| (*t, &d[..])).collect();
                let id = u16::from_be_bytes([buf[0], buf[1]]);
                let mut reply = answer_to(about, id, flags, &records);
                // Echo the type that was asked, as a real server does.
                let at = question(about, 1, id).unwrap().len() - 4;
                reply[at..at + 2].copy_from_slice(&buf[n - 4..n - 2]);
                // A stray datagram first: it must be ignored.
                let _ = socket.send_to(b"noise", peer);
                let _ = socket.send_to(&reply, peer);
            }
        });
        (addr, asked)
    }

    /// Whatever a server sends, reading it neither panics nor returns more
    /// than the stored bounds. The same 100,000 datagrams on every run.
    #[test]
    fn dns_reader_holds_its_bounds_on_100000_random_and_mutated_datagrams() {
        let mut state = 0x2026_1224_0000_0001u64;
        let mut next = move || {
            state ^= state << 13;
            state ^= state >> 7;
            state ^= state << 17;
            state
        };
        let big = [&[255u8][..], &[b'x'; 255]].concat();
        let valid = [
            answer(9, [0x81, 0x80], &[(5, &[0xc0, 12]), (1, &[192, 0, 2, 7])]),
            answer(
                9,
                [0x81, 0x80],
                &[(15, &[0, 10, 4, b'm', b'a', b'i', b'l', 0xc0, 16])],
            ),
            answer(9, [0x81, 0x80], &[(16, &[1, b'a', 2, b'c', b'd'])]),
            answer(
                9,
                [0x81, 0x80],
                &[(
                    6,
                    &[
                        0xc0, 12, 0xc0, 16, 0, 0, 0, 42, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0,
                        0, 0,
                    ],
                )],
            ),
            answer(9, [0x83, 0x83], &[]),
            answer(9, [0x81, 0x80], &vec![(16, &big[..]); 40]),
            answer(
                9,
                [0x81, 0x80],
                &[(
                    28,
                    &[0x20, 1, 0xd, 0xb8, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 7],
                )],
            ),
        ];
        let ascii = |text: &str| text.bytes().all(|b| (0x20..=0x7e).contains(&b));
        let (mut replies, mut records, mut names, mut texts) = (0, 0, 0, 0);
        for round in 0..100_000 {
            let qtype = RECORDS[(next() % 8) as usize].1;
            let ask = question("svc.example.net", qtype, 9).unwrap();
            let mut msg = match round % 3 {
                // Noise of any length.
                0 => (0..next() % 600).map(|_| next() as u8).collect::<Vec<_>>(),
                // A reply header that claims records, followed by noise.
                1 => {
                    let mut msg: Vec<u8> = (0..12 + next() % 300).map(|_| next() as u8).collect();
                    msg[4..8].copy_from_slice(&[0, (next() % 3) as u8, 0, (next() % 80) as u8]);
                    msg
                }
                // A well-formed reply with bytes changed, cut short or extended.
                _ => {
                    let mut msg = asking(qtype, &valid[(next() % valid.len() as u64) as usize]);
                    for _ in 0..next() % 6 {
                        let at = (next() % msg.len() as u64) as usize;
                        msg[at] = next() as u8;
                    }
                    match next() % 4 {
                        0 => msg.truncate((next() % (msg.len() as u64 + 1)) as usize),
                        1 => msg.extend((0..next() % 40).map(|_| next() as u8)),
                        _ => (),
                    }
                    msg
                }
            };
            // Seven in eight carry the right identifier and the reply bit, and half of
            // the noise also echoes the question, so the reader goes on to the records.
            if next() % 8 != 0 && msg.len() >= 12 {
                msg[..2].copy_from_slice(&[0, 9]);
                msg[2] |= 0x80;
                if round % 3 != 2 && next() % 2 == 0 && msg.len() >= ask.len() {
                    msg[4..6].copy_from_slice(&[0, 1]);
                    msg[12..ask.len()].copy_from_slice(&ask[12..]);
                }
            }
            if let Some(reply) = parse(&msg, &ask) {
                replies += 1;
                records += reply.answers.len();
                assert!(reply.answers.len() <= 16 && reply.rcode < 16);
                assert!(reply.answers.iter().map(String::len).sum::<usize>() <= 2000);
                for text in &reply.answers {
                    assert!(text.len() <= 200 && ascii(text), "{text:?}");
                }
            }
            // The two inner readers, started anywhere with any claimed length.
            // Mostly inside the datagram, sometimes past its end.
            let at = (next() % (msg.len() as u64 + 8)) as usize;
            let len = [4, 16, (next() % 300) as usize][(next() % 3) as usize];
            if let Some((name, end)) = dns_name(&msg, at) {
                names += 1;
                assert!(
                    name.len() <= 254 && ascii(&name) && end <= msg.len(),
                    "{name:?} {end}"
                );
            }
            if let Some(text) = rdata(&msg, RECORDS[(next() % 8) as usize].1, at, len) {
                texts += 1;
                assert!(text.len() <= 200 && ascii(&text), "{text:?}");
            }
        }
        // The run is only worth something if many datagrams were read through.
        println!("replies {replies}, records {records}, names {names}, texts {texts}");
        // The seed is fixed, so these counts never vary: 10,211 replies, 4,819 records,
        // 14,694 names and 10,919 texts were read whole. A floor of 2,000 each means the
        // reader went past the header on thousands of inputs; a generator change that
        // made nearly every datagram stop at the header would fall below it.
        assert!(replies > 10_000 && records > 2_000 && names > 2_000 && texts > 2_000);
    }

    #[tokio::test]
    async fn a_dns_reply_about_another_name_is_ignored() {
        let record = vec![(1, vec![192, 0, 2, 7])];
        let (server, asked) = name_server_about("svc.example.org", [0x81, 0x80], record);
        let a = approved(&["127.0.0.1/32"], &["svc.example.net"]);
        let options = json!({"server":"127.0.0.1","record":"A"});
        let p = probe("dns", "svc.example.net", None, options);
        let (mut detail, limit) = (Map::new(), Duration::from_millis(400));
        let stop = dns(&a, &p, limit, &mut detail, server.port())
            .await
            .unwrap_err();
        assert!(
            matches!(&stop, Failed(reason) if reason == "The DNS server did not answer."),
            "{stop:?}"
        );
        assert!(!detail.contains_key("answers"));
        assert_eq!(hits(&asked, 1), 1);
    }

    #[tokio::test]
    async fn a_truncated_dns_reply_is_reported_and_never_retried_over_tcp() {
        // Truncated, no error, one record.
        let (server, asked) = name_server([0x83, 0x80], vec![(1, vec![192, 0, 2, 7])]);
        let tcp = TcpListener::bind(("127.0.0.1", server.port())).unwrap();
        tcp.set_nonblocking(true).unwrap();
        let a = approved(&["127.0.0.1/32"], &["svc.example.net"]);
        let p = probe(
            "dns",
            "svc.example.net",
            None,
            json!({"server":"127.0.0.1","record":"A"}),
        );
        let mut detail = Map::new();
        dns(&a, &p, Duration::from_secs(2), &mut detail, server.port())
            .await
            .unwrap();
        assert_eq!(detail["truncated"], true);
        assert_eq!(detail["answers"], json!(["A 192.0.2.7"]));
        thread::sleep(Duration::from_millis(100));
        assert_eq!(tcp.accept().unwrap_err().kind(), ErrorKind::WouldBlock);
        assert_eq!(hits(&asked, 1), 1);
    }

    #[tokio::test]
    async fn a_dns_check_waiting_for_its_reply_does_not_hold_up_another_check() {
        let quiet = UdpSocket::bind("127.0.0.1:0").unwrap();
        let (open, _) = serve(vec![]);
        let a = approved(&["127.0.0.1/32"], &["svc.example.net"]);
        let p = probe(
            "dns",
            "svc.example.net",
            None,
            json!({"server":"127.0.0.1","record":"A"}),
        );
        let (mut detail, began) = (Map::new(), Instant::now());
        let waiting = dns(
            &a,
            &p,
            Duration::from_secs(1),
            &mut detail,
            quiet.local_addr().unwrap().port(),
        );
        let other = async {
            let r = run(&a, &probe("tcp", "127.0.0.1", Some(open.port()), json!({}))).await;
            (r, began.elapsed())
        };
        let (waited, (r, done)) = tokio::join!(waiting, other);
        assert!(matches!(waited, Err(Failed(_))));
        assert!(began.elapsed() >= Duration::from_millis(900));
        assert_eq!(r["state"], "ok", "{r}");
        assert!(done < Duration::from_millis(500), "{done:?}");
    }

    #[tokio::test]
    async fn dns_asks_only_an_approved_server_about_an_approved_name() {
        let (server, asked) = name_server([0x81, 0x80], vec![(1, vec![192, 0, 2, 7])]);
        let p = probe(
            "dns",
            "svc.example.net",
            None,
            json!({"server":"127.0.0.1","record":"A"}),
        );
        let limit = Duration::from_secs(2);
        for a in [
            approved(&["192.0.2.0/24"], &["svc.example.net"]),
            approved(&["127.0.0.1/32"], &["other.example.net"]),
        ] {
            let mut detail = Map::new();
            let stop = dns(&a, &p, limit, &mut detail, server.port())
                .await
                .unwrap_err();
            assert!(matches!(stop, Refused(_)), "{stop:?}");
            assert_eq!(run(&a, &p).await["state"], "error");
        }
        assert_eq!(hits(&asked, 0), 0);

        let a = approved(&["127.0.0.1/32"], &["svc.example.net"]);
        let mut detail = Map::new();
        dns(&a, &p, limit, &mut detail, server.port())
            .await
            .unwrap();
        assert_eq!(
            Value::Object(detail),
            json!({"server":"127.0.0.1","record":"A","rcode":"NOERROR","answers":["A 192.0.2.7"]})
        );
        assert_eq!(hits(&asked, 1), 1);

        // Answers are kept in one order, however the server rotates them.
        let (rotating, _) = name_server(
            [0x81, 0x80],
            vec![(1, vec![192, 0, 2, 9]), (1, vec![192, 0, 2, 7])],
        );
        let r = run_at(&a, &p, rotating.port()).await;
        assert_eq!(r["state"], "ok", "{r}");
        assert_eq!(
            r["detail"]["answers"],
            json!(["A 192.0.2.7", "A 192.0.2.9"])
        );

        // One answer is at most 200 characters, so the first record of the type asked
        // always fits what is kept: a name that has such a record never reads as having none.
        let (long, _) = name_server([0x81, 0x80], vec![(16, vec![0u8; 420])]);
        let txt = probe(
            "dns",
            "svc.example.net",
            None,
            json!({"server":"127.0.0.1","record":"TXT"}),
        );
        let r = run_at(&a, &txt, long.port()).await;
        let kept = r["detail"]["answers"].as_array().unwrap();
        assert_eq!((r["state"].as_str(), kept.len()), (Some("ok"), 1), "{r}");
        let text = kept[0].as_str().unwrap();
        assert!(
            text.len() == 200 && text.starts_with("TXT \"\" \"\""),
            "{text}"
        );
        // No record of that type at all is still a failure.
        let (other, _) = name_server([0x81, 0x80], vec![(1, vec![192, 0, 2, 7])]);
        let r = run_at(&a, &txt, other.port()).await;
        assert_eq!(r["state"], "fail", "{r}");
        assert_eq!(
            r["detail"]["reason"],
            "The DNS server returned no TXT record."
        );

        // The server is an address. A name is refused there, even a listed one
        // that resolves to an approved address, and nothing is asked.
        let named = with_hosts(
            approved(&["127.0.0.1/32"], &["svc.example.net", "ns.example.net"]),
            &[("ns.example.net", &["127.0.0.1"])],
        );
        let by_name = probe(
            "dns",
            "svc.example.net",
            None,
            json!({"server":"ns.example.net","record":"A"}),
        );
        let stop = dns(&named, &by_name, limit, &mut Map::new(), server.port())
            .await
            .unwrap_err();
        assert!(matches!(stop, Refused(_)), "{stop:?}");
        assert_eq!(run(&named, &by_name).await["state"], "error");
        assert_eq!(hits(&asked, 1), 1);

        let (gone, _) = name_server([0x81, 0x83], vec![]);
        let mut detail = Map::new();
        let stop = dns(&a, &p, limit, &mut detail, gone.port())
            .await
            .unwrap_err();
        assert!(matches!(stop, Failed(_)), "{stop:?}");
        assert_eq!(detail["rcode"], "NXDOMAIN");
        // No server at all: the check fails inside its timeout.
        let quiet = UdpSocket::bind("127.0.0.1:0").unwrap();
        let mut detail = Map::new();
        let started = Instant::now();
        let stop = dns(
            &a,
            &p,
            Duration::from_millis(300),
            &mut detail,
            quiet.local_addr().unwrap().port(),
        )
        .await
        .unwrap_err();
        assert!(matches!(stop, Failed(_)), "{stop:?}");
        assert!(started.elapsed() < Duration::from_secs(1));
    }

    #[test]
    fn a_run_that_overlaps_the_previous_one_is_skipped_and_counted() {
        let mut p = probe("tcp", "192.0.2.1", Some(80), json!({}));
        p.id = Uuid::from_u128(60 * 1000);
        p.interval_s = 30;
        let (mut schedule, start) = (Schedule::default(), Instant::now());
        let at = |s: u64| start + Duration::from_secs(s);
        let ids = |due: Vec<(Probe, u64)>| due.iter().map(|(p, n)| (p.id, *n)).collect::<Vec<_>>();
        let probes = [p.clone()];
        assert_eq!(ids(schedule.due(&probes, at(0), |_| false)), [(p.id, 0)]);
        assert_eq!(ids(schedule.due(&probes, at(29), |_| false)), []);
        // Still running at the next two turns: skipped twice, then reported once.
        assert_eq!(ids(schedule.due(&probes, at(30), |_| true)), []);
        assert_eq!(ids(schedule.due(&probes, at(45), |_| true)), []);
        assert_eq!(ids(schedule.due(&probes, at(60), |_| true)), []);
        assert_eq!(ids(schedule.due(&probes, at(90), |_| false)), [(p.id, 2)]);
        assert_eq!(ids(schedule.due(&probes, at(120), |_| false)), [(p.id, 0)]);

        // The first run waits a fixed part of a minute taken from the identity.
        let mut late = p.clone();
        late.id = Uuid::from_u128(60 * 1000 + 17);
        let mut schedule = Schedule::default();
        assert_eq!(ids(schedule.due(&[late.clone()], at(0), |_| false)), []);
        assert_eq!(ids(schedule.due(&[late.clone()], at(16), |_| false)), []);
        assert_eq!(
            ids(schedule.due(&[late.clone()], at(17), |_| false)),
            [(late.id, 0)]
        );
        // A check that is withdrawn and assigned again starts from nothing.
        schedule.due(&[], at(18), |_| false);
        assert!(schedule.next.is_empty() && schedule.skipped.is_empty());

        // More checks due at once than may be in flight: the rest are counted.
        let crowd: Vec<_> = (0..MAX_PROBES as u128)
            .map(|n| Probe {
                id: Uuid::from_u128(n * 60),
                ..p.clone()
            })
            .collect();
        let mut schedule = Schedule::default();
        assert_eq!(schedule.due(&crowd, at(0), |_| false).len(), IN_FLIGHT);
        assert_eq!(schedule.skipped.len(), MAX_PROBES - IN_FLIGHT);
    }

    #[tokio::test]
    async fn runner_does_nothing_until_a_check_is_assigned() {
        let (addr, count) = serve(vec![]);
        let mut p = probe("tcp", "127.0.0.1", Some(addr.port()), json!({}));
        p.id = Uuid::from_u128(600);
        let mut off = Runner::new(approved(&["127.0.0.1/32"], &[]), false);
        off.assign(std::slice::from_ref(&p));
        assert!(!off.active());

        let mut runner = Runner::new(approved(&["127.0.0.1/32"], &[]), true);
        assert!(!runner.active());
        runner.assign(&[]);
        assert!(!runner.active());
        runner.assign(std::slice::from_ref(&p));
        assert!(runner.active());
        let mut results = vec![];
        for _ in 0..100 {
            tokio::time::sleep(Duration::from_millis(20)).await;
            results.extend(runner.take().0);
            if !results.is_empty() {
                break;
            }
        }
        assert_eq!(results.len(), 1, "{results:?}");
        assert_eq!(results[0]["state"], "ok");
        assert_eq!(hits(&count, 1), 1);
        runner.assign(&[]);
        assert!(!runner.active());
    }

    #[test]
    fn assignments_are_bounded() {
        let p = probe("tcp", "192.0.2.1", Some(80), json!({}));
        assert!(p.valid());
        for change in [
            |p: &mut Probe| p.interval_s = 29,
            |p: &mut Probe| p.interval_s = 3601,
            |p: &mut Probe| p.timeout_s = 0,
            |p: &mut Probe| p.timeout_s = 11,
            |p: &mut Probe| p.target = String::new(),
            |p: &mut Probe| p.target = "x".repeat(2049),
            |p: &mut Probe| p.options = json!({"match":"x".repeat(2048)}),
        ] {
            let mut bad = p.clone();
            change(&mut bad);
            assert!(!bad.valid());
        }
        // A newer server may send fields this build does not know.
        let later: Probe = serde_json::from_value(json!({
            "id":p.id,"kind":"tcp","target":"192.0.2.1","interval_s":60,"timeout_s":5,"later":true
        }))
        .unwrap();
        assert!(later.valid() && later.port.is_none());
    }
}
