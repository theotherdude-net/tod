use super::*;

#[test]
fn gate_pairing_updates_and_recovery() {
    let id = uuid::Uuid::from_u128(1);
    let other = uuid::Uuid::from_u128(2);
    let key = "a".repeat(48);
    assert!(plan(None, None, &key).is_err());
    assert!(plan(None, Some(id), "").is_err());
    assert!(plan(None, Some(id), "untrusted").is_err());
    assert!(plan(None, Some(id), &"1".repeat(129)).is_err());
    assert_eq!(plan(None, Some(id), &key).unwrap(), Action::Enroll);
    assert_eq!(
        plan(Some(false), Some(other), &key).unwrap(),
        Action::Enroll
    );
    assert_eq!(plan(Some(true), None, "").unwrap(), Action::Update);
    assert!(plan(Some(true), Some(id), &key).is_err());
    assert!(plan(Some(true), None, &key).is_err());
}

#[test]
fn service_requests_only_directory_traversal() {
    let privileges = service_privileges();
    let list = String::from_utf16(&privileges).unwrap();
    assert_eq!(list, "SeChangeNotifyPrivilege\0\0");
}

#[test]
fn service_command_is_quoted_and_excludes_inputs() {
    let dir = std::path::Path::new(r"C:\Program Files\TOD Agent");
    let a = command(&dir.join("tod-agent.exe"), &dir.join("agent.json")).unwrap();
    assert!(a.starts_with("\"C:\\Program Files"));
    assert!(a.ends_with("agent.json\" --service"));
    assert_eq!(a.matches('"').count(), 4);
    for term in [
        "--pair",
        "--code-stdin",
        "--local-check",
        "--once",
        "https://",
    ] {
        assert!(!a.contains(term));
    }
    assert!(command(std::path::Path::new("bad\"name"), dir).is_err());
}

#[test]
fn setup_only_accepts_the_matching_empty_template() {
    let dir = tempfile::tempdir().unwrap();
    let file = dir.path().join("agent.json");
    let id = "00000000-0000-4000-8000-000000000007";
    let mut value = serde_json::json!({
        "managed":true,"id":id,"origin":"https://tod.example.org",
        "state_dir":r"%LOCALAPPDATA%\TOD-Agent",
        "token_file":format!(r"%LOCALAPPDATA%\TOD-Agent\{id}.token"),
        "snmp":{},"checks":{}
    });
    std::fs::write(&file, value.to_string()).unwrap();
    let read = template::read(&file, template::WINDOWS).unwrap();
    assert_eq!(read.origin, "https://tod.example.org");
    assert_eq!(read.id.to_string(), id);
    value["ca_file"] = "unapproved".into();
    std::fs::write(&file, value.to_string()).unwrap();
    assert!(template::read(&file, template::WINDOWS).is_err());
}
