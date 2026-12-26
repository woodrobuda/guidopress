// Copyright 2026 Roy Woods
use guidopress::parity::{crate_root, run_check};

#[test]
fn golden_parity_has_zero_gap_and_zero_fail() {
    let report = run_check(&crate_root().join("goldens"));
    assert!(
        report.gaps.is_empty() && report.fails.is_empty(),
        "gaps={:?} fails={:?}",
        report.gaps,
        report.fails
    );
}
