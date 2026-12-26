// Copyright 2026 Roy Woods
//! Golden parity CLI. `--check` must report 0 gap / 0 fail.

use clap::Parser;
use guidopress::parity::{crate_root, format_report, run_check};
use std::path::PathBuf;

#[derive(Parser)]
#[command(about = "Compare the Rust port with goldens captured from the frozen Python reference")]
struct Args {
    /// Run the parity check and exit non-zero on any gap or fail.
    #[arg(long)]
    check: bool,
    /// Directory of golden JSON files.
    #[arg(long)]
    goldens: Option<PathBuf>,
}

fn main() {
    let args = Args::parse();
    let goldens = args.goldens.unwrap_or_else(|| crate_root().join("goldens"));
    let report = run_check(&goldens);
    println!("{}", format_report(&report));
    for gap in &report.gaps {
        eprintln!("gap: {gap}");
    }
    for fail in &report.fails {
        eprintln!("fail: {fail}");
    }
    if args.check && (!report.gaps.is_empty() || !report.fails.is_empty()) {
        std::process::exit(1);
    }
}
