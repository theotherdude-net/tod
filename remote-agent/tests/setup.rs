use serde_json::{Value, json};
use std::{
    fs,
    process::{Command, Output},
};

fn template() -> Value {
    let dir = if cfg!(windows) {
        r"%LOCALAPPDATA%\TOD-Agent"
    } else {
        "/var/lib/tod-agent"
    };
    let id = "00000000-0000-4000-8000-000000000003";
    json!({
        "managed":true,"origin":"https://tod.example.org","id":id,
        "state_dir":dir,"token_file":std::path::Path::new(dir).join(format!("{id}.token")),
        "checks":{},"snmp":{}
    })
}

fn validate(bytes: &[u8]) -> Output {
    let dir = tempfile::tempdir().unwrap();
    let file = dir.path().join("file with spaces.json");
    fs::write(&file, bytes).unwrap();
    let output = Command::new(env!("CARGO_BIN_EXE_tod-agent"))
        .arg(&file)
        .arg("--check-setup")
        .output()
        .unwrap();
    assert_eq!(fs::read_dir(dir.path()).unwrap().count(), 1);
    output
}

#[test]
fn offline_setup_preview_needs_no_state_directory_or_server() {
    let r = validate(template().to_string().as_bytes());
    assert!(r.status.success(), "{}", String::from_utf8_lossy(&r.stderr));
    assert_eq!(
        String::from_utf8(r.stdout).unwrap().trim(),
        "https://tod.example.org\n00000000-0000-4000-8000-000000000003"
    );
}

#[test]
fn no_extra_permissions_or_unsafe_paths_at_setup() {
    for (name, value) in [
        ("managed", json!(false)),
        ("id", json!("00000000-0000-0000-0000-000000000000")),
        ("origin", json!("http://tod.example.org")),
        ("origin", json!("https://tod.example.org/elsewhere")),
        ("origin", json!("https://fixture-marker@tod.example.org")),
        ("origin", json!("https://tod.example.org\n")),
        ("state_dir", json!("..")),
        ("token_file", json!("unrelated.token")),
        ("snmp", json!({"192.0.2.10":{}})),
        ("checks", json!({"status":["check_demo"]})),
        ("check_targets", json!({})),
        ("listen", json!({})),
        ("code", json!("fixture-marker")),
        ("ca_file", json!("fixture-marker")),
    ] {
        let mut t = template();
        t[name] = value;
        let r = validate(t.to_string().as_bytes());
        assert!(!r.status.success(), "{name}");
        assert!(r.stdout.is_empty());
        assert!(!String::from_utf8_lossy(&r.stderr).contains("fixture-marker"));
    }
    let mut large = template().to_string();
    large.push_str(&" ".repeat(8192));
    assert!(!validate(large.as_bytes()).status.success());
    let duplicate = template()
        .to_string()
        .replacen('{', r#"{"managed":true,"#, 1);
    assert!(!validate(duplicate.as_bytes()).status.success());
}

#[test]
fn preview_cannot_start_an_agent() {
    for flag in ["--pair", "--once", "--code-stdin"] {
        let status = Command::new(env!("CARGO_BIN_EXE_tod-agent"))
            .args(["unused.json", "--check-setup", flag])
            .output()
            .unwrap();
        assert_eq!(status.status.code(), Some(2));
    }
}
