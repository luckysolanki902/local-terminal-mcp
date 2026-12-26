use super::*;
use std::{
    collections::BTreeMap,
    path::{Component, Path},
    time::{Instant, UNIX_EPOCH},
};
use zeroize::Zeroizing;

#[derive(Default)]
pub struct Leases(BTreeMap<String, (Zeroizing<String>, Instant)>);
impl Leases {
    pub fn apply(&mut self, r: &Value) -> Result<Value> {
        let now = Instant::now();
        self.0.retain(|_, (_, until)| *until > now);
        if r["op"] == "leases" {
            let resources = self
                .0
                .iter()
                .map(|(k, (_, until))| (k, (*until - now).as_secs_f64()))
                .collect::<BTreeMap<_, _>>();
            return Ok(json!({"resources":resources}));
        }
        let name = id(r)?;
        if name.is_empty() || name.chars().count() > 100 {
            return Err("invalid resource");
        }
        let seconds = number(r, "seconds", 300, 1, 3600)?;
        if let Some((key, _)) = self.0.get(name) {
            if r["value"].as_str() != Some(key.as_str()) {
                return Err("already reserved");
            }
            if r["op"] == "release" {
                self.0.remove(name);
                return Ok(json!({"released":true}));
            }
        } else {
            if r["op"] == "release" {
                return Err("unknown reservation");
            }
            if self.0.len() >= 100 {
                return Err("lease capacity");
            }
        }
        let entry = self
            .0
            .entry(name.to_owned())
            .or_insert_with(|| (Zeroizing::new(String::new()), now));
        if entry.0.is_empty() {
            let mut bytes = Zeroizing::new([0; 16]);
            getrandom::fill(&mut bytes[..]).map_err(|_| "random source unavailable")?;
            *entry.0 = format!("{:032x}", u128::from_be_bytes(*bytes));
        }
        entry.1 = now + Duration::from_secs(seconds);
        Ok(json!({"resource":name,"token":entry.0.as_str(),"seconds":seconds}))
    }
    pub fn expire(&mut self) {
        self.0.retain(|_, (_, until)| *until > Instant::now());
    }
}

pub fn watch(root: &Path, r: &Value) -> Result<Value> {
    let name = Path::new(id(r)?);
    if name
        .components()
        .any(|c| !matches!(c, Component::Normal(_) | Component::CurDir))
    {
        return Err("relative paths only");
    }
    let expected = r
        .get("value")
        .map_or(Ok(""), |s| s.as_str().ok_or("invalid stamp"))?;
    let until = Instant::now() + wait(r)?;
    loop {
        let mut path = root.to_owned();
        let mut stamp = String::from("missing");
        let mut exists = true;
        for part in name.components() {
            path.push(part);
            match path.symlink_metadata() {
                Ok(m) if m.is_symlink() => return Err("symlinks unsupported"),
                Ok(_) => {}
                Err(e) if e.kind() == io::ErrorKind::NotFound => {
                    exists = false;
                    break;
                }
                Err(_) => return Err("cannot stat path"),
            }
        }
        if exists {
            let path = path.canonicalize().map_err(|_| "invalid path")?;
            if !path.starts_with(root) {
                return Err("outside root");
            }
            let stat = path.metadata().map_err(|_| "cannot stat path")?;
            let nanos = stat
                .modified()
                .map_err(|_| "missing mtime")?
                .duration_since(UNIX_EPOCH)
                .map_err(|_| "invalid mtime")?
                .as_nanos();
            stamp = format!("{}:{}", nanos, stat.len());
        }
        if expected != stamp || Instant::now() >= until {
            return Ok(json!({"stamp":stamp,"changed":expected!=stamp}));
        }
        thread::sleep(Duration::from_millis(50))
    }
}
