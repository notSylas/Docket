//! Files: privacy, identity, opening without following links, and publishing by rename.
//!
//! Unix permission bits have no Windows equivalent. There the protection is the access list of the folder
//! ([`make_private_dir`] and [`protect_dir`]), which everything created inside inherits.
use std::fs::{self, File, OpenOptions};
use std::io;
use std::path::Path;

/// Files this process and its children create are their owner's alone.
pub fn private_umask() {
    // SAFETY: umask(2) only sets this process's file creation mask.
    #[cfg(unix)]
    unsafe {
        libc::umask(0o077)
    };
}

/// Create the file with this mode (Unix). On Windows the folder's access list applies.
pub fn mode(options: &mut OpenOptions, bits: u32) -> &mut OpenOptions {
    #[cfg(unix)]
    {
        use std::os::unix::fs::OpenOptionsExt;
        options.mode(bits);
    }
    let _ = bits;
    options
}

/// Open the named thing itself, never a link's target, and never wait on a pipe or device. Replaces any other custom
/// open flags. Check the opened file's type afterwards, or use [`open_nofollow`].
pub fn no_follow(options: &mut OpenOptions) -> &mut OpenOptions {
    #[cfg(unix)]
    {
        use std::os::unix::fs::OpenOptionsExt;
        options
            .custom_flags(libc::O_NOFOLLOW | libc::O_NONBLOCK | libc::O_NOCTTY | libc::O_CLOEXEC);
    }
    #[cfg(windows)]
    {
        use std::os::windows::fs::OpenOptionsExt;
        options.custom_flags(0x0020_0000 | 0x0200_0000); // open reparse point, allow folders
    }
    options
}

/// Open an existing file for reading, refusing a symbolic link (or any Windows reparse point) as the last component.
pub fn open_nofollow(path: &Path) -> io::Result<File> {
    let file = no_follow(OpenOptions::new().read(true)).open(path)?;
    if file.metadata()?.file_type().is_symlink() {
        return Err(io::Error::new(
            io::ErrorKind::InvalidInput,
            "a link is not followed here",
        ));
    }
    Ok(file)
}

/// Set Unix permission bits. Does nothing on Windows, where the folder's access list protects the file.
pub fn set_mode(path: &Path, bits: u32) -> io::Result<()> {
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        fs::set_permissions(path, fs::Permissions::from_mode(bits))
    }
    #[cfg(not(unix))]
    {
        let _ = bits;
        fs::metadata(path).map(|_| ())
    }
}

pub fn set_file_mode(file: &File, bits: u32) -> io::Result<()> {
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        file.set_permissions(fs::Permissions::from_mode(bits))
    }
    #[cfg(not(unix))]
    {
        let _ = (file, bits);
        Ok(())
    }
}

/// Restrict a folder and what is created in it to this user.
pub fn protect_dir(path: &Path) -> io::Result<()> {
    #[cfg(unix)]
    {
        set_mode(path, 0o700)
    }
    #[cfg(windows)]
    {
        use crate::win::{check, wide, OwnerOnlySecurity};
        use windows_sys::Win32::Security::{
            SetFileSecurityW, DACL_SECURITY_INFORMATION, PROTECTED_DACL_SECURITY_INFORMATION,
        };
        let security = OwnerOnlySecurity::new(true)?;
        let name = wide(path);
        // SAFETY: a terminated path and a valid descriptor.
        check(unsafe {
            SetFileSecurityW(
                name.as_ptr(),
                DACL_SECURITY_INFORMATION | PROTECTED_DACL_SECURITY_INFORMATION,
                security.descriptor,
            )
        })
    }
}

/// Create a folder only this user can use, with its parents. An existing folder is left as it is.
pub fn make_private_dir(path: &Path) -> io::Result<()> {
    if path.is_dir() {
        return Ok(());
    }
    let mut builder = fs::DirBuilder::new();
    builder.recursive(true);
    #[cfg(unix)]
    {
        use std::os::unix::fs::DirBuilderExt;
        builder.mode(0o700);
    }
    builder.create(path)?;
    if cfg!(windows) {
        protect_dir(path)?;
    }
    Ok(())
}

/// What identifies a file whatever it is called.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
pub struct FileId {
    pub dev: u64,
    pub ino: u64,
}

/// The identity and number of names of an open file.
pub fn identity(file: &File) -> io::Result<(FileId, u64)> {
    #[cfg(unix)]
    {
        use std::os::unix::fs::MetadataExt;
        let meta = file.metadata()?;
        Ok((
            FileId {
                dev: meta.dev(),
                ino: meta.ino(),
            },
            meta.nlink(),
        ))
    }
    #[cfg(windows)]
    {
        use std::os::windows::io::AsRawHandle;
        use windows_sys::Win32::Storage::FileSystem::{
            GetFileInformationByHandle, BY_HANDLE_FILE_INFORMATION,
        };
        // SAFETY: an open handle and a zeroed structure of the expected type.
        unsafe {
            let mut info: BY_HANDLE_FILE_INFORMATION = std::mem::zeroed();
            crate::win::check(GetFileInformationByHandle(file.as_raw_handle(), &mut info))?;
            let ino = u64::from(info.nFileIndexHigh) << 32 | u64::from(info.nFileIndexLow);
            Ok((
                FileId {
                    dev: u64::from(info.dwVolumeSerialNumber),
                    ino,
                },
                u64::from(info.nNumberOfLinks),
            ))
        }
    }
}

/// The identity of what `path` names, without following a final link.
pub fn path_identity(path: &Path) -> io::Result<FileId> {
    #[cfg(unix)]
    {
        use std::os::unix::fs::MetadataExt;
        let meta = fs::symlink_metadata(path)?;
        Ok(FileId {
            dev: meta.dev(),
            ino: meta.ino(),
        })
    }
    #[cfg(windows)]
    {
        let file = no_follow(OpenOptions::new().access_mode_zero()).open(path)?;
        identity(&file).map(|(id, _)| id)
    }
}

#[cfg(windows)]
trait AccessModeZero {
    fn access_mode_zero(&mut self) -> &mut Self;
}

#[cfg(windows)]
impl AccessModeZero for OpenOptions {
    fn access_mode_zero(&mut self) -> &mut Self {
        use std::os::windows::fs::OpenOptionsExt;
        self.access_mode(0)
    }
}

/// Whether the file or folder belongs to this user. On Windows ownership is not consulted: the access list decides.
pub fn owned_by_me(path: &Path) -> io::Result<bool> {
    #[cfg(unix)]
    {
        use std::os::unix::fs::MetadataExt;
        // SAFETY: geteuid has no preconditions and cannot fail.
        Ok(fs::symlink_metadata(path)?.uid() == unsafe { libc::geteuid() })
    }
    #[cfg(not(unix))]
    {
        fs::symlink_metadata(path).map(|_| true)
    }
}

/// The path an open file really has now, to compare with the one that was asked for.
pub fn path_of(file: &File) -> io::Result<std::path::PathBuf> {
    #[cfg(target_os = "linux")]
    {
        use std::os::fd::AsRawFd;
        fs::read_link(format!("/proc/self/fd/{}", file.as_raw_fd()))
    }
    #[cfg(target_os = "macos")]
    {
        use std::os::fd::AsRawFd;
        use std::os::unix::ffi::OsStringExt;
        let mut buffer = vec![0u8; libc::PATH_MAX as usize];
        // SAFETY: F_GETPATH writes at most PATH_MAX bytes, terminated.
        if unsafe { libc::fcntl(file.as_raw_fd(), libc::F_GETPATH, buffer.as_mut_ptr()) } != 0 {
            return Err(io::Error::last_os_error());
        }
        buffer.truncate(buffer.iter().position(|b| *b == 0).unwrap_or(0));
        Ok(std::ffi::OsString::from_vec(buffer).into())
    }
    #[cfg(windows)]
    {
        use std::os::windows::ffi::OsStringExt;
        use std::os::windows::io::AsRawHandle;
        use windows_sys::Win32::Storage::FileSystem::GetFinalPathNameByHandleW;
        let mut buffer = vec![0u16; 32768];
        // SAFETY: the stated capacity is the buffer's.
        let length = unsafe {
            GetFinalPathNameByHandleW(
                file.as_raw_handle(),
                buffer.as_mut_ptr(),
                buffer.len() as u32,
                0,
            )
        } as usize;
        if length == 0 || length >= buffer.len() {
            return Err(io::Error::last_os_error());
        }
        Ok(std::ffi::OsString::from_wide(&buffer[..length]).into())
    }
    #[cfg(not(any(target_os = "linux", target_os = "macos", windows)))]
    {
        let _ = file;
        Err(crate::unsupported("reading the path of an open file"))
    }
}

/// Whether two absolute paths name the same place. Windows and macOS file names ignore case, and Windows reports an
/// open file with a `\\?\` prefix that the name it was opened by may not carry.
pub fn same_path(left: &Path, right: &Path) -> bool {
    if !cfg!(any(windows, target_os = "macos")) {
        return left == right;
    }
    let spelled = |path: &Path| {
        let text = path.to_string_lossy().replace('\\', "/").to_lowercase();
        text.strip_prefix("//?/").unwrap_or(&text).to_string()
    };
    spelled(left) == spelled(right)
}

/// Rename `from` to `to` only if nothing is called `to`.
pub fn rename_noreplace(from: &Path, to: &Path) -> io::Result<()> {
    #[cfg(target_os = "linux")]
    {
        linux_rename(from, to, libc::RENAME_NOREPLACE)
    }
    #[cfg(target_os = "macos")]
    {
        mac_rename(from, to, libc::RENAME_EXCL)
    }
    #[cfg(windows)]
    {
        use crate::win::{check, wide};
        use windows_sys::Win32::Storage::FileSystem::{MoveFileExW, MOVEFILE_WRITE_THROUGH};
        let (from, to) = (wide(from), wide(to));
        // SAFETY: two terminated paths. Without the replace flag an existing target makes the call fail.
        check(unsafe { MoveFileExW(from.as_ptr(), to.as_ptr(), MOVEFILE_WRITE_THROUGH) })
    }
    #[cfg(not(any(target_os = "linux", target_os = "macos", windows)))]
    {
        let _ = (from, to);
        Err(crate::unsupported("renaming without replacing"))
    }
}

/// Swap two names in one step. Windows has no such operation and returns an error.
pub fn rename_exchange(a: &Path, b: &Path) -> io::Result<()> {
    #[cfg(target_os = "linux")]
    {
        linux_rename(a, b, libc::RENAME_EXCHANGE)
    }
    #[cfg(target_os = "macos")]
    {
        mac_rename(a, b, libc::RENAME_SWAP)
    }
    #[cfg(not(any(target_os = "linux", target_os = "macos")))]
    {
        let _ = (a, b);
        Err(crate::unsupported("exchanging two names atomically"))
    }
}

#[cfg(unix)]
fn c_path(path: &Path) -> io::Result<std::ffi::CString> {
    use std::os::unix::ffi::OsStrExt;
    std::ffi::CString::new(path.as_os_str().as_bytes())
        .map_err(|_| io::ErrorKind::InvalidInput.into())
}

#[cfg(target_os = "linux")]
fn linux_rename(from: &Path, to: &Path, flags: libc::c_uint) -> io::Result<()> {
    let (from, to) = (c_path(from)?, c_path(to)?);
    // SAFETY: two terminated paths, resolved from the current folder.
    let done = unsafe {
        libc::syscall(
            libc::SYS_renameat2,
            libc::AT_FDCWD,
            from.as_ptr(),
            libc::AT_FDCWD,
            to.as_ptr(),
            flags,
        )
    };
    if done == 0 {
        Ok(())
    } else {
        Err(io::Error::last_os_error())
    }
}

#[cfg(target_os = "macos")]
fn mac_rename(from: &Path, to: &Path, flags: libc::c_uint) -> io::Result<()> {
    let (from, to) = (c_path(from)?, c_path(to)?);
    // SAFETY: two terminated paths.
    if unsafe { libc::renamex_np(from.as_ptr(), to.as_ptr(), flags) } == 0 {
        Ok(())
    } else {
        Err(io::Error::last_os_error())
    }
}

/// The Unix builder methods, usable on every system.
pub trait Private {
    /// Create with these Unix permission bits. On Windows the folder's access list applies.
    fn private_mode(&mut self, bits: u32) -> &mut Self;
}

impl Private for OpenOptions {
    fn private_mode(&mut self, bits: u32) -> &mut Self {
        mode(self, bits)
    }
}

impl Private for fs::DirBuilder {
    fn private_mode(&mut self, bits: u32) -> &mut Self {
        #[cfg(unix)]
        {
            use std::os::unix::fs::DirBuilderExt;
            self.mode(bits);
        }
        let _ = bits;
        self
    }
}

pub trait NoFollow {
    /// See [`no_follow`].
    fn nofollow(&mut self) -> &mut Self;
}

impl NoFollow for OpenOptions {
    fn nofollow(&mut self) -> &mut Self {
        no_follow(self)
    }
}

/// The permission bits of a file; on systems without them, owner-only.
pub fn unix_mode(meta: &fs::Metadata) -> u32 {
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        meta.permissions().mode()
    }
    #[cfg(not(unix))]
    {
        if meta.is_dir() {
            0o700
        } else {
            0o600
        }
    }
}

/// Whether this file may be run: an execute bit on Unix, an existing file elsewhere.
pub fn is_executable(path: &Path) -> bool {
    path.is_file() && (!cfg!(unix) || fs::metadata(path).is_ok_and(|m| unix_mode(&m) & 0o111 != 0))
}

/// A symbolic link. Windows allows it only with a privilege, and the error is returned as it is.
pub fn symlink(target: &Path, link: &Path) -> io::Result<()> {
    #[cfg(unix)]
    {
        std::os::unix::fs::symlink(target, link)
    }
    #[cfg(windows)]
    {
        if target.is_dir() {
            std::os::windows::fs::symlink_dir(target, link)
        } else {
            std::os::windows::fs::symlink_file(target, link)
        }
    }
}

/// Whether a failed hard link means the file system cannot do it (copy instead), rather than that something is wrong.
pub fn hard_link_unsupported(error: &io::Error) -> bool {
    #[cfg(unix)]
    {
        matches!(
            error.raw_os_error(),
            Some(libc::EPERM | libc::EOPNOTSUPP | libc::EMLINK | libc::EXDEV)
        )
    }
    #[cfg(not(unix))]
    {
        !matches!(
            error.kind(),
            io::ErrorKind::AlreadyExists | io::ErrorKind::NotFound
        )
    }
}

/// Make a finished file durable. Windows flushes only through a handle that may write.
pub fn sync_file(path: &Path) -> io::Result<()> {
    OpenOptions::new()
        .read(true)
        .write(cfg!(windows))
        .open(path)?
        .sync_all()
}

/// Make the names in a folder durable. Windows has no such call for folders; NTFS journals the names itself.
pub fn sync_dir(path: &Path) -> io::Result<()> {
    if cfg!(windows) {
        return Ok(());
    }
    File::open(path)?.sync_all()
}
