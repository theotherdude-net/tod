//! SQLite schema and JSON envelopes are shared with the original collector.
use super::Tasks;
use anyhow::{Context, Result};
use base64::{Engine, engine::general_purpose::STANDARD};
use rusqlite::{Connection, Transaction, params};
use serde_json::{Value, json};
use std::{collections::BTreeMap, net::IpAddr, path::Path};
use uuid::Uuid;

#[derive(Clone, Copy, serde::Deserialize)]
#[serde(default, deny_unknown_fields)]
pub struct Buffer {
    hours: i64,
    max_mib: i64,
    max_records: i64,
}

impl Default for Buffer {
    fn default() -> Self {
        Self {
            hours: 24,
            max_mib: 256,
            max_records: 4_000_000,
        }
    }
}

impl Buffer {
    pub fn validate(self) -> Result<()> {
        anyhow::ensure!(
            (1..=168).contains(&self.hours),
            "offline_buffer.hours must be 1–168"
        );
        anyhow::ensure!(
            (1..=4096).contains(&self.max_mib),
            "offline_buffer.max_mib must be 1–4096"
        );
        anyhow::ensure!(
            (1..=4_000_000).contains(&self.max_records),
            "offline_buffer.max_records must be 1–4000000"
        );
        Ok(())
    }
}

pub struct Queue {
    db: Connection,
    table: &'static str,
    buffer: Buffer,
    max_pages: i64,
    pages: std::cell::Cell<i64>,
    rows: std::cell::Cell<i64>,
}

fn used_pages(db: &Connection) -> Result<i64> {
    Ok(db.query_row(
        "SELECT page_count - freelist_count FROM pragma_page_count, pragma_freelist_count",
        [],
        |r| r.get(0),
    )?)
}

// The UDP writer leaves 10 ms between batches. On Windows a lock retry
// needs to fit in that gap. Keep rusqlite's five-second budget per lock.
// SQLite calls this synchronously on the waiting thread, starting at zero.
#[cfg(any(windows, test))]
fn wait_for_poll_lock(attempt: i32) -> bool {
    use std::{
        cell::Cell,
        time::{Duration, Instant},
    };
    thread_local! { static START: Cell<Instant> = Cell::new(Instant::now()); }
    if attempt == 0 {
        START.set(Instant::now());
    }
    let Some(left) = Duration::from_secs(5).checked_sub(START.get().elapsed()) else {
        return false;
    };
    std::thread::sleep(left.min(Duration::from_millis(4)));
    true
}

impl Queue {
    #[cfg(test)]
    pub fn open(path: &Path, managed: bool) -> Result<Self> {
        Self::configured(path, managed, Buffer::default())
    }

    pub fn configured(path: &Path, managed: bool, buffer: Buffer) -> Result<Self> {
        buffer.validate()?;
        let mut db = Connection::open(path)?;
        #[cfg(windows)]
        db.busy_handler(Some(wait_for_poll_lock))?;
        let table = if managed { "pending" } else { "queue" };
        let tx = db.transaction()?;
        tx.execute_batch(&format!("CREATE TABLE IF NOT EXISTS {table}(id INTEGER PRIMARY KEY,body TEXT,added INTEGER NOT NULL DEFAULT 0);
            CREATE TABLE IF NOT EXISTS metadata(id INTEGER PRIMARY KEY,tasks TEXT,dropped INTEGER DEFAULT 0);
            INSERT OR IGNORE INTO metadata(id,tasks) VALUES(1,'{{}}');"))?;
        if !tx.query_row(
            "SELECT EXISTS(SELECT 1 FROM pragma_table_info(?) WHERE name='added')",
            [table],
            |r| r.get::<_, bool>(0),
        )? {
            tx.execute_batch(&format!(
                "ALTER TABLE {table} ADD COLUMN added INTEGER NOT NULL DEFAULT 0"
            ))?;
        }
        tx.execute_batch(&format!(
            "CREATE INDEX IF NOT EXISTS {table}_age ON {table}(added);
            UPDATE {table} SET added=unixepoch() WHERE added=0"
        ))?;
        let pages: i64 = tx.query_row(
            "SELECT sum(pageno) FROM dbstat WHERE aggregate=TRUE AND name IN (?1,?1||'_age')",
            [table],
            |r| r.get(0),
        )?;
        let rows: i64 = tx.query_row(&format!("SELECT count(*) FROM {table}"), [], |r| r.get(0))?;
        let size: i64 = tx.query_row("PRAGMA page_size", [], |r| r.get(0))?;
        tx.commit()?;
        let q = Self {
            db,
            table,
            buffer,
            max_pages: (buffer.max_mib << 20) / size,
            pages: pages.into(),
            rows: rows.into(),
        };
        q.expire()?;
        Ok(q)
    }

    // The process lock gives us one polling writer. An immediate transaction excludes
    // event writes while measuring the polling table and index's change in page use.
    fn edit(&self, change: impl FnOnce(&Transaction) -> Result<(i64, i64)>) -> Result<()> {
        let t = self.table;
        let tx = Transaction::new_unchecked(&self.db, rusqlite::TransactionBehavior::Immediate)?;
        let base = used_pages(&tx)? - self.pages.get();
        let (delta, mut lost) = change(&tx)?;
        let mut rows = self.rows.get() + delta;
        let mut pages = used_pages(&tx)? - base;
        while rows > self.buffer.max_records || pages > self.max_pages {
            let n = tx.execute(
                &format!("DELETE FROM {t} WHERE id IN (SELECT id FROM {t} ORDER BY id LIMIT ?)"),
                [(rows - self.buffer.max_records).max(1)],
            )? as i64;
            anyhow::ensure!(n > 0, "Polling queue cannot fit in configured storage");
            rows -= n;
            lost += n;
            pages = used_pages(&tx)? - base;
        }
        if lost > 0 {
            tx.execute(
                "UPDATE metadata SET dropped=min(dropped+?,2147483647) WHERE id=1",
                [lost],
            )?;
        }
        tx.commit()?;
        self.pages.set(pages);
        self.rows.set(rows);
        Ok(())
    }

    pub fn expire(&self) -> Result<()> {
        self.edit(|tx| {
            let n = tx.execute(
                &format!("DELETE FROM {} WHERE added <= unixepoch()-?", self.table),
                [self.buffer.hours * 3600],
            )? as i64;
            Ok((-n, n))
        })
    }

    pub fn counts(&self) -> Result<(u32, u32)> {
        Ok((
            self.rows.get() as u32,
            self.db
                .query_row("SELECT dropped FROM metadata WHERE id=1", [], |r| r.get(0))?,
        ))
    }
    pub fn remember(&self, tasks: &Tasks) -> Result<()> {
        self.db.execute(
            "UPDATE metadata SET tasks=? WHERE id=1",
            [serde_json::to_string(tasks)?],
        )?;
        Ok(())
    }
    pub fn tasks(&self) -> Result<Tasks> {
        let s: String = self
            .db
            .query_row("SELECT tasks FROM metadata WHERE id=1", [], |r| r.get(0))?;
        Ok(serde_json::from_str(&s)?)
    }
    pub fn enqueue(&mut self, kind: &str, data: Value) -> Result<()> {
        let t = self.table;
        let value = if t == "pending" {
            json!([kind, data])
        } else {
            data
        };
        self.edit(|tx| {
            tx.execute(
                &format!("INSERT INTO {t}(body,added) VALUES(?,unixepoch())"),
                [value.to_string()],
            )?;
            Ok((1, 0))
        })
    }
    pub fn batch(&self) -> Result<Option<(i64, usize, Value)>> {
        let mut stmt = self.db.prepare(&format!(
            "SELECT id,body FROM {} ORDER BY id LIMIT 3",
            self.table
        ))?;
        let mut rows = stmt.query([])?;
        let mut checks = vec![];
        let mut readings = vec![];
        let mut probes = vec![];
        let mut id = 0;
        while let Some(row) = rows.next()? {
            id = row.get(0)?;
            let data: String = row.get(1)?;
            if self.table == "pending" {
                let (kind, record): (String, Value) = serde_json::from_str(&data)?;
                match kind.as_str() {
                    "checks" => checks.push(record),
                    "readings" => readings.push(record),
                    "probes" => probes.push(record),
                    _ => anyhow::bail!("Unknown queue entry"),
                }
            } else {
                checks.push(serde_json::from_str(&data)?)
            }
        }
        let count = checks.len() + readings.len() + probes.len();
        if count == 0 {
            return Ok(None);
        }
        let body = if self.table == "pending" {
            let mut body = json!({"checks":checks,"readings":readings});
            // An older server rejects a key it does not know, so send it only with results.
            if !probes.is_empty() {
                body["probes"] = json!(probes);
            }
            body
        } else {
            json!(checks)
        };
        Ok(Some((id, count, body)))
    }
    pub fn ack(&self, id: i64) -> Result<()> {
        self.edit(|tx| {
            let n = tx.execute(&format!("DELETE FROM {} WHERE id<=?", self.table), [id])?;
            Ok((-(n as i64), 0))
        })
    }
    /// Count results that were lost before they reached the queue.
    pub fn lose(&self, n: u64) -> Result<()> {
        self.db.execute(
            "UPDATE metadata SET dropped=min(dropped+?,2147483647) WHERE id=1",
            [n.min(i32::MAX as u64) as i64],
        )?;
        Ok(())
    }
    /// Drop waiting service check results and count them. A server that no
    /// longer lists service checks would reject them and hold up everything behind.
    pub fn forget_probes(&self) -> Result<()> {
        self.edit(|tx| {
            let n = tx.execute(
                &format!(
                    r#"DELETE FROM {} WHERE body LIKE '["probes",%'"#,
                    self.table
                ),
                [],
            )? as i64;
            Ok((-n, n))
        })
    }
}

pub const MAX_DATAGRAM: usize = 8192;
const BATCH_ROWS: usize = 500;
// Leaves room for the report inside the 512 KiB request envelope.
const BATCH_BYTES: usize = 500 * 1024;
// JSON keys, identity, address and time around the encoded datagram.
const RECORD_OVERHEAD: usize = 192;

pub fn new_id() -> Result<Uuid> {
    let mut bytes = [0u8; 16];
    getrandom::fill(&mut bytes).map_err(|_| anyhow::anyhow!("Random source unavailable"))?;
    Ok(uuid::Builder::from_random_bytes(bytes).into_uuid())
}

/// One datagram. The identity and time are fixed at receipt and never change on retry.
pub struct Event {
    pub id: Uuid,
    pub protocol: &'static str,
    pub address: IpAddr,
    /// Microseconds since the Unix epoch, UTC.
    pub at: i64,
    pub data: Vec<u8>,
}

pub struct Limits {
    pub rows: i64,
    pub bytes: i64,
}
impl Default for Limits {
    fn default() -> Self {
        Self {
            rows: 50_000,
            bytes: 64 << 20,
        }
    }
}

pub struct Batch {
    pub body: Value,
    report: bool,
    last: i64,
    rows: BTreeMap<String, i64>,
}

/// Received datagrams awaiting delivery. Lives in the agent file beside the
/// polling queue and is created only when a listener is configured.
pub struct Events {
    db: Connection,
    limits: Limits,
}

fn add(tx: &Transaction, reason: &str, protocol: &str, n: i64) -> Result<()> {
    tx.execute(
        "INSERT INTO event_counts(reason,protocol,count) VALUES(?1,?2,max(?3,0))
         ON CONFLICT DO UPDATE SET count=max(count+?3,0)",
        params![reason, protocol, n],
    )?;
    Ok(())
}

impl Events {
    pub fn open(path: &Path, limits: Limits) -> Result<Self> {
        let db = Connection::open(path)?;
        db.execute_batch(
            "CREATE TABLE IF NOT EXISTS events(seq INTEGER PRIMARY KEY AUTOINCREMENT,
               id TEXT NOT NULL,protocol TEXT NOT NULL,address TEXT NOT NULL,at INTEGER NOT NULL,data BLOB NOT NULL);
             CREATE TABLE IF NOT EXISTS event_counts(reason TEXT NOT NULL,protocol TEXT NOT NULL,
               count INTEGER NOT NULL,PRIMARY KEY(reason,protocol)) WITHOUT ROWID;
             CREATE TABLE IF NOT EXISTS event_state(id INTEGER PRIMARY KEY CHECK(id=1),
               rows INTEGER NOT NULL DEFAULT 0,bytes INTEGER NOT NULL DEFAULT 0,since INTEGER,report TEXT);
             INSERT OR IGNORE INTO event_state(id) VALUES(1);",
        )?;
        Ok(Self { db, limits })
    }

    #[cfg(test)]
    pub fn count(&mut self, reason: &str, protocol: &str, n: i64) -> Result<()> {
        self.store_batch(&[], [(reason, protocol, n)])
    }

    #[cfg(test)]
    pub fn store(&mut self, events: &[Event]) -> Result<()> {
        self.store_batch(events, [])
    }

    /// Commit preceding drops and received rows together, then enforce both
    /// storage limits before the new batch becomes visible.
    pub fn store_batch<'a>(
        &mut self,
        events: &[Event],
        losses: impl IntoIterator<Item = (&'a str, &'a str, i64)>,
    ) -> Result<()> {
        let tx = self.db.transaction()?;
        for (reason, protocol, n) in losses {
            add(&tx, reason, protocol, n)?;
        }
        if events.is_empty() {
            return Ok(tx.commit()?);
        }
        let (mut rows, mut bytes) = (0, 0);
        for e in events {
            if e.data.len() > MAX_DATAGRAM {
                add(&tx, "oversize", e.protocol, 1)?;
                continue;
            }
            tx.prepare_cached("INSERT INTO events(id,protocol,address,at,data) VALUES(?,?,?,?,?)")?
                .execute(params![
                    e.id.to_string(),
                    e.protocol,
                    e.address.to_string(),
                    e.at,
                    e.data
                ])?;
            rows += 1;
            bytes += e.data.len() as i64;
        }
        let (rows, bytes): (i64, i64) = tx.query_row(
            "UPDATE event_state SET rows=rows+?,bytes=bytes+? RETURNING rows,bytes",
            [rows, bytes],
            |r| Ok((r.get(0)?, r.get(1)?)),
        )?;
        let (mut extra, mut over) = (rows - self.limits.rows, bytes - self.limits.bytes);
        if extra > 0 || over > 0 {
            let mut evicted = BTreeMap::<String, i64>::new();
            let (mut last, mut freed) = (0, 0);
            {
                let mut stmt =
                    tx.prepare("SELECT seq,protocol,length(data) FROM events ORDER BY seq")?;
                let mut oldest = stmt.query([])?;
                while extra > 0 || over > 0 {
                    let row = oldest.next()?.context("Event accounting mismatch")?;
                    let size: i64 = row.get(2)?;
                    last = row.get(0)?;
                    *evicted.entry(row.get(1)?).or_default() += 1;
                    freed += size;
                    extra -= 1;
                    over -= size;
                }
            }
            tx.execute("DELETE FROM events WHERE seq<=?", [last])?;
            tx.execute(
                "UPDATE event_state SET rows=rows-?,bytes=bytes-?",
                [evicted.values().sum::<i64>(), freed],
            )?;
            for (protocol, n) in evicted {
                add(&tx, "overflow", &protocol, n)?;
            }
        }
        Ok(tx.commit()?)
    }

    /// The oldest undelivered rows and any loss report. An unacknowledged
    /// report is repeated unchanged so the server can recognize the retry.
    pub fn batch(&mut self, now: i64) -> Result<Option<Batch>> {
        let tx = self.db.transaction()?;
        let (since, pending): (Option<i64>, Option<String>) =
            tx.query_row("SELECT since,report FROM event_state", [], |r| {
                Ok((r.get(0)?, r.get(1)?))
            })?;
        let report = match pending {
            Some(text) => Some(serde_json::from_str::<Value>(&text)?),
            None => {
                let (mut lost, mut unknown) = (vec![], 0i64);
                {
                    let mut stmt = tx.prepare(
                        "SELECT protocol,reason,count FROM event_counts WHERE count>0 ORDER BY protocol,reason",
                    )?;
                    let mut rows = stmt.query([])?;
                    while let Some(row) = rows.next()? {
                        let (protocol, reason, count): (String, String, i64) =
                            (row.get(0)?, row.get(1)?, row.get(2)?);
                        if reason == "unknown" {
                            unknown += count;
                        } else {
                            lost.push(json!({"protocol":protocol,"reason":reason,"count":count}));
                        }
                    }
                }
                if lost.is_empty() && unknown == 0 {
                    None
                } else {
                    let report = json!({"id":new_id()?,"since":time(since.unwrap_or(now))?,
                        "until":time(now)?,"lost":lost,"unknown":unknown});
                    tx.execute("DELETE FROM event_counts", [])?;
                    tx.execute(
                        "UPDATE event_state SET since=?,report=?",
                        params![now, report.to_string()],
                    )?;
                    Some(report)
                }
            }
        };
        let (mut events, mut rows, mut last, mut size) = (vec![], BTreeMap::new(), 0, 0);
        {
            let mut stmt = tx.prepare(&format!(
                "SELECT seq,id,protocol,address,at,data FROM events ORDER BY seq LIMIT {BATCH_ROWS}"
            ))?;
            let mut oldest = stmt.query([])?;
            while let Some(row) = oldest.next()? {
                let data: Vec<u8> = row.get(5)?;
                size += data.len().div_ceil(3) * 4 + RECORD_OVERHEAD;
                if size > BATCH_BYTES {
                    break;
                }
                last = row.get(0)?;
                let protocol: String = row.get(2)?;
                events.push(json!({"id":row.get::<_,String>(1)?,"protocol":protocol,
                    "address":row.get::<_,String>(3)?,"at":time(row.get(4)?)?,"data":STANDARD.encode(data)}));
                *rows.entry(protocol).or_default() += 1;
            }
        }
        tx.commit()?;
        if events.is_empty() && report.is_none() {
            return Ok(None);
        }
        let mut body = json!({"events":events});
        let report = report.map(|r| body["report"] = r).is_some();
        Ok(Some(Batch {
            body,
            report,
            last,
            rows,
        }))
    }

    /// Call only after the server confirmed the whole request.
    pub fn ack(&mut self, batch: &Batch) -> Result<()> {
        let tx = self.db.transaction()?;
        if batch.report {
            tx.execute("UPDATE event_state SET report=NULL", [])?;
        }
        // Rows evicted while the request was in flight were delivered after
        // all. Take them back out of the overflow count.
        let mut missing = batch.rows.clone();
        let (mut rows, mut bytes) = (0, 0);
        {
            let mut stmt = tx.prepare(
                "SELECT protocol,count(*),sum(length(data)) FROM events WHERE seq<=? GROUP BY protocol",
            )?;
            let mut kept = stmt.query([batch.last])?;
            while let Some(row) = kept.next()? {
                let n: i64 = row.get(1)?;
                *missing.entry(row.get(0)?).or_default() -= n;
                rows += n;
                bytes += row.get::<_, i64>(2)?;
            }
        }
        for (protocol, n) in missing {
            if n > 0 {
                add(&tx, "overflow", &protocol, -n)?;
            }
        }
        tx.execute("DELETE FROM events WHERE seq<=?", [batch.last])?;
        tx.execute(
            "UPDATE event_state SET rows=rows-?,bytes=bytes-?",
            [rows, bytes],
        )?;
        Ok(tx.commit()?)
    }
}

#[cfg(test)]
impl Events {
    /// Queued rows and datagram bytes.
    pub fn usage(&self) -> Result<(i64, i64)> {
        Ok(self
            .db
            .query_row("SELECT rows,bytes FROM event_state", [], |r| {
                Ok((r.get(0)?, r.get(1)?))
            })?)
    }
    fn pending(&self, filter: &str) -> Result<i64> {
        Ok(self.db.query_row(
            &format!(
                "SELECT coalesce(sum(count),0) FROM event_counts WHERE reason{filter}'unknown'"
            ),
            [],
            |r| r.get(0),
        )?)
    }
    pub fn pending_unknown(&self) -> Result<i64> {
        self.pending("=")
    }
    pub fn pending_lost(&self) -> Result<i64> {
        self.pending("<>")
    }
}

fn time(micros: i64) -> Result<String> {
    Ok(chrono::DateTime::from_timestamp_micros(micros)
        .context("Invalid receipt time")?
        .to_rfc3339_opts(chrono::SecondsFormat::Micros, true))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn polling_lock_expires_then_retries_without_replaying_a_write() -> Result<()> {
        use std::time::{Duration, Instant};
        let tmp = tempfile::tempdir()?;
        let path = tmp.path().join("agent.db");
        let mut q = Queue::open(&path, true)?;
        #[cfg(not(windows))]
        q.db.busy_handler(Some(wait_for_poll_lock))?;
        let other = Connection::open(&path)?;
        other.execute_batch("BEGIN IMMEDIATE")?;
        let started = Instant::now();
        let error = q.enqueue("readings", json!({"i":1})).unwrap_err();
        assert_eq!(
            error
                .downcast_ref::<rusqlite::Error>()
                .and_then(|e| e.sqlite_error_code()),
            Some(rusqlite::ErrorCode::DatabaseBusy)
        );
        assert!(started.elapsed() >= Duration::from_secs(5));
        assert_eq!(q.counts()?, (0, 0));
        let release = std::thread::spawn(move || {
            std::thread::sleep(Duration::from_millis(40));
            other.execute_batch("ROLLBACK")
        });
        q.enqueue("readings", json!({"i":2}))?;
        release.join().unwrap()?;
        drop(q);
        let q = Queue::open(&path, true)?;
        assert_eq!(q.counts()?, (1, 0));
        assert_eq!(q.batch()?.unwrap().2["readings"], json!([{"i":2}]));
        Ok(())
    }

    #[test]
    fn day_at_one_hundred_devices_per_minute_fits() -> Result<()> {
        let tmp = tempfile::tempdir()?;
        let path = tmp.path().join("agent.db");
        let q = Queue::open(&path, true)?;
        let body = json!(["readings", {
            "device":"00000000-0000-4000-8000-000000000001",
            "address":"192.0.2.1","at":"2026-12-27T12:00:00Z","uptime_ticks":123,
            "interfaces":[{"name":"ether1","rx":123456789,"tx":987654321}]
        }]);
        // Seed the previous 1,439 minutes, then append the final polling round normally.
        q.db.execute(
            "WITH RECURSIVE history(i) AS (
            VALUES(1) UNION ALL SELECT i+1 FROM history WHERE i<143900)
            INSERT INTO pending(body,added) SELECT ?,unixepoch()-60*((i-1)/100+1) FROM history",
            [body.to_string()],
        )?;
        drop(q);
        let mut q = Queue::open(&path, true)?;
        for _ in 0..100 {
            q.enqueue("readings", body[1].clone())?;
        }
        assert_eq!(q.counts()?, (144000, 0));
        println!("144000 buffered readings: {} bytes", path.metadata()?.len());
        assert!(path.metadata()?.len() < 256 << 20);
        Ok(())
    }

    #[test]
    fn offline_age_storage_and_restart() -> Result<()> {
        for managed in [true, false] {
            let tmp = tempfile::tempdir()?;
            let path = tmp.path().join("agent.db");
            let limits: Buffer = serde_json::from_value(json!({"hours":1,"max_mib":1}))?;
            let mut q = Queue::configured(&path, managed, limits)?;
            q.enqueue("checks", json!({"old":true}))?;
            q.db.execute(
                &format!("UPDATE {} SET added=unixepoch()-3601", q.table),
                [],
            )?;
            q.enqueue("checks", json!({"recent":true}))?;
            q.expire()?;
            assert_eq!(q.counts()?, (1, 1));
            let (id, _, _) = q.batch()?.unwrap();
            q.ack(id)?;
            for i in 0..150 {
                q.enqueue("checks", json!({"n":i,"value":"x".repeat(12000)}))?;
            }
            let (rows, dropped) = q.counts()?;
            assert!(rows > 0 && rows < 150);
            assert_eq!(rows + dropped, 151);
            let pages = q.pages.get();
            assert!(pages <= q.max_pages);
            drop(q);
            let q = Queue::configured(&path, managed, limits)?;
            assert_eq!(q.pages.get(), pages);
            assert_eq!(q.counts()?, (rows, dropped));
            let b = q.batch()?.unwrap().2;
            assert_eq!(if managed { &b["checks"] } else { &b }[0]["n"], 150 - rows);
        }
        Ok(())
    }

    #[test]
    fn offline_settings_are_bounded() {
        for bad in [
            json!({"hours":0}),
            json!({"hours":169}),
            json!({"max_mib":0}),
            json!({"max_mib":4097}),
            json!({"max_records":0}),
            json!({"max_records":4000001}),
        ] {
            assert!(
                serde_json::from_value::<Buffer>(bad)
                    .unwrap()
                    .validate()
                    .is_err()
            );
        }
        assert!(serde_json::from_value::<Buffer>(json!({"typo":1})).is_err());
    }

    #[test]
    fn hour_outage_survives_restart_and_replays_in_order() -> Result<()> {
        let tmp = tempfile::tempdir()?;
        let path = tmp.path().join("poll.db");
        let mut q = Queue::open(&path, true)?;
        q.db.execute_batch("PRAGMA synchronous=OFF;")?;
        for i in 0..6000 {
            q.enqueue("readings", json!({"sample":i}))?;
        }
        drop(q);
        let q = Queue::open(&path, true)?;
        assert_eq!(q.counts()?, (6000, 0));
        q.db.execute_batch("PRAGMA synchronous=OFF;")?;
        for i in (0..6000).step_by(3) {
            let (id, n, body) = q.batch()?.unwrap();
            assert_eq!(n, 3);
            assert_eq!(body["readings"][0]["sample"], i);
            assert_eq!(body["readings"][2]["sample"], i + 2);
            q.ack(id)?;
        }
        assert_eq!(q.counts()?, (0, 0));
        Ok(())
    }

    #[test]
    fn resume_python_queue() -> Result<()> {
        let tmp = tempfile::tempdir()?;
        let path = tmp.path().join("agent.db");
        Connection::open(&path)?.execute_batch(
            r#"
            CREATE TABLE pending(id INTEGER PRIMARY KEY,body TEXT);
            CREATE TABLE metadata(id INTEGER PRIMARY KEY,tasks TEXT,dropped INTEGER DEFAULT 0);
            INSERT INTO metadata VALUES(1,'{"checks":["ping"],"interval":45}',7);
            INSERT INTO pending VALUES(42,'["checks", {"name":"ping"}]');
            INSERT INTO pending VALUES(43,'["readings", {"uptime":123}]');
        "#,
        )?;
        let q = Queue::open(&path, true)?;
        assert_eq!(q.tasks()?.checks, ["ping"]);
        assert_eq!(q.tasks()?.interval, Some(45));
        assert_eq!(q.counts()?, (2, 7));
        let (id, count, body) = q.batch()?.unwrap();
        assert_eq!((id, count), (43, 2));
        assert_eq!(
            body,
            json!({"checks":[{"name":"ping"}],"readings":[{"uptime":123}]})
        );
        q.ack(id)?;
        assert_eq!(q.counts()?, (0, 7));
        Ok(())
    }
    #[test]
    fn service_check_results_share_the_polling_queue() -> Result<()> {
        let mut q = Queue::open(Path::new(":memory:"), true)?;
        q.enqueue("readings", json!({"uptime":1}))?;
        // Without results the request is the one an older server accepts.
        assert_eq!(
            q.batch()?.unwrap().2,
            json!({"checks":[],"readings":[{"uptime":1}]})
        );
        q.enqueue("probes", json!({"state":"ok"}))?;
        q.enqueue(
            "probes",
            json!({"state":"fail","detail":{"reason":"[\"probes\","}}),
        )?;
        q.enqueue("checks", json!(["probes", 1]))?;
        let (id, n, body) = q.batch()?.unwrap();
        assert_eq!(n, 3);
        assert_eq!(body["probes"][0], json!({"state":"ok"}));
        assert_eq!(body["probes"].as_array().unwrap().len(), 2);
        q.buffer.max_records = 2000;
        for i in 0..2000 {
            q.enqueue("probes", json!({"i":i}))?;
        }
        assert_eq!(q.counts()?, (2000, 4));
        q.ack(id)?;
        q.enqueue("checks", json!(["probes", 1]))?;
        q.enqueue("readings", json!({"uptime":2}))?;
        q.lose(5)?;
        assert_eq!(q.counts()?, (2000, 11));
        // An older server takes none of them: only they go, and they are counted.
        q.forget_probes()?;
        assert_eq!(q.counts()?, (2, 2009));
        assert_eq!(
            q.batch()?.unwrap().2,
            json!({"checks":[["probes", 1]],"readings":[{"uptime":2}]})
        );
        q.lose(u64::MAX)?;
        assert_eq!(q.counts()?.1, 2147483647);
        Ok(())
    }
    #[test]
    fn legacy_and_managed() {
        for managed in [false, true] {
            let mut q = Queue::open(Path::new(":memory:"), managed).unwrap();
            q.buffer.max_records = 2000;
            for i in 0..2001 {
                q.enqueue("checks", json!({"i":i})).unwrap();
            }
            assert_eq!(q.counts().unwrap(), (2000, 1));
            let (id, n, b) = q.batch().unwrap().unwrap();
            assert_eq!(n, 3);
            assert_eq!(if managed { &b["checks"] } else { &b }[0]["i"], 1);
            assert_eq!(q.batch().unwrap().unwrap().2, b);
            q.ack(id).unwrap();
            assert_eq!(q.counts().unwrap(), (1997, 1));
        }
    }

    fn event(protocol: &'static str, n: usize) -> Event {
        Event {
            id: new_id().unwrap(),
            protocol,
            address: "192.0.2.10".parse().unwrap(),
            at: 1_798_000_000_000_000,
            data: vec![b'x'; n],
        }
    }
    fn tables(path: &Path) -> Vec<String> {
        let db = Connection::open(path).unwrap();
        let mut stmt = db
            .prepare("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")
            .unwrap();
        stmt.query_map([], |r| r.get(0))
            .unwrap()
            .collect::<rusqlite::Result<_>>()
            .unwrap()
    }
    fn open(tmp: &tempfile::TempDir, rows: i64, bytes: i64) -> Events {
        Events::open(&tmp.path().join("agent.db"), Limits { rows, bytes }).unwrap()
    }
    fn lost(batch: &Batch) -> Value {
        batch.body["report"]["lost"].clone()
    }

    #[test]
    fn events_stay_absent_until_enabled() -> Result<()> {
        let tmp = tempfile::tempdir()?;
        let path = tmp.path().join("agent.db");
        let mut q = Queue::open(&path, true)?;
        q.enqueue("checks", json!({"name":"ping"}))?;
        assert_eq!(tables(&path), ["metadata", "pending"]);
        let mut events = Events::open(&path, Limits::default())?;
        events.store(&[event("syslog", 10)])?;
        assert_eq!(q.counts()?, (1, 0));
        assert_eq!(q.batch()?.unwrap().1, 1);
        Ok(())
    }

    #[test]
    fn events_bounded_by_rows_and_bytes() -> Result<()> {
        let tmp = tempfile::tempdir()?;
        let mut q = open(&tmp, 5, 1 << 20);
        let batch: Vec<_> = (0..7).map(|_| event("syslog", 10)).collect();
        q.store(&batch)?;
        q.store(&[event("trap", MAX_DATAGRAM), event("trap", MAX_DATAGRAM + 1)])?;
        assert_eq!(q.usage()?, (5, 4 * 10 + MAX_DATAGRAM as i64));
        let b = q.batch(1)?.unwrap();
        let ids: Vec<_> = b.body["events"].as_array().unwrap().iter().collect();
        assert_eq!(ids.len(), 5);
        assert_eq!(ids[0]["id"], json!(batch[3].id));
        assert_eq!(
            lost(&b),
            json!([
                {"protocol":"syslog","reason":"overflow","count":3},
                {"protocol":"trap","reason":"oversize","count":1}
            ])
        );

        let tmp = tempfile::tempdir()?;
        let mut q = open(&tmp, 100, 1000);
        q.store(&[event("flow", 400), event("flow", 400), event("flow", 400)])?;
        assert_eq!(q.usage()?, (2, 800));
        assert_eq!(
            lost(&q.batch(1)?.unwrap()),
            json!([{"protocol":"flow","reason":"overflow","count":1}])
        );
        Ok(())
    }

    #[test]
    fn receiver_flush_keeps_counts_and_payload_in_one_commit() -> Result<()> {
        let tmp = tempfile::tempdir()?;
        let path = tmp.path().join("agent.db");
        let mut q = Events::open(&path, Limits::default())?;
        let batch = [event("trap", 10)];
        let counts = [("unknown", "flow", 4), ("overload", "trap", 2)];
        q.db.execute_batch(
            "CREATE TEMP TRIGGER interrupt_write BEFORE INSERT ON events
             BEGIN SELECT RAISE(ABORT,'interrupted'); END;",
        )?;
        assert!(q.store_batch(&batch, counts).is_err());
        assert_eq!(q.usage()?, (0, 0));
        assert_eq!((q.pending_unknown()?, q.pending_lost()?), (0, 0));
        q.db.execute_batch("DROP TRIGGER interrupt_write")?;
        q.store_batch(&batch, counts)?;
        drop(q);
        let mut q = Events::open(&path, Limits::default())?;
        assert_eq!(q.usage()?, (1, 10));
        assert_eq!((q.pending_unknown()?, q.pending_lost()?), (4, 2));
        q.store_batch(&[], [("overload", "trap", 1)])?;
        assert_eq!((q.pending_unknown()?, q.pending_lost()?), (4, 3));
        assert_eq!(q.usage()?, (1, 10));
        Ok(())
    }

    #[test]
    fn event_retry_is_identical_until_acknowledged() -> Result<()> {
        let tmp = tempfile::tempdir()?;
        let mut q = open(&tmp, 100, 1 << 20);
        assert!(q.batch(1)?.is_none());
        q.count("unknown", "syslog", 4)?;
        q.count("overload", "trap", 2)?;
        q.store(&[event("syslog", 3), event("trap", 4)])?;
        let first = q.batch(10)?.unwrap();
        assert_eq!(first.body["events"][0]["data"], "eHh4");
        assert_eq!(first.body["events"][0]["at"], "2026-12-23T04:26:40.000000Z");
        assert_eq!(first.body["events"][1]["address"], "192.0.2.10");
        assert_eq!(first.body["report"]["unknown"], 4);
        assert_eq!(
            lost(&first),
            json!([{"protocol":"trap","reason":"overload","count":2}])
        );
        // A lost reply repeats the same records and the same report identity.
        // Later counts wait for the next report.
        q.count("overload", "trap", 1)?;
        let retry = q.batch(20)?.unwrap();
        assert_eq!(retry.body, first.body);
        q.ack(&retry)?;
        assert_eq!(q.usage()?, (0, 0));
        let next = q.batch(30)?.unwrap();
        assert_eq!(next.body["events"], json!([]));
        assert_ne!(next.body["report"]["id"], first.body["report"]["id"]);
        assert_eq!(
            lost(&next),
            json!([{"protocol":"trap","reason":"overload","count":1}])
        );
        q.ack(&next)?;
        assert!(q.batch(40)?.is_none());
        Ok(())
    }

    #[test]
    fn delivered_rows_evicted_in_flight_are_not_reported_lost() -> Result<()> {
        let tmp = tempfile::tempdir()?;
        let mut q = open(&tmp, 3, 1 << 20);
        q.store(&[event("syslog", 1), event("syslog", 1), event("trap", 1)])?;
        let sent = q.batch(1)?.unwrap();
        let newer = [event("syslog", 2), event("syslog", 2), event("syslog", 2)];
        q.store(&newer)?;
        q.ack(&sent)?;
        assert_eq!(q.usage()?, (3, 6));
        let next = q.batch(2)?.unwrap();
        assert_eq!(next.body["events"][0]["id"], json!(newer[0].id));
        assert!(next.body.get("report").is_none());
        Ok(())
    }

    #[test]
    fn event_batches_fit_the_request_limit() -> Result<()> {
        let tmp = tempfile::tempdir()?;
        let mut q = open(&tmp, 1000, 64 << 20);
        let big: Vec<_> = (0..100).map(|_| event("flow", MAX_DATAGRAM)).collect();
        q.store(&big)?;
        q.count("unknown", "flow", 1)?;
        let b = q.batch(1)?.unwrap();
        let n = b.body["events"].as_array().unwrap().len();
        assert!((40..100).contains(&n), "{n}");
        assert!(serde_json::to_vec(&b.body)?.len() <= 512 * 1024);
        q.ack(&b)?;
        assert_eq!(q.usage()?.0, 100 - n as i64);

        let tmp = tempfile::tempdir()?;
        let mut q = open(&tmp, 1000, 64 << 20);
        let small: Vec<_> = (0..501).map(|_| event("syslog", 1)).collect();
        q.store(&small)?;
        assert_eq!(
            q.batch(1)?.unwrap().body["events"]
                .as_array()
                .unwrap()
                .len(),
            500
        );
        Ok(())
    }
}
