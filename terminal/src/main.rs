mod preview;
mod ssh;
mod tui;

use anyhow::Result;
use clap::{Parser, Subcommand};

#[derive(Parser)]
#[command(about = "The Other Dude • operator tools")]
struct Cli {
    #[command(subcommand)]
    command: Command,
}

#[derive(Subcommand)]
enum Command {
    /// Start a key-only SSH session on a preconfigured TOD gateway.
    Connect(ssh::Connect),
    /// Gateway forced command for one organization (requires OpenSSH ExposeAuthInfo).
    Tui(tui::Options),
    /// Convert a sanitized device-list CSV to a local Bulk Add preview.
    Preview(preview::Options),
    /// Configure local evidence, operator notes or the read-only MCP server.
    #[command(disable_help_flag = true)]
    Agent(Companion),
    /// Retrieve a bounded JSON or Markdown evidence page.
    #[command(disable_help_flag = true)]
    Context(Companion),
}

#[derive(clap::Args)]
struct Companion {
    #[arg(trailing_var_arg = true, allow_hyphen_values = true)]
    args: Vec<std::ffi::OsString>,
}

fn companion(command: &str, opts: Companion) -> Result<()> {
    use anyhow::Context;
    let result = std::process::Command::new("tod-local")
        .arg(command)
        .args(opts.args)
        .status()
        .context("Install the optional tod-local companion and add it to PATH")?;
    std::process::exit(result.code().unwrap_or(1))
}

fn main() -> Result<()> {
    match Cli::parse().command {
        Command::Agent(args) => companion("agent", args),
        Command::Context(args) => companion("context", args),
        Command::Connect(opts) => ssh::connect(opts),
        Command::Tui(opts) => tui::run(opts),
        Command::Preview(opts) => preview::run(opts),
    }
}
