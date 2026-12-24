//! Hostile and broken PDFs through the real sandboxed helper. Needs `bwrap` and PDFium (`DOCKET_PDFIUM_LIB`, or
//! `DOCKET_TEST_PYTHON` for that environment's copy); without them the test says so and passes.

use docket_knowledge::{check_pdf_pages, use_pdf_helper};
use serde_json::json;

/// A one page PDF printing `words`.
fn pdf(words: &str) -> Vec<u8> {
    let stream = format!("BT /F1 10 Tf 72 700 Td ({words}) Tj ET\n");
    let objects = [
        "<< /Type /Catalog /Pages 2 0 R >>".to_string(),
        "<< /Type /Pages /Kids [4 0 R] /Count 1 >>".to_string(),
        "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>".to_string(),
        "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 842] /Resources << /Font << /F1 3 0 R >> >> \
         /Contents 5 0 R >>"
            .to_string(),
        format!("<< /Length {} >>\nstream\n{stream}endstream", stream.len()),
    ];
    let mut body = "%PDF-1.4\n".to_string();
    let mut offsets = vec![];
    for (number, object) in objects.iter().enumerate() {
        offsets.push(body.len());
        body += &format!("{} 0 obj\n{object}\nendobj\n", number + 1);
    }
    let xref = body.len();
    body += "xref\n0 6\n0000000000 65535 f \n";
    for offset in offsets {
        body += &format!("{offset:010} 00000 n \n");
    }
    body += &format!("trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n");
    body.into_bytes()
}

#[test]
fn hostile_and_broken_files_are_refused_and_a_true_one_is_borne_out() {
    if std::env::var_os("DOCKET_PDFIUM_LIB").is_none() {
        let Ok(interpreter) = std::env::var("DOCKET_TEST_PYTHON") else {
            eprintln!("neither DOCKET_PDFIUM_LIB nor DOCKET_TEST_PYTHON is set; not checked");
            return;
        };
        std::env::set_var("DOCKET_WORKER_CMD", interpreter);
    }
    if !std::path::Path::new("/usr/bin/bwrap").is_file() {
        eprintln!("bwrap is not installed; not checked");
        return;
    }
    use_pdf_helper(env!("CARGO_BIN_EXE_docket-pdf-helper").into());

    let place = json!({"page": 1,
        "bbox": {"l": 70.0, "r": 130.0, "b": 697.0, "t": 710.0, "origin": "BOTTOMLEFT"}});
    let table = json!({"id": "t", "parts": [{"locators": [place]}], "columns": [{}],
        "rows": [{"locator": {"part": 0}, "cells": [{"column": 0, "value": "96", "locator": place}]}]});
    let record = json!({"tables": [table], "blocks": []});
    let check = |file: Vec<u8>| check_pdf_pages(&record, &table, &file);

    // the whole path works: the true page is borne out, another figure is not
    assert_eq!(check(pdf("96")), None);
    assert!(check(pdf("99")).unwrap().contains("does not show"));

    let mut deep = b"%PDF-1.4\n1 0 obj\n".to_vec();
    deep.extend(std::iter::repeat_n(b'[', 3_000_000));
    deep.extend_from_slice(b"\nendobj\ntrailer\n<< /Root 1 0 R >>\n%%EOF\n");
    let mut cyclic = pdf("96");
    let at = cyclic.windows(7).position(|w| w == b"[4 0 R]").unwrap();
    cyclic[at..at + 7].copy_from_slice(b"[2 0 R]");
    let cut = pdf("96")[..60].to_vec();
    for (name, file) in [
        ("empty", vec![]),
        ("not a PDF", b"MZ\x90\0 nothing here".repeat(1000)),
        ("cut short", cut),
        ("deeply nested", deep),
        ("page tree in a circle", cyclic),
    ] {
        let why = check(file);
        assert!(why.is_some(), "{name} was borne out");
        println!("{name}: {why:?}");
    }
    // the service is still able to check after all of that
    assert_eq!(check(pdf("96")), None);
}
