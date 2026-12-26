use crate::Result;
use std::{env, process::Command};

/// Only dispatch options whose complete semantics we implement. In particular,
/// never drop an approval policy or reinterpret a configured transport.
pub fn eligible(args: &[String], configured: bool) -> bool {
    if configured {
        return false;
    }
    let mut compact = false;
    let mut args = args.iter();
    while let Some(flag) = args.next() {
        match flag.as_str() {
            "--compact" | "--lite" => compact = true,
            "--doctor" => {}
            "--root" | "--max-jobs" | "--allow-commands" => {
                let Some(value) = args.next() else {
                    return false;
                };
                if value.starts_with('-') {
                    return false;
                }
                if flag == "--allow-commands"
                    && (value.is_empty()
                        || value.split(',').any(|s| s.trim().is_empty())
                        || !value
                            .bytes()
                            .all(|b| b.is_ascii_alphanumeric() || b" .,-_+".contains(&b)))
                {
                    return false;
                }
            }
            _ => return false,
        }
    }
    compact
}

pub fn select(args: &[String]) -> Result<()> {
    let configured = env::vars_os().any(|(key, _)| {
        let key = key.to_string_lossy().to_ascii_uppercase();
        key.starts_with("CMDJET_") || key.starts_with("LTMCP_")
    });
    if eligible(args, configured) {
        return Ok(());
    }
    let sibling = env::current_exe()
        .and_then(|path| path.canonicalize())
        .map_err(|_| "cannot locate bundle")?
        .with_file_name(if cfg!(windows) {
            "cmdjet-python.exe"
        } else {
            "cmdjet-python"
        });
    let mut command = Command::new(sibling);
    command.args(args);
    #[cfg(unix)]
    {
        use std::os::unix::process::CommandExt;
        let _ = command.exec();
        Err("cannot launch bundled Python runtime")
    }
    #[cfg(not(unix))]
    {
        let status = command
            .status()
            .map_err(|_| "cannot launch bundled Python runtime")?;
        std::process::exit(status.code().unwrap_or(1))
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn routing() {
        let check = |s: &str, env| {
            eligible(
                &s.split_whitespace().map(str::to_owned).collect::<Vec<_>>(),
                env,
            )
        };
        assert!(check("--compact --max-jobs 4 --root .", false));
        assert!(check("--lite --allow-commands git,rg", false));
        assert!(!check("--compact", true));
        for arg in [
            "--history x",
            "--allow-commands *",
            "--pty",
            "--transport http",
            "--approval tty",
            "--allow-write",
            "--allowlist-file rules",
            "--max-output-bytes 32",
            "--auth-token X",
        ] {
            assert!(!check(&format!("--compact {arg}"), false), "{arg}");
        }
        assert!(!check("approve id", false));
        assert!(!check("", false));
    }
}
