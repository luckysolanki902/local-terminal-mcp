use crate::{Policy, Result, Value, fields, number, wait};
use regex_lite::Regex;
use serde_json::json;
use std::{
    collections::VecDeque,
    io::Read,
    process::{Child, Command},
    sync::{Arc, Condvar, LazyLock, Mutex},
    thread,
    time::{Duration, Instant},
};
use zeroize::Zeroize;
const CAP: usize = 262144;
static SECRET: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(r"(?i)\b(?:password|passwd|api[_-]?key|secret|token|authorization|bearer)[\s:=]+(?:bearer\s+)?[^\s,;]+").unwrap()
});
static ERRORS: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(r"(?i)\b(error\w*|fail\w*|panic|exception|warning|fatal)\b").unwrap()
});
static ANSI: LazyLock<Regex> = LazyLock::new(|| Regex::new(r"\x1b\[[0-?]*[ -/]*[@-~]").unwrap());

#[derive(Default)]
struct State {
    bytes: VecDeque<u8>,
    total: u64,
    exit: Option<i32>,
    status: &'static str,
    cancel: bool,
    drained: bool,
    incomplete: bool,
    finished: Option<Instant>,
}
impl Drop for State {
    fn drop(&mut self) {
        let (first, last) = self.bytes.as_mut_slices();
        first.zeroize();
        last.zeroize();
    }
}
pub struct Job {
    pub id: String,
    inner: Mutex<State>,
    changed: Condvar,
}
impl Job {
    pub fn ready(&self, pattern: &str) -> bool {
        let mut state = self.inner.lock().unwrap();
        state.status == "running"
            && state
                .bytes
                .make_contiguous()
                .windows(pattern.len())
                .any(|v| v == pattern.as_bytes())
    }
    pub fn status(&self) -> &'static str {
        self.inner.lock().unwrap().status
    }
    pub fn cancel(&self) {
        self.inner.lock().unwrap().cancel = true;
        self.changed.notify_all()
    }
    pub fn wait_done(&self, time: Duration) -> &'static str {
        self.changed
            .wait_timeout_while(self.inner.lock().unwrap(), time, |s| s.status == "running")
            .unwrap()
            .0
            .status
    }
    fn pump(&self, mut pipe: std::io::PipeReader) {
        let mut buf = [0; 16384];
        let mut filter = crate::privacy::Filter::default();
        loop {
            let n = match pipe.read(&mut buf) {
                Ok(0) => break,
                Ok(n) => n,
                Err(e) if e.kind() == std::io::ErrorKind::Interrupted => continue,
                Err(_) => {
                    self.inner.lock().unwrap().incomplete = true;
                    break;
                }
            };
            filter.scrub(&mut buf[..n]);
            let mut s = self.inner.lock().unwrap();
            if s.incomplete {
                buf.zeroize();
                break;
            }
            s.total += n as u64;
            let skip = (s.bytes.len() + n).saturating_sub(CAP);
            for byte in s.bytes.iter_mut().take(skip) {
                byte.zeroize()
            }
            s.bytes.drain(..skip);
            s.bytes.extend(&buf[..n]);
            buf[..n].zeroize();
            self.changed.notify_all();
        }
        self.inner.lock().unwrap().drained = true;
        self.changed.notify_all();
    }
    fn supervise(&self, mut child: Child, timeout: u64) {
        let deadline = Instant::now() + Duration::from_secs(timeout);
        let (status, exit) = loop {
            match child.try_wait() {
                Ok(Some(code)) => {
                    break (
                        if code.success() {
                            "succeeded"
                        } else {
                            "failed"
                        },
                        code.code(),
                    );
                }
                Err(_) => {
                    kill(&mut child);
                    break ("failed", None);
                }
                _ => {}
            }
            let s = self.inner.lock().unwrap();
            if s.cancel || Instant::now() >= deadline {
                let status = if s.cancel { "cancelled" } else { "timed_out" };
                drop(s);
                kill(&mut child);
                break (status, None);
            }
            drop(
                self.changed
                    .wait_timeout(s, Duration::from_millis(2))
                    .unwrap(),
            );
        };
        let mut s = self
            .changed
            .wait_timeout_while(
                self.inner.lock().unwrap(),
                Duration::from_millis(250),
                |s| !s.drained,
            )
            .unwrap()
            .0;
        if !s.drained {
            s.incomplete = true;
            #[cfg(unix)]
            kill_group(child.id());
        }
        s.finished = Some(Instant::now());
        s.status = status;
        s.exit = exit;
        self.changed.notify_all();
    }
    pub fn observe(&self, r: &Value) -> Result<Value> {
        let after = number(r, "after", 0, 0, u64::MAX)?;
        let budget = budget(r)?;
        let view = view(r)?;
        let needle = r
            .get("match")
            .map_or(Ok(""), |v| v.as_str().ok_or("invalid match"))?;
        if needle.len() > 256 || (view == "search" && needle.is_empty()) {
            return Err("invalid match");
        }
        let delay = wait(r)?;
        let mut s = self.inner.lock().unwrap();
        if after > s.total {
            return Err("cursor ahead of output");
        }
        if delay != Duration::ZERO {
            s = self
                .changed
                .wait_timeout_while(s, delay, |s| {
                    if s.status != "running" {
                        return false;
                    }
                    if needle.is_empty() {
                        return view == "status" || s.total == after;
                    }
                    let start = s.total - s.bytes.len() as u64;
                    let offset = after.saturating_sub(start) as usize;
                    !s.bytes.make_contiguous()[offset..]
                        .windows(needle.len())
                        .any(|v| v == needle.as_bytes())
                })
                .unwrap()
                .0;
        }
        let start = s.total - s.bytes.len() as u64;
        let pos = start.max(after);
        let end = s.total;
        let mut out = json!({"id":self.id,"status":s.status,"exit":s.exit,"total":end,"next":pos,"lost":start.saturating_sub(after)});
        if s.incomplete {
            out["incomplete"] = json!(true)
        }
        if !needle.is_empty() {
            let offset = (pos - start) as usize;
            out["matched"] = json!(
                s.bytes.make_contiguous()[offset..]
                    .windows(needle.len())
                    .any(|v| v == needle.as_bytes())
            );
        }
        if view == "status" {
            return Ok(out);
        }
        let mut data = Vec::from(s.bytes.clone());
        let done = s.status != "running";
        drop(s);
        let offset = (pos - start) as usize;
        let mut upto = data.len();
        if view == "raw" {
            upto = upto.min(offset + budget)
        }
        if upto < data.len() || !done {
            let slice = &data[offset..upto];
            let tail = &slice[slice.len().saturating_sub(4)..];
            for i in 0..tail.len() {
                if tail[i] >= 192
                    && std::str::from_utf8(&tail[i..]).is_err_and(|e| e.error_len().is_none())
                {
                    upto -= tail.len() - i;
                    break;
                }
            }
        }
        // Preserve raw byte offsets through invalid UTF-8 and redaction.
        let mut i = 0;
        while let Err(e) = std::str::from_utf8(&data[i..]) {
            i += e.valid_up_to();
            let n = e.error_len().unwrap_or(data.len() - i);
            data[i..i + n].fill(b'?');
            i += n;
        }
        let ranges: Vec<_> = SECRET
            .find_iter(std::str::from_utf8(&data).unwrap())
            .map(|m| m.range())
            .collect();
        for range in ranges {
            data[range].fill(b'*')
        }
        let text = String::from_utf8_lossy(&data[offset..upto]);
        let clean = ANSI.replace_all(&text, "");
        let clean = SECRET.replace_all(&clean, "[redacted]");
        let mut shown = match view {
            "search" => clean
                .lines()
                .filter(|l| l.contains(needle))
                .collect::<Vec<_>>()
                .join("\n"),
            "errors" => clean
                .lines()
                .filter(|l| ERRORS.is_match(l))
                .collect::<Vec<_>>()
                .join("\n"),
            "summary" => {
                let lines: Vec<_> = clean.lines().collect();
                lines[lines.len().saturating_sub(8)..].join("\n")
            }
            _ => clean.into_owned(),
        };
        if view != "raw" {
            out["raw_after"] = json!(pos)
        }
        if shown.len() > budget {
            let mut n = budget;
            while !shown.is_char_boundary(n) {
                n -= 1
            }
            shown.truncate(n);
            out["truncated"] = json!(true)
        }
        out["text"] = json!(shown);
        out["next"] = json!(start + upto as u64);
        out["more"] = json!(upto < data.len());
        Ok(out)
    }
}
#[cfg(unix)]
fn kill_group(pid: u32) {
    // SAFETY: each child is spawned in a dedicated process group with this ID.
    if pid > 1 {
        unsafe {
            libc::killpg(pid as i32, libc::SIGKILL);
        }
    }
}
fn kill(child: &mut Child) {
    #[cfg(unix)]
    kill_group(child.id());
    #[cfg(windows)]
    if let Some(root) = std::env::var_os("SystemRoot") {
        let _ = Command::new(std::path::PathBuf::from(root).join("System32/taskkill.exe"))
            .args(["/T", "/F", "/PID", &child.id().to_string()])
            .output();
    }
    let _ = child.kill();
    let _ = child.wait();
}
fn budget(r: &Value) -> Result<usize> {
    Ok(
        number(r, "budget", 4096, 32, 100000)?.min(number(r, "token_budget", 100000, 32, 100000)?)
            as usize,
    )
}
fn view(r: &Value) -> Result<&str> {
    match r.get("view") {
        None => Ok("raw"),
        Some(v) => match v.as_str() {
            Some(s @ ("raw" | "errors" | "summary" | "search" | "status")) => Ok(s),
            _ => Err("invalid view"),
        },
    }
}

#[derive(Default)]
pub struct Pool {
    pub resources: std::collections::HashSet<String>,
    jobs: VecDeque<Arc<Job>>,
    counter: u64,
    pub closed: bool,
}
impl Pool {
    pub fn expire(&mut self, age: Duration) {
        self.jobs.retain(|job| {
            job.inner
                .lock()
                .unwrap()
                .finished
                .is_none_or(|t| t.elapsed() < age)
        });
    }
    pub fn forget(&mut self, id: &str) -> Result<Value> {
        let i = self
            .jobs
            .iter()
            .position(|j| j.id == id)
            .ok_or("unknown job")?;
        if self.jobs[i].status() == "running" {
            return Err("cancel the job first");
        }
        self.jobs.remove(i);
        Ok(json!({"forgotten":true}))
    }
    pub fn get(&self, id: &str) -> Result<Arc<Job>> {
        self.jobs
            .iter()
            .find(|j| j.id == id)
            .cloned()
            .ok_or("unknown job")
    }
    pub fn list(&self) -> Value {
        json!({"jobs":self.jobs.iter().map(|j|{let s=j.inner.lock().unwrap();json!({"id":j.id,"status":s.status,"exit":s.exit})}).collect::<Vec<_>>()})
    }
    pub fn shutdown(&mut self) {
        self.closed = true;
        for j in &self.jobs {
            j.cancel()
        }
        for j in &self.jobs {
            j.wait_done(Duration::from_secs(2));
        }
    }
    pub fn available(&self, max: usize) -> bool {
        !self.closed && self.jobs.iter().filter(|j| j.status() == "running").count() < max
    }
    pub fn start(&mut self, mut cmd: Command, timeout: u64, max: usize) -> Result<Arc<Job>> {
        if !self.available(max) {
            return Err("no capacity");
        }
        if self.jobs.len() >= 64 {
            let i = self
                .jobs
                .iter()
                .position(|j| j.status() != "running")
                .ok_or("no capacity")?;
            self.jobs.remove(i);
        }
        let (read, write) = std::io::pipe().map_err(|_| "pipe failure")?;
        cmd.stdout(write.try_clone().map_err(|_| "pipe failure")?)
            .stderr(write);
        let child = cmd.spawn().map_err(|_| "spawn failed")?;
        drop(cmd);
        self.counter += 1;
        let job = Arc::new(Job {
            id: format!("{:x}", self.counter),
            inner: Mutex::new(State {
                bytes: VecDeque::with_capacity(CAP),
                status: "running",
                ..State::default()
            }),
            changed: Condvar::new(),
        });
        self.jobs.push_back(job.clone());
        let j = job.clone();
        thread::spawn(move || j.pump(read));
        let j = job.clone();
        thread::spawn(move || j.supervise(child, timeout));
        Ok(job)
    }
}
pub fn execute(policy: &Policy, pool: &Mutex<Pool>, r: &Value) -> Result<Value> {
    fields(
        r,
        &[
            "command",
            "cwd",
            "timeout",
            "brief",
            "wait",
            "budget",
            "token_budget",
            "view",
            "interactive",
        ],
    )?;
    if r.get("interactive").is_some_and(|v| v != false) || view(r)? == "search" {
        return Err("unsupported option");
    }
    let brief = r
        .get("brief")
        .map_or(Ok(false), |v| v.as_bool().ok_or("invalid brief"))?;
    let timeout = number(r, "timeout", 600, 1, 43200)?;
    budget(r)?;
    let delay = wait(r)?;
    let cmd = policy.command(r)?;
    let job = pool.lock().unwrap().start(cmd, timeout, policy.limit)?;
    job.wait_done(delay);
    let mut args = r.clone();
    args["wait"] = json!(0);
    let result = job.observe(&args)?;
    if brief
        && view(r)? == "raw"
        && result["status"] == "succeeded"
        && result["text"] != ""
        && result["more"] == false
        && result["lost"] == 0
        && result["incomplete"].is_null()
        && result["truncated"].is_null()
    {
        return Ok(result["text"].clone());
    }
    Ok(result)
}

#[cfg(test)]
mod tests {
    use super::*;
    fn job(bytes: &[u8]) -> Job {
        Job {
            id: "x".into(),
            inner: Mutex::new(State {
                bytes: bytes.to_vec().into(),
                total: bytes.len() as u64,
                status: "succeeded",
                ..State::default()
            }),
            changed: Condvar::new(),
        }
    }
    #[test]
    fn cursor_roundtrip() {
        let s = "🙂🦀xéß".repeat(512);
        for n in 32..97 {
            let j = job(s.as_bytes());
            let mut after = 0;
            let mut got = String::new();
            loop {
                let r = j.observe(&json!({"after":after,"budget":n})).unwrap();
                let t = r["text"].as_str().unwrap();
                assert!(t.len() <= n);
                got.push_str(t);
                let next = r["next"].as_u64().unwrap();
                assert!(next > after);
                after = next;
                if r["more"] == false {
                    break;
                }
            }
            assert_eq!(s, got)
        }
    }
    #[test]
    fn mask_at_boundaries() {
        for i in 0..80 {
            let s = format!(
                "{}api_key=not-for-output\nAuthorization: Bearer hidden\n",
                ".".repeat(i)
            );
            let mut bytes = vec![255];
            bytes.extend(s.as_bytes());
            let j = job(&bytes);
            for offset in 0..bytes.len() {
                let r = j.observe(&json!({"budget":32,"after":offset})).unwrap();
                let t = r["text"].as_str().unwrap();
                assert!(!t.contains("output") && !t.contains("hidden"));
            }
        }
    }
    #[test]
    fn incomplete_utf8() {
        let j = job(&[b'a', 0xf0, 0x9f]);
        j.inner.lock().unwrap().status = "running";
        let r = j.observe(&json!({})).unwrap();
        assert_eq!(r["text"], "a");
        assert_eq!(r["next"], 1)
    }
    #[test]
    fn invalid_view() {
        for r in [
            json!({"after":1}),
            json!({"wait":-1}),
            json!({"view":false}),
            json!({"view":"other"}),
            json!({"view":"search"}),
            json!({"budget":31}),
            json!({"token_budget":100001}),
        ] {
            assert!(job(b"").observe(&r).is_err())
        }
    }
    #[test]
    fn filtered() {
        let j = job(b"\x1b[31merror boom\x1b[0m\nignored\n");
        assert_eq!(
            j.observe(&json!({"view":"errors"})).unwrap()["text"],
            "error boom"
        );
        assert_eq!(
            j.observe(&json!({"view":"search","match":"ignored"}))
                .unwrap()["text"],
            "ignored"
        );
        assert_eq!(j.observe(&json!({"view":"status"})).unwrap()["next"], 0);
    }
    #[test]
    fn overflow() {
        let j = job(b"tail");
        j.inner.lock().unwrap().total = 10000;
        let r = j.observe(&json!({})).unwrap();
        assert_eq!(r["lost"], 9996);
        assert_eq!(r["next"], 10000);
        assert_eq!(r["text"], "tail")
    }
    #[test]
    fn capacity_recovery() {
        let mut pool = Pool::default();
        assert!(
            pool.start(Command::new("missing-command-cmdjet-test"), 1, 1)
                .is_err()
        );
        assert!(pool.available(1));
        pool.shutdown();
        assert!(!pool.available(1));
    }
}

#[cfg(test)]
mod privacy_tests {
    use super::*;
    use std::io::Write;
    #[test]
    fn capture_and_expiry() {
        let job = Arc::new(Job {
            id: "test".into(),
            inner: Mutex::new(State {
                bytes: VecDeque::new(),
                status: "succeeded",
                finished: Some(Instant::now()),
                ..State::default()
            }),
            changed: Condvar::new(),
        });
        let (reader, mut writer) = std::io::pipe().unwrap();
        writer.write_all(b"password=never-store-me\n").unwrap();
        drop(writer);
        job.pump(reader);
        let captured = Vec::from(job.inner.lock().unwrap().bytes.clone());
        assert!(
            !String::from_utf8(captured)
                .unwrap()
                .contains("never-store-me")
        );
        let mut pool = Pool::default();
        pool.jobs.push_back(job);
        pool.expire(Duration::from_secs(900));
        assert!(pool.get("test").is_ok());
        pool.expire(Duration::ZERO);
        assert!(pool.get("test").is_err());
    }
}
