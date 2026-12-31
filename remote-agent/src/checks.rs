#[cfg(unix)]
use anyhow::{Result, ensure};
#[cfg(unix)]
use nix::{
    sys::signal::{Signal, killpg},
    unistd::{AccessFlags, Pid, access},
};
use serde_json::{Value, json};
#[cfg(any(unix, test))]
use std::path::Path;
use std::{process::Stdio, time::Duration};
use tokio::{io::AsyncReadExt, process::Command};

#[cfg(windows)]
pub use crate::windows::validate;
#[cfg(unix)]
pub fn validate(dir: &Path, argv: &[String]) -> Result<()> {
    let root = dir.canonicalize()?;
    let exe = Path::new(argv.first().map(String::as_str).unwrap_or(""));
    ensure!(
        exe.is_absolute()
            && exe.is_file()
            && exe.canonicalize()?.parent() == Some(&root)
            && exe
                .file_name()
                .is_some_and(|n| n.as_encoded_bytes().starts_with(b"check_"))
            && access(exe, AccessFlags::X_OK).is_ok()
            && access(root.as_path(), AccessFlags::W_OK).is_err()
            && access(exe, AccessFlags::W_OK).is_err(),
        "Expected administrator-installed check in plugin_dir"
    );
    Ok(())
}

fn unknown(reason: &str) -> Value {
    json!({"state":"UNKNOWN","output":reason,"perfdata":""})
}
fn parse(data: &[u8], code: Option<i32>) -> Value {
    let Some(exit @ 0..=3) = code else {
        return unknown("Invalid plugin response");
    };
    if data.is_empty() {
        return unknown("Invalid plugin response");
    }
    let text = String::from_utf8_lossy(data).replace('\0', "");
    let (mut messages, mut perf) = (vec![], vec![]);
    for line in text.lines() {
        let (message, values) = line.split_once('|').unwrap_or((line, ""));
        messages.push(message.trim());
        if !values.is_empty() {
            perf.push(values.trim());
        }
    }
    let state = ["OK", "WARNING", "CRITICAL", "UNKNOWN"][exit as usize];
    json!({"state":state,"output":messages.join("\n").chars().take(1024).collect::<String>(),
 "perfdata":perf.join(" ").chars().take(2048).collect::<String>()})
}

pub async fn local(config: &crate::Config, name: &str) -> Option<Value> {
    let argv = config.checks.get(name)?;
    #[cfg(unix)]
    let cmd = command(argv);
    #[cfg(windows)]
    let cmd = {
        if argv.is_empty() {
            return None;
        }
        let Ok(exe) = std::env::current_exe() else {
            return Some(unknown("Cannot start check worker"));
        };
        let mut cmd = Command::new(exe);
        cmd.arg(&config.source).arg("--local-check").arg(name);
        cmd
    };
    Some(run(cmd, Duration::from_secs(config.timeout.unwrap_or(10))).await)
}

#[cfg(unix)]
fn command(argv: &[String]) -> Command {
    let mut cmd = Command::new(&argv[0]);
    cmd.args(&argv[1..])
        .env_clear()
        .env("PATH", "/usr/bin:/bin")
        .env("LC_ALL", "C")
        .current_dir("/")
        .process_group(0);
    cmd
}

// Drain bounded output and include descendant processes in the deadline.
async fn run(mut cmd: Command, limit: Duration) -> Value {
    let Ok(mut child) = cmd
        .stdin(Stdio::null())
        .stderr(Stdio::null())
        .stdout(Stdio::piped())
        .kill_on_drop(true)
        .spawn()
    else {
        return unknown("Cannot run check");
    };
    #[cfg(unix)]
    let pid = Pid::from_raw(child.id().unwrap() as i32);
    let mut pipe = child.stdout.take().unwrap().take(8193);
    let mut bytes = vec![];
    let result = tokio::time::timeout(limit, async {
        pipe.read_to_end(&mut bytes).await?;
        if bytes.len() > 8192 {
            return Ok::<_, std::io::Error>(unknown("Output exceeded 8 KiB"));
        }
        Ok(parse(&bytes, child.wait().await?.code()))
    })
    .await;
    #[cfg(unix)]
    let _ = killpg(pid, Signal::SIGKILL);
    #[cfg(windows)]
    let _ = child.start_kill();
    let _ = child.wait().await;
    match result {
        Ok(Ok(v)) => v,
        Ok(Err(_)) => unknown("Cannot read check"),
        Err(_) => unknown("Check timed out"),
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn status_and_perfdata() {
        for (i, state) in ["OK", "WARNING", "CRITICAL", "UNKNOWN"].iter().enumerate() {
            let v = parse(b"check | x=0ms;1;2\nmore |y=2", Some(i as i32));
            assert_eq!(v["state"], *state);
            assert_eq!(v["output"], "check\nmore");
            assert_eq!(v["perfdata"], "x=0ms;1;2 y=2");
        }
        assert!(validate(Path::new("/usr/bin"), &["/usr/bin/printf".into()]).is_err());
    }
    #[cfg(windows)]
    #[tokio::test]
    async fn bounded() {
        let helper = |fixture: &str| {
            let mut cmd = Command::new(std::env::current_exe().unwrap());
            cmd.args(["--exact", "checks::tests::worker_fixture", "--nocapture"])
                .env("TOD_CHECK_FIXTURE", fixture);
            cmd
        };
        let root = tempfile::tempdir().unwrap();
        let lock = root.path().join("child.lock");
        let mut wait = helper("wait");
        wait.env("TOD_CHILD_LOCK", &lock);
        let v = run(wait, Duration::from_secs(2)).await;
        assert_eq!(v["output"], "Check timed out");
        // A descendant that outlives the job would still hold this lock.
        let file = std::fs::OpenOptions::new()
            .read(true)
            .write(true)
            .open(lock)
            .unwrap();
        let started = std::time::Instant::now();
        while file.try_lock().is_err() {
            assert!(
                started.elapsed() < Duration::from_secs(2),
                "descendant still running"
            );
            tokio::time::sleep(Duration::from_millis(20)).await;
        }
        let v = run(helper("long"), Duration::from_secs(5)).await;
        assert_eq!(v["output"], "Output exceeded 8 KiB");
    }

    #[cfg(windows)]
    #[test]
    fn worker_fixture() {
        match std::env::var("TOD_CHECK_FIXTURE").as_deref() {
            Ok("wait") => {
                let _group = crate::windows::check_job().unwrap();
                let mut child = std::process::Command::new(std::env::current_exe().unwrap())
                    .args(["--exact", "checks::tests::worker_fixture", "--nocapture"])
                    .env("TOD_CHECK_FIXTURE", "child")
                    .spawn()
                    .unwrap();
                let _ = child.wait();
            }
            Ok("child") => {
                let file =
                    std::fs::File::create(std::env::var_os("TOD_CHILD_LOCK").unwrap()).unwrap();
                file.lock().unwrap();
                std::thread::sleep(Duration::from_secs(12));
            }
            Ok("long") => println!("{}", "a".repeat(9000)),
            _ => (),
        }
    }

    #[cfg(unix)]
    #[tokio::test]
    async fn bounded() {
        let v = run(
            command(&["/bin/sleep".into(), "2".into()]),
            Duration::from_millis(50),
        )
        .await;
        assert_eq!(v["output"], "Check timed out");
        let v = run(
            command(&["/usr/bin/printf".into(), "%s".into(), "a".repeat(9000)]),
            Duration::from_secs(2),
        )
        .await;
        assert_eq!(v["output"], "Output exceeded 8 KiB");
    }
}
