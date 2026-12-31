use super::*;
use std::ptr::null_mut;

#[test]
fn service_stop_requires_a_successful_agent_exit() {
    assert!(service_result(Ok(ExitCode::SUCCESS)).is_ok());
    assert!(service_result(Ok(ExitCode::FAILURE)).is_err());
    let error = anyhow::anyhow!("agent startup failed");
    assert_eq!(
        service_result(Err(error)).unwrap_err().to_string(),
        "agent startup failed"
    );
}

#[test]
fn only_accept_stop_when_running() {
    for state in [SERVICE_START_PENDING, SERVICE_STOP_PENDING, SERVICE_STOPPED] {
        assert_eq!(status(state, 0).dwControlsAccepted, 0);
    }
    let running = status(SERVICE_RUNNING, 0);
    assert_eq!(
        running.dwControlsAccepted,
        SERVICE_ACCEPT_STOP | SERVICE_ACCEPT_SHUTDOWN
    );
    assert_eq!(running.dwCheckPoint, 0);
    assert_eq!(running.dwWaitHint, 0);
    assert!(status(SERVICE_START_PENDING, 0).dwWaitHint > 0);
    let failed = status(SERVICE_STOPPED, 1);
    assert_eq!(failed.dwWin32ExitCode, ERROR_SERVICE_SPECIFIC_ERROR);
    assert_eq!(failed.dwServiceSpecificExitCode, 1);
}

#[test]
fn startup_accepts_only_the_manager_and_one_temporary_value() {
    let mut name = [84, 0];
    let mut code = [65; 129];
    let mut input = [name.as_mut_ptr(), code.as_mut_ptr()];
    // SAFETY: each fixture supplies accessible argument pointers. The last
    // one checks that an unterminated value stops at the documented bound.
    unsafe {
        assert!(request(1, input.as_mut_ptr()).unwrap().is_none());
        assert!(request(0, null_mut()).is_err());
        assert!(request(3, input.as_mut_ptr()).is_err());
        assert!(request(2, input.as_mut_ptr()).is_err());
        code[50] = 0;
        input[1] = code.as_mut_ptr();
        assert_eq!(request(2, input.as_mut_ptr()).unwrap().unwrap().len(), 50);
        input[1] = null_mut();
        assert!(request(2, input.as_mut_ptr()).is_err());
    }
}

#[test]
fn service_cannot_run_as_a_check_or_use_interactive_pairing() {
    for flag in [
        "--pair",
        "--once",
        "--check-setup",
        "--code-stdin",
        "--local-check=example",
    ] {
        assert!(Options::try_parse_from(["tod-agent", "agent.json", "--service", flag]).is_err());
    }
    assert!(
        Options::try_parse_from(["tod-agent", "agent.json", "--service"])
            .unwrap()
            .service
    );
}
