use super::*;
use std::collections::{BTreeMap, HashSet};
struct Plan {
    value: Value,
    stop: bool,
}
#[derive(Default)]
pub struct Plans {
    counter: u64,
    items: BTreeMap<String, Arc<Mutex<Plan>>>,
}
impl Plans {
    pub fn status(&mut self, key: &str, stop: bool) -> Result<Value> {
        let mut plan = self.items.get(key).ok_or("unknown plan")?.lock().unwrap();
        plan.stop |= stop;
        Ok(plan.value.clone())
    }
}
pub fn start(server: &Arc<Server>, r: &Value) -> Result<Value> {
    fields(r, &["steps", "parallel", "on_error"])?;
    let steps = r["steps"]
        .as_array()
        .filter(|a| (1..=16).contains(&a.len()))
        .ok_or("invalid steps")?;
    let limit = number(r, "parallel", 4, 1, 8)?.min(server.policy.limit as u64) as usize;
    let fail_fast = match r.get("on_error") {
        None => false,
        Some(v) if v == "stop" => true,
        Some(v) if v == "continue" => false,
        _ => return Err("invalid on_error"),
    };
    let mut pending = vec![];
    let mut states = json!({});
    for step in steps {
        fields(step, &["id", "command", "after", "timeout", "cwd"])?;
        let name = id(step)?;
        if name.is_empty()
            || name.len() > 48
            || !name
                .bytes()
                .all(|b| b.is_ascii_alphanumeric() || b"_-".contains(&b))
            || !states[name].is_null()
        {
            return Err("invalid step id");
        }
        states[name] = json!({"status":"pending"});
        let mut deps = vec![];
        if let Some(after) = step.get("after") {
            for dep in after
                .as_array()
                .filter(|a| a.len() <= 16)
                .ok_or("invalid dependencies")?
            {
                deps.push(dep.as_str().ok_or("invalid dependency")?.to_owned());
            }
        }
        pending.push((
            name.to_owned(),
            deps,
            server.policy.command(step)?,
            number(step, "timeout", 600, 1, 43200)?,
        ));
    }
    let mut reached = HashSet::new();
    for _ in 0..steps.len() {
        for (name, deps, _, _) in &pending {
            if deps.iter().all(|d| reached.contains(d)) {
                reached.insert(name.clone());
            }
        }
    }
    if reached.len() != steps.len() {
        return Err("cycle or missing dependency");
    }
    let mut plans = server.plans.lock().unwrap();
    if plans
        .items
        .values()
        .filter(|p| p.lock().unwrap().value["finished"] == false)
        .count()
        >= 4
    {
        return Err("plan capacity");
    }
    if plans.items.len() >= 32 {
        let key = plans
            .items
            .iter()
            .find(|(_, p)| p.lock().unwrap().value["finished"] == true)
            .unwrap()
            .0
            .clone();
        plans.items.remove(&key);
    }
    plans.counter += 1;
    let key = format!("p{}", plans.counter);
    let plan = Arc::new(Mutex::new(Plan {
        value: json!({"plan":key,"steps":states,"finished":false,"cancelled":false}),
        stop: false,
    }));
    plans.items.insert(key.clone(), plan.clone());
    let server = server.clone();
    thread::spawn(move || {
        let mut running: Vec<(String, Arc<jobs::Job>)> = vec![];
        loop {
            let mut p = plan.lock().unwrap();
            running.retain(|(name, j)| {
                let status = j.status();
                if status == "running" {
                    return true;
                }
                p.value["steps"][name]["status"] = json!(status);
                if status != "succeeded" && fail_fast {
                    p.stop = true
                }
                false
            });
            let mut pool = server.pool.lock().unwrap();
            if p.stop || pool.closed {
                p.value["cancelled"] = json!(true);
                for (_, j) in &running {
                    j.cancel()
                }
                for (name, _, _, _) in pending.drain(..) {
                    p.value["steps"][&name]["status"] = json!("skipped");
                }
            }
            let mut i = 0;
            while i < pending.len()
                && running.len() < limit
                && !p.stop
                && pool.available(server.policy.limit)
            {
                let states = &p.value["steps"];
                let deps = &pending[i].1;
                if deps
                    .iter()
                    .any(|d| matches!(states[d]["status"].as_str(), Some("pending" | "running")))
                {
                    i += 1;
                    continue;
                }
                let (name, deps, cmd, timeout) = pending.remove(i);
                if deps.iter().any(|d| states[d]["status"] != "succeeded") {
                    p.value["steps"][&name]["status"] = json!("skipped");
                    continue;
                }
                match pool.start(cmd, timeout, server.policy.limit) {
                    Ok(j) => {
                        p.value["steps"][&name] = json!({"status":"running","job":j.id});
                        running.push((name, j))
                    }
                    Err(_) => {
                        p.value["steps"][&name]["status"] = json!("failed");
                        p.stop |= fail_fast
                    }
                }
            }
            if pending.is_empty() && running.is_empty() {
                p.value["finished"] = json!(true);
                break;
            }
            drop(pool);
            drop(p);
            thread::sleep(Duration::from_millis(5));
        }
    });
    Ok(json!({"plan":key}))
}
