mod checks;
mod listen;
mod probe;
mod queue;
mod setup;
mod snmp;
mod transport;
#[cfg(windows)]
mod windows;

use anyhow::{Context, Result, ensure};
use clap::Parser;
#[cfg(unix)]
use nix::{
    sys::stat::{Mode, umask},
    unistd::Uid,
};
use queue::{Events, Limits, Queue};
use serde::{Deserialize, Serialize};
use serde_json::{Value, json};
#[cfg(unix)]
use std::os::unix::fs::PermissionsExt;
#[cfg(any(test, unix))]
use std::path::Path;
use std::{
    collections::BTreeMap,
    fs::{self, File},
    net::IpAddr,
    path::PathBuf,
    process::ExitCode,
    sync::Arc,
    time::{Duration, Instant},
};
use transport::Server;
use uuid::Uuid;
#[cfg(windows)]
use windows::private_text;

#[derive(Parser)]
#[command(version, about = "Outbound TOD SNMP and Nagios collector")]
struct Options {
    config: PathBuf,
    /// Run under the Windows Service Control Manager.
    #[cfg(windows)]
    #[arg(long, conflicts_with_all = ["pair", "once", "check_setup", "local_check", "code_stdin"])]
    service: bool,
    // The Windows worker accepts only a name already approved in this file.
    #[cfg(windows)]
    #[arg(long, hide = true, conflicts_with_all = ["pair", "once", "check_setup"])]
    local_check: Option<String>,
    /// Check the downloaded template locally and print the TOD address and enrollment ID.
    #[arg(long, conflicts_with_all = ["once", "pair", "code_stdin"])]
    check_setup: bool,
    /// Register this installation using a one-time code.
    #[arg(long, conflicts_with = "once")]
    pair: bool,
    /// Read a pairing code from a private pipe instead of prompting.
    #[arg(long, requires = "pair")]
    code_stdin: bool,
    /// Collect and flush once, then exit.
    #[arg(long)]
    once: bool,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Config {
    #[cfg(windows)]
    #[serde(skip)]
    source: PathBuf,
    #[serde(default)]
    managed: bool,
    id: Uuid,
    origin: String,
    token_file: PathBuf,
    state_dir: PathBuf,
    #[serde(default)]
    offline_buffer: queue::Buffer,
    ca_file: Option<PathBuf>,
    plugin_dir: Option<PathBuf>,
    interval: Option<u64>,
    timeout: Option<u64>,
    #[serde(default)]
    checks: BTreeMap<String, Vec<String>>,
    #[serde(default)]
    snmp: BTreeMap<IpAddr, snmp::Target>,
    /// UDP receipt for approved targets. Absent means no socket, thread or table.
    #[serde(default)]
    listen: listen::Listen,
    /// Networks and names that service checks may contact. Absent means none.
    /// Only this file can approve a target: nothing the server sends adds one.
    #[serde(default)]
    check_targets: probe::Approved,
}
#[cfg(unix)]
fn private_text(path: &Path) -> Result<String> {
    let meta = fs::symlink_metadata(path)?;
    ensure!(
        meta.is_file() && meta.permissions().mode() & 0o077 == 0,
        "Expected a private regular file (0600)"
    );
    Ok(fs::read_to_string(path)?)
}
fn valid_name(name: &str) -> bool {
    (1..=64).contains(&name.len())
        && name
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || matches!(b, b'_' | b'-' | b'.'))
}
impl Config {
    fn listeners(&self) -> Result<&listen::Listen> {
        ensure!(
            self.managed || self.listen.is_empty(),
            "Listeners require a managed agent"
        );
        listen::validate(&self.listen)?;
        Ok(&self.listen)
    }
    fn check_targets(&self) -> Result<&probe::Approved> {
        ensure!(
            self.managed || self.check_targets.is_empty(),
            "Check targets require a managed agent"
        );
        Ok(&self.check_targets)
    }
    fn validate(&self) -> Result<()> {
        self.offline_buffer.validate()?;
        self.listeners()?;
        self.check_targets()?;
        #[cfg(windows)]
        windows::private_dir(&self.state_dir)?;
        #[cfg(unix)]
        ensure!(
            self.state_dir.is_dir()
                && fs::metadata(&self.state_dir)?.permissions().mode() & 0o077 == 0,
            "Use a private state directory (0700)"
        );
        ensure!(
            self.managed || (!self.checks.is_empty() && self.snmp.is_empty()),
            "File-managed mode requires plugin checks only"
        );
        ensure!(
            self.snmp.len() <= 100
                && self.checks.len() <= 100
                && (30..=3600).contains(&self.interval.unwrap_or(60))
                && (1..=60).contains(&self.timeout.unwrap_or(10)),
            "Invalid schedule or task count"
        );
        for (ip, target) in &self.snmp {
            target
                .validate(*ip)
                .with_context(|| format!("Invalid profile for {ip}"))?;
        }
        for (name, argv) in &self.checks {
            ensure!(valid_name(name), "Invalid check name");
            checks::validate(
                self.plugin_dir.as_deref().context("Missing plugin_dir")?,
                argv,
            )?;
        }
        Ok(())
    }
}

#[derive(Default, Deserialize, Serialize)]
struct Tasks {
    #[serde(default)]
    targets: BTreeMap<Uuid, IpAddr>,
    #[serde(default)]
    checks: Vec<String>,
    interval: Option<u64>,
    /// Service checks assigned to this agent. Present, even when empty, only
    /// from a server that also accepts `capabilities`.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    probes: Option<Vec<probe::Probe>>,
}
impl Tasks {
    fn validate(&self) -> Result<()> {
        let probes = self.probes.as_deref().unwrap_or_default();
        ensure!(
            self.targets.len() <= 100
                && self.checks.len() <= 100
                && probes.len() <= probe::MAX_PROBES
                && probes.iter().all(probe::Probe::valid)
                && self.checks.iter().all(|s| valid_name(s))
                && (30..=3600).contains(&self.interval.unwrap_or(60)),
            "Invalid assignments"
        );
        Ok(())
    }
}
#[derive(Debug)]
struct Denied;
impl std::fmt::Display for Denied {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        write!(f, "Agent authorization denied. Stopping.")
    }
}
impl std::error::Error for Denied {}

fn now() -> String {
    chrono::Utc::now().to_rfc3339_opts(chrono::SecondsFormat::Micros, true)
}

async fn collect(c: &Config, tasks: &Tasks, q: &mut Queue) -> Result<()> {
    for (uid, ip) in &tasks.targets {
        let Some(target) = c.snmp.get(ip) else {
            continue;
        };
        let (ticks, ports) = match snmp::poll(*ip, target).await {
            Ok((ticks, ports)) => (Some(ticks), ports),
            Err(_) => {
                eprintln!("SNMP unavailable for {ip}");
                (None, vec![])
            }
        };
        q.enqueue(
            "readings",
            json!({"device":uid,"address":ip,"at":now(),"uptime_ticks":ticks,"interfaces":ports}),
        )?;
    }
    for name in &tasks.checks {
        let Some(mut v) = checks::local(c, name).await else {
            continue;
        };
        v["name"] = json!(name);
        v["at"] = json!(now());
        q.enqueue("checks", v)?;
    }
    Ok(())
}

#[cfg(test)]
#[tokio::test]
async fn cached_assignments_require_local_approval() -> Result<()> {
    let tmp = tempfile::tempdir()?;
    let state = tmp.path().join("poller");
    #[cfg(unix)]
    {
        fs::create_dir(&state)?;
        fs::set_permissions(&state, fs::Permissions::from_mode(0o700))?;
    }
    #[cfg(windows)]
    windows::create_state(&state)?;
    let id = "00000000-0000-4000-8000-000000000001";
    let c: Config = serde_json::from_value(json!({
        "managed":true,"id":id,"origin":"https://tod.example.org",
        "token_file":state.join("token"),"state_dir":state
    }))?;
    c.validate()?;
    let mut q = Queue::open(Path::new(":memory:"), true)?;
    q.remember(&serde_json::from_value(json!({
        "targets":{(id):"192.0.2.1"},"checks":["unlisted"]
    }))?)?;
    collect(&c, &q.tasks()?, &mut q).await?;
    assert_eq!(q.counts()?, (0, 0));
    assert!(c.listen.is_empty());
    Ok(())
}

/// Report health and fetch assignments. An older server rejects a field it
/// does not know, so `capabilities` goes only to a server whose reply lists
/// `probes`: once straight after the first such reply, then with every
/// heartbeat. Any failure returns to the plain form.
async fn heartbeat<F, R>(
    mut data: Value,
    capabilities: Value,
    speaks: &mut bool,
    mut post: F,
) -> Result<Tasks>
where
    F: FnMut(Value) -> R,
    R: Future<Output = Result<Value>>,
{
    let told = std::mem::take(speaks);
    if told {
        data["capabilities"] = capabilities.clone();
    }
    let mut tasks: Tasks = serde_json::from_value(post(data.clone()).await?)?;
    if tasks.probes.is_some() && !told {
        data["capabilities"] = capabilities;
        tasks = serde_json::from_value(post(data).await?)?;
    }
    *speaks = tasks.probes.is_some();
    tasks.validate()?;
    Ok(tasks)
}

/// Move finished service check results into the polling queue.
fn store_probes(runner: &mut probe::Runner, q: &mut Queue) -> Result<()> {
    let (results, lost) = runner.take();
    for result in results {
        q.enqueue("probes", result)?;
    }
    if lost > 0 {
        q.lose(lost)?;
    }
    Ok(())
}

/// Send what is queued. True once the queue is empty. With nothing queued
/// there is no request at all.
async fn flush<F, R>(q: &Queue, mut post: F) -> Result<bool>
where
    F: FnMut(Value) -> R,
    R: Future<Output = Result<Value>>,
{
    for _ in 0..100 {
        let Some((id, n, body)) = q.batch()? else {
            return Ok(true);
        };
        match post(body).await {
            Ok(reply) if reply["received"] == n => q.ack(id)?,
            Err(e) if e.is::<Denied>() => return Err(e),
            _ => return Ok(false),
        }
    }
    Ok(q.counts()?.0 == 0)
}

async fn send(c: &Config, server: &Server, q: &Queue) -> Result<bool> {
    let path = if c.managed { "/results" } else { "" };
    flush(q, |body| async move { server.post(c, path, &body).await }).await
}

/// Wait for the next polling turn. While service checks run, their results
/// leave every few seconds instead of waiting for it.
async fn pause(
    c: &Config,
    server: &Server,
    q: &mut Queue,
    runner: &mut probe::Runner,
    until: Instant,
) -> Result<()> {
    loop {
        let left = until.saturating_duration_since(Instant::now());
        if !runner.active() || left <= EVENT_PERIOD {
            tokio::time::sleep(left).await;
            return Ok(());
        }
        tokio::time::sleep(EVENT_PERIOD).await;
        store_probes(runner, q)?;
        send(c, server, q).await?;
    }
}

const EVENT_PERIOD: Duration = Duration::from_secs(5);
const EVENT_BATCHES: usize = 8;

/// Send the oldest received datagrams. True once the queue is empty. Rows
/// leave only after a reply that accounts for the whole request.
async fn deliver_events<F, R>(events: &mut Events, mut post: F) -> Result<bool>
where
    F: FnMut(Value) -> R,
    R: Future<Output = Result<Value>>,
{
    for _ in 0..EVENT_BATCHES {
        let Some(mut batch) = events.batch(chrono::Utc::now().timestamp_micros())? else {
            return Ok(true);
        };
        let n = batch.body["events"].as_array().map_or(0, Vec::len) as u64;
        match post(batch.body.take()).await {
            Ok(reply)
                if reply["received"] == n && reply["rejected"].as_u64().is_some_and(|r| r <= n) =>
            {
                events.ack(&batch)?
            }
            Err(e) if e.is::<Denied>() => return Err(e),
            _ => return Ok(false),
        }
    }
    Ok(false)
}

/// Runs beside polling. Ends only when the server denies this agent.
async fn event_loop(c: Arc<Config>, server: Arc<Server>, mut events: Events) -> Result<()> {
    let mut failing = false;
    loop {
        let started = Instant::now();
        let sent = deliver_events(&mut events, |body| {
            let (c, server) = (&c, &server);
            async move { server.post(c, "/events", &body).await }
        })
        .await;
        match &sent {
            Err(e) if e.is::<Denied>() => return sent.map(|_| ()),
            Err(e) if !failing => eprintln!("Event delivery failed: {e}"),
            _ => (),
        }
        failing = sent.is_err();
        tokio::time::sleep(
            EVENT_PERIOD
                .saturating_sub(started.elapsed())
                .max(Duration::from_secs(1)),
        )
        .await;
    }
}

async fn cycle(
    c: &Config,
    server: &Server,
    q: &mut Queue,
    interval: &mut u64,
    receiver: Option<&listen::Receiver>,
    runner: &mut probe::Runner,
    speaks: &mut bool,
) -> Result<bool> {
    q.expire()?;
    let mut online = true;
    let tasks = if c.managed {
        let (queued, dropped) = q.counts()?;
        let data = json!({"queued":queued,"dropped":dropped,"version":env!("CARGO_PKG_VERSION")});
        let capabilities = json!(c.check_targets.capabilities());
        let reply = heartbeat(data, capabilities, speaks, |body| async move {
            server.post(c, "/heartbeat", &body).await
        });
        match reply.await {
            Ok(tasks) => {
                if tasks.probes.is_none() {
                    q.forget_probes()?;
                }
                q.remember(&tasks)?;
                tasks
            }
            Err(e) if e.is::<Denied>() => return Err(e),
            Err(e) => {
                eprintln!("Heartbeat failed: {e}");
                online = false;
                q.tasks()?
            }
        }
    } else {
        Tasks {
            checks: c.checks.keys().cloned().collect(),
            ..Default::default()
        }
    };
    tasks.validate()?;
    if let Some(receiver) = receiver {
        receiver.approve(tasks.targets.values().copied());
    }
    if let Some(s) = tasks.interval {
        *interval = s
    }
    runner.assign(tasks.probes.as_deref().unwrap_or_default());
    collect(c, &tasks, q).await?;
    store_probes(runner, q)?;
    if !online {
        return Ok(false);
    }
    send(c, server, q).await
}

async fn start(
    opt: Options,
    #[cfg(windows)] mut boot: Option<windows::service::Boot>,
) -> Result<ExitCode> {
    if opt.check_setup {
        let state = if cfg!(windows) {
            setup::WINDOWS
        } else {
            "/var/lib/tod-agent"
        };
        let t = setup::read(&opt.config, state)?;
        println!("{}\n{}", t.origin, t.id);
        return Ok(ExitCode::SUCCESS);
    }
    #[cfg(unix)]
    {
        ensure!(
            !Uid::effective().is_root(),
            "Use a dedicated unprivileged account"
        );
        umask(Mode::from_bits_truncate(0o077));
    }
    #[cfg(windows)]
    windows::require_service_user()?;
    let c: Config = serde_json::from_slice(&fs::read(&opt.config)?)
        .map_err(|_| anyhow::anyhow!("Invalid agent JSON"))?;
    #[cfg(windows)]
    let c = windows::prepare(c, &opt)?;
    c.validate()?;
    #[cfg(windows)]
    if let Some(name) = &opt.local_check {
        return windows::worker(&c, name);
    }
    let c = Arc::new(c);
    let lock = File::create(c.state_dir.join(format!("{}.lock", c.id)))?;
    lock.try_lock().context("Agent already running")?;
    let server = Arc::new(Server::new(&c)?);
    if opt.pair {
        server.pair(&c, opt.code_stdin, None).await?;
        return Ok(ExitCode::SUCCESS);
    }
    #[cfg(windows)]
    if let Some(code) = boot.as_mut().and_then(|b| b.code.take()) {
        server.pair(&c, false, Some(code)).await?;
    }
    ensure!(
        !private_text(&c.token_file)?.trim().is_empty(),
        "Empty agent token"
    );
    let db = c.state_dir.join(format!("{}.db", c.id));
    let mut q = Queue::configured(&db, c.managed, c.offline_buffer)?;
    // A single collection run never opens a socket.
    let mut telemetry = if c.listen.is_empty() || opt.once {
        None
    } else {
        let receiver = listen::start(&c.listen, &db, Limits::default())?;
        let events = Events::open(&db, Limits::default())?;
        let sender = tokio::spawn(event_loop(c.clone(), server.clone(), events));
        Some((receiver, sender))
    };
    let mut interval = c.interval.unwrap_or(60);
    // A single collection run starts no service check.
    let mut runner = probe::Runner::new(c.check_targets.clone(), c.managed && !opt.once);
    #[cfg(windows)]
    if boot.as_ref().is_some_and(|b| !b.verify) {
        boot.take().unwrap().ready()?;
    }
    let mut speaks = false;
    loop {
        let started = Instant::now();
        let receiver = telemetry.as_ref().map(|t| &t.0);
        let turn = cycle(
            &c,
            &server,
            &mut q,
            &mut interval,
            receiver,
            &mut runner,
            &mut speaks,
        );
        let delivered = match turn.await {
            Err(e) if e.is::<Denied>() => {
                q.remember(&Tasks::default())?;
                return Err(e);
            }
            other => other?,
        };
        #[cfg(windows)]
        if let Some(pending) = boot.take() {
            ensure!(delivered, "First check-in failed");
            pending.ready()?;
        }
        if !delivered {
            eprintln!("Delivery pending. Check connectivity and agent settings.")
        }
        if opt.once {
            return Ok(if delivered {
                ExitCode::SUCCESS
            } else {
                ExitCode::FAILURE
            });
        }
        let until =
            (started + Duration::from_secs(interval)).max(Instant::now() + Duration::from_secs(1));
        let waited = match &mut telemetry {
            None => pause(&c, &server, &mut q, &mut runner, until).await,
            Some((_, sender)) => tokio::select! {
                waited = pause(&c, &server, &mut q, &mut runner, until) => waited,
                ended = sender => Err(match ended {
                    Ok(Err(e)) if e.is::<Denied>() => e,
                    _ => anyhow::anyhow!("Event delivery stopped"),
                }),
            },
        };
        if let Err(e) = waited {
            if e.is::<Denied>() {
                q.remember(&Tasks::default())?;
            }
            return Err(e);
        }
    }
}
#[tokio::main(flavor = "current_thread")]
async fn main() -> ExitCode {
    let opt = Options::parse();
    #[cfg(windows)]
    if opt.service {
        return windows::service::dispatch();
    }
    match start(
        opt,
        #[cfg(windows)]
        None,
    )
    .await
    {
        Ok(code) => code,
        Err(e) => {
            eprintln!("{e:#}");
            if e.is::<Denied>() {
                ExitCode::from(2)
            } else {
                ExitCode::FAILURE
            }
        }
    }
}

#[cfg(test)]
mod event_tests {
    use super::*;
    use queue::{Event, Events, Limits};
    use std::cell::RefCell;

    fn queued(n: usize) -> Result<(tempfile::TempDir, Events)> {
        let tmp = tempfile::tempdir()?;
        let mut events = Events::open(&tmp.path().join("agent.db"), Limits::default())?;
        let rows: Vec<_> = (0..n)
            .map(|_| Event {
                id: queue::new_id().unwrap(),
                protocol: "syslog",
                address: "192.0.2.10".parse().unwrap(),
                at: 1,
                data: b"fixture".to_vec(),
            })
            .collect();
        events.store(&rows)?;
        Ok((tmp, events))
    }

    #[test]
    fn listen_requires_managed_mode() {
        let c = |managed: bool, listen: serde_json::Value| -> Result<Config> {
            Ok(serde_json::from_value(json!({
                "managed":managed,"id":"00000000-0000-4000-8000-000000000001",
                "origin":"https://tod.example.org","token_file":"/nonexistent/token",
                "state_dir":std::env::temp_dir(),"listen":listen,
                "plugin_dir":"/nonexistent","checks":{"ping":["check_ping"]}
            }))?)
        };
        assert!(c(true, json!({})).unwrap().listen.is_empty());
        assert_eq!(
            c(true, json!({"syslog":"192.0.2.10:5514"}))
                .unwrap()
                .listen
                .len(),
            1
        );
        assert!(
            c(false, json!({"syslog":"192.0.2.10:5514"}))
                .unwrap()
                .listeners()
                .is_err()
        );
        assert!(
            c(true, json!({"syslog":"0.0.0.0:5514"}))
                .unwrap()
                .listeners()
                .is_err()
        );
        assert!(
            c(true, json!({"syslog":"192.0.2.10:5514"}))
                .unwrap()
                .listeners()
                .is_ok()
        );
    }

    fn base() -> Value {
        json!({"queued":0,"dropped":0,"version":"10.0.0"})
    }

    /// A server from before service checks: it rejects a field it does not know
    /// and its reply has no `probes`.
    #[tokio::test]
    async fn new_agent_with_old_server() -> Result<()> {
        let seen = RefCell::new(vec![]);
        let old = |body: Value| {
            seen.borrow_mut().push(body.clone());
            std::future::ready(if body.get("capabilities").is_some() {
                Err(anyhow::anyhow!("TOD returned 422 Unprocessable Entity"))
            } else {
                Ok(json!({"targets":{},"checks":["disk"],"interval":60}))
            })
        };
        let mut speaks = false;
        for _ in 0..3 {
            let tasks = heartbeat(base(), json!(["tcp"]), &mut speaks, old).await?;
            assert_eq!(tasks.checks, ["disk"]);
            assert!(tasks.probes.is_none() && !speaks);
        }
        assert_eq!(*seen.borrow(), vec![base(); 3]);

        // The server was newer and has been rolled back: one heartbeat fails,
        // the next is plain again.
        speaks = true;
        assert!(
            heartbeat(base(), json!(["tcp"]), &mut speaks, old)
                .await
                .is_err()
        );
        assert!(!speaks);
        heartbeat(base(), json!(["tcp"]), &mut speaks, old).await?;
        assert_eq!(seen.borrow().last(), Some(&base()));

        // Results queued for the newer server would be rejected by this one
        // and hold up everything behind them. They go and are counted.
        let mut q = Queue::open(Path::new(":memory:"), true)?;
        q.enqueue("probes", json!({"state":"ok"}))?;
        q.enqueue("checks", json!({"name":"disk"}))?;
        q.forget_probes()?;
        assert_eq!(q.counts()?, (1, 1));
        assert_eq!(
            q.batch()?.unwrap().2,
            json!({"checks":[{"name":"disk"}],"readings":[]})
        );
        Ok(())
    }

    #[tokio::test]
    async fn capabilities_follow_the_first_reply_that_lists_probes() -> Result<()> {
        let seen = RefCell::new(vec![]);
        let probe = json!({"id":"00000000-0000-4000-8000-000000000002","kind":"tcp",
            "target":"192.0.2.1","port":443,"options":{},"interval_s":60,"timeout_s":5});
        let new = |body: Value| {
            seen.borrow_mut().push(body);
            std::future::ready(Ok(
                json!({"targets":{},"checks":[],"interval":60,"probes":[probe]}),
            ))
        };
        let mut speaks = false;
        let told = json!({"queued":0,"dropped":0,"version":"10.0.0","capabilities":["tcp"]});
        let tasks = heartbeat(base(), json!(["tcp"]), &mut speaks, new).await?;
        assert_eq!(tasks.probes.unwrap()[0].target, "192.0.2.1");
        assert!(speaks);
        assert_eq!(*seen.borrow(), [base(), told.clone()]);
        heartbeat(base(), json!(["tcp"]), &mut speaks, new).await?;
        assert_eq!(seen.borrow().len(), 3);
        assert_eq!(seen.borrow()[2], told);

        // The assignment survives a restart without the server, and an
        // assignment with no service checks is stored as before.
        let q = Queue::open(Path::new(":memory:"), true)?;
        q.remember(&serde_json::from_value(json!({"probes":[probe]}))?)?;
        assert_eq!(q.tasks()?.probes.unwrap().len(), 1);
        q.remember(&Tasks::default())?;
        assert!(q.tasks()?.probes.is_none());
        assert_eq!(
            serde_json::to_value(Tasks::default())?,
            json!({"targets":{},"checks":[],"interval":null})
        );
        Ok(())
    }

    #[tokio::test]
    async fn the_agent_refuses_more_than_100_checks_or_one_out_of_bounds() {
        let probe = |n: u128, timeout: u64| {
            json!({"id":Uuid::from_u128(n),"kind":"tcp","target":"192.0.2.1","port":443,
                "interval_s":60,"timeout_s":timeout})
        };
        for (probes, accepted) in [
            ((0..100).map(|n| probe(n, 5)).collect::<Vec<_>>(), true),
            ((0..101).map(|n| probe(n, 5)).collect(), false),
            (vec![probe(1, 11)], false),
        ] {
            let mut speaks = true;
            let reply = heartbeat(base(), json!([]), &mut speaks, |_| {
                std::future::ready(Ok(json!({"probes":probes})))
            })
            .await;
            assert_eq!(reply.is_ok(), accepted);
        }
    }

    #[test]
    fn check_targets_come_only_from_a_managed_agent_file() {
        let c = |managed: bool, extra: Value| -> Result<Config> {
            let mut file = json!({
                "managed":managed,"id":"00000000-0000-4000-8000-000000000001",
                "origin":"https://tod.example.org","token_file":"/nonexistent/token",
                "state_dir":std::env::temp_dir()
            });
            file.as_object_mut()
                .unwrap()
                .extend(extra.as_object().unwrap().clone());
            Ok(serde_json::from_value(file)?)
        };
        let none = c(true, json!({})).unwrap();
        assert!(none.check_targets.is_empty());
        assert!(none.check_targets.capabilities().is_empty());
        let some =
            json!({"check_targets":{"networks":["192.0.2.0/24"],"names":["router.example.net"]}});
        let kinds = c(true, some.clone())
            .unwrap()
            .check_targets()
            .unwrap()
            .capabilities();
        assert!(
            ["dns", "http", "tcp"]
                .iter()
                .all(|kind| kinds.contains(kind))
        );
        assert!(c(false, some).unwrap().check_targets().is_err());
        assert!(c(true, json!({"check_targets":{"networks":["192.0.2.9/24"]}})).is_err());
        assert!(c(true, json!({"check_targets":{"allow":["192.0.2.0/24"]}})).is_err());
        // The server names checks. It has no field that names a target to approve.
        let tasks: Tasks = serde_json::from_value(json!({
            "check_targets":{"networks":["0.0.0.0/0"]},"probes":[]
        }))
        .unwrap();
        assert_eq!(
            serde_json::to_value(&tasks).unwrap(),
            json!({"targets":{},"checks":[],"interval":null,"probes":[]})
        );
    }

    /// With checks assigned and no new result, the agent makes no request
    /// between heartbeats. A result is sent once and not again.
    #[tokio::test]
    async fn nothing_is_sent_while_there_are_no_results() -> Result<()> {
        let mut q = Queue::open(Path::new(":memory:"), true)?;
        let mut runner = probe::Runner::new(Default::default(), true);
        let far = json!({"id":Uuid::from_u128(59),"kind":"tcp","target":"192.0.2.1","port":9,
            "interval_s":3600,"timeout_s":1});
        // Assigned, and not due for most of a minute.
        runner.assign(&[serde_json::from_value(far)?]);
        assert!(runner.active());
        let posts = RefCell::new(vec![]);
        let reply = RefCell::new(Ok(json!({"received":1,"inserted":1})));
        let post = |body: Value| {
            posts.borrow_mut().push(body);
            let reply = reply.replace(Ok(json!({"received":1,"inserted":1})));
            std::future::ready(reply)
        };
        for _ in 0..3 {
            store_probes(&mut runner, &mut q)?;
            assert!(flush(&q, post).await?);
        }
        assert!(posts.borrow().is_empty());

        q.enqueue("probes", json!({"state":"ok"}))?;
        // A reply that does not account for the request keeps the result for the next try.
        *reply.borrow_mut() = Ok(json!({"received":0}));
        assert!(!flush(&q, post).await?);
        assert!(flush(&q, post).await?);
        assert!(flush(&q, post).await?);
        assert_eq!(posts.borrow().len(), 2);
        assert_eq!(
            posts.borrow()[1],
            json!({"checks":[],"readings":[],"probes":[{"state":"ok"}]})
        );
        assert_eq!(q.counts()?, (0, 0));

        q.enqueue("probes", json!({"state":"ok"}))?;
        *reply.borrow_mut() = Err(Denied.into());
        assert!(flush(&q, post).await.unwrap_err().is::<Denied>());
        assert_eq!(q.counts()?.0, 1);
        Ok(())
    }

    #[tokio::test]
    async fn rows_leave_only_after_a_full_reply() -> Result<()> {
        let (_tmp, mut events) = queued(3)?;
        let bodies = RefCell::new(vec![]);
        for reply in [
            Err(anyhow::anyhow!("TOD returned 503")),
            Ok(json!({"received":2,"rejected":0})),
            Ok(json!({"received":3})),
            Ok(json!({"received":3,"rejected":4})),
        ] {
            let reply = RefCell::new(Some(reply));
            let done = deliver_events(&mut events, |body| {
                bodies.borrow_mut().push(body);
                std::future::ready(reply.borrow_mut().take().unwrap())
            })
            .await?;
            assert!(!done);
            assert_eq!(events.usage()?.0, 3);
        }
        let done = deliver_events(&mut events, |body| {
            bodies.borrow_mut().push(body);
            std::future::ready(Ok(json!({"received":3,"rejected":1})))
        })
        .await?;
        assert!(done);
        assert_eq!(events.usage()?, (0, 0));
        let bodies = bodies.into_inner();
        assert_eq!(bodies.len(), 5);
        assert!(bodies.iter().all(|b| b["events"] == bodies[0]["events"]));
        Ok(())
    }

    #[tokio::test]
    async fn one_tick_sends_a_bounded_number_of_batches() -> Result<()> {
        let (_tmp, mut events) = queued(4600)?;
        let sizes = RefCell::new(vec![]);
        let done = deliver_events(&mut events, |body| {
            let n = body["events"].as_array().unwrap().len();
            sizes.borrow_mut().push(n);
            std::future::ready(Ok(json!({"received":n,"rejected":0})))
        })
        .await?;
        assert!(!done);
        assert_eq!(*sizes.borrow(), [500; 8]);
        assert_eq!(events.usage()?.0, 600);
        Ok(())
    }

    #[tokio::test]
    async fn revocation_stops_delivery_and_keeps_rows() -> Result<()> {
        let (_tmp, mut events) = queued(1)?;
        let err = deliver_events(&mut events, |_| std::future::ready(Err(Denied.into())))
            .await
            .unwrap_err();
        assert!(err.is::<Denied>());
        assert_eq!(events.usage()?.0, 1);
        Ok(())
    }
}
