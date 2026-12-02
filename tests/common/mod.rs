#![allow(dead_code)]

use rusqlite::Connection;
use std::fs::{self, File};
use std::io::Write;
use std::os::unix::fs::PermissionsExt;
use std::path::{Path, PathBuf};
use std::process::Command;
use std::sync::Mutex;
use tempfile::TempDir;
use tokenscope::config::Config;
use tokenscope::db;
use tokenscope::paths::Paths;

/// Shared lock across fake-binary writes and spawns to prevent Linux ETXTBSY races
/// when multiple test threads fork while another thread still holds a script FD open.
pub static SPAWN_LOCK: Mutex<()> = Mutex::new(());

pub struct TestSandbox {
    _dir: TempDir,
    pub home: PathBuf,
    pub bin_dir: PathBuf,
    pub paths: Paths,
    pub cfg: Config,
    pub conn: Connection,
    pub now: i64,
}

impl Default for TestSandbox {
    fn default() -> Self {
        Self::new()
    }
}

impl TestSandbox {
    pub fn new() -> Self {
        let dir = TempDir::new().expect("create TempDir");
        let home = dir.path().join("home");
        let bin_dir = dir.path().join("bin");
        fs::create_dir_all(&home).expect("create sandbox home");
        fs::create_dir_all(&bin_dir).expect("create sandbox bin_dir");

        let paths = Paths { home: home.clone() };
        let conn = db::open(&paths.db()).expect("open sandbox db");

        Self {
            _dir: dir,
            home,
            bin_dir,
            paths,
            cfg: Config::default(),
            conn,
            now: 1_762_400_000,
        }
    }

    pub fn advance(&mut self, secs: i64) -> i64 {
        self.now += secs;
        self.now
    }

    pub fn write_fake_bin(&self, name: &str, body: &str) -> PathBuf {
        let _g = SPAWN_LOCK.lock().unwrap_or_else(|e| e.into_inner());
        let path = self.bin_dir.join(name);
        {
            let mut f = File::create(&path).expect("create fake binary");
            writeln!(f, "#!/bin/sh").expect("write shebang");
            f.write_all(body.as_bytes()).expect("write fake body");
            f.sync_all().ok();
        }
        let mut perms = fs::metadata(&path).expect("stat fake bin").permissions();
        perms.set_mode(0o755);
        fs::set_permissions(&path, perms).expect("chmod fake bin");
        path
    }

    pub fn fake_ok(&self, name: &str, stdout: &str) -> PathBuf {
        let escaped = stdout.replace('\'', "'\\''");
        self.write_fake_bin(name, &format!("printf '%s' '{escaped}'\n"))
    }

    pub fn fake_fail(&self, name: &str, code: i32, stderr: &str) -> PathBuf {
        let escaped = stderr.replace('\'', "'\\''");
        self.write_fake_bin(
            name,
            &format!("printf '%s\\n' '{escaped}' >&2\nexit {code}\n"),
        )
    }

    pub fn fake_hang(&self, name: &str, sleep_secs: u64) -> PathBuf {
        self.write_fake_bin(name, &format!("sleep {sleep_secs}\n"))
    }

    pub fn fake_malformed(&self, name: &str, garbage: &str) -> PathBuf {
        self.fake_ok(name, garbage)
    }

    pub fn with_spawn_lock<T>(f: impl FnOnce() -> T) -> T {
        let _g = SPAWN_LOCK.lock().unwrap_or_else(|e| e.into_inner());
        f()
    }

    pub fn isolated_cmd(&self, bin: &Path) -> Command {
        let mut cmd = Command::new(bin);
        cmd.env_clear()
            .env("HOME", &self.home)
            .env("PATH", format!("{}:/usr/bin:/bin", self.bin_dir.display()))
            .env("TZ", "UTC");
        cmd
    }

    pub fn kv_set(&self, k: &str, v: &str) {
        self.conn
            .execute("INSERT OR REPLACE INTO kv(key,value) VALUES(?1,?2)", [k, v])
            .expect("kv_set");
    }

    pub fn kv_get(&self, k: &str) -> Option<String> {
        use rusqlite::OptionalExtension;
        self.conn
            .query_row("SELECT value FROM kv WHERE key=?1", [k], |r| r.get(0))
            .optional()
            .expect("kv_get")
    }
}
