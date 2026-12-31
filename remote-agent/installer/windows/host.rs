//! Only manage the exact machine-wide TOD Agent layout. Keep all mutable
//! service files in a separately permissioned folder beside the read-only program.
use super::{
    Action, command,
    manager::{self, check, wide},
    plan,
    template::Template,
};
use anyhow::{Context, Result, ensure};
use std::{
    ffi::OsString,
    fs, io,
    os::windows::{ffi::OsStringExt, fs::MetadataExt, process::CommandExt},
    path::{Path, PathBuf},
    process::Command,
    ptr::{null, null_mut},
};
use windows_sys::{
    Win32::{
        Foundation::ERROR_FILE_NOT_FOUND,
        Storage::FileSystem::*,
        System::{Com::CoTaskMemFree, LibraryLoader::*, Registry::*},
        UI::Shell::{FOLDERID_ProgramFiles, FOLDERID_System, SHGetKnownFolderPath},
    },
    core::{GUID, w},
};

const KEY: *const u16 = w!(r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\TODAgent");
const RT_RCDATA: *const u16 = 10usize as *const u16;
const TITLE: &str = "TOD Agent";

fn folder(id: &GUID) -> Result<PathBuf> {
    let mut raw = null_mut();
    // SAFETY: on success Windows returns a NUL-terminated allocated string.
    unsafe {
        ensure!(
            SHGetKnownFolderPath(id, 0, null_mut(), &mut raw) >= 0 && !raw.is_null(),
            "Windows could not locate its installation folders."
        );
        let mut len = 0;
        while *raw.add(len) != 0 {
            len += 1;
        }
        let path = PathBuf::from(OsString::from_wide(std::slice::from_raw_parts(raw, len)));
        CoTaskMemFree(raw.cast());
        Ok(path)
    }
}

fn resource(id: usize) -> Result<&'static [u8]> {
    // SAFETY: immutable RCDATA in this main executable lives until exit.
    unsafe {
        let module = GetModuleHandleW(null());
        let r = FindResourceW(module, id as *const u16, RT_RCDATA);
        ensure!(
            !r.is_null(),
            "Missing installer data. Download a fresh copy."
        );
        let size = SizeofResource(module, r) as usize;
        let data = LockResource(LoadResource(module, r));
        ensure!(
            size > 0 && size < 64 * 1024 * 1024 && !data.is_null(),
            "Invalid installer data."
        );
        Ok(std::slice::from_raw_parts(data.cast(), size))
    }
}

fn result(code: u32) -> io::Result<()> {
    if code == 0 {
        Ok(())
    } else {
        Err(io::Error::from_raw_os_error(code as i32))
    }
}

fn list_app(setup: Option<&Path>) -> Result<()> {
    // SAFETY: only this application's fixed uninstall key is touched. Values
    // are copied before their UTF-16 buffers and the local key are released.
    unsafe {
        let Some(path) = setup else {
            let rc = RegDeleteKeyW(HKEY_LOCAL_MACHINE, KEY);
            if rc != ERROR_FILE_NOT_FOUND {
                result(rc)?;
            }
            return Ok(());
        };
        let mut key = null_mut();
        result(RegCreateKeyExW(
            HKEY_LOCAL_MACHINE,
            KEY,
            0,
            null(),
            0,
            KEY_SET_VALUE,
            null(),
            &mut key,
            null_mut(),
        ))?;
        let remove = format!("\"{}\" --remove", path.display());
        let saved = [
            ("DisplayName", TITLE),
            ("DisplayVersion", env!("CARGO_PKG_VERSION")),
            ("Publisher", "The Other Dude"),
            ("UninstallString", remove.as_str()),
        ]
        .iter()
        .try_for_each(|(name, value)| {
            let data = wide(value);
            result(RegSetValueExW(
                key,
                wide(name).as_ptr(),
                0,
                REG_SZ,
                data.as_ptr().cast(),
                (data.len() * 2) as u32,
            ))
        });
        RegCloseKey(key);
        saved?;
    }
    Ok(())
}

fn restrict(state: &Path) -> Result<()> {
    let utility = folder(&FOLDERID_System)?.join("icacls.exe");
    for args in [
        vec!["/setowner", "*S-1-5-32-544"],
        vec![
            "/inheritance:r",
            "/grant:r",
            "*S-1-5-18:(OI)(CI)F",
            "*S-1-5-32-544:(OI)(CI)F",
            r"NT SERVICE\TODAgent:(OI)(CI)M",
        ],
    ] {
        let output = Command::new(&utility)
            .arg(state)
            .args(args)
            .creation_flags(0x08000000)
            .output()?;
        ensure!(
            output.status.success(),
            "Could not secure the private service folder."
        );
    }
    Ok(())
}

fn replace(path: &Path, bytes: &[u8]) -> Result<()> {
    let temp = path.with_extension("tod-new");
    fs::write(&temp, bytes)?;
    fs::rename(temp, path)?;
    Ok(())
}

fn remove_file(path: &Path) -> Result<()> {
    if path.try_exists()? {
        fs::remove_file(path)?;
    }
    Ok(())
}

pub struct Layout {
    dir: PathBuf,
    exe: PathBuf,
    settings: PathBuf,
    state: PathBuf,
    installer: PathBuf,
    marker: PathBuf,
    command: String,
}
impl Layout {
    pub fn new() -> Result<Self> {
        let dir = folder(&FOLDERID_ProgramFiles)?.join(TITLE);
        let exe = dir.join("tod-agent.exe");
        let settings = dir.join("agent.json");
        let state = dir.join("State");
        let marker = dir.join("enrollment.id");
        let installer = dir.join("Setup.exe");
        for path in [&dir, &exe, &settings, &state, &marker, &installer] {
            match fs::symlink_metadata(path) {
                Ok(meta) => ensure!(
                    meta.file_attributes() & FILE_ATTRIBUTE_REPARSE_POINT == 0,
                    "Review the links in the existing installation."
                ),
                Err(e) if e.kind() == io::ErrorKind::NotFound => (),
                Err(e) => return Err(e.into()),
            }
        }
        let command = command(&exe, &settings)?;
        Ok(Self {
            dir,
            exe,
            settings,
            state,
            marker,
            installer,
            command,
        })
    }

    pub fn paired(&self) -> Result<Option<bool>> {
        if !self.dir.try_exists()? {
            ensure!(
                manager::find(&self.command)?.is_none(),
                "An existing service must be reviewed first."
            );
            return Ok(None);
        }
        let id = fs::read_to_string(&self.marker)
            .context("Review the existing TOD Agent folder first.")?;
        let id = uuid::Uuid::parse_str(id.trim())?;
        ensure!(
            self.settings.is_file(),
            "The installed agent.json is missing. Restore it before continuing."
        );
        Ok(Some(self.state.join(format!("{id}.token")).try_exists()?))
    }

    pub fn install(&self, file: Option<Template>, code: String) -> Result<&'static str> {
        let paired = self.paired()?;
        let action = plan(paired, file.as_ref().map(|t| t.id), &code)?;
        let program = resource(101)?;
        ensure!(program.starts_with(b"MZ"), "Invalid agent program.");
        let previous = manager::find(&self.command)?;
        let resume = self.dir.join("first-contact.pending");
        if paired.is_none() {
            fs::create_dir(&self.dir)?;
        }
        if let Some(t) = file {
            ensure!(
                !self.state.join(format!("{}.token", t.id)).try_exists()?,
                "This enrollment already has a token."
            );
            let data = serde_json::json!({
                "managed":true,"id":t.id,"origin":t.origin,
                "state_dir":self.state,
                "token_file":self.state.join(format!("{}.token",t.id)),
                "checks":{},"snmp":{}
            });
            replace(&self.settings, &serde_json::to_vec_pretty(&data)?)?;
            replace(&self.marker, t.id.to_string().as_bytes())?;
            fs::write(&resume, b"pending")?;
        }
        let fresh = previous.is_none();
        let service = match previous {
            Some(v) => v,
            None => manager::create(&self.command)?,
        };
        if !self.state.try_exists()? {
            fs::create_dir(&self.state)?;
        }
        restrict(&self.state)?;
        service.limit_privileges()?;
        let me = std::env::current_exe()?;
        if !self.installer.try_exists()? || self.installer.canonicalize()? != me.canonicalize()? {
            replace(&self.installer, &fs::read(me)?)?;
        }
        list_app(Some(&self.installer))?;
        replace(&self.dir.join("LICENSE.txt"), resource(102)?)?;
        replace(&self.dir.join("THIRD-PARTY.txt"), resource(103)?)?;
        let old = if self.exe.try_exists()? {
            Some(fs::read(&self.exe)?)
        } else {
            None
        };
        let running = service.stop()?;
        let verify = fresh || resume.try_exists()?;
        let launch = || -> Result<()> {
            replace(&self.exe, program)?;
            if action == Action::Enroll {
                service.start(Some(&code))?;
            } else if verify {
                service.start(Some("verify"))?;
            } else if running {
                service.start(None)?;
            }
            if verify {
                service.automatic()?;
                remove_file(&resume)?;
            }
            Ok(())
        };
        if let Err(e) = launch() {
            if let Some(old) = old {
                service.stop()?;
                replace(&self.exe, &old)?;
                if running {
                    service.start(None)?;
                }
            }
            return Err(e);
        }
        Ok(if verify {
            "Connected. Check last contact under Remote pollers. The service starts with Windows."
        } else {
            "Updated. The service kept its pairing and previous running state."
        })
    }

    pub fn remove(&self) -> Result<&'static str> {
        ensure!(self.paired()?.is_some(), "No managed installation found.");
        if let Some(service) = manager::find(&self.command)? {
            service.remove()?;
        }
        for path in [
            &self.exe,
            &self.dir.join("LICENSE.txt"),
            &self.dir.join("THIRD-PARTY.txt"),
        ] {
            remove_file(path)?;
        }
        list_app(None)?;
        if self.installer.try_exists()?
            && self.installer.canonicalize()? == std::env::current_exe()?.canonicalize()?
        {
            let path = wide(self.installer.to_str().context("Invalid setup path")?);
            // SAFETY: Windows will release this running setup file on reboot.
            check(unsafe { MoveFileExW(path.as_ptr(), null(), MOVEFILE_DELAY_UNTIL_REBOOT) })?;
        } else {
            remove_file(&self.installer)?;
        }
        Ok(
            "Service removed. Private settings and state remain. Revoke the enrollment in TOD to retire this host.",
        )
    }
}
