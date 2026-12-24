//! The text layer of a PDF, read with the PDFium library that the Python importer reads it with (`pypdfium2`), so both
//! see the same characters in the same places. Loaded at run time; without it no PDF table is vouched for.
//!
//! PDFium parses untrusted files: [`with`] is only for the isolated helper process (`pdf_helper`), never the service.

use std::cell::OnceCell;
use std::ffi::{c_char, c_double, c_int, c_ushort, c_void};
use std::path::{Path, PathBuf};
use std::sync::{Mutex, OnceLock, PoisonError};

use libloading::Library;

type Handle = *mut c_void;

struct Api {
    load: unsafe extern "C" fn(*const c_void, usize, *const c_char) -> Handle,
    close: unsafe extern "C" fn(Handle),
    page_count: unsafe extern "C" fn(Handle) -> c_int,
    load_page: unsafe extern "C" fn(Handle, c_int) -> Handle,
    close_page: unsafe extern "C" fn(Handle),
    width: unsafe extern "C" fn(Handle) -> f32,
    height: unsafe extern "C" fn(Handle) -> f32,
    text_load: unsafe extern "C" fn(Handle) -> Handle,
    text_close: unsafe extern "C" fn(Handle),
    count_chars: unsafe extern "C" fn(Handle) -> c_int,
    unicode: unsafe extern "C" fn(Handle, c_int) -> u32,
    char_box: unsafe extern "C" fn(
        Handle,
        c_int,
        *mut c_double,
        *mut c_double,
        *mut c_double,
        *mut c_double,
    ) -> c_int,
    bounded: unsafe extern "C" fn(
        Handle,
        c_double,
        c_double,
        c_double,
        c_double,
        *mut c_ushort,
        c_int,
    ) -> c_int,
    _library: Library,
}

/// PDFium is not thread safe: one document is read at a time.
static LOCK: Mutex<()> = Mutex::new(());
static API: OnceLock<Option<Api>> = OnceLock::new();

/// The copy inside one Python environment, whatever its Python version.
fn inside(environment: &Path) -> Option<PathBuf> {
    std::fs::read_dir(environment.join("lib"))
        .ok()?
        .filter_map(|entry| {
            let found = entry
                .ok()?
                .path()
                .join("site-packages/pypdfium2_raw/libpdfium.so");
            found.is_file().then_some(found)
        })
        .next()
}

/// `DOCKET_PDFIUM_LIB`, else the copy of the installed environment (`DOCKET_PREFIX`, as the launcher sets it), else of
/// the environment the configured worker command runs from.
pub(crate) fn location() -> Option<PathBuf> {
    if let Some(named) = std::env::var_os("DOCKET_PDFIUM_LIB") {
        return Some(PathBuf::from(named)).filter(|p| p.is_file());
    }
    let installed = std::env::var_os("DOCKET_PREFIX").map(|p| PathBuf::from(p).join("venv"));
    if let Some(found) = installed.as_deref().and_then(inside) {
        return Some(found);
    }
    let command = std::env::var("DOCKET_WORKER_CMD").ok()?;
    let program = PathBuf::from(command.split_whitespace().next()?);
    // a bare program name would have to be searched for on PATH, which is never done
    inside(program.parent().filter(|p| p.is_absolute())?.parent()?)
}

fn open(path: &Path) -> Option<Api> {
    // SAFETY: the library is PDFium as shipped with pypdfium2, and every symbol below is declared with the signature of
    // PDFium's public C headers (fpdfview.h, fpdf_text.h).
    unsafe {
        let library = Library::new(path).ok()?;
        macro_rules! symbol {
            ($name:literal) => {
                *library.get(concat!($name, "\0").as_bytes()).ok()?
            };
        }
        let init: unsafe extern "C" fn() = symbol!("FPDF_InitLibrary");
        let api = Api {
            load: symbol!("FPDF_LoadMemDocument64"),
            close: symbol!("FPDF_CloseDocument"),
            page_count: symbol!("FPDF_GetPageCount"),
            load_page: symbol!("FPDF_LoadPage"),
            close_page: symbol!("FPDF_ClosePage"),
            width: symbol!("FPDF_GetPageWidthF"),
            height: symbol!("FPDF_GetPageHeightF"),
            text_load: symbol!("FPDFText_LoadPage"),
            text_close: symbol!("FPDFText_ClosePage"),
            count_chars: symbol!("FPDFText_CountChars"),
            unicode: symbol!("FPDFText_GetUnicode"),
            char_box: symbol!("FPDFText_GetCharBox"),
            bounded: symbol!("FPDFText_GetBoundedText"),
            _library: library,
        };
        init();
        Some(api)
    }
}

/// A character that is printed, at the centre of its box in the page's own (bottom-left) coordinates.
pub(crate) struct Glyph {
    pub ch: char,
    pub x: f64,
    pub y: f64,
}

pub(crate) struct Page {
    pub width: f64,
    pub height: f64,
    api: &'static Api,
    glyphs: OnceCell<Vec<Glyph>>,
    page: Handle,
    text: Handle,
}

/// One open document.
pub(crate) struct Document {
    api: &'static Api,
    document: Handle,
    pub pages: Vec<Page>,
    _bytes: Vec<u8>,
}

/// Most pages a table check reads.
const MAX_PAGES: c_int = 2_000;

/// Runs `read` over the document; `None` when PDFium is not available or cannot open the file.
pub(crate) fn with<T>(
    library: &Path,
    bytes: Vec<u8>,
    read: impl FnOnce(&Document) -> T,
) -> Option<T> {
    let api = API.get_or_init(|| open(library)).as_ref()?;
    let _one = LOCK.lock().unwrap_or_else(PoisonError::into_inner);
    // SAFETY: the bytes outlive the document (both are dropped together, the document first), handles are checked for
    // null and closed once, and the lock keeps every call on one thread at a time.
    let mut document = unsafe {
        let handle = (api.load)(bytes.as_ptr().cast(), bytes.len(), std::ptr::null());
        if handle.is_null() {
            return None;
        }
        Document {
            api,
            document: handle,
            pages: vec![],
            _bytes: bytes,
        }
    };
    // SAFETY: as above.
    unsafe {
        let count = (api.page_count)(document.document);
        if count <= 0 || count > MAX_PAGES {
            return None;
        }
        for number in 0..count {
            let page = (api.load_page)(document.document, number);
            if page.is_null() {
                return None;
            }
            let text = (api.text_load)(page);
            if text.is_null() {
                (api.close_page)(page);
                return None;
            }
            document.pages.push(Page {
                width: f64::from((api.width)(page)),
                height: f64::from((api.height)(page)),
                api,
                glyphs: OnceCell::new(),
                page,
                text,
            });
        }
    }
    Some(read(&document))
}

impl Page {
    /// Every printed character of the page, read when first asked for.
    pub fn glyphs(&self) -> &[Glyph] {
        self.glyphs.get_or_init(|| {
            let mut glyphs = vec![];
            // SAFETY: a page lives inside its `Document`, whose text handle stays open and whose maker holds the lock.
            unsafe {
                for index in 0..(self.api.count_chars)(self.text).max(0) {
                    let Some(ch) = char::from_u32((self.api.unicode)(self.text, index)) else {
                        continue;
                    };
                    let (mut l, mut r, mut b, mut t) = (0.0, 0.0, 0.0, 0.0);
                    if ch.is_whitespace()
                        || (self.api.char_box)(self.text, index, &mut l, &mut r, &mut b, &mut t)
                            == 0
                    {
                        continue;
                    }
                    glyphs.push(Glyph {
                        ch,
                        x: (l + r) / 2.0,
                        y: (b + t) / 2.0,
                    });
                }
            }
            glyphs
        })
    }
}

impl Document {
    /// The text PDFium finds inside a rectangle of a page (by intersection).
    pub fn bounded(&self, page: &Page, left: f64, bottom: f64, right: f64, top: f64) -> String {
        // SAFETY: the page's text handle is open while `self` is; the first call asks for the length, and the second
        // writes at most that many code units into a buffer of that length.
        unsafe {
            let api = self.api;
            let needed =
                (api.bounded)(page.text, left, top, right, bottom, std::ptr::null_mut(), 0);
            if needed <= 0 {
                return String::new();
            }
            let mut buffer = vec![0u16; needed as usize];
            let written = (api.bounded)(
                page.text,
                left,
                top,
                right,
                bottom,
                buffer.as_mut_ptr(),
                needed,
            );
            buffer.truncate(written.clamp(0, needed) as usize);
            String::from_utf16_lossy(&buffer)
                .trim_end_matches('\0')
                .to_string()
        }
    }
}

impl Drop for Document {
    fn drop(&mut self) {
        // SAFETY: each handle was opened once in `with` and is closed once here, pages before their document.
        unsafe {
            for page in &self.pages {
                (self.api.text_close)(page.text);
                (self.api.close_page)(page.page);
            }
            (self.api.close)(self.document);
        }
    }
}
