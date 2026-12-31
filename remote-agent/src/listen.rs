//! Optional UDP receipt for approved targets. Nothing here runs without `listen`.
use crate::queue::{Event, Events, Limits, MAX_DATAGRAM, new_id};
use anyhow::{Context, Result, ensure};
use std::{
    collections::{BTreeMap, HashSet},
    io::ErrorKind,
    net::{IpAddr, SocketAddr, UdpSocket},
    path::Path,
    sync::{
        Arc, RwLock,
        atomic::{AtomicBool, AtomicU64, AtomicUsize, Ordering::Relaxed},
        mpsc::{self, RecvTimeoutError, SyncSender},
    },
    thread::{self, JoinHandle},
    time::Duration,
};

/// Protocol name to one explicit local address. Empty means off.
pub type Listen = BTreeMap<String, SocketAddr>;
const PROTOCOLS: [&str; 3] = ["flow", "syslog", "trap"];
// Buffer short bursts through a disk flush without doubling the payload budget.
const WAITING: usize = 2048;
const WAITING_BYTES: usize = 8 << 20;
const WRITE_ROWS: usize = 256;

pub fn validate(listen: &Listen) -> Result<()> {
    for (name, addr) in listen {
        ensure!(PROTOCOLS.contains(&name.as_str()), "Unknown listener");
        ensure!(
            addr.port() != 0 && !addr.ip().is_unspecified() && !addr.ip().is_multicast(),
            "Listeners need one explicit local address and port"
        );
    }
    Ok(())
}

#[derive(Default)]
struct Shared {
    known: RwLock<HashSet<IpAddr>>,
    stop: AtomicBool,
    waiting_bytes: AtomicUsize,
    unknown: [AtomicU64; 3],
    overload: [AtomicU64; 3],
}

impl Shared {
    fn offer(&self, tx: &SyncSender<Event>, event: Event) -> bool {
        // Reserve before publishing. The reader and writer share only this count.
        let n = event.data.len();
        let used = self.waiting_bytes.fetch_add(n, Relaxed);
        if used + n <= WAITING_BYTES && tx.try_send(event).is_ok() {
            return true;
        }
        self.waiting_bytes.fetch_sub(n, Relaxed);
        false
    }

    fn release(&self, batch: &[Event]) {
        let n = batch.iter().map(|event| event.data.len()).sum();
        self.waiting_bytes.fetch_sub(n, Relaxed);
    }
}

/// Owns the sockets and their threads. Dropping it closes every listener.
pub struct Receiver {
    shared: Arc<Shared>,
    threads: Vec<JoinHandle<()>>,
    #[cfg(test)]
    pub local: BTreeMap<String, SocketAddr>,
}

/// Bind every configured address or none. Receipt runs on its own threads so
/// a flood cannot hold up polling.
pub fn start(listen: &Listen, path: &Path, limits: Limits) -> Result<Receiver> {
    ensure!(!listen.is_empty(), "No listener configured");
    let events = Events::open(path, limits)?;
    let shared = Arc::new(Shared::default());
    let (tx, rx) = mpsc::sync_channel(WAITING);
    let mut sockets = vec![];
    for (name, addr) in listen {
        let protocol = PROTOCOLS
            .iter()
            .position(|p| p == name)
            .context("Unknown listener")?;
        let socket = UdpSocket::bind(addr).with_context(|| format!("Cannot listen for {name}"))?;
        socket.set_read_timeout(Some(Duration::from_millis(250)))?;
        sockets.push((protocol, socket));
    }
    let mut receiver = Receiver {
        shared: shared.clone(),
        threads: vec![],
        #[cfg(test)]
        local: BTreeMap::new(),
    };
    for (protocol, socket) in sockets {
        #[cfg(test)]
        receiver
            .local
            .insert(PROTOCOLS[protocol].into(), socket.local_addr()?);
        let (shared, tx) = (shared.clone(), tx.clone());
        receiver
            .threads
            .push(thread::spawn(move || read(socket, protocol, &shared, tx)));
    }
    drop(tx);
    receiver
        .threads
        .push(thread::spawn(move || write(events, rx, &shared)));
    Ok(receiver)
}

impl Receiver {
    /// Replace the sender addresses the server currently approves.
    pub fn approve(&self, addresses: impl IntoIterator<Item = IpAddr>) {
        let next = addresses.into_iter().map(|ip| ip.to_canonical()).collect();
        if let Ok(mut known) = self.shared.known.write() {
            *known = next;
        }
    }
}
impl Drop for Receiver {
    fn drop(&mut self) {
        self.shared.stop.store(true, Relaxed);
        for t in self.threads.drain(..) {
            let _ = t.join();
        }
    }
}

// An extra byte reveals truncation, so an oversize datagram is counted, not stored.
fn read(socket: UdpSocket, protocol: usize, shared: &Shared, tx: SyncSender<Event>) {
    let mut buf = [0u8; MAX_DATAGRAM + 1];
    while !shared.stop.load(Relaxed) {
        let (n, peer) = match socket.recv_from(&mut buf) {
            Ok(received) => received,
            Err(e) => {
                if !matches!(e.kind(), ErrorKind::WouldBlock | ErrorKind::TimedOut) {
                    thread::sleep(Duration::from_millis(250));
                }
                continue;
            }
        };
        let address = peer.ip().to_canonical();
        if !shared.known.read().is_ok_and(|k| k.contains(&address)) {
            shared.unknown[protocol].fetch_add(1, Relaxed);
            continue;
        }
        let queued = new_id().is_ok_and(|id| {
            shared.offer(
                &tx,
                Event {
                    id,
                    protocol: PROTOCOLS[protocol],
                    address,
                    at: chrono::Utc::now().timestamp_micros(),
                    data: buf[..n].to_vec(),
                },
            )
        });
        if !queued {
            shared.overload[protocol].fetch_add(1, Relaxed);
        }
    }
}

// One transaction per batch, including up to two counts per protocol.
// Keep the reader atomics available while the disk is busy.
fn flush(events: &mut Events, batch: &[Event], shared: &Shared) -> bool {
    let mut counts = Vec::new();
    for (i, protocol) in PROTOCOLS.iter().enumerate() {
        for (reason, counter) in [
            ("unknown", &shared.unknown[i]),
            ("overload", &shared.overload[i]),
        ] {
            let n = counter.swap(0, Relaxed);
            if n > 0 {
                counts.push((reason, *protocol, counter, n));
            }
        }
    }
    if batch.is_empty() && counts.is_empty() {
        return true;
    }
    let losses = counts
        .iter()
        .map(|&(reason, protocol, _, n)| (reason, protocol, n as i64));
    if events.store_batch(batch, losses).is_ok() {
        return true;
    }
    // The transaction rolled back. Include newer drops and this failed batch.
    for (_, _, counter, n) in counts {
        counter.fetch_add(n, Relaxed);
    }
    for e in batch {
        if let Some(i) = PROTOCOLS.iter().position(|p| *p == e.protocol) {
            shared.overload[i].fetch_add(1, Relaxed);
        }
    }
    false
}

// The only writer of received rows. Ends after the last reader has gone.
fn write(mut events: Events, rx: mpsc::Receiver<Event>, shared: &Shared) {
    let mut batch = Vec::with_capacity(WRITE_ROWS);
    let mut failing = false;
    loop {
        let closed = match rx.recv_timeout(Duration::from_millis(100)) {
            Ok(event) => {
                batch.push(event);
                batch.extend(rx.try_iter().take(WRITE_ROWS - 1));
                shared.release(&batch);
                false
            }
            Err(RecvTimeoutError::Timeout) => false,
            Err(RecvTimeoutError::Disconnected) => true,
        };
        let ok = flush(&mut events, &batch, shared);
        batch.clear();
        if !ok && !failing {
            eprintln!("Event queue unavailable. Datagrams are counted and dropped.");
        }
        failing = !ok;
        if closed {
            return;
        }
        // Leave the file free between transactions so polling can write.
        thread::sleep(Duration::from_millis(10));
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::queue::{Events, Limits, Queue};
    use serde_json::json;
    use std::{
        net::UdpSocket,
        time::{Duration, Instant},
    };

    fn config(value: serde_json::Value) -> Result<Listen> {
        let listen: Listen = serde_json::from_value(value)?;
        validate(&listen)?;
        Ok(listen)
    }
    fn settle(events: &Events, want: impl Fn(i64) -> bool) -> i64 {
        let deadline = Instant::now() + Duration::from_secs(5);
        loop {
            let rows = events.usage().unwrap().0;
            if want(rows) || Instant::now() > deadline {
                return rows;
            }
            std::thread::sleep(Duration::from_millis(20));
        }
    }

    #[test]
    fn explicit_addresses_only() {
        assert!(config(json!({})).unwrap().is_empty());
        assert_eq!(
            config(json!({"syslog":"192.0.2.10:5514","trap":"[2001:db8::10]:5162","flow":"192.0.2.10:2055"}))
                .unwrap()
                .len(),
            3
        );
        for bad in [
            json!({"syslog":"0.0.0.0:5514"}),
            json!({"syslog":"[::]:5514"}),
            json!({"syslog":"192.0.2.10:0"}),
            json!({"syslog":"224.0.0.1:5514"}),
            json!({"netflow":"192.0.2.10:2055"}),
            json!({"syslog":"192.0.2.10"}),
        ] {
            assert!(config(bad.clone()).is_err(), "{bad}");
        }
    }

    #[test]
    fn stores_approved_senders_and_counts_the_rest() -> Result<()> {
        let tmp = tempfile::tempdir()?;
        let path = tmp.path().join("agent.db");
        let listen = Listen::from([("syslog".into(), "127.0.0.1:0".parse()?)]);
        let receiver = start(&listen, &path, Limits::default())?;
        let mut events = Events::open(&path, Limits::default())?;
        let to = receiver.local["syslog"];
        let client = UdpSocket::bind("127.0.0.1:0")?;

        // Fail closed before the server approves a target.
        client.send_to(b"early", to)?;
        receiver.approve(["192.0.2.1".parse()?]);
        client.send_to(b"other", to)?;
        let unknown = |events: &mut Events| -> Result<serde_json::Value> {
            Ok(events
                .batch(1)?
                .map(|b| b.body["report"]["unknown"].clone())
                .unwrap_or(json!(0)))
        };
        let deadline = Instant::now() + Duration::from_secs(5);
        while Instant::now() < deadline && events.pending_unknown()? < 2 {
            std::thread::sleep(Duration::from_millis(20));
        }
        assert_eq!(events.usage()?, (0, 0));
        assert_eq!(unknown(&mut events)?, 2);

        receiver.approve(["127.0.0.1".parse()?]);
        client.send_to(b"<13>fixture", to)?;
        client.send_to(&vec![b'x'; crate::queue::MAX_DATAGRAM + 100], to)?;
        assert_eq!(settle(&events, |rows| rows == 1), 1);
        drop(receiver);
        let b = events.batch(2)?.unwrap();
        assert_eq!(b.body["events"].as_array().unwrap().len(), 1);
        assert_eq!(b.body["events"][0]["protocol"], "syslog");
        assert_eq!(b.body["events"][0]["address"], "127.0.0.1");
        assert_eq!(b.body["events"][0]["data"], "PDEzPmZpeHR1cmU=");
        // The socket is closed once the receiver is dropped.
        assert!(UdpSocket::bind(to).is_ok());
        Ok(())
    }

    fn event(size: usize, at: i64) -> Event {
        Event {
            id: new_id().unwrap(),
            protocol: "syslog",
            address: "127.0.0.1".parse().unwrap(),
            at,
            data: vec![0; size],
        }
    }

    #[test]
    fn failed_flush_returns_all_losses_to_the_next_report() -> Result<()> {
        let tmp = tempfile::tempdir()?;
        let path = tmp.path().join("agent.db");
        let mut events = Events::open(&path, Limits::default())?;
        let other = rusqlite::Connection::open(&path)?;
        let shared = Shared::default();
        shared.unknown[0].store(3, Relaxed);
        shared.overload[2].store(5, Relaxed);
        other.execute_batch(
            "CREATE TRIGGER reject_event BEFORE INSERT ON events
             BEGIN SELECT RAISE(ABORT,'unavailable'); END;",
        )?;
        assert!(!flush(&mut events, &[event(40, 1)], &shared));
        assert_eq!(events.pending_lost()?, 0);
        assert_eq!(events.pending_unknown()?, 0);
        shared.unknown[1].fetch_add(1, Relaxed);
        other.execute_batch("DROP TRIGGER reject_event")?;
        assert!(flush(&mut events, &[], &shared));
        assert!(flush(&mut events, &[], &shared));
        assert_eq!(events.usage()?, (0, 0));
        assert_eq!(events.pending_lost()?, 6);
        assert_eq!(events.pending_unknown()?, 4);
        Ok(())
    }

    #[test]
    fn small_burst_fits_while_the_writer_is_busy() {
        let shared = Shared::default();
        let (tx, rx) = mpsc::sync_channel(WAITING);
        for i in 0..2048 {
            assert!(shared.offer(&tx, event(200, i)), "dropped row {i}");
        }
        assert!(!shared.offer(&tx, event(1, 2048)));
        assert_eq!(shared.waiting_bytes.load(Relaxed), 2048 * 200);
        let batch: Vec<_> = rx.try_iter().collect();
        assert!(batch.iter().map(|e| e.at).eq(0..2048));
        shared.release(&batch);
        drop(rx);
        assert!(!shared.offer(&tx, event(100, 2049)));
        assert_eq!(shared.waiting_bytes.load(Relaxed), 0);
    }

    #[test]
    fn listeners_share_one_eight_mib_payload_budget() {
        let shared = Shared::default();
        let (tx, rx) = mpsc::sync_channel(WAITING);
        std::thread::scope(|scope| {
            for _ in 0..3 {
                scope.spawn(|| {
                    for i in 0..512 {
                        shared.offer(&tx, event(MAX_DATAGRAM, i));
                    }
                });
            }
        });
        let batch: Vec<_> = rx.try_iter().collect();
        assert_eq!(batch.len() * MAX_DATAGRAM, 8 << 20);
        assert!(!shared.offer(&tx, event(1, 0)));
        shared.release(&batch);
        assert!(shared.offer(&tx, event(1, 1)));
        assert_eq!(shared.waiting_bytes.load(Relaxed), 1);
    }

    #[test]
    fn polling_queue_stays_responsive_during_a_flood() -> Result<()> {
        let tmp = tempfile::tempdir()?;
        let path = tmp.path().join("agent.db");
        let listen = Listen::from([("syslog".into(), "127.0.0.1:0".parse()?)]);
        let limits = || Limits {
            rows: 2000,
            bytes: 1 << 20,
        };
        let receiver = start(&listen, &path, limits())?;
        receiver.approve(["127.0.0.1".parse()?]);
        let to = receiver.local["syslog"];
        let flood = std::thread::spawn(move || -> std::io::Result<u64> {
            let client = UdpSocket::bind("127.0.0.1:0")?;
            let (line, mut sent) = ([b'x'; 200], 0);
            let until = Instant::now() + Duration::from_millis(800);
            while Instant::now() < until {
                // A full local buffer is ordinary UDP loss, not a test failure.
                sent += client.send_to(&line, to).is_ok() as u64;
            }
            Ok(sent)
        });
        let mut q = Queue::open(&path, true)?;
        let mut slowest = Duration::ZERO;
        for i in 0..20 {
            let started = Instant::now();
            q.enqueue("readings", json!({"i":i}))?;
            slowest = slowest.max(started.elapsed());
            std::thread::sleep(Duration::from_millis(40));
        }
        let sent = flood.join().unwrap()?;
        drop(receiver);
        let events = Events::open(&path, limits())?;
        let (rows, bytes) = events.usage()?;
        let lost = events.pending_lost()?;
        println!("flood sent={sent} queued={rows} counted_lost={lost} slowest_enqueue={slowest:?}");
        assert_eq!(q.counts()?, (20, 0));
        assert!(slowest < Duration::from_secs(2), "{slowest:?}");
        assert!(sent > 2000 && rows == 2000 && bytes == 2000 * 200);
        assert!(lost > 0 && rows + lost <= sent as i64);
        Ok(())
    }
}
