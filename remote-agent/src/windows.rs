//! Windows host policy. Native calls use OS handles, security descriptors and
//! fixed options. No shell, ACL command output or translated group names.
use crate::{Config, Options};
use anyhow::{Context, Result, ensure};
use std::{
    ffi::{CStr, CString, c_void},
    fs::{File, OpenOptions},
    io::{self, Read},
    mem::{size_of, size_of_val},
    os::windows::{
        ffi::OsStrExt,
        fs::{MetadataExt, OpenOptionsExt},
        io::{AsRawHandle, FromRawHandle, OwnedHandle},
    },
    path::{Component, Path, Prefix},
    process::{Command, ExitCode, Stdio},
    ptr::{addr_of, null, null_mut},
};
use windows_sys::Win32::{
    Foundation::{GENERIC_ALL, GENERIC_WRITE, LocalFree},
    Security::{Authorization::*, *},
    Storage::FileSystem::*,
    System::{
        JobObjects::*,
        SystemServices::ACCESS_ALLOWED_ACE_TYPE,
        Threading::{GetCurrentProcess, OpenProcessToken},
    },
};

pub(super) mod service;
#[cfg(test)]
mod tests;

/// Windows can retry a refused loopback connection past a short check deadline.
/// Use the first result only on this socket. Older stacks can keep the default.
pub(super) fn local_tcp(
    address: std::net::SocketAddr,
    timeout: std::time::Duration,
) -> io::Result<std::net::TcpStream> {
    use socket2::{Protocol, SockAddr, Socket, Type};
    use std::os::windows::io::AsRawSocket;
    use windows_sys::Win32::Networking::WinSock::{
        SIO_TCP_INITIAL_RTO, TCP_INITIAL_RTO_NO_SYN_RETRANSMISSIONS, TCP_INITIAL_RTO_PARAMETERS,
        WSAIoctl,
    };
    debug_assert!(address.ip().is_loopback());
    let address = SockAddr::from(address);
    let socket = Socket::new(address.domain(), Type::STREAM, Some(Protocol::TCP))?;
    let settings = TCP_INITIAL_RTO_PARAMETERS {
        MaxSynRetransmissions: TCP_INITIAL_RTO_NO_SYN_RETRANSMISSIONS as u8,
        ..Default::default()
    };
    let mut bytes = 0;
    // SAFETY: the socket, fixed input and byte count live through this synchronous call.
    unsafe {
        WSAIoctl(
            socket.as_raw_socket() as usize,
            SIO_TCP_INITIAL_RTO,
            addr_of!(settings).cast(),
            size_of_val(&settings) as u32,
            null_mut(),
            0,
            &mut bytes,
            null_mut(),
            None,
        );
    }
    socket.connect_timeout(&address, timeout)?;
    Ok(socket.into())
}

fn check(ok: i32) -> io::Result<()> {
    if ok == 0 {
        Err(io::Error::last_os_error())
    } else {
        Ok(())
    }
}

struct Local(*mut c_void);
impl Drop for Local {
    fn drop(&mut self) {
        // SAFETY: constructed only from successful Win32 LocalAlloc outputs.
        unsafe {
            LocalFree(self.0);
        }
    }
}

fn token() -> io::Result<OwnedHandle> {
    let mut raw = null_mut();
    // SAFETY: valid current process, output written on success, owned once.
    unsafe {
        check(OpenProcessToken(GetCurrentProcess(), TOKEN_QUERY, &mut raw))?;
        Ok(OwnedHandle::from_raw_handle(raw))
    }
}

fn with_user<T>(f: impl FnOnce(PSID) -> Result<T>) -> Result<T> {
    let token = token()?;
    // TOKEN_USER contains a pointer into the same aligned buffer. Keep
    // that buffer alive for the entire call and never return the pointer.
    let mut user = [0usize; 32];
    let mut received = 0;
    // SAFETY: GetTokenInformation fills a TOKEN_USER and its SID or fails.
    unsafe {
        check(GetTokenInformation(
            token.as_raw_handle(),
            TokenUser,
            user.as_mut_ptr().cast(),
            size_of_val(&user) as u32,
            &mut received,
        ))?;
        f((*user.as_ptr().cast::<TOKEN_USER>()).User.Sid)
    }
}

pub fn require_service_user() -> Result<()> {
    let token = token()?;
    let mut elevation = TOKEN_ELEVATION::default();
    let mut kind = 0i32;
    let mut received = 0;
    // SAFETY: typed, fixed-size outputs for the requested token classes.
    unsafe {
        for (class, data, size) in [
            (
                TokenElevation,
                (&mut elevation as *mut TOKEN_ELEVATION).cast(),
                size_of_val(&elevation),
            ),
            (
                TokenElevationType,
                (&mut kind as *mut i32).cast(),
                size_of_val(&kind),
            ),
        ] {
            check(GetTokenInformation(
                token.as_raw_handle(),
                class,
                data,
                size as u32,
                &mut received,
            ))?;
        }
    }
    let dedicated = with_user(|sid| {
        // SAFETY: the token buffer is alive while Windows compares its SID.
        Ok(unsafe {
            [WinLocalSystemSid, WinLocalServiceSid, WinNetworkServiceSid]
                .iter()
                .all(|&kind| IsWellKnownSid(sid, kind) == 0)
        })
    })?;
    ensure!(
        dedicated && elevation.TokenIsElevated == 0 && kind == TokenElevationTypeDefault,
        "Use a dedicated, non-administrator Windows account"
    );
    Ok(())
}

fn local(path: &Path) -> bool {
    let mut parts = path.components();
    path.is_absolute()
        && matches!(parts.next(), Some(Component::Prefix(prefix))
            if matches!(prefix.kind(),Prefix::Disk(_) | Prefix::VerbatimDisk(_)))
        && parts.all(|part| match part {
            Component::RootDir => true,
            Component::Normal(name) => !name.as_encoded_bytes().contains(&b':'),
            _ => false,
        })
}

fn open(path: &Path) -> Result<File> {
    ensure!(local(path), "Use an absolute local drive path");
    Ok(OpenOptions::new()
        .read(true)
        .custom_flags(FILE_FLAG_BACKUP_SEMANTICS | FILE_FLAG_OPEN_REPARSE_POINT)
        .open(path)?)
}

const WRITE: u32 = GENERIC_WRITE
    | GENERIC_ALL
    | WRITE_OWNER
    | WRITE_DAC
    | DELETE
    | FILE_APPEND_DATA
    | FILE_DELETE_CHILD
    | FILE_WRITE_DATA
    | FILE_WRITE_EA
    | FILE_WRITE_ATTRIBUTES;

// State can be held by the service account. A plugin and its directory
// must instead be administrator-owned and read-only for that account.
fn permissions(file: &File, directory: bool, plugin: bool) -> Result<()> {
    let meta = file.metadata()?;
    ensure!(
        meta.file_attributes() & FILE_ATTRIBUTE_REPARSE_POINT == 0
            && (if directory {
                meta.is_dir()
            } else {
                meta.is_file()
            }),
        "Use a regular local file or directory without a link"
    );
    let (mut owner, mut acl, mut sd) = (null_mut(), null_mut(), null_mut());
    // SAFETY: use a live handle. The returned descriptor owns the owner SID
    // and DACL. Visit only valid Windows entries before dropping its storage.
    unsafe {
        let error = GetSecurityInfo(
            file.as_raw_handle(),
            SE_FILE_OBJECT,
            DACL_SECURITY_INFORMATION | OWNER_SECURITY_INFORMATION,
            &mut owner,
            null_mut(),
            &mut acl,
            null_mut(),
            &mut sd,
        );
        if error != 0 {
            return Err(io::Error::from_raw_os_error(error as i32).into());
        }
        let _guard = Local(sd);
        ensure!(
            !owner.is_null() && !acl.is_null() && IsValidAcl(acl) != 0,
            "A restricted ACL is required"
        );
        with_user(|user| {
            let trusted = |sid| {
                IsWellKnownSid(sid, WinLocalSystemSid) != 0
                    || IsWellKnownSid(sid, WinBuiltinAdministratorsSid) != 0
                    || (!plugin && EqualSid(sid, user) != 0)
            };
            ensure!(trusted(owner), "Unexpected Windows file owner");
            let mut inherits = false;
            for n in 0..u32::from((*acl).AceCount) {
                let mut raw = null_mut();
                check(GetAce(acl, n, &mut raw))?;
                let header = &*raw.cast::<ACE_HEADER>();
                ensure!(
                    u32::from(header.AceType) == ACCESS_ALLOWED_ACE_TYPE
                        && usize::from(header.AceSize) >= size_of::<ACCESS_ALLOWED_ACE>(),
                    "Use a simple allow-only ACL"
                );
                let entry = &*raw.cast::<ACCESS_ALLOWED_ACE>();
                let sid = addr_of!(entry.SidStart).cast_mut().cast();
                if !plugin || entry.Mask & WRITE != 0 {
                    ensure!(trusted(sid), "Unexpected Windows permissions");
                }
                let flags = u32::from(header.AceFlags);
                inherits |= EqualSid(sid, user) != 0
                    && flags & OBJECT_INHERIT_ACE != 0
                    && flags & INHERIT_ONLY_ACE == 0
                    && entry.Mask & FILE_WRITE_DATA != 0;
            }
            ensure!(
                !directory || plugin || inherits,
                "Private state permissions must apply to its files"
            );
            Ok(())
        })
    }
}

pub fn private_dir(path: &Path) -> Result<()> {
    permissions(&open(path)?, true, false).context("Use a private state directory")
}

pub fn private_text(path: &Path) -> Result<String> {
    let mut file = open(path)?;
    permissions(&file, false, false).context("Use a private file")?;
    let mut data = String::new();
    file.read_to_string(&mut data)?;
    Ok(data)
}

pub fn new_token(path: &Path) -> Result<File> {
    ensure!(local(path), "Use an absolute local token path");
    private_dir(path.parent().context("Missing token folder")?)?;
    let file = OpenOptions::new()
        .create_new(true)
        .write(true)
        .access_mode(GENERIC_WRITE | READ_CONTROL | FILE_READ_ATTRIBUTES)
        .custom_flags(FILE_FLAG_OPEN_REPARSE_POINT)
        .open(path)?;
    permissions(&file, false, false)?;
    Ok(file)
}

fn owner_string() -> Result<String> {
    with_user(|sid| {
        let mut raw = null_mut();
        // SAFETY: the input belongs to the token and the returned string is
        // NUL-terminated and freed with LocalFree after making an owned copy.
        unsafe {
            check(ConvertSidToStringSidA(sid, &mut raw))?;
            let _guard = Local(raw.cast());
            Ok(CStr::from_ptr(raw.cast()).to_str()?.to_owned())
        }
    })
}

fn make_folder(path: &Path, rights: &str) -> Result<()> {
    ensure!(local(path), "Use an absolute local directory");
    let mut wide: Vec<u16> = path.as_os_str().encode_wide().collect();
    ensure!(!wide.contains(&0), "Invalid directory name");
    wide.push(0);
    let rights = CString::new(rights)?;
    let mut sd = null_mut();
    // SAFETY: both strings are NUL-terminated, and the descriptor remains
    // alive for the duration of CreateDirectoryW. Never change an existing ACL.
    unsafe {
        check(ConvertStringSecurityDescriptorToSecurityDescriptorA(
            rights.as_ptr().cast(),
            SDDL_REVISION_1,
            &mut sd,
            null_mut(),
        ))?;
        let _guard = Local(sd);
        let attributes = SECURITY_ATTRIBUTES {
            nLength: size_of::<SECURITY_ATTRIBUTES>() as u32,
            lpSecurityDescriptor: sd,
            bInheritHandle: 0,
        };
        check(CreateDirectoryW(wide.as_ptr(), &attributes))?;
    }
    Ok(())
}

pub(super) fn create_state(path: &Path) -> Result<()> {
    let user = owner_string()?;
    make_folder(
        path,
        &format!("D:P(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)(A;OICI;FA;;;{user})"),
    )
}

use crate::setup::WINDOWS as DEFAULT;
fn resolve(c: &mut Config, root: &Path) -> Result<()> {
    if c.managed && c.state_dir == Path::new(DEFAULT) {
        let name = format!("{}.token", c.id);
        ensure!(
            c.token_file == c.state_dir.join(&name),
            "Use the downloaded token path"
        );
        c.state_dir = root.join("TOD-Agent");
        c.token_file = c.state_dir.join(name);
    }
    ensure!(
        local(&c.state_dir) && local(&c.token_file),
        "Use absolute local paths for state and token"
    );
    Ok(())
}

pub fn prepare(mut c: Config, opt: &Options) -> Result<Config> {
    c.source = std::fs::canonicalize(&opt.config)?;
    let create = opt.pair && c.managed && c.state_dir == Path::new(DEFAULT);
    let root = std::env::var_os("LOCALAPPDATA").context("Missing local application data folder")?;
    resolve(&mut c, Path::new(&root))?;
    if create && !c.state_dir.try_exists()? {
        create_state(&c.state_dir)?;
    }
    Ok(c)
}

pub fn validate(dir: &Path, argv: &[String]) -> Result<()> {
    let exe = Path::new(argv.first().context("Missing plugin")?);
    ensure!(
        local(dir)
            && local(exe)
            && exe.parent() == Some(dir)
            && exe
                .file_name()
                .is_some_and(|n| n.as_encoded_bytes().starts_with(b"check_"))
            && exe
                .extension()
                .is_some_and(|ext| ext.eq_ignore_ascii_case("exe"))
            && exe.canonicalize()?.parent() == Some(dir.canonicalize()?.as_path()),
        "Expected an administrator-installed check_*.exe in plugin_dir"
    );
    permissions(&open(dir)?, true, true)?;
    permissions(&open(exe)?, false, true)
}

pub(super) fn check_job() -> io::Result<OwnedHandle> {
    let mut limits = JOBOBJECT_EXTENDED_LIMIT_INFORMATION::default();
    limits.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
    // SAFETY: create an unnamed, non-inheritable job with an owned handle.
    // The worker joins before it starts the plugin, so grandchildren cannot
    // outlive an agent timeout or cancellation.
    unsafe {
        let raw = CreateJobObjectW(null(), null());
        if raw.is_null() {
            return Err(io::Error::last_os_error());
        }
        let job = OwnedHandle::from_raw_handle(raw);
        check(SetInformationJobObject(
            raw,
            JobObjectExtendedLimitInformation,
            addr_of!(limits).cast(),
            size_of_val(&limits) as u32,
        ))?;
        check(AssignProcessToJobObject(raw, GetCurrentProcess()))?;
        Ok(job)
    }
}

/// A fresh worker revalidates the local configuration. The parent passes
/// only the name of the check, never a program, arguments or a shell string.
pub fn worker(c: &Config, name: &str) -> Result<ExitCode> {
    let args = c.checks.get(name).context("Unknown local check")?;
    let dir = c.plugin_dir.as_ref().context("Missing plugin directory")?;
    let system_root = std::env::var_os("SystemRoot").context("Missing Windows directory")?;
    let _job = check_job()?;
    let code = Command::new(&args[0])
        .args(&args[1..])
        .current_dir(dir)
        .env_clear()
        .env("SystemRoot", system_root)
        .stdin(Stdio::null())
        .stderr(Stdio::null())
        .status()
        .ok()
        .and_then(|s| s.code())
        .filter(|n| (0..=3).contains(n))
        .unwrap_or(4);
    // Windows releases our last job handle as this process exits. Dropping
    // it before we exit could terminate this worker before reporting status.
    std::process::exit(code)
}
