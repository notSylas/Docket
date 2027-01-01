//! Files under one held directory, and nothing else. Every path is resolved by the kernel relative to that descriptor
//! with `openat2`, which refuses to leave it, to follow any link or to cross a mount; every decision is then made on the
//! descriptor that was opened, never on the path again. Without `openat2` nothing is opened at all.
// Most of this module is the Linux implementation.
#![cfg_attr(not(target_os = "linux"), allow(dead_code, unused_imports))]

#[cfg(target_os = "linux")]
use std::ffi::{CStr, CString};
use std::fs::File;
#[cfg(target_os = "linux")]
use std::io::{Read, Write};
#[cfg(target_os = "linux")]
use std::os::fd::{AsRawFd, FromRawFd};
#[cfg(target_os = "linux")]
use std::os::unix::fs::MetadataExt;
use std::path::Path;

const RESOLVE_NO_XDEV: u64 = 0x01;
const RESOLVE_NO_MAGICLINKS: u64 = 0x02;
const RESOLVE_NO_SYMLINKS: u64 = 0x04;
const RESOLVE_BENEATH: u64 = 0x08;

/// Largest file read, copied or written.
pub const MAX_FILE: u64 = 256 * 1024;
/// Folders below the root.
pub const MAX_DEPTH: usize = 4;
/// Entries looked at in one walk.
const MAX_VISITED: usize = 500;
const MAX_NAME: usize = 120;
/// Our own half-written files. Hidden, so no tool ever lists or opens one.
const TEMP: &str = ".docket-tmp-";

#[cfg(target_os = "linux")]
#[repr(C)]
struct OpenHow {
    flags: u64,
    mode: u64,
    resolve: u64,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Fs {
    NotFound,
    Exists,
    /// The name or the thing is not one a tool may touch; why, in words.
    Refused(&'static str),
    TooLarge,
    Unsupported,
    Io(String),
}

impl Fs {
    pub fn say(&self) -> String {
        match self {
            Fs::NotFound => "there is no such file in the workspace".into(),
            Fs::Exists => "something with that name already exists".into(),
            Fs::Refused(why) => (*why).to_string(),
            Fs::TooLarge => format!("it is larger than the {} KB limit", MAX_FILE / 1024),
            Fs::Unsupported => {
                "this system cannot resolve paths safely, so nothing was opened".into()
            }
            Fs::Io(e) => format!("the file system refused it ({e})"),
        }
    }

    #[cfg(target_os = "linux")]
    fn last() -> Fs {
        let e = std::io::Error::last_os_error();
        match e.raw_os_error() {
            Some(libc::ENOENT) => Fs::NotFound,
            Some(libc::EEXIST) => Fs::Exists,
            Some(libc::ELOOP) => Fs::Refused("links are not followed"),
            Some(libc::EXDEV) => Fs::Refused("it leads outside the workspace"),
            Some(libc::ENOTDIR) => Fs::Refused("a part of that path is not a folder"),
            Some(libc::ENOSYS) => Fs::Unsupported,
            _ => Fs::Io(e.kind().to_string()),
        }
    }
}

/// Names that look like they hold a secret.
fn credential_like(name: &str) -> bool {
    let n = name.to_lowercase();
    [
        "password",
        "passwd",
        "secret",
        "credential",
        "apikey",
        "api_key",
        "api-key",
        "private_key",
        "private-key",
        "id_rsa",
        "id_ed25519",
        "netrc",
        "token",
    ]
    .iter()
    .any(|w| n.contains(w))
        || [".pem", ".key", ".env", ".pfx", ".p12", ".kdbx", ".keystore"]
            .iter()
            .any(|s| n.ends_with(s))
}

/// The parts of a path a tool may name: relative, no `.` or `..`, nothing hidden or secret-looking, bounded depth.
pub fn parts(rel: &str) -> Result<Vec<&str>, Fs> {
    if rel.is_empty()
        || rel.starts_with('/')
        || rel.len() > 512
        || rel.chars().any(char::is_control)
        || rel.contains('\\')
    {
        return Err(Fs::Refused("that is not a path inside the workspace"));
    }
    let parts: Vec<&str> = rel.split('/').collect();
    if parts.len() > MAX_DEPTH + 1 {
        return Err(Fs::Refused("that path is too deep"));
    }
    for p in &parts {
        if p.is_empty() || *p == "." || *p == ".." || p.len() > MAX_NAME {
            return Err(Fs::Refused("that is not a path inside the workspace"));
        }
        if p.starts_with('.') {
            return Err(Fs::Refused("hidden files are not available"));
        }
        if credential_like(p) {
            return Err(Fs::Refused(
                "files that look like credentials are not available",
            ));
        }
    }
    Ok(parts)
}

/// What a file was when it was looked at. An approval is bound to this.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Version {
    pub dev: u64,
    pub ino: u64,
    pub size: u64,
    pub sha: String,
}

impl Version {
    pub fn token(&self) -> String {
        format!("{}:{}:{}:{}", self.dev, self.ino, self.size, self.sha)
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Entry {
    pub path: String,
    pub dir: bool,
    pub size: u64,
    pub modified_s: i64,
}

#[derive(Debug, Default)]
pub struct Listing {
    pub entries: Vec<Entry>,
    /// Links, hard-linked files, special files and hidden or secret-looking names that were passed over.
    pub skipped: usize,
    pub truncated: bool,
}

pub fn sha256(bytes: &[u8]) -> String {
    ring::digest::digest(&ring::digest::SHA256, bytes)
        .as_ref()
        .iter()
        .map(|b| format!("{b:02x}"))
        .collect()
}

#[cfg(target_os = "linux")]
fn cstr(s: &str) -> Result<CString, Fs> {
    CString::new(s).map_err(|_| Fs::Refused("that is not a path inside the workspace"))
}

#[cfg(target_os = "linux")]
/// A regular file with one name, within the size limit.
fn plain_file(f: &File) -> Result<std::fs::Metadata, Fs> {
    let m = f.metadata().map_err(|e| Fs::Io(e.kind().to_string()))?;
    if !m.is_file() {
        return Err(Fs::Refused("it is not an ordinary file"));
    }
    if m.nlink() > 1 {
        return Err(Fs::Refused(
            "it has more than one name (a hard link), so it is not opened",
        ));
    }
    if m.len() > MAX_FILE {
        return Err(Fs::TooLarge);
    }
    Ok(m)
}

#[cfg(target_os = "linux")]
pub struct Root {
    fd: File,
}

#[cfg(target_os = "linux")]
impl Root {
    pub fn open(path: &Path) -> Result<Root, Fs> {
        let c = CString::new(path.as_os_str().as_encoded_bytes())
            .map_err(|_| Fs::Refused("bad root"))?;
        // SAFETY: a NUL-terminated path; the descriptor returned is owned by the File.
        let fd = unsafe {
            libc::open(
                c.as_ptr(),
                libc::O_PATH | libc::O_DIRECTORY | libc::O_NOFOLLOW | libc::O_CLOEXEC,
            )
        };
        if fd < 0 {
            return Err(Fs::last());
        }
        // SAFETY: `fd` was just opened and nothing else owns it.
        let root = Root {
            fd: unsafe { File::from_raw_fd(fd) },
        };
        root.at(".", libc::O_PATH | libc::O_DIRECTORY, 0)?;
        Ok(root)
    }

    /// The only way anything below the root is opened.
    fn at(&self, rel: &str, flags: i32, mode: u32) -> Result<File, Fs> {
        let c = cstr(rel)?;
        let how = OpenHow {
            flags: (flags | libc::O_CLOEXEC) as u64,
            mode: u64::from(mode),
            resolve: RESOLVE_BENEATH
                | RESOLVE_NO_SYMLINKS
                | RESOLVE_NO_MAGICLINKS
                | RESOLVE_NO_XDEV,
        };
        // SAFETY: the path and the struct outlive the call, and its size is passed with it.
        let fd = unsafe {
            libc::syscall(
                libc::SYS_openat2,
                self.fd.as_raw_fd(),
                c.as_ptr(),
                std::ptr::from_ref(&how),
                std::mem::size_of::<OpenHow>(),
            )
        };
        if fd < 0 {
            return Err(Fs::last());
        }
        // SAFETY: a fresh descriptor from the kernel.
        Ok(unsafe { File::from_raw_fd(fd as i32) })
    }

    /// The folder a path is in, held open, and the last name.
    fn parent<'a>(&self, rel: &'a str) -> Result<(File, &'a str), Fs> {
        let p = parts(rel)?;
        let name = *p.last().ok_or(Fs::NotFound)?;
        let dir = if p.len() == 1 {
            "."
        } else {
            &rel[..rel.len() - name.len() - 1]
        };
        Ok((self.at(dir, libc::O_RDONLY | libc::O_DIRECTORY, 0)?, name))
    }

    /// The bytes of a file and the version they are.
    pub fn read(&self, rel: &str) -> Result<(Vec<u8>, Version), Fs> {
        parts(rel)?;
        // Non-blocking so that opening a pipe cannot hang; the type is checked before anything is read.
        let f = self.at(rel, libc::O_RDONLY | libc::O_NONBLOCK | libc::O_NOCTTY, 0)?;
        let m = plain_file(&f)?;
        let mut bytes = Vec::with_capacity(m.len() as usize);
        (&f).take(MAX_FILE + 1)
            .read_to_end(&mut bytes)
            .map_err(|e| Fs::Io(e.kind().to_string()))?;
        if bytes.len() as u64 > MAX_FILE {
            return Err(Fs::TooLarge);
        }
        let version = Version {
            dev: m.dev(),
            ino: m.ino(),
            size: bytes.len() as u64,
            sha: sha256(&bytes),
        };
        Ok((bytes, version))
    }

    /// Whether anything at all has that name, without opening it.
    pub fn exists(&self, rel: &str) -> Result<bool, Fs> {
        match self.at(rel, libc::O_PATH | libc::O_NOFOLLOW, 0) {
            Ok(_) => Ok(true),
            Err(Fs::NotFound) => Ok(false),
            // A link by that name is still something by that name.
            Err(Fs::Refused("links are not followed")) => Ok(true),
            Err(e) => Err(e),
        }
    }

    pub fn stat(&self, rel: &str) -> Result<Entry, Fs> {
        parts(rel)?;
        let f = self.at(rel, libc::O_PATH, 0)?;
        let m = f.metadata().map_err(|e| Fs::Io(e.kind().to_string()))?;
        if !m.is_dir() && !m.is_file() {
            return Err(Fs::Refused("it is not an ordinary file or folder"));
        }
        if m.is_file() && m.nlink() > 1 {
            return Err(Fs::Refused(
                "it has more than one name (a hard link), so it is not opened",
            ));
        }
        Ok(Entry {
            path: rel.into(),
            dir: m.is_dir(),
            size: if m.is_dir() { 0 } else { m.len() },
            modified_s: m.mtime(),
        })
    }

    fn names(dir: File) -> Result<Vec<String>, Fs> {
        use std::os::fd::IntoRawFd;
        let fd = dir.into_raw_fd();
        // SAFETY: fdopendir takes ownership of the descriptor; closedir releases both.
        let d = unsafe { libc::fdopendir(fd) };
        if d.is_null() {
            let e = Fs::last();
            // SAFETY: fdopendir failed, so the descriptor is still ours.
            unsafe { libc::close(fd) };
            return Err(e);
        }
        let mut out = vec![];
        loop {
            // SAFETY: `d` is open; the entry is read before the next call.
            let e = unsafe { libc::readdir(d) };
            if e.is_null() || out.len() > MAX_VISITED {
                break;
            }
            // SAFETY: d_name is a NUL-terminated array inside the entry.
            let name = unsafe { CStr::from_ptr((*e).d_name.as_ptr()) };
            match name.to_str() {
                Ok("." | "..") => {}
                Ok(n) => out.push(n.to_string()),
                // A name that is not text is counted and never opened.
                Err(_) => out.push(String::from(".unreadable")),
            }
        }
        // SAFETY: `d` came from fdopendir and is closed once.
        unsafe { libc::closedir(d) };
        out.sort();
        Ok(out)
    }

    /// Everything a tool may see under `under` ("" is the root), breadth first and bounded.
    pub fn walk(&self, under: &str, deep: bool) -> Result<Listing, Fs> {
        if !under.is_empty() {
            parts(under)?;
        }
        let mut out = Listing::default();
        let mut queue = std::collections::VecDeque::from([under.to_string()]);
        let mut visited = 0;
        while let Some(at) = queue.pop_front() {
            let names = self
                .at(
                    if at.is_empty() { "." } else { &at },
                    libc::O_RDONLY | libc::O_DIRECTORY,
                    0,
                )
                .and_then(Self::names);
            let names = match names {
                Ok(n) => n,
                // A folder that cannot be opened is passed over; the one asked for has to open.
                Err(_) if at != under => {
                    out.skipped += 1;
                    continue;
                }
                Err(e) => return Err(e),
            };
            for name in names {
                visited += 1;
                if visited > MAX_VISITED {
                    out.truncated = true;
                    return Ok(out);
                }
                let path = if at.is_empty() {
                    name
                } else {
                    format!("{at}/{name}")
                };
                match self.stat(&path) {
                    Ok(e) => {
                        if e.dir && deep {
                            if path.split('/').count() <= MAX_DEPTH {
                                queue.push_back(path);
                            } else {
                                out.truncated = true;
                            }
                        }
                        out.entries.push(e);
                    }
                    Err(Fs::NotFound) => {}
                    Err(_) => out.skipped += 1,
                }
            }
        }
        out.entries.sort_by(|a, b| a.path.cmp(&b.path));
        Ok(out)
    }

    fn rename_at(dir: &File, from: &str, to: &str, flags: u32) -> Result<(), Fs> {
        let (a, b) = (cstr(from)?, cstr(to)?);
        // SAFETY: two NUL-terminated names relative to one open folder.
        let r = unsafe {
            libc::syscall(
                libc::SYS_renameat2,
                dir.as_raw_fd(),
                a.as_ptr(),
                dir.as_raw_fd(),
                b.as_ptr(),
                flags,
            )
        };
        if r != 0 {
            return Err(Fs::last());
        }
        dir.sync_all().map_err(|e| Fs::Io(e.kind().to_string()))
    }

    fn unlink_temp(dir: &File, name: &str) {
        if let Ok(c) = cstr(name) {
            // SAFETY: a NUL-terminated name in an open folder. Only our own temporary names reach this.
            unsafe { libc::unlinkat(dir.as_raw_fd(), c.as_ptr(), 0) };
        }
    }

    /// A complete temporary file in the folder of the target.
    fn temp(
        &self,
        dir_rel: &str,
        tag: &str,
        bytes: &[u8],
        mode: u32,
    ) -> Result<(File, String), Fs> {
        if bytes.len() as u64 > MAX_FILE {
            return Err(Fs::TooLarge);
        }
        let dir = self.at(dir_rel, libc::O_RDONLY | libc::O_DIRECTORY, 0)?;
        let name = format!("{TEMP}{tag}");
        let path = if dir_rel == "." {
            name.clone()
        } else {
            format!("{dir_rel}/{name}")
        };
        let mut f = self.at(
            &path,
            libc::O_WRONLY | libc::O_CREAT | libc::O_EXCL | libc::O_NOFOLLOW,
            mode,
        )?;
        if let Err(e) = f.write_all(bytes).and_then(|_| f.sync_all()) {
            Self::unlink_temp(&dir, &name);
            return Err(Fs::Io(e.kind().to_string()));
        }
        Ok((dir, name))
    }

    fn folder_of(rel: &str) -> Result<(&str, &str), Fs> {
        let p = parts(rel)?;
        let name = *p.last().ok_or(Fs::NotFound)?;
        Ok((
            if p.len() == 1 {
                "."
            } else {
                &rel[..rel.len() - name.len() - 1]
            },
            name,
        ))
    }

    /// A new file that appears whole or not at all, and never over another.
    pub fn create(&self, rel: &str, bytes: &[u8], tag: &str) -> Result<(), Fs> {
        let (folder, name) = Self::folder_of(rel)?;
        let (dir, temp) = self.temp(folder, tag, bytes, 0o600)?;
        let done = Self::rename_at(&dir, &temp, name, libc::RENAME_NOREPLACE);
        if done.is_err() {
            Self::unlink_temp(&dir, &temp);
        }
        done
    }

    /// Both names in the same folder; refused if the new one is taken.
    pub fn rename(&self, from: &str, to: &str) -> Result<(), Fs> {
        let (a, _) = Self::folder_of(from)?;
        let (b, new) = Self::folder_of(to)?;
        if a != b {
            return Err(Fs::Refused("a rename stays in its folder"));
        }
        let (dir, old) = self.parent(from)?;
        Self::rename_at(&dir, old, new, libc::RENAME_NOREPLACE)
    }

    /// Replace the content of exactly the version that was approved. The two files are swapped in one step and the one that
    /// came out is checked: if it is not the approved version, they are swapped back.
    pub fn replace(
        &self,
        rel: &str,
        expected: &Version,
        bytes: &[u8],
        tag: &str,
    ) -> Result<(), Fs> {
        const CHANGED: Fs = Fs::Refused("the file changed after the preview");
        let (folder, name) = Self::folder_of(rel)?;
        if self.read(rel)?.1 != *expected {
            return Err(CHANGED);
        }
        let mode = self
            .at(rel, libc::O_PATH, 0)?
            .metadata()
            .map_err(|e| Fs::Io(e.kind().to_string()))?
            .mode()
            & 0o777;
        let (dir, temp) = self.temp(folder, tag, bytes, mode)?;
        if let Err(e) = Self::rename_at(&dir, &temp, name, libc::RENAME_EXCHANGE) {
            Self::unlink_temp(&dir, &temp);
            return Err(e);
        }
        let out = if folder == "." {
            temp.clone()
        } else {
            format!("{folder}/{temp}")
        };
        // The old file now has the temporary name, which `parts` would refuse as hidden; it is opened directly.
        let old = self
            .at(&out, libc::O_RDONLY | libc::O_NONBLOCK | libc::O_NOCTTY, 0)
            .and_then(|f| {
                let m = plain_file(&f)?;
                let mut b = vec![];
                (&f).take(MAX_FILE + 1)
                    .read_to_end(&mut b)
                    .map_err(|e| Fs::Io(e.kind().to_string()))?;
                Ok(Version {
                    dev: m.dev(),
                    ino: m.ino(),
                    size: b.len() as u64,
                    sha: sha256(&b),
                })
            });
        if old.as_ref() != Ok(expected) {
            Self::rename_at(&dir, &temp, name, libc::RENAME_EXCHANGE)?;
            Self::unlink_temp(&dir, &temp);
            return Err(CHANGED);
        }
        Self::unlink_temp(&dir, &temp);
        dir.sync_all().map_err(|e| Fs::Io(e.kind().to_string()))
    }
}

/// Resolving a path beneath a folder without being led out of it needs the kernel's help, which only Linux gives here. On
/// other systems there are no file tools: nothing is opened.
#[cfg(not(target_os = "linux"))]
pub struct Root;

#[cfg(not(target_os = "linux"))]
impl Root {
    pub fn open(_path: &Path) -> Result<Root, Fs> {
        Err(Fs::Unsupported)
    }
    pub fn read(&self, _rel: &str) -> Result<(Vec<u8>, Version), Fs> {
        Err(Fs::Unsupported)
    }
    pub fn exists(&self, _rel: &str) -> Result<bool, Fs> {
        Err(Fs::Unsupported)
    }
    pub fn stat(&self, _rel: &str) -> Result<Entry, Fs> {
        Err(Fs::Unsupported)
    }
    pub fn walk(&self, _under: &str, _deep: bool) -> Result<Listing, Fs> {
        Err(Fs::Unsupported)
    }
    pub fn create(&self, _rel: &str, _bytes: &[u8], _tag: &str) -> Result<(), Fs> {
        Err(Fs::Unsupported)
    }
    pub fn rename(&self, _from: &str, _to: &str) -> Result<(), Fs> {
        Err(Fs::Unsupported)
    }
    pub fn replace(
        &self,
        _rel: &str,
        _expected: &Version,
        _bytes: &[u8],
        _tag: &str,
    ) -> Result<(), Fs> {
        Err(Fs::Unsupported)
    }
}

#[cfg(all(test, target_os = "linux"))]
mod tests {
    use super::*;

    #[test]
    fn only_plain_relative_names_are_paths() {
        assert_eq!(parts("reports/a.md").unwrap(), ["reports", "a.md"]);
        for bad in [
            "",
            "/etc/passwd",
            "../x",
            "a/../b",
            "a//b",
            "./a",
            ".env",
            "a/.git/x",
            "id_rsa",
            "x/secrets.txt",
            "server.key",
            "a\\b",
            "a\nb",
            "1/2/3/4/5/6",
        ] {
            assert!(parts(bad).is_err(), "{bad:?}");
        }
    }

    #[test]
    fn nothing_outside_the_root_and_nothing_but_plain_files_is_opened() {
        let dir = tempfile::tempdir().unwrap();
        let root = dir.path().join("ws");
        std::fs::create_dir_all(root.join("sub")).unwrap();
        std::fs::write(dir.path().join("outside.txt"), "outside").unwrap();
        std::fs::write(root.join("sub/a.txt"), "inside").unwrap();
        std::os::unix::fs::symlink(dir.path().join("outside.txt"), root.join("link.txt")).unwrap();
        std::os::unix::fs::symlink(dir.path(), root.join("linkdir")).unwrap();
        std::fs::hard_link(dir.path().join("outside.txt"), root.join("hard.txt")).unwrap();
        let fifo = CString::new(root.join("pipe.txt").as_os_str().as_encoded_bytes()).unwrap();
        // SAFETY: a NUL-terminated path in the scratch folder.
        assert_eq!(unsafe { libc::mkfifo(fifo.as_ptr(), 0o600) }, 0);
        let r = Root::open(&root).unwrap();
        assert_eq!(r.read("sub/a.txt").unwrap().0, b"inside");
        for bad in [
            "link.txt",
            "linkdir/outside.txt",
            "hard.txt",
            "pipe.txt",
            "../outside.txt",
            "sub",
            "nothing.txt",
        ] {
            assert!(r.read(bad).is_err(), "{bad}");
        }
        let l = r.walk("", true).unwrap();
        assert_eq!(
            l.entries
                .iter()
                .map(|e| e.path.as_str())
                .collect::<Vec<_>>(),
            ["sub", "sub/a.txt"]
        );
        assert_eq!(l.skipped, 4);
        // Writing does not go through a link either.
        assert!(r.create("linkdir/new.txt", b"x", "t1").is_err());
        assert_eq!(r.create("link.txt", b"x", "t2"), Err(Fs::Exists));
        assert_eq!(r.create("sub/a.txt", b"x", "t3"), Err(Fs::Exists));
        assert_eq!(
            std::fs::read(dir.path().join("outside.txt")).unwrap(),
            b"outside"
        );
        assert!(!dir.path().join("new.txt").exists());
        assert_eq!(
            std::fs::read_dir(root.join("sub")).unwrap().count(),
            1,
            "no temporary file is left behind"
        );
    }

    #[test]
    fn a_replace_touches_only_the_approved_version() {
        let dir = tempfile::tempdir().unwrap();
        std::fs::write(dir.path().join("a.txt"), "one").unwrap();
        let r = Root::open(dir.path()).unwrap();
        let v = r.read("a.txt").unwrap().1;
        std::fs::write(dir.path().join("a.txt"), "two").unwrap();
        assert!(r.replace("a.txt", &v, b"mine", "t1").is_err());
        assert_eq!(std::fs::read(dir.path().join("a.txt")).unwrap(), b"two");
        let v = r.read("a.txt").unwrap().1;
        r.replace("a.txt", &v, b"mine", "t2").unwrap();
        assert_eq!(std::fs::read(dir.path().join("a.txt")).unwrap(), b"mine");
        assert_eq!(std::fs::read_dir(dir.path()).unwrap().count(), 1);
    }
}
