use super::{
    host::Layout,
    manager::wide,
    plan,
    template::{self, Template},
};
use anyhow::{Result, ensure};
use std::{
    ffi::OsString,
    os::windows::ffi::OsStringExt,
    path::PathBuf,
    ptr::{null, null_mut},
    sync::{
        Mutex,
        atomic::{AtomicBool, Ordering},
    },
};
use windows_sys::{
    Win32::{
        Foundation::HWND,
        System::LibraryLoader::GetModuleHandleW,
        UI::{
            Controls::{Dialogs::*, EM_SETLIMITTEXT},
            Input::KeyboardAndMouse::EnableWindow,
            WindowsAndMessaging::*,
        },
    },
    core::w,
};

const PICK: i32 = 10;
const FILE: i32 = 11;
const CODE: i32 = 12;
const STATUS: i32 = 13;
const REMOVE: i32 = 14;
const DONE: u32 = WM_APP + 1;
static FILE_DATA: Mutex<Option<Template>> = Mutex::new(None);
static RESULT: Mutex<Option<(bool, String)>> = Mutex::new(None);
static BUSY: AtomicBool = AtomicBool::new(false);
static COMPLETE: AtomicBool = AtomicBool::new(false);

fn text(hwnd: HWND, control: i32, s: &str) {
    // SAFETY: all dialog updates are synchronous on the owning thread.
    unsafe {
        SetDlgItemTextW(hwnd, control, wide(s).as_ptr());
    }
}
fn enable(hwnd: HWND, control: i32, on: bool) {
    // SAFETY: the controls belong to this open dialog.
    unsafe {
        EnableWindow(GetDlgItem(hwnd, control), on.into());
    }
}
fn refresh(hwnd: HWND) -> Result<()> {
    let layout = Layout::new()?;
    let paired = layout.paired()?;
    enable(hwnd, REMOVE, paired.is_some());
    enable(hwnd, PICK, paired != Some(true));
    enable(hwnd, CODE, paired != Some(true));
    enable(hwnd, IDOK, true);
    if paired == Some(true) {
        text(hwnd, FILE, "Installed configuration");
        text(hwnd, IDOK, "Update or repair");
        text(
            hwnd,
            STATUS,
            "Keeps the current enrollment and private settings.",
        );
    } else {
        text(hwnd, FILE, "Choose the file from Connected services");
        text(hwnd, IDOK, "Install and pair");
        text(
            hwnd,
            STATUS,
            "Select Windows in TOD, then generate the code and download agent.json.",
        );
    }
    Ok(())
}

fn browse(hwnd: HWND) -> Result<()> {
    let mut path = vec![0u16; 32768];
    let mut choose = OPENFILENAMEW {
        lStructSize: size_of::<OPENFILENAMEW>() as u32,
        hwndOwner: hwnd,
        lpstrFilter: w!("TOD configuration (*.json)\0*.json\0"),
        lpstrFile: path.as_mut_ptr(),
        nMaxFile: path.len() as u32,
        Flags: OFN_FILEMUSTEXIST | OFN_NOCHANGEDIR | OFN_PATHMUSTEXIST | OFN_HIDEREADONLY,
        ..Default::default()
    };
    // SAFETY: the selection buffer is valid for all nMaxFile characters.
    if unsafe { GetOpenFileNameW(&mut choose) } == 0 {
        return Ok(());
    }
    let len = path.iter().take_while(|v| **v != 0).count();
    let file = PathBuf::from(OsString::from_wide(&path[..len]));
    *FILE_DATA.lock().unwrap() = None;
    text(hwnd, FILE, "Choose a valid agent.json");
    text(hwnd, CODE, "");
    let t = template::read(&file, template::WINDOWS)?;
    text(hwnd, FILE, &t.origin);
    text(
        hwnd,
        STATUS,
        &format!("Confirm this server and enrollment in TOD.\r\n{}", t.id),
    );
    *FILE_DATA.lock().unwrap() = Some(t);
    Ok(())
}

fn begin(hwnd: HWND, remove: bool) -> Result<()> {
    let layout = Layout::new()?;
    let mut data = [0u16; 131];
    // SAFETY: size includes space for a terminator. Read only the returned units.
    let size =
        unsafe { GetDlgItemTextW(hwnd, CODE, data.as_mut_ptr(), data.len() as i32) } as usize;
    let code = String::from_utf16(&data[..size])?.trim().to_owned();
    data.fill(0);
    let mut file = FILE_DATA.lock().unwrap();
    let message = if remove {
        "Stop and remove the service? The enrollment and private files will remain on this computer.".to_owned()
    } else {
        plan(layout.paired()?, file.as_ref().map(|f| f.id), &code)?;
        if let Some(t) = file.as_ref() {
            format!(
                "Install the TOD Agent service and pair it with {}?\r\n\r\nEnrollment {}",
                t.origin, t.id
            )
        } else {
            "Update the installed service and keep its current pairing?".into()
        }
    };
    // SAFETY: the confirmation owns no caller data after MessageBoxW returns.
    if unsafe {
        MessageBoxW(
            hwnd,
            wide(&message).as_ptr(),
            w!("TOD Agent"),
            MB_YESNO | MB_DEFBUTTON2 | MB_ICONQUESTION,
        )
    } != IDYES
    {
        return Ok(());
    }
    let selected = file.take();
    drop(file);
    text(hwnd, CODE, "");
    BUSY.store(true, Ordering::Release);
    for id in [PICK, CODE, IDOK, IDCANCEL, REMOVE] {
        enable(hwnd, id, false);
    }
    text(
        hwnd,
        STATUS,
        if remove {
            "Removing service…"
        } else {
            "Setting up the service. This can take up to 90 seconds."
        },
    );
    let window = hwnd as usize;
    std::thread::spawn(move || {
        let result = std::panic::catch_unwind(|| {
            if remove {
                layout.remove()
            } else {
                layout.install(selected, code)
            }
        })
        .unwrap_or_else(|_| {
            Err(anyhow::anyhow!(
                "Setup stopped. Review the installation and try again."
            ))
        });
        *RESULT.lock().unwrap() = Some(match result {
            Ok(s) => (true, s.to_owned()),
            Err(e) => (false, format!("{e:#}")),
        });
        // SAFETY: no pointers travel in this message. The UI reads the
        // synchronized result and prevents closure while work is in flight.
        unsafe {
            PostMessageW(window as HWND, DONE, 0, 0);
        }
    });
    Ok(())
}

unsafe extern "system" fn dialog(hwnd: HWND, msg: u32, wparam: usize, _lparam: isize) -> isize {
    let action = (wparam & 0xffff) as i32;
    if msg == DONE {
        let Some((ok, s)) = RESULT.lock().unwrap().take() else {
            return 0;
        };
        BUSY.store(false, Ordering::Release);
        enable(hwnd, IDCANCEL, true);
        if ok {
            COMPLETE.store(true, Ordering::Release);
            text(hwnd, IDCANCEL, "Close");
        } else if let Err(error) = refresh(hwnd) {
            text(hwnd, STATUS, &error.to_string());
            return 1;
        }
        text(hwnd, STATUS, &s);
        return 1;
    }
    if BUSY.load(Ordering::Acquire) {
        return (msg == WM_COMMAND || msg == WM_CLOSE).into();
    }
    if msg == WM_CLOSE || (msg == WM_COMMAND && action == IDCANCEL) {
        // SAFETY: end our own modal dialog on its UI thread.
        unsafe {
            EndDialog(hwnd, 0);
        }
        return 1;
    }
    if COMPLETE.load(Ordering::Acquire) {
        return 0;
    }
    let result = match msg {
        WM_INITDIALOG => {
            // SAFETY: the password control has no pointer argument here.
            unsafe {
                SendDlgItemMessageW(hwnd, CODE, EM_SETLIMITTEXT, 130, 0);
            }
            enable(hwnd, IDOK, false);
            enable(hwnd, REMOVE, false);
            let start = refresh(hwnd);
            if start.is_ok()
                && std::env::args_os().nth(1).as_deref() == Some(std::ffi::OsStr::new("--remove"))
            {
                ensure_remove(hwnd)
            } else {
                start
            }
        }
        WM_COMMAND if action == PICK => browse(hwnd),
        WM_COMMAND if action == REMOVE => ensure_remove(hwnd),
        WM_COMMAND if action == IDOK => begin(hwnd, false),
        _ => return 0,
    };
    if let Err(e) = result {
        text(hwnd, STATUS, &format!("{e:#}"));
    }
    1
}

fn ensure_remove(hwnd: HWND) -> Result<()> {
    ensure!(
        Layout::new()?.paired()?.is_some(),
        "No managed installation found."
    );
    begin(hwnd, true)
}

pub fn show() {
    // SAFETY: dialog resource 100 is embedded at link time. The callback
    // stays valid for the duration of the modal message pump.
    unsafe {
        if DialogBoxParamW(
            GetModuleHandleW(null()),
            100usize as *const u16,
            null_mut(),
            Some(dialog),
            0,
        ) == -1
        {
            MessageBoxW(
                null_mut(),
                w!("Could not load setup. Use the complete Windows installer."),
                w!("TOD Agent"),
                MB_ICONERROR,
            );
        }
    }
}
