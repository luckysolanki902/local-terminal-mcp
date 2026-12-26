use crate::{Result, Value};
use std::{
    env,
    path::PathBuf,
    process::{Command, Stdio},
};

pub struct Policy {
    pub root: PathBuf,
    pub rules: Vec<Vec<String>>,
    pub limit: usize,
}

fn valid_name(s: &str) -> bool {
    !s.starts_with('.')
        && !s.is_empty()
        && s.bytes()
            .all(|b| b.is_ascii_alphanumeric() || b"_-+.".contains(&b))
}
fn split(s: &str) -> Result<Vec<String>> {
    if s.is_empty()
        || s.len() > 4096
        || s.contains(['\0', '\r', '\n', '|', '&', ';', '<', '>', '$', '\\', '\x60'])
    {
        return Err("use one command and forward slashes");
    }
    let parts = shlex::split(s).ok_or("unclosed quotes")?;
    if !parts.first().is_some_and(|p| valid_name(p)) {
        return Err("expected bare executable name");
    }
    Ok(parts)
}
impl Policy {
    pub fn new(root: PathBuf, allow: &str, limit: usize) -> Result<Self> {
        let root = root.canonicalize().map_err(|_| "invalid root")?;
        if !root.is_dir() || !(1..=32).contains(&limit) {
            return Err("invalid root or capacity");
        }
        let mut rules = vec![];
        if !allow.is_empty() {
            for item in allow.split(',') {
                let rule = split(item)?;
                if rule.iter().any(|s| s.contains(['*', '?', '[', ']'])) {
                    return Err("only literal rules supported");
                }
                rules.push(rule);
            }
        }
        Ok(Self { root, rules, limit })
    }
    pub fn command(&self, r: &Value) -> Result<Command> {
        let args = split(r["command"].as_str().ok_or("missing command")?)?;
        if !self
            .rules
            .iter()
            .any(|rule| rule == &args || (rule.len() == 1 && rule[0] == args[0]))
        {
            return Err("command denied");
        }
        for a in &args[1..] {
            let path = a.split_once('=').map_or(a.as_str(), |(_, v)| v);
            if path.starts_with(['/', '~'])
                || path.as_bytes().get(1) == Some(&b':')
                || a.split('/').any(|v| v == "..")
            {
                return Err("path denied");
            }
        }
        let wd = match r.get("cwd") {
            None => "",
            Some(v) => v.as_str().ok_or("invalid cwd")?,
        };
        let cwd = self
            .root
            .join(wd)
            .canonicalize()
            .map_err(|_| "invalid directory")?;
        if !cwd.starts_with(&self.root) || !cwd.is_dir() {
            return Err("outside root");
        }
        let mut name = args[0].clone();
        if cfg!(windows) && !name.to_ascii_lowercase().ends_with(".exe") {
            name.push_str(".exe")
        }
        let exe = env::split_paths(&env::var_os("PATH").unwrap_or_default())
            .filter(|p| p.is_absolute())
            .map(|p| p.join(&name))
            .find(|p| p.is_file())
            .ok_or("program unavailable")?;
        let mut cmd = Command::new(exe);
        cmd.args(&args[1..])
            .current_dir(cwd)
            .stdin(Stdio::null())
            .env_clear();
        for key in [
            "PATH",
            "HOME",
            "USER",
            "LANG",
            "LC_ALL",
            "LC_CTYPE",
            "TMPDIR",
            "TEMP",
            "TMP",
            "SYSTEMROOT",
            "VIRTUAL_ENV",
            "TERM",
            "TZ",
            "CARGO_HOME",
            "RUSTUP_HOME",
        ] {
            if let Some(v) = env::var_os(key) {
                cmd.env(key, v);
            }
        }
        cmd.env("GIT_TERMINAL_PROMPT", "0").env("NO_COLOR", "1");
        #[cfg(unix)]
        {
            use std::os::unix::process::CommandExt;
            cmd.process_group(0);
        }
        Ok(cmd)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;
    #[test]
    fn reject() {
        for bad in [
            "*",
            "../git",
            "git *",
            "git,",
            "git ??",
            "/git",
            "git | cmd",
            "git '",
        ] {
            assert!(Policy::new(".".into(), bad, 1).is_err(), "{bad}");
        }
        let p = Policy::new(".".into(), "git", 1).unwrap();
        for bad in [
            "",
            "git aa | cat",
            "git --foo=/etc",
            "git ../../etc",
            "git ~",
            "git \n",
            "git $(pwd)",
            "git C:/tmp",
            "git foo;echo",
            "./git",
            "git > file",
            "other",
        ] {
            assert!(p.command(&json!({"command":bad})).is_err(), "{bad}");
        }
        assert!(p.command(&json!({"command":"git","cwd":".."})).is_err());
    }
    #[test]
    fn literal() {
        let p = Policy::new(".".into(), "git --version", 1).unwrap();
        assert!(p.command(&json!({"command":"git --version"})).is_ok());
        assert!(p.command(&json!({"command":"git status"})).is_err());
    }
}
