//! Service registration is local only. Identify existing services by their
//! executable, configuration, service type and account before changing them.
use anyhow::{Context, Result, ensure};
use std::{
    io,
    ptr::{null, null_mut},
    thread,
    time::{Duration, Instant},
};
use windows_sys::{
    Win32::{Foundation::ERROR_SERVICE_DOES_NOT_EXIST, System::Services::*},
    core::w,
};

const NAME: *const u16 = w!("TODAgent");
pub const ACCOUNT: &str = r"NT SERVICE\TODAgent";
pub fn wide(s: &str) -> Vec<u16> {
    s.encode_utf16().chain([0]).collect()
}

pub fn check(value: i32) -> io::Result<()> {
    if value == 0 {
        Err(io::Error::last_os_error())
    } else {
        Ok(())
    }
}

pub struct Service(SC_HANDLE);
impl Drop for Service {
    fn drop(&mut self) {
        // SAFETY: only owned, successfully opened SCM handles are wrapped.
        unsafe {
            CloseServiceHandle(self.0);
        }
    }
}

fn handle(value: SC_HANDLE) -> io::Result<Service> {
    if value.is_null() {
        Err(io::Error::last_os_error())
    } else {
        Ok(Service(value))
    }
}

fn local() -> Result<Service> {
    // SAFETY: null host/database select the local active services database.
    Ok(handle(unsafe {
        OpenSCManagerW(
            null(),
            null(),
            SC_MANAGER_CONNECT | SC_MANAGER_CREATE_SERVICE,
        )
    })?)
}

pub fn find(expected: &str) -> Result<Option<Service>> {
    let scm = local()?;
    // SAFETY: SCM handle is alive and the name is a fixed UTF-16 string.
    let service = match handle(unsafe { OpenServiceW(scm.0, NAME, SERVICE_ALL_ACCESS) }) {
        Ok(s) => s,
        Err(e) if e.raw_os_error() == Some(ERROR_SERVICE_DOES_NOT_EXIST as i32) => return Ok(None),
        Err(e) => return Err(e.into()),
    };
    // QueryServiceConfigW has an 8 KiB documented maximum. Its string
    // pointers refer to this aligned, owned allocation.
    let mut data = [0usize; 1024];
    let config = data.as_mut_ptr().cast::<QUERY_SERVICE_CONFIGW>();
    let mut needed = 0;
    // SAFETY: read the typed header and bounded strings only on success.
    unsafe {
        check(QueryServiceConfigW(
            service.0,
            config,
            size_of_val(&data) as u32,
            &mut needed,
        ))?;
        let text = |p: *const u16| -> Result<String> {
            let start = p as usize;
            let end = data.as_ptr() as usize + size_of_val(&data);
            ensure!(
                start >= data.as_ptr() as usize && start < end && start.is_multiple_of(2),
                "Unexpected service configuration"
            );
            let slice = std::slice::from_raw_parts(p, (end - start) / 2);
            let last = slice
                .iter()
                .position(|v| *v == 0)
                .context("Incomplete service configuration")?;
            Ok(String::from_utf16(&slice[..last])?)
        };
        ensure!(
            (*config).dwServiceType == SERVICE_WIN32_OWN_PROCESS
                && text((*config).lpBinaryPathName)? == expected
                && text((*config).lpServiceStartName)?.eq_ignore_ascii_case(ACCOUNT),
            "Another service uses the TODAgent name. Review it in Services."
        );
    }
    Ok(Some(service))
}

pub fn create(command: &str) -> Result<Service> {
    let scm = local()?;
    // SAFETY: all input strings are NUL-terminated and borrowed for this call.
    // A virtual account uses no password. Enable autostart only after contact.
    Ok(handle(unsafe {
        CreateServiceW(
            scm.0,
            NAME,
            w!("TOD Agent"),
            SERVICE_ALL_ACCESS,
            SERVICE_WIN32_OWN_PROCESS,
            SERVICE_DEMAND_START,
            SERVICE_ERROR_NORMAL,
            wide(command).as_ptr(),
            null(),
            null_mut(),
            null(),
            wide(ACCOUNT).as_ptr(),
            null(),
        )
    })?)
}

impl Service {
    // Keep the virtual account subject to the agent's normal non-elevation check.
    // The poller needs directory traversal, without impersonation or other service privileges.
    pub fn limit_privileges(&self) -> Result<()> {
        let mut names = super::service_privileges();
        let info = SERVICE_REQUIRED_PRIVILEGES_INFOW {
            pmszRequiredPrivileges: names.as_mut_ptr(),
        };
        // SAFETY: the manager copies the list synchronously while both buffers are live.
        check(unsafe {
            ChangeServiceConfig2W(
                self.0,
                SERVICE_CONFIG_REQUIRED_PRIVILEGES_INFO,
                std::ptr::from_ref(&info).cast(),
            )
        })?;
        Ok(())
    }

    fn state(&self) -> Result<u32> {
        let mut status = SERVICE_STATUS::default();
        // SAFETY: the service handle outlives the call and status is an output.
        check(unsafe { QueryServiceStatus(self.0, &mut status) })?;
        Ok(status.dwCurrentState)
    }
    fn wait(&self, target: u32) -> Result<()> {
        let start = Instant::now();
        loop {
            let state = self.state()?;
            if state == target {
                return Ok(());
            }
            ensure!(
                state != SERVICE_STOPPED && start.elapsed() < Duration::from_secs(90),
                "The service did not start. Check the code, HTTPS address and last contact in TOD. Run setup again to retry."
            );
            thread::sleep(Duration::from_millis(250));
        }
    }

    pub fn stop(&self) -> Result<bool> {
        let state = self.state()?;
        if state == SERVICE_STOPPED {
            return Ok(false);
        }
        ensure!(
            state == SERVICE_RUNNING,
            "The service is busy. Try again when it finishes starting or stopping."
        );
        // SAFETY: a valid output structure receives the current status.
        check(unsafe {
            ControlService(self.0, SERVICE_CONTROL_STOP, &mut SERVICE_STATUS::default())
        })?;
        self.wait(SERVICE_STOPPED)?;
        Ok(true)
    }

    pub fn start(&self, arg: Option<&str>) -> Result<()> {
        let mut data = wide(arg.unwrap_or_default());
        let input = data.as_ptr();
        // SAFETY: StartServiceW copies the optional UTF-16 value for ServiceMain.
        // The value is never part of the installed command or registry entry.
        let result = check(unsafe { StartServiceW(self.0, u32::from(arg.is_some()), &input) });
        data.fill(0);
        result?;
        self.wait(SERVICE_RUNNING)
    }

    pub fn automatic(&self) -> Result<()> {
        // SAFETY: null arguments leave all unrelated settings unchanged.
        check(unsafe {
            ChangeServiceConfigW(
                self.0,
                SERVICE_NO_CHANGE,
                SERVICE_AUTO_START,
                SERVICE_NO_CHANGE,
                null(),
                null(),
                null_mut(),
                null(),
                null(),
                null(),
                null(),
            )
        })?;
        Ok(())
    }

    pub fn remove(self) -> Result<()> {
        self.stop()?;
        // SAFETY: this service has been identified and stopped.
        check(unsafe { DeleteService(self.0) })?;
        Ok(())
    }
}
