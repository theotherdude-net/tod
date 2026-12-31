//! The manager starts a dedicated process. Installation can supply one
//! transient service argument for pairing. Normal starts have no argument.
use crate::{Options, start};
use anyhow::{Result, ensure};
use clap::Parser;
use std::{ffi::c_void, panic::catch_unwind, process::ExitCode, ptr::null, time::Duration};
use tokio::sync::Notify;
use windows_sys::Win32::{
    Foundation::{ERROR_CALL_NOT_IMPLEMENTED, ERROR_SERVICE_SPECIFIC_ERROR, NO_ERROR},
    System::Services::*,
};

#[cfg(test)]
mod tests;

const NAME: *const u16 = windows_sys::core::w!("TODAgent");
static STOP: Notify = Notify::const_new();

fn status(state: u32, error: u32) -> SERVICE_STATUS {
    let pending = matches!(state, SERVICE_STOP_PENDING | SERVICE_START_PENDING);
    SERVICE_STATUS {
        dwServiceType: SERVICE_WIN32_OWN_PROCESS,
        dwCurrentState: state,
        dwControlsAccepted: if state == SERVICE_RUNNING {
            SERVICE_ACCEPT_STOP | SERVICE_ACCEPT_SHUTDOWN
        } else {
            0
        },
        dwWin32ExitCode: if error == 0 {
            NO_ERROR
        } else {
            ERROR_SERVICE_SPECIFIC_ERROR
        },
        dwServiceSpecificExitCode: error,
        dwCheckPoint: u32::from(pending),
        dwWaitHint: match state {
            SERVICE_START_PENDING => 90_000,
            SERVICE_STOP_PENDING => 10_000,
            _ => 0,
        },
    }
}

#[derive(Clone, Copy)]
struct Registration(SERVICE_STATUS_HANDLE);
impl Registration {
    fn report(self, state: u32, error: u32) -> Result<()> {
        // SAFETY: the handle is from this process's handler registration
        // and is used only on its owning service thread until STOPPED.
        super::check(unsafe { SetServiceStatus(self.0, &status(state, error)) })?;
        Ok(())
    }
}

pub(crate) struct Boot {
    registration: Registration,
    pub(crate) verify: bool,
    pub(crate) code: Option<String>,
}
impl Boot {
    pub(crate) fn ready(self) -> Result<()> {
        self.registration.report(SERVICE_RUNNING, 0)
    }
}

unsafe extern "system" fn control(
    action: u32,
    _event: u32,
    _data: *mut c_void,
    _context: *mut c_void,
) -> u32 {
    match action {
        SERVICE_CONTROL_SHUTDOWN | SERVICE_CONTROL_STOP => STOP.notify_one(),
        SERVICE_CONTROL_INTERROGATE => (),
        _ => return ERROR_CALL_NOT_IMPLEMENTED,
    }
    NO_ERROR
}

// SAFETY: the manager provides argc NUL-terminated strings while ServiceMain runs.
unsafe fn request(argc: u32, argv: *mut *mut u16) -> Result<Option<String>> {
    ensure!(
        !argv.is_null() && matches!(argc, 1 | 2),
        "Invalid service arguments"
    );
    if argc == 1 {
        return Ok(None);
    }
    let value = unsafe { *argv.add(1) };
    ensure!(!value.is_null(), "Missing setup value");
    let mut text = String::new();
    for i in 0..=128 {
        let ch = unsafe { *value.add(i) };
        if ch == 0 {
            return Ok(Some(text));
        }
        ensure!(ch <= 127, "Invalid setup value");
        text.push(ch as u8 as char);
    }
    anyhow::bail!("Invalid setup length")
}

fn service_result(result: Result<ExitCode>) -> Result<()> {
    ensure!(result? == ExitCode::SUCCESS, "Agent exited unsuccessfully");
    Ok(())
}

fn run(registration: Registration, arg: Option<String>) -> Result<()> {
    let boot = Boot {
        registration,
        verify: arg.is_some(),
        code: arg.filter(|v| v != "verify"),
    };
    let options = Options::try_parse()?;
    let runtime = tokio::runtime::Builder::new_current_thread()
        .enable_all()
        .build()?;
    let result = runtime.block_on(async {
        tokio::select! {
            result = start(options, Some(boot)) => service_result(result),
            _ = STOP.notified() => registration.report(SERVICE_STOP_PENDING, 0),
        }
    });
    runtime.shutdown_timeout(Duration::from_secs(3));
    result
}

unsafe extern "system" fn service_main(argc: u32, argv: *mut *mut u16) {
    // SAFETY: static service name and handler. No context points at the stack.
    let handle = unsafe { RegisterServiceCtrlHandlerExW(NAME, Some(control), null()) };
    if handle.is_null() {
        return;
    }
    let registration = Registration(handle);
    let result = catch_unwind(|| {
        registration.report(SERVICE_START_PENDING, 0)?;
        // SAFETY: the manager owns the argument vector for this callback.
        run(registration, unsafe { request(argc, argv) }?)
    });
    let code = if matches!(result, Ok(Ok(()))) { 0 } else { 1 };
    let _ = registration.report(SERVICE_STOPPED, code);
}

pub(crate) fn dispatch() -> ExitCode {
    let entries = [
        SERVICE_TABLE_ENTRYW {
            lpServiceName: NAME.cast_mut(),
            lpServiceProc: Some(service_main),
        },
        SERVICE_TABLE_ENTRYW::default(),
    ];
    // SAFETY: the null-terminated table and name outlive this blocking call.
    if unsafe { StartServiceCtrlDispatcherW(entries.as_ptr()) } == 0 {
        eprintln!("Start the installed TOD Agent service through Windows.");
        ExitCode::FAILURE
    } else {
        ExitCode::SUCCESS
    }
}
