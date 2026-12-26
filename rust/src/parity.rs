// Copyright 2026 Roy Woods
//! Golden parity checker against outputs captured from the frozen Python reference.

use crate::audit::{compute_hash, GENESIS};
use crate::config::test_settings;
use crate::sanitize::{clean_html, escape_like, is_valid_slug, plain_text, slugify_default};
use crate::schemas::{ContentCreateIn, ContentUpdateIn, ReasonIn, TemplateCreateIn};
use crate::staff_assist::{build_prompt, status, AI_LABEL, SYSTEM_PROMPT};
use crate::workflow::{review_cycle_days, target_status, transition_table};
use serde_json::Value;
use std::collections::HashMap;
use std::fs;
use std::path::{Path, PathBuf};

#[derive(Default)]
pub struct Report {
    pub gaps: Vec<String>,
    pub fails: Vec<String>,
    pub checks: usize,
}

impl Report {
    fn check(&mut self, name: &str, ok: bool, detail: impl Into<String>) {
        self.checks += 1;
        if !ok {
            self.fails.push(format!("{name}: {}", detail.into()));
        }
    }

    fn gap(&mut self, name: &str) {
        self.gaps.push(name.to_string());
    }
}

fn load(dir: &Path, name: &str) -> Result<Value, String> {
    let path = dir.join(name);
    let raw = fs::read_to_string(&path).map_err(|e| format!("missing golden {name}: {e}"))?;
    serde_json::from_str(&raw).map_err(|e| format!("invalid golden {name}: {e}"))
}

pub fn crate_root() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR"))
}

pub fn run_check(goldens: &Path) -> Report {
    let mut report = Report::default();
    check_sanitize(&mut report, goldens);
    check_audit(&mut report, goldens);
    check_workflow(&mut report, goldens);
    check_killswitch(&mut report, goldens);
    check_staff(&mut report, goldens);
    check_schemas(&mut report, goldens);
    check_api_shape(&mut report, goldens);
    report
}

fn check_sanitize(report: &mut Report, goldens: &Path) {
    let Ok(data) = load(goldens, "sanitize.json") else {
        report.gap("sanitize.json");
        return;
    };
    if let Some(cases) = data.get("cases").and_then(|v| v.as_array()) {
        for case in cases {
            let input = case.get("input").and_then(|v| v.as_str()).unwrap_or("");
            let expected_html = case.get("clean_html").and_then(|v| v.as_str()).unwrap_or("");
            let expected_plain = case.get("plain_text").and_then(|v| v.as_str()).unwrap_or("");
            report.check(
                "clean_html",
                clean_html(input) == expected_html,
                format!("input={input:?} got={:?} expected={expected_html:?}", clean_html(input)),
            );
            report.check(
                "plain_text",
                plain_text(input) == expected_plain,
                format!(
                    "input={input:?} got={:?} expected={expected_plain:?}",
                    plain_text(input)
                ),
            );
        }
    }
    if let Some(cases) = data.get("escape_like").and_then(|v| v.as_array()) {
        for case in cases {
            let input = case.get("input").and_then(|v| v.as_str()).unwrap_or("");
            let expected = case.get("output").and_then(|v| v.as_str()).unwrap_or("");
            report.check("escape_like", escape_like(input) == expected, format!("{input:?}"));
        }
    }
    if let Some(cases) = data.get("slug_checks").and_then(|v| v.as_array()) {
        for case in cases {
            let input = case.get("input").and_then(|v| v.as_str()).unwrap_or("");
            let valid = case.get("valid").and_then(|v| v.as_bool()).unwrap_or(false);
            let slug = case.get("slugify").and_then(|v| v.as_str()).unwrap_or("");
            report.check("is_valid_slug", is_valid_slug(input) == valid, format!("{input:?}"));
            report.check(
                "slugify",
                slugify_default(input) == slug,
                format!("{input:?} got={}", slugify_default(input)),
            );
        }
    }
}

fn check_audit(report: &mut Report, goldens: &Path) {
    let Ok(data) = load(goldens, "audit_hash.json") else {
        report.gap("audit_hash.json");
        return;
    };
    report.check(
        "genesis",
        data.get("genesis").and_then(|v| v.as_str()) == Some(GENESIS),
        "genesis mismatch",
    );
    if let Some(cases) = data.get("cases").and_then(|v| v.as_array()) {
        for case in cases {
            let seq = case.get("seq").and_then(|v| v.as_i64()).unwrap_or(0);
            let actor = case.get("actor_id").and_then(|v| v.as_str()).unwrap_or("");
            let action = case.get("action").and_then(|v| v.as_str()).unwrap_or("");
            let object_type = case.get("object_type").and_then(|v| v.as_str()).unwrap_or("");
            let object_id = case.get("object_id").and_then(|v| v.as_str()).unwrap_or("");
            let details = case.get("details").cloned().unwrap_or(Value::Null);
            let created = case.get("created_at").and_then(|v| v.as_str()).unwrap_or("");
            let prev = case.get("prev_hash").and_then(|v| v.as_str()).unwrap_or("");
            let expected = case.get("hash").and_then(|v| v.as_str()).unwrap_or("");
            let got = compute_hash(seq, actor, action, object_type, object_id, &details, created, prev);
            report.check(
                "audit_hash",
                got == expected,
                format!("seq={seq} got={got} expected={expected}"),
            );
        }
    }
}

fn check_workflow(report: &mut Report, goldens: &Path) {
    let Ok(data) = load(goldens, "workflow.json") else {
        report.gap("workflow.json");
        return;
    };
    let table = transition_table();
    if let Some(expected) = data.get("transitions") {
        let got = serde_json::to_value(&table).unwrap_or(Value::Null);
        // Compare action keys and from-states; target lists are single-element.
        if let Some(map) = expected.as_object() {
            for (action, mapping) in map {
                if let Some(froms) = mapping.as_object() {
                    for (from, targets) in froms {
                        let rust_targets = table.get(action).and_then(|m| m.get(from));
                        let expected_targets: Vec<String> = targets
                            .as_array()
                            .map(|a| a.iter().filter_map(|v| v.as_str().map(|s| s.to_string())).collect())
                            .unwrap_or_default();
                        report.check(
                            "transition",
                            rust_targets == Some(&expected_targets),
                            format!("{action} from {from}"),
                        );
                    }
                }
            }
        }
        let _ = got;
    }
    if let Some(targets) = data.get("target").and_then(|v| v.as_object()) {
        for (action, status) in targets {
            report.check("target", target_status(action) == status.as_str(), action.to_string());
        }
    }
    if let Some(days) = data.get("review_cycle_days").and_then(|v| v.as_object()) {
        for (months, expected) in days {
            let m: i64 = months.parse().unwrap_or(0);
            report.check(
                "review_cycle_days",
                review_cycle_days(m) == expected.as_i64().unwrap_or(-1),
                format!("months={months} got={}", review_cycle_days(m)),
            );
        }
    }
}

fn check_killswitch(report: &mut Report, goldens: &Path) {
    let Ok(data) = load(goldens, "killswitch.json") else {
        report.gap("killswitch.json");
        return;
    };
    #[cfg(feature = "ai")]
    {
        if let Some(cases) = data.get("cases").and_then(|v| v.as_array()) {
            for case in cases {
                let mut env = HashMap::new();
                if let Some(map) = case.get("env").and_then(|v| v.as_object()) {
                    for (k, v) in map {
                        env.insert(k.clone(), v.as_str().unwrap_or("").to_string());
                    }
                }
                let expected = case.get("enabled").and_then(|v| v.as_bool()).unwrap_or(false);
                let got = crate::ai::killswitch::ai_enabled(Some(&env));
                report.check("killswitch", got == expected, format!("{env:?}"));
            }
        }
        report.check(
            "killswitch_exit",
            data.get("exit_disabled").and_then(|v| v.as_i64()) == Some(crate::ai::killswitch::EXIT_DISABLED as i64),
            "exit code",
        );
    }
    #[cfg(not(feature = "ai"))]
    {
        report.gap("killswitch requires --features ai");
        let _ = data;
    }
}

fn check_staff(report: &mut Report, goldens: &Path) {
    let Ok(data) = load(goldens, "staff_assist.json") else {
        report.gap("staff_assist.json");
        return;
    };
    report.check(
        "ai_label",
        data.get("label").and_then(|v| v.as_str()) == Some(AI_LABEL),
        "label",
    );
    report.check(
        "system_prompt",
        data.get("system_prompt").and_then(|v| v.as_str()) == Some(SYSTEM_PROMPT),
        "system prompt",
    );
    if let Some(prompts) = data.get("prompts").and_then(|v| v.as_array()) {
        for prompt in prompts {
            let task = prompt.get("task").and_then(|v| v.as_str()).unwrap_or("");
            let instruction = prompt.get("instruction").and_then(|v| v.as_str()).unwrap_or("");
            let title = prompt.get("title").and_then(|v| v.as_str()).unwrap_or("");
            let body = prompt.get("body").and_then(|v| v.as_str()).unwrap_or("");
            let expected = prompt.get("output").and_then(|v| v.as_str()).unwrap_or("");
            report.check(
                "build_prompt",
                build_prompt(task, instruction, title, body) == expected,
                task.to_string(),
            );
        }
    }
    let mut settings = test_settings("/tmp/unused.db");
    settings.ai_enabled = false;
    let disabled = status(&settings);
    report.check(
        "status_disabled",
        disabled.get("ai_features") == data.pointer("/status_disabled/ai_features"),
        "disabled status",
    );
    settings.ai_enabled = true;
    settings.ai_provider = "fake".into();
    let enabled = status(&settings);
    report.check(
        "status_enabled",
        enabled.get("provider") == data.pointer("/status_enabled_fake/provider"),
        "enabled status",
    );
}

fn check_schemas(report: &mut Report, goldens: &Path) {
    let Ok(data) = load(goldens, "schemas.json") else {
        report.gap("schemas.json");
        return;
    };
    if let Some(accepted) = data.get("accepted").and_then(|v| v.as_array()) {
        for case in accepted {
            let input = case.get("input").cloned().unwrap_or(Value::Null);
            match serde_json::from_value::<ContentCreateIn>(input.clone()) {
                Ok(parsed) => match parsed.validate() {
                    Ok((fields, slug, _)) => {
                        report.check(
                            "schema_title",
                            case.get("title").and_then(|v| v.as_str()) == Some(fields.title.as_str()),
                            format!("{input}"),
                        );
                        report.check(
                            "schema_body",
                            case.get("body").and_then(|v| v.as_str()) == Some(fields.body.as_str()),
                            format!("{input}"),
                        );
                        report.check(
                            "schema_slug",
                            case.get("slug").and_then(|v| v.as_str()) == Some(slug.as_str()),
                            format!("got {slug}"),
                        );
                        report.check(
                            "schema_topic",
                            case.get("topic").and_then(|v| v.as_str()) == Some(fields.topic.as_str()),
                            "topic",
                        );
                    }
                    Err(err) => report.check("schema_accept", false, format!("{err}")),
                },
                Err(err) => report.check("schema_accept_parse", false, format!("{err}")),
            }
        }
    }
    if let Some(rejected) = data.get("rejected").and_then(|v| v.as_array()) {
        for case in rejected {
            let input = case.get("input").cloned().unwrap_or(Value::Null);
            let parsed = serde_json::from_value::<ContentCreateIn>(input.clone());
            let ok = match parsed {
                Ok(p) => p.validate().is_ok(),
                Err(_) => false,
            };
            report.check("schema_reject", !ok, format!("should reject {input}"));
        }
    }
    if let Ok(update) = serde_json::from_value::<ContentUpdateIn>(json_update()) {
        if let Ok(fields) = update.validate() {
            report.check(
                "schema_update",
                data.pointer("/update/title").and_then(|v| v.as_str()) == Some(fields.title.as_str())
                    && data.pointer("/update/body").and_then(|v| v.as_str()) == Some(fields.body.as_str()),
                "update",
            );
        }
    }
    if let Ok(reason) = serde_json::from_value::<ReasonIn>(serde_json::json!({"reason": "  outdated leaflet  "})) {
        report.check(
            "reason_ok",
            reason.validate().ok().as_deref() == data.get("reason_ok").and_then(|v| v.as_str()),
            "reason",
        );
    }
    if let Ok(reason) = serde_json::from_value::<ReasonIn>(serde_json::json!({"reason": "<b></b>"})) {
        report.check("reason_empty", reason.validate().is_err(), "empty reason");
    }
    if let Ok(template) = serde_json::from_value::<TemplateCreateIn>(
        serde_json::json!({"name": "Leaflet", "metadata_schema": {"level": "<b>plain</b>"}}),
    ) {
        if let Ok((name, _, schema)) = template.validate() {
            report.check(
                "template_name",
                data.pointer("/template/name").and_then(|v| v.as_str()) == Some(name.as_str()),
                "template",
            );
            report.check(
                "template_schema",
                schema.get("level").and_then(|v| v.as_str()) == Some("plain"),
                "template schema",
            );
        }
    }
}

fn json_update() -> Value {
    serde_json::json!({"title": "<b>Heart</b> health", "body": "<p>Hi</p><script>x</script>"})
}

fn check_api_shape(report: &mut Report, goldens: &Path) {
    let Ok(data) = load(goldens, "api_workflow.json") else {
        report.gap("api_workflow.json");
        return;
    };
    let steps = data
        .get("steps")
        .and_then(|v| v.as_array())
        .cloned()
        .unwrap_or_default();
    report.check("api_steps", steps.len() >= 10, "workflow golden too small");
    if let Some(create) = steps
        .iter()
        .find(|s| s.get("name").and_then(|v| v.as_str()) == Some("create"))
    {
        report.check(
            "api_create_status",
            create.get("status").and_then(|v| v.as_i64()) == Some(201),
            "create",
        );
        report.check(
            "api_create_slug",
            create.pointer("/body/slug").and_then(|v| v.as_str()) == Some("heart-health-basics"),
            "slug",
        );
    }
}

pub fn format_report(report: &Report) -> String {
    format!(
        "parity: {} checks, {} gap / {} fail",
        report.checks,
        report.gaps.len(),
        report.fails.len()
    )
}
