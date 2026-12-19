use serde_json::{json, Map, Value};
use sha2::{Digest, Sha256};
use std::fs;
use std::path::{Path, PathBuf};

use crate::args::{bool_arg, string_arg};
use crate::filesystem::{normalize_path, roots_from_env};

#[cfg(windows)]
mod com;
#[cfg(windows)]
use com::ComOfficeAdapter;
#[cfg(not(windows))]
mod unavailable;
#[cfg(not(windows))]
use unavailable::ComOfficeAdapter;

const READ_ONLY_ACTIONS: &[&str] = &[
    "list_apps",
    "word_read_text",
    "excel_list_sheets",
    "excel_read_range",
    "powerpoint_list_slides",
    "powerpoint_read_text",
];
const SIDE_EFFECT_ACTIONS: &[&str] = &[
    "open",
    "save_as",
    "export_pdf",
    "create_word",
    "create_excel",
    "create_powerpoint",
    "word_replace_text",
    "excel_write_range",
];
const APP_WHITELIST: &[&str] = &["word", "excel", "powerpoint", "wps_word", "wps_excel", "wps_powerpoint"];

pub trait OfficeAdapter {
    fn available(&self) -> bool;
    fn list_apps(&self) -> Result<Vec<String>, String>;
    fn open(&self, app: &str, path: &Path, visible: bool) -> Result<Value, String>;
    fn create_word(&self, app: &str, destination: &Path, visible: bool) -> Result<Value, String>;
    fn create_excel(&self, app: &str, destination: &Path, visible: bool) -> Result<Value, String>;
    fn create_powerpoint(&self, app: &str, destination: &Path, visible: bool) -> Result<Value, String>;
    fn save_as(&self, app: &str, path: &Path, destination: &Path, visible: bool) -> Result<Value, String>;
    fn export_pdf(&self, app: &str, path: &Path, destination: &Path, visible: bool) -> Result<Value, String>;
    fn word_read_text(&self, path: &Path, visible: bool) -> Result<Value, String>;
    fn word_replace_text(&self, path: &Path, text: &str, replacement: &str, visible: bool) -> Result<Value, String>;
    fn excel_list_sheets(&self, path: &Path, visible: bool) -> Result<Value, String>;
    fn excel_read_range(&self, path: &Path, sheet: &str, range_name: &str, visible: bool) -> Result<Value, String>;
    fn excel_write_range(&self, path: &Path, sheet: &str, range_name: &str, values: Vec<Vec<Value>>, visible: bool) -> Result<Value, String>;
    fn powerpoint_list_slides(&self, path: &Path, visible: bool) -> Result<Value, String>;
    fn powerpoint_read_text(&self, path: &Path, visible: bool) -> Result<Value, String>;
}

pub fn call(arguments: &Map<String, Value>) -> Result<Value, String> {
    let adapter = ComOfficeAdapter::new();
    let roots: Vec<PathBuf> = roots_from_env().into_iter().map(|root| normalize_path(&root)).collect();
    run_with_adapter(&adapter, &roots, arguments)
}

pub fn run_with_adapter(adapter: &dyn OfficeAdapter, roots: &[PathBuf], arguments: &Map<String, Value>) -> Result<Value, String> {
    let action = string_arg(arguments, "action").unwrap_or_default().trim().to_string();
    if !READ_ONLY_ACTIONS.contains(&action.as_str()) && !SIDE_EFFECT_ACTIONS.contains(&action.as_str()) {
        return Err(format!("InvalidArguments: unsupported action '{action}'"));
    }
    if action == "list_apps" {
        if !adapter.available() {
            return Err("OfficeUnavailable: Office automation requires Windows".to_string());
        }
        let apps = adapter.list_apps()?;
        return Ok(json!({"action": action, "apps": apps}));
    }

    let app = resolve_app(&action, arguments)?;
    let visible = bool_arg(arguments, "visible", false);
    let path = require_path(&action, arguments, roots)?;
    let destination = require_destination(&action, arguments, roots)?;
    if !adapter.available() {
        return Err("OfficeUnavailable: Office automation requires Windows".to_string());
    }

    match action.as_str() {
        "open" => adapter.open(&app, path.as_ref().unwrap(), visible),
        "create_word" => adapter.create_word(&app, destination.as_ref().unwrap(), visible),
        "create_excel" => adapter.create_excel(&app, destination.as_ref().unwrap(), visible),
        "create_powerpoint" => adapter.create_powerpoint(&app, destination.as_ref().unwrap(), visible),
        "save_as" => adapter.save_as(&app, path.as_ref().unwrap(), destination.as_ref().unwrap(), visible),
        "export_pdf" => adapter.export_pdf(&app, path.as_ref().unwrap(), destination.as_ref().unwrap(), visible),
        "word_read_text" => adapter.word_read_text(path.as_ref().unwrap(), visible),
        "word_replace_text" => {
            let text = require_text(arguments, "text")?;
            let replacement = require_text(arguments, "replacement")?;
            adapter.word_replace_text(path.as_ref().unwrap(), &text, &replacement, visible)
        }
        "excel_list_sheets" => adapter.excel_list_sheets(path.as_ref().unwrap(), visible),
        "excel_read_range" => {
            let (sheet, range_name) = require_sheet_and_range(arguments)?;
            adapter.excel_read_range(path.as_ref().unwrap(), &sheet, &range_name, visible)
        }
        "excel_write_range" => {
            let (sheet, range_name) = require_sheet_and_range(arguments)?;
            let values = normalize_values(arguments.get("values"))?;
            adapter.excel_write_range(path.as_ref().unwrap(), &sheet, &range_name, values, visible)
        }
        "powerpoint_list_slides" => adapter.powerpoint_list_slides(path.as_ref().unwrap(), visible),
        "powerpoint_read_text" => adapter.powerpoint_read_text(path.as_ref().unwrap(), visible),
        _ => Err(format!("NotImplemented: {action}")),
    }
}

fn resolve_app(action: &str, arguments: &Map<String, Value>) -> Result<String, String> {
    if let Some(raw) = arguments.get("app").filter(|value| !value.is_null()) {
        let app = match raw {
            Value::String(value) => value.trim().to_string(),
            other => other.to_string(),
        };
        if !APP_WHITELIST.contains(&app.as_str()) {
            return Err(format!("InvalidArguments: unsupported app '{app}'"));
        }
        return Ok(app);
    }
    match action {
        "create_word" | "save_as" | "export_pdf" | "word_read_text" | "word_replace_text" | "open" => Ok("word".to_string()),
        "create_excel" | "excel_list_sheets" | "excel_read_range" | "excel_write_range" => Ok("excel".to_string()),
        "create_powerpoint" | "powerpoint_list_slides" | "powerpoint_read_text" => Ok("powerpoint".to_string()),
        _ => Err("InvalidArguments: app is required".to_string()),
    }
}

fn raw_path_text(value: &Value) -> String {
    match value {
        Value::String(text) => text.clone(),
        other => other.to_string(),
    }
}

fn resolve_allowed_path(raw_path: &str, roots: &[PathBuf]) -> Result<PathBuf, String> {
    if raw_path.starts_with("\\\\") || raw_path.starts_with("//") {
        return Err(format!("PathOutsideRoot: {raw_path}"));
    }
    let requested = PathBuf::from(raw_path);
    let joined = if requested.is_absolute() { requested } else { roots[0].join(requested) };
    let resolved = normalize_path(&joined);
    if !roots.iter().any(|root| resolved == *root || resolved.starts_with(root)) {
        return Err(format!("PathOutsideRoot: {}", resolved.display()));
    }
    Ok(resolved)
}

fn require_path(action: &str, arguments: &Map<String, Value>, roots: &[PathBuf]) -> Result<Option<PathBuf>, String> {
    if matches!(action, "list_apps" | "create_word" | "create_excel" | "create_powerpoint") {
        return Ok(None);
    }
    let raw = arguments.get("path").filter(|value| !value.is_null()).ok_or_else(|| "InvalidArguments: path is required".to_string())?;
    Ok(Some(resolve_allowed_path(&raw_path_text(raw), roots)?))
}

fn require_destination(action: &str, arguments: &Map<String, Value>, roots: &[PathBuf]) -> Result<Option<PathBuf>, String> {
    if !matches!(action, "save_as" | "export_pdf" | "create_word" | "create_excel" | "create_powerpoint") {
        return Ok(None);
    }
    let raw = arguments
        .get("destination")
        .filter(|value| !value.is_null())
        .ok_or_else(|| "InvalidArguments: destination is required".to_string())?;
    let path = resolve_allowed_path(&raw_path_text(raw), roots)?;
    let overwrite = bool_arg(arguments, "overwrite", false);
    if path.exists() {
        if !overwrite {
            return Err(format!("AlreadyExists: {}", path.display()));
        }
        check_expected_hash(&path, arguments.get("expected_hash"))?;
    } else if let Some(parent) = path.parent() {
        if !parent.exists() {
            fs::create_dir_all(parent).map_err(|error| format!("FileSystemError: {error}"))?;
        }
    }
    Ok(Some(path))
}

fn check_expected_hash(path: &Path, expected_hash: Option<&Value>) -> Result<String, String> {
    let expected = expected_hash.and_then(Value::as_str).unwrap_or("");
    if expected.is_empty() {
        return Err(format!("HashRequired: {}", path.display()));
    }
    let mut file = fs::File::open(path).map_err(|error| format!("FileSystemError: {error}"))?;
    let mut hasher = Sha256::new();
    let mut buffer = [0u8; 8192];
    loop {
        use std::io::Read;
        let read = file.read(&mut buffer).map_err(|error| format!("FileSystemError: {error}"))?;
        if read == 0 {
            break;
        }
        hasher.update(&buffer[..read]);
    }
    let digest = hasher.finalize();
    let mut actual = String::with_capacity(digest.len() * 2);
    for byte in digest {
        use std::fmt::Write;
        let _ = write!(actual, "{byte:02x}");
    }
    if actual != expected {
        return Err(format!("HashMismatch: {}", path.display()));
    }
    Ok(actual)
}

fn require_text(arguments: &Map<String, Value>, key: &str) -> Result<String, String> {
    match arguments.get(key) {
        Some(Value::String(text)) => Ok(text.clone()),
        Some(Value::Null) | None => Err(format!("InvalidArguments: {key} is required")),
        Some(other) => Ok(other.to_string()),
    }
}

fn require_sheet_and_range(arguments: &Map<String, Value>) -> Result<(String, String), String> {
    let sheet = string_arg(arguments, "sheet").unwrap_or_default().trim().to_string();
    if sheet.is_empty() {
        return Err("InvalidArguments: sheet is required".to_string());
    }
    let range_name = string_arg(arguments, "range").unwrap_or_default().trim().to_string();
    if range_name.is_empty() {
        return Err("InvalidArguments: range is required".to_string());
    }
    Ok((sheet, range_name))
}

fn normalize_values(raw: Option<&Value>) -> Result<Vec<Vec<Value>>, String> {
    let value = match raw {
        None | Some(Value::Null) => return Ok(Vec::new()),
        Some(value) => value,
    };
    let items = value.as_array().ok_or_else(|| "InvalidArguments: values must be a list".to_string())?;
    let mut rows = Vec::with_capacity(items.len());
    for item in items {
        match item {
            Value::Array(row) => rows.push(row.clone()),
            other => rows.push(vec![other.clone()]),
        }
    }
    Ok(rows)
}

#[cfg(test)]
mod tests {
    use super::*;

    struct StubAdapter {
        calls: std::cell::RefCell<Vec<String>>,
    }

    impl StubAdapter {
        fn new() -> Self {
            StubAdapter { calls: std::cell::RefCell::new(Vec::new()) }
        }
    }

    impl OfficeAdapter for StubAdapter {
        fn available(&self) -> bool {
            true
        }
        fn list_apps(&self) -> Result<Vec<String>, String> {
            Ok(vec!["word".to_string()])
        }
        fn open(&self, app: &str, path: &Path, visible: bool) -> Result<Value, String> {
            self.calls.borrow_mut().push(format!("open:{app}"));
            Ok(json!({"action":"open","app":app,"path":path.to_string_lossy(),"visible":visible}))
        }
        fn create_word(&self, _app: &str, destination: &Path, _visible: bool) -> Result<Value, String> {
            Ok(json!({"action":"create_word","path":destination.to_string_lossy()}))
        }
        fn create_excel(&self, _app: &str, _destination: &Path, _visible: bool) -> Result<Value, String> {
            unreachable!()
        }
        fn create_powerpoint(&self, _app: &str, _destination: &Path, _visible: bool) -> Result<Value, String> {
            unreachable!()
        }
        fn save_as(&self, _app: &str, _path: &Path, _destination: &Path, _visible: bool) -> Result<Value, String> {
            unreachable!()
        }
        fn export_pdf(&self, _app: &str, _path: &Path, _destination: &Path, _visible: bool) -> Result<Value, String> {
            unreachable!()
        }
        fn word_read_text(&self, _path: &Path, _visible: bool) -> Result<Value, String> {
            unreachable!()
        }
        fn word_replace_text(&self, _path: &Path, text: &str, replacement: &str, _visible: bool) -> Result<Value, String> {
            Ok(json!({"action":"word_replace_text","text":text,"replacement":replacement}))
        }
        fn excel_list_sheets(&self, _path: &Path, _visible: bool) -> Result<Value, String> {
            unreachable!()
        }
        fn excel_read_range(&self, _path: &Path, _sheet: &str, _range_name: &str, _visible: bool) -> Result<Value, String> {
            unreachable!()
        }
        fn excel_write_range(&self, _path: &Path, _sheet: &str, _range_name: &str, values: Vec<Vec<Value>>, _visible: bool) -> Result<Value, String> {
            Ok(json!({"action":"excel_write_range","values":values}))
        }
        fn powerpoint_list_slides(&self, _path: &Path, _visible: bool) -> Result<Value, String> {
            unreachable!()
        }
        fn powerpoint_read_text(&self, _path: &Path, _visible: bool) -> Result<Value, String> {
            unreachable!()
        }
    }

    #[test]
    fn resolves_default_app_and_validates_actions() {
        let adapter = StubAdapter::new();
        let root = std::env::current_dir().unwrap();
        let roots = vec![root.clone()];
        let arguments = json!({"action": "list_apps"}).as_object().unwrap().clone();
        assert_eq!(run_with_adapter(&adapter, &roots, &arguments).unwrap()["apps"], json!(["word"]));

        let bad = json!({"action": "explode"}).as_object().unwrap().clone();
        assert_eq!(run_with_adapter(&adapter, &roots, &bad).unwrap_err(), "InvalidArguments: unsupported action 'explode'");
    }

    #[test]
    fn escapes_root_are_rejected_and_destinations_need_overwrite() {
        let adapter = StubAdapter::new();
        let root = PathBuf::from(env!("CARGO_MANIFEST_DIR"));
        let roots = vec![root];
        let outside = json!({"action": "open", "path": "../Cargo.toml"}).as_object().unwrap().clone();
        assert!(run_with_adapter(&adapter, &roots, &outside).unwrap_err().starts_with("PathOutsideRoot:"));

        let create = json!({"action": "create_word", "destination": "Cargo.toml"}).as_object().unwrap().clone();
        assert!(run_with_adapter(&adapter, &roots, &create).unwrap_err().starts_with("AlreadyExists:"));
    }

    #[test]
    fn normalizes_values_to_rows() {
        let values = normalize_values(Some(&json!([[1, "a"], [2, "b"]]))).unwrap();
        assert_eq!(values, vec![vec![json!(1), json!("a")], vec![json!(2), json!("b")]]);
        assert_eq!(normalize_values(Some(&json!(5))).unwrap_err(), "InvalidArguments: values must be a list");
        assert!(normalize_values(None).unwrap().is_empty());
    }
}
