use super::*;
use std::io::Write;

#[test]
fn state_inherits_private_token_permissions_and_prevents_replacement() -> Result<()> {
    let root = tempfile::tempdir()?;
    let state = root.path().join("poller");
    create_state(&state)?;
    private_dir(&state)?;
    let path = state.join("test.token");
    let mut token = new_token(&path)?;
    token.write_all(b"fixture")?;
    drop(token);
    assert!(new_token(&path).is_err());
    assert_eq!(private_text(&path)?, "fixture");
    assert!(private_text(&state).is_err());
    assert!(private_dir(&path).is_err());
    Ok(())
}

#[test]
fn reject_shared_or_non_inheriting_directories() -> Result<()> {
    let root = tempfile::tempdir()?;
    let sid = owner_string()?;
    for (index, rights) in ["(A;OICI;FR;;;WD)", "(A;OICI;FR;;;BU)", "(A;OICI;FW;;;AU)"]
        .iter()
        .enumerate()
    {
        let path = root.path().join(index.to_string());
        make_folder(&path, &format!("D:P(A;OICI;FA;;;{sid}){rights}"))?;
        assert!(private_dir(&path).is_err());
        let token = path.join("test.token");
        assert!(new_token(&token).is_err());
        assert!(!token.exists());
        std::fs::write(&token, b"fixture")?;
        assert!(private_text(&token).is_err());
    }
    let path = root.path().join("no_inheritance");
    make_folder(&path, &format!("D:P(A;;FA;;;{sid})"))?;
    assert!(private_dir(&path).is_err());
    Ok(())
}

#[test]
fn only_exact_local_state_template_is_expanded() -> Result<()> {
    let mut c: crate::Config = serde_json::from_value(serde_json::json!({
        "managed":true, "id":"00000000-0000-4000-8000-000000000001",
        "origin":"https://tod.example.org",
        "state_dir":r"%LOCALAPPDATA%\TOD-Agent",
        "token_file":r"%LOCALAPPDATA%\TOD-Agent\00000000-0000-4000-8000-000000000001.token"
    }))?;
    let root = tempfile::tempdir()?;
    let state = root.path().join("TOD-Agent");
    let original = c.token_file.clone();
    c.token_file = r"%LOCALAPPDATA%\TOD-Agent\other.token".into();
    assert!(resolve(&mut c, root.path()).is_err());
    c.token_file = original;
    resolve(&mut c, root.path())?;
    assert_eq!(c.state_dir, state);
    assert_eq!(c.token_file, state.join(format!("{}.token", c.id)));
    assert!(!state.exists());
    for value in [
        r"\\server\share\file",
        r"\\?\UNC\server\share\file",
        r"C:relative",
        r"..\escape",
        r"C:\tmp\..\file",
        r"C:\test:stream",
    ] {
        assert!(!local(Path::new(value)), "{value}");
    }
    Ok(())
}

#[test]
fn plugins_must_be_administrator_installed_executables() -> Result<()> {
    let root = tempfile::tempdir()?;
    let dir = root.path().join("user");
    create_state(&dir)?;
    for file in [
        "check_local.exe",
        "check_local.bat",
        "check_local.cmd",
        "other.exe",
    ] {
        let path = dir.join(file);
        std::fs::write(&path, b"fixture")?;
        assert!(crate::checks::validate(&dir, &[path.to_string_lossy().into_owned()]).is_err());
    }
    Ok(())
}
