//! Small shared pieces of the Windows implementations.
use std::ffi::OsStr;
use std::io;
use std::os::windows::ffi::OsStrExt;
use std::ptr::{null, null_mut};
use windows_sys::Win32::Foundation::{CloseHandle, LocalFree, HANDLE};
use windows_sys::Win32::Security::Authorization::{
    ConvertSidToStringSidW, ConvertStringSecurityDescriptorToSecurityDescriptorW,
};
use windows_sys::Win32::Security::{
    GetTokenInformation, TokenUser, PSECURITY_DESCRIPTOR, SECURITY_ATTRIBUTES, TOKEN_QUERY,
    TOKEN_USER,
};
use windows_sys::Win32::System::Threading::{
    GetCurrentProcess, OpenProcess, OpenProcessToken, PROCESS_QUERY_LIMITED_INFORMATION,
};

pub(crate) fn wide(text: impl AsRef<OsStr>) -> Vec<u16> {
    text.as_ref().encode_wide().chain([0]).collect()
}

pub(crate) fn check(ok: i32) -> io::Result<()> {
    if ok == 0 {
        Err(io::Error::last_os_error())
    } else {
        Ok(())
    }
}

/// A handle closed when dropped.
pub(crate) struct Owned(pub HANDLE);

// SAFETY: kernel handles may be used from any thread.
unsafe impl Send for Owned {}
// SAFETY: as above; every call on them is synchronised by the kernel.
unsafe impl Sync for Owned {}

impl Drop for Owned {
    fn drop(&mut self) {
        // SAFETY: the handle is open and owned here.
        unsafe { CloseHandle(self.0) };
    }
}

/// The user SID of `process`, as text.
fn sid_of(process: HANDLE) -> io::Result<String> {
    let mut token = null_mut();
    // SAFETY: out-pointers are to locals; the token is closed by `Owned`; the buffer is sized by the first call and holds
    // a TOKEN_USER whose SID points inside it.
    unsafe {
        check(OpenProcessToken(process, TOKEN_QUERY, &mut token))?;
        let token = Owned(token);
        let mut size = 0;
        GetTokenInformation(token.0, TokenUser, null_mut(), 0, &mut size);
        let mut buffer = vec![0u64; (size as usize).div_ceil(8)];
        check(GetTokenInformation(
            token.0,
            TokenUser,
            buffer.as_mut_ptr().cast(),
            size,
            &mut size,
        ))?;
        let user = &*buffer.as_ptr().cast::<TOKEN_USER>();
        let mut text: *mut u16 = null_mut();
        check(ConvertSidToStringSidW(user.User.Sid, &mut text))?;
        let mut length = 0;
        while *text.add(length) != 0 {
            length += 1;
        }
        let sid = String::from_utf16_lossy(std::slice::from_raw_parts(text, length));
        LocalFree(text.cast());
        Ok(sid)
    }
}

pub(crate) fn current_sid() -> io::Result<String> {
    // SAFETY: the pseudo-handle of this process needs no closing.
    sid_of(unsafe { GetCurrentProcess() })
}

/// Whether process `pid` runs as the same user as this one.
pub(crate) fn same_user(pid: u32) -> io::Result<bool> {
    // SAFETY: opens for limited query only; closed by `Owned`.
    let handle = unsafe { OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, 0, pid) };
    if handle.is_null() {
        return Err(io::Error::last_os_error());
    }
    let process = Owned(handle);
    Ok(sid_of(process.0)? == current_sid()?)
}

/// Access for this user and the system only, not inherited from any parent.
pub(crate) struct OwnerOnlySecurity {
    pub descriptor: PSECURITY_DESCRIPTOR,
}

impl OwnerOnlySecurity {
    /// `inherit` adds the object and container inherit flags, for folders.
    pub fn new(inherit: bool) -> io::Result<Self> {
        let sid = current_sid()?;
        let flags = if inherit { "OICI" } else { "" };
        let sddl = wide(format!("D:P(A;{flags};GA;;;{sid})(A;{flags};GA;;;SY)"));
        let mut descriptor = null_mut();
        // SAFETY: a terminated string and an out-pointer; the result is freed on drop.
        unsafe {
            check(ConvertStringSecurityDescriptorToSecurityDescriptorW(
                sddl.as_ptr(),
                1,
                &mut descriptor,
                null_mut(),
            ))?;
        }
        Ok(Self { descriptor })
    }

    pub fn attributes(&self) -> SECURITY_ATTRIBUTES {
        SECURITY_ATTRIBUTES {
            nLength: std::mem::size_of::<SECURITY_ATTRIBUTES>() as u32,
            lpSecurityDescriptor: self.descriptor,
            bInheritHandle: 0,
        }
    }
}

impl Drop for OwnerOnlySecurity {
    fn drop(&mut self) {
        // SAFETY: allocated by the conversion function above.
        unsafe { LocalFree(self.descriptor) };
    }
}

#[allow(dead_code)]
pub(crate) const NULL_SECURITY: *const SECURITY_ATTRIBUTES = null();
