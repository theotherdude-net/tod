use anyhow::{Context, Result, ensure};
use std::{
    ffi::c_void,
    mem::{offset_of, size_of},
    ptr::NonNull,
};
use windows_sys::Win32::{
    Security::{ACCESS_ALLOWED_ACE, ACE_HEADER, PSID, SID},
    System::SystemServices::{ACCESS_ALLOWED_ACE_TYPE, SID_MAX_SUB_AUTHORITIES},
};

/// Read the fixed fields and locate the complete variable-length SID.
///
/// # Safety
/// A non-null pointer must come from GetAce on a validated ACL. Keep the
/// descriptor alive and unchanged through the last use of the returned SID.
pub(super) unsafe fn read_allow(raw: *mut c_void) -> Result<(ACCESS_ALLOWED_ACE, PSID)> {
    let ace = NonNull::new(raw).context("Missing Windows ACL entry")?;
    // SAFETY: a validated ACE includes a header. Check the type and the
    // fixed part of the SID before reading the longer allow record.
    let header = unsafe { ace.cast::<ACE_HEADER>().read_unaligned() };
    const SID_START: usize = offset_of!(ACCESS_ALLOWED_ACE, SidStart);
    const PREFIX: usize = SID_START + offset_of!(SID, SubAuthority);
    let size = usize::from(header.AceSize);
    ensure!(
        u32::from(header.AceType) == ACCESS_ALLOWED_ACE_TYPE && size >= PREFIX,
        "Use a simple allow-only ACL"
    );
    // SAFETY: PREFIX includes the mask and the SID's first eight bytes.
    // Keep the full ACE's provenance for the trailing variable-length SID.
    let (entry, sid) = unsafe {
        (
            ace.cast::<ACCESS_ALLOWED_ACE>().read_unaligned(),
            raw.byte_add(SID_START),
        )
    };
    let count = entry.SidStart.to_ne_bytes()[offset_of!(SID, SubAuthorityCount)];
    ensure!(
        u32::from(count) <= SID_MAX_SUB_AUTHORITIES
            && usize::from(count) * size_of::<u32>() <= size - PREFIX,
        "Incomplete Windows ACL identifier"
    );
    Ok((entry, sid))
}

#[cfg(test)]
mod tests {
    use super::*;
    use windows_sys::Win32::Security::SID_IDENTIFIER_AUTHORITY;

    #[repr(C)]
    struct Record {
        header: ACE_HEADER,
        mask: u32,
        sid: SID,
        second_authority: u32,
    }

    #[test]
    fn allow_entry_requires_a_complete_sid() {
        let mut record = Record {
            header: ACE_HEADER {
                AceType: ACCESS_ALLOWED_ACE_TYPE as u8,
                AceFlags: 1,
                AceSize: size_of::<Record>() as u16,
            },
            mask: 2,
            sid: SID {
                Revision: 1,
                SubAuthorityCount: 2,
                IdentifierAuthority: SID_IDENTIFIER_AUTHORITY {
                    Value: [0, 0, 0, 0, 0, 5],
                },
                SubAuthority: [32],
            },
            second_authority: 544,
        };
        // SAFETY: a live, complete record backs each call, including the
        // shorter declared lengths. No pointer escapes the test.
        unsafe {
            let (entry, sid) = read_allow(std::ptr::from_mut(&mut record).cast()).unwrap();
            assert_eq!(entry.Mask, 2);
            assert_eq!(entry.Header.AceFlags, 1);
            assert_eq!(sid, std::ptr::addr_of_mut!(record.sid).cast());
            for len in [size_of::<ACCESS_ALLOWED_ACE>(), size_of::<Record>() - 4] {
                record.header.AceSize = len as u16;
                assert!(read_allow(std::ptr::from_mut(&mut record).cast()).is_err());
            }
            record.sid.SubAuthorityCount = 1;
            record.sid.SubAuthority = [18];
            assert!(read_allow(std::ptr::from_mut(&mut record).cast()).is_ok());
            record.header.AceType = 1;
            assert!(read_allow(std::ptr::from_mut(&mut record).cast()).is_err());
        }
    }

    #[test]
    fn absent_ace_is_an_error() {
        // SAFETY: a missing output is explicitly permitted and rejected.
        assert!(unsafe { read_allow(std::ptr::null_mut()) }.is_err());
    }
}
