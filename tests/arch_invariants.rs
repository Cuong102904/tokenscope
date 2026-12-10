mod common;

use common::TestSandbox;
use std::fs;
use std::path::{Path, PathBuf};
use std::time::{Duration, Instant};
use tokenscope::adapters::agy;
use tokenscope::collect;
use walkdir::WalkDir;

fn repo_root() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR"))
}

fn strip_line_comments(src: &str) -> String {
    src.lines()
        .map(|line| match line.find("//") {
            Some(idx) => &line[..idx],
            None => line,
        })
        .collect::<Vec<_>>()
        .join("\n")
}

fn extract_vendor_variants(model_rs: &str) -> Vec<String> {
    let start = model_rs
        .find("pub enum Vendor")
        .expect("pub enum Vendor in src/model.rs");
    let body_start = model_rs[start..].find('{').expect("Vendor opening brace") + start + 1;
    let body_end = model_rs[body_start..]
        .find('}')
        .expect("Vendor closing brace")
        + body_start;
    model_rs[body_start..body_end]
        .lines()
        .map(str::trim)
        .filter(|l| !l.is_empty() && !l.starts_with("//") && !l.starts_with('#'))
        .map(|l| l.trim_end_matches(',').trim().to_string())
        .collect()
}

#[test]
fn adapters_never_bypass_safety_guard() {
    let adapters_dir = repo_root().join("src/adapters");
    for entry in fs::read_dir(&adapters_dir).expect("read src/adapters") {
        let path = entry.expect("dir entry").path();
        if path.extension().and_then(|e| e.to_str()) != Some("rs") {
            continue;
        }
        let raw = fs::read_to_string(&path).expect("read adapter file");
        let code = strip_line_comments(&raw);
        for forbidden in ["File::open(", "fs::read_to_string(", "fs::read("] {
            assert!(
                !code.contains(forbidden),
                "{} contains direct I/O `{forbidden}` instead of safety::* helpers",
                path.display()
            );
        }
    }
}

#[test]
fn vendor_registry_matches_cli_and_dashboard() {
    let root = repo_root();
    let model_rs = fs::read_to_string(root.join("src/model.rs")).expect("read model.rs");
    let main_rs = fs::read_to_string(root.join("src/main.rs")).expect("read main.rs");
    let app_js = fs::read_to_string(root.join("assets/web/app.js")).expect("read app.js");

    let variants = extract_vendor_variants(&model_rs);
    assert!(!variants.is_empty(), "expected Vendor variants");

    let all_vendors_pos = main_rs
        .find("const ALL_VENDORS")
        .expect("ALL_VENDORS in src/main.rs");
    let all_vendors_end = main_rs[all_vendors_pos..]
        .find("];")
        .expect("ALL_VENDORS closing bracket")
        + all_vendors_pos;
    let all_vendors_block = &main_rs[all_vendors_pos..all_vendors_end];

    let vname_line = app_js
        .lines()
        .find(|l| l.contains("const VENDOR_NAME"))
        .expect("VENDOR_NAME in app.js");
    let vslot_line = app_js
        .lines()
        .find(|l| l.contains("const VENDOR_SLOT"))
        .expect("VENDOR_SLOT in app.js");

    for variant in variants {
        let lower = variant.to_ascii_lowercase();
        assert!(
            all_vendors_block.contains(&format!("Vendor::{variant}")),
            "Vendor::{variant} missing from ALL_VENDORS in src/main.rs"
        );
        assert!(
            vname_line.contains(&format!("{lower}:")),
            "vendor `{lower}` missing from VENDOR_NAME in assets/web/app.js"
        );
        assert!(
            vslot_line.contains(&format!("{lower}:")),
            "vendor `{lower}` missing from VENDOR_SLOT in assets/web/app.js"
        );
    }
}

#[test]
fn server_always_binds_loopback_with_host_guard() {
    assert_eq!(tokenscope::server::bind_addr(8765), "127.0.0.1:8765");
    let server_rs =
        fs::read_to_string(repo_root().join("src/server.rs")).expect("read src/server.rs");
    assert!(
        server_rs.contains("host_guard"),
        "src/server.rs must wire host_guard middleware"
    );
    assert!(
        server_rs.contains("REFRESH_HEADER"),
        "src/server.rs must enforce REFRESH_HEADER for process-running endpoints"
    );
}

#[test]
fn fixtures_contain_no_real_emails_or_host_paths() {
    let fixtures = repo_root().join("tests/fixtures");
    let allowed_domains = [
        "example.com",
        "example.org",
        "example.net",
        "example.test",
        "test.local",
        "anthropic.com",
    ];
    let allowed_users = [
        "u", "user", "test", "runner", "ubuntu", "ci", "example", "demo", "dev",
    ];

    for entry in WalkDir::new(&fixtures).into_iter().filter_map(Result::ok) {
        if !entry.file_type().is_file() {
            continue;
        }
        let path = entry.path();
        let text = fs::read_to_string(path).expect("read fixture text");
        for (idx, line) in text.lines().enumerate() {
            for word in line.split(|c: char| {
                c.is_whitespace() || matches!(c, '"' | '\'' | ',' | ';' | '<' | '>' | '(' | ')')
            }) {
                if let Some((_, domain)) = word.split_once('@')
                    && domain.contains('.')
                    && !domain.starts_with('.')
                {
                    let clean_domain =
                        domain.trim_end_matches(|c: char| !c.is_ascii_alphanumeric() && c != '.');
                    assert!(
                        allowed_domains.contains(&clean_domain.to_ascii_lowercase().as_str()),
                        "{}:{}: non-synthetic email domain `{clean_domain}`",
                        path.display(),
                        idx + 1
                    );
                }
            }
            for prefix in ["/home/", "/Users/"] {
                let mut rest = line;
                while let Some(pos) = rest.find(prefix) {
                    let after = &rest[pos + prefix.len()..];
                    let user: String = after
                        .chars()
                        .take_while(|c| c.is_ascii_alphanumeric() || matches!(c, '.' | '_' | '-'))
                        .collect();
                    if !user.is_empty() && !user.starts_with('.') {
                        assert!(
                            allowed_users.contains(&user.as_str()),
                            "{}:{}: non-synthetic home path user `{user}`",
                            path.display(),
                            idx + 1
                        );
                    }
                    rest = after;
                }
            }
        }
    }
}

#[test]
fn sandbox_fault_injection_and_isolation_work() {
    let mut sb = TestSandbox::new();
    let t0 = sb.now;
    assert_eq!(sb.advance(60), t0 + 60);

    sb.kv_set("probe", "ok");
    assert_eq!(sb.kv_get("probe").as_deref(), Some("ok"));

    let ok_bin = sb.fake_ok("fake-ok", "hello-sandbox");
    let fail_bin = sb.fake_fail("fake-fail", 7, "boom");
    let bad_bin = sb.fake_malformed("fake-bad", "{not-json");
    let hang_bin = sb.fake_hang("fake-hang", 10);

    let out =
        TestSandbox::with_spawn_lock(|| sb.isolated_cmd(&ok_bin).output().expect("run fake_ok"));
    assert!(out.status.success());
    assert_eq!(String::from_utf8_lossy(&out.stdout), "hello-sandbox");

    let fail_out = TestSandbox::with_spawn_lock(|| {
        sb.isolated_cmd(&fail_bin).output().expect("run fake_fail")
    });
    assert_eq!(fail_out.status.code(), Some(7));
    assert!(String::from_utf8_lossy(&fail_out.stderr).contains("boom"));

    let bad_out =
        TestSandbox::with_spawn_lock(|| sb.isolated_cmd(&bad_bin).output().expect("run fake_bad"));
    assert_eq!(String::from_utf8_lossy(&bad_out.stdout), "{not-json");

    let timed_out = TestSandbox::with_spawn_lock(|| {
        agy::refresh_with_timeout(
            &sb.paths,
            &sb.cfg,
            &mut sb.conn,
            &hang_bin,
            sb.now,
            Duration::from_millis(120),
        )
    });
    assert!(timed_out.is_err(), "hanging binary must time out");

    // Verify sandbox path doesn't leak host HOME
    assert!(Path::new(&sb.home).starts_with(std::env::temp_dir()));
}

#[test]
fn hot_path_collect_smoke_is_fast() {
    let mut sb = TestSandbox::new();
    let started = Instant::now();
    let statuses = collect::run_all(
        &mut sb.conn,
        &sb.paths,
        &sb.cfg,
        &collect::default_adapters(),
    );
    let elapsed = started.elapsed();
    assert!(!statuses.is_empty());
    assert!(
        statuses.iter().all(|s| s.error.is_none()),
        "empty sandbox collect should have no adapter errors: {statuses:?}"
    );
    assert!(
        elapsed < Duration::from_secs(2),
        "collect smoke took too long: {elapsed:?}"
    );
}

/// A limit scope is `five_hour`, `weekly`, `monthly` or `window_<n>m`, optionally followed by
/// `:<model or group>` (CLAUDE.md, Limits). Anything else will not land on the dashboard cards.
fn scope_is_valid(scope: &str) -> bool {
    let (base, qualifier) = match scope.split_once(':') {
        Some((b, q)) => (b, Some(q)),
        None => (scope, None),
    };
    let base_ok = matches!(base, "five_hour" | "weekly" | "monthly")
        || base
            .strip_prefix("window_")
            .and_then(|r| r.strip_suffix('m'))
            .is_some_and(|n| !n.is_empty() && n.chars().all(|c| c.is_ascii_digit()));
    base_ok && qualifier.is_none_or(|q| !q.trim().is_empty())
}

#[test]
fn scope_validator_accepts_and_rejects_the_right_shapes() {
    for ok in [
        "five_hour",
        "weekly",
        "monthly",
        "window_60m",
        "weekly:Fable",
        "window_90m:gpt 5",
    ] {
        assert!(scope_is_valid(ok), "{ok} should be a valid scope");
    }
    for bad in [
        "",
        "5h",
        "seven_day",
        "weekly:",
        "window_m",
        "window_5",
        "Weekly",
    ] {
        assert!(!scope_is_valid(bad), "{bad} should be rejected");
    }
}

#[test]
fn limit_scopes_from_every_source_follow_the_naming_convention() {
    let fixtures = repo_root().join("tests/fixtures");
    let mut scopes: Vec<(String, String)> = Vec::new();

    let claude =
        fs::read_to_string(fixtures.join("claude_usage/usage.txt")).expect("claude fixture");
    for s in tokenscope::adapters::claude_usage::parse_usage(&claude, 0, "acct") {
        scopes.push(("claude /usage".into(), s.scope));
    }
    let agy_text = fs::read_to_string(fixtures.join("agy/usage.txt")).expect("agy fixture");
    for s in tokenscope::adapters::agy::parse_usage(&agy_text, 0, "acct") {
        scopes.push(("agy /usage".into(), s.scope));
    }
    let codex: serde_json::Value = serde_json::from_str(
        &fs::read_to_string(fixtures.join("codex_usage/rate_limits.json")).expect("codex fixture"),
    )
    .expect("codex fixture is JSON");
    for s in tokenscope::adapters::codex_usage::parse_rate_limits(&codex, 0) {
        scopes.push(("codex app-server".into(), s.scope));
    }
    for minutes in [300, 10080, 43200, 90] {
        scopes.push((
            "codex scope_for".into(),
            tokenscope::adapters::codex::scope_for(minutes),
        ));
    }

    assert!(
        scopes.len() >= 4,
        "fixtures produced too few scopes to prove anything: {scopes:?}"
    );
    for (source, scope) in &scopes {
        assert!(
            scope_is_valid(scope),
            "source `{source}` produced limit scope `{scope}`. Use five_hour, weekly, monthly or \
             window_<n>m, optionally `:<model or group>` (CLAUDE.md, Limits), so the reading lands \
             on the same dashboard card. Fix the adapter; do not loosen this check."
        );
    }
}

#[test]
fn schema_stores_no_cost_columns() {
    let db_rs = fs::read_to_string(repo_root().join("src/db.rs")).expect("read src/db.rs");
    let start = db_rs
        .find("const SCHEMA")
        .expect("SCHEMA const in src/db.rs");
    let end = db_rs[start..].find("\";").expect("end of SCHEMA") + start;
    let schema = db_rs[start..end].to_lowercase();
    for word in ["cost", "price", "usd", "dollar", "amount", "spend"] {
        assert!(
            !schema.contains(word),
            "src/db.rs SCHEMA mentions `{word}`. Cost is computed at query time from the price \
             table and never stored (CLAUDE.md, Cost), so price changes apply to history. Compute \
             it in src/query/ instead of adding a column."
        );
    }
}

#[test]
fn tests_never_spawn_the_real_agent_clis() {
    let mut files: Vec<PathBuf> = WalkDir::new(repo_root().join("tests"))
        .into_iter()
        .filter_map(Result::ok)
        .map(|e| e.into_path())
        .filter(|p| p.extension().and_then(|e| e.to_str()) == Some("rs"))
        .collect();
    files.sort();
    for path in files {
        let code = strip_line_comments(&fs::read_to_string(&path).expect("read test file"));
        for tool in ["claude", "codex", "agy"] {
            for pattern in [
                format!("Command::new(\"{tool}\")"),
                format!("Command::new(\"/usr/bin/{tool}\")"),
            ] {
                assert!(
                    !code.contains(&pattern),
                    "{} runs the real `{tool}` via `{pattern}`. Tests must never run the real \
                     claude, codex or agy: write a fake script with TestSandbox::fake_ok / \
                     fake_fail and run it with isolated_cmd, or stamp the refresh throttle in kv \
                     first (CLAUDE.md, Safety and privacy).",
                    path.display()
                );
            }
        }
    }
}
