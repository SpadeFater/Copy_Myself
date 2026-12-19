use serde_json::{json, Map, Value};
use std::fs;
use std::path::{Component, Path, PathBuf};
use std::process::{Command, Stdio};
use std::time::{Duration, Instant};

use crate::args::{float_arg, string_arg, string_list_arg};

const GENERATED_ROOT_ENV: &str = "COPY_MYSELF_GENERATED_TOOLS_ROOT";
const RUST_IMAGE: &str = "rust:1.85-slim";
const CAPABILITIES: &[&str] = &["network", "filesystem_read", "filesystem_write", "process", "secrets"];
const SENSITIVE_PARTS: &[&str] = &[".git", ".codex", ".env", "keys"];
const MAX_SOURCE_BYTES: usize = 200_000;
const BUILD_TIMEOUT_SECONDS: u64 = 1800;

pub fn create_tool(arguments: &Map<String, Value>) -> Result<Value, String> {
    create_at(arguments, &generated_root())
}

fn generated_root() -> PathBuf {
    if let Some(configured) = std::env::var_os(GENERATED_ROOT_ENV) {
        if !configured.is_empty() {
            let path = PathBuf::from(configured);
            let text = path.to_string_lossy();
            if text == "~" || text.starts_with("~/") || text.starts_with("~\\") {
                if let Some(home) = std::env::var_os("USERPROFILE").or_else(|| std::env::var_os("HOME")) {
                    let rest = text[1..].trim_start_matches(['/', '\\']);
                    return PathBuf::from(home).join(rest);
                }
            }
            return path;
        }
    }
    let cwd = std::env::current_dir().unwrap_or_else(|_| PathBuf::from("."));
    cwd.join("generated_tools")
}

#[derive(Debug)]
struct ManifestSpec {
    tool_id: String,
    version: String,
    name: String,
    description: String,
    entrypoint: String,
    source: String,
    capabilities: Vec<String>,
    secrets: Vec<String>,
    filesystem_roots: Vec<String>,
    next_call: Value,
    timeout_seconds: f64,
}

fn create_at(arguments: &Map<String, Value>, root: &Path) -> Result<Value, String> {
    let spec = validate_manifest(arguments)?;
    let tool_dir = root.join(&spec.tool_id);
    let tool_root = tool_dir.join(&spec.version);
    if tool_root.exists() {
        return Err("generated_tool_version_exists".to_string());
    }
    fs::create_dir_all(&tool_root).map_err(|error| format!("generated_tool_write_failed: {error}"))?;
    let entrypoint_path = tool_root.join(&spec.entrypoint);
    if let Some(parent) = entrypoint_path.parent() {
        fs::create_dir_all(parent).map_err(|error| format!("generated_tool_write_failed: {error}"))?;
    }
    fs::write(&entrypoint_path, spec.source.as_bytes()).map_err(|error| format!("generated_tool_write_failed: {error}"))?;

    let manifest_path = tool_root.join("manifest.json");
    let base_manifest = json!({
        "tool_id": &spec.tool_id,
        "version": &spec.version,
        "name": &spec.name,
        "description": &spec.description,
        "runtime": "rust",
        "entrypoint": &spec.entrypoint,
        "dependencies": [],
        "capabilities": &spec.capabilities,
        "secrets": &spec.secrets,
        "filesystem_roots": &spec.filesystem_roots,
        "next_call": &spec.next_call,
        "timeout_seconds": spec.timeout_seconds,
    });

    match prepare_runtime(&tool_root, &spec) {
        Ok((image, command, args)) => {
            let mut manifest = base_manifest;
            manifest["image"] = json!(image);
            manifest["status"] = json!("enabled");
            manifest["command"] = json!(command);
            manifest["args"] = json!(args);
            write_json(&manifest_path, &manifest)?;
            fs::create_dir_all(&tool_dir).map_err(|error| format!("generated_tool_write_failed: {error}"))?;
            write_json(&tool_dir.join("active.json"), &json!({"version": &spec.version}))?;
            Ok(json!({
                "status": "enabled",
                "tool_id": &spec.tool_id,
                "version": &spec.version,
                "manifest": manifest_path.to_string_lossy(),
                "service_id": format!("generated-{}", spec.tool_id),
                "next_call": &spec.next_call,
            }))
        }
        Err(error) => {
            let mut manifest = base_manifest;
            manifest["status"] = json!("failed");
            let _ = write_json(&manifest_path, &manifest);
            Err(error)
        }
    }
}

fn write_json(path: &Path, value: &Value) -> Result<(), String> {
    let text = serde_json::to_string_pretty(value).map_err(|error| format!("generated_tool_write_failed: {error}"))?;
    fs::write(path, text).map_err(|error| format!("generated_tool_write_failed: {error}"))
}

fn validate_manifest(arguments: &Map<String, Value>) -> Result<ManifestSpec, String> {
    let tool_id = string_arg(arguments, "tool_id").unwrap_or_default().trim().to_string();
    let version = string_arg(arguments, "version").unwrap_or_else(|| "1.0.0".to_string()).trim().to_string();
    let name = string_arg(arguments, "name").unwrap_or_else(|| tool_id.clone()).trim().to_string();
    let description = string_arg(arguments, "description").unwrap_or_default().trim().to_string();
    let runtime = string_arg(arguments, "runtime").unwrap_or_else(|| "rust".to_string()).trim().to_lowercase();
    let entrypoint = string_arg(arguments, "entrypoint").unwrap_or_else(|| "main.rs".to_string()).trim().to_string();
    let source = arguments.get("source").and_then(Value::as_str).unwrap_or("").to_string();

    if !valid_tool_id(&tool_id) {
        return Err("generated_tool_id_invalid".to_string());
    }
    if !valid_version(&version) {
        return Err("generated_tool_version_invalid".to_string());
    }
    if name.is_empty() || description.is_empty() {
        return Err("generated_tool_manifest_invalid".to_string());
    }
    if runtime != "rust" {
        return Err(format!("generated_tool_runtime_invalid: only rust is supported, got '{runtime}'"));
    }
    if !valid_entrypoint(&entrypoint) {
        return Err("generated_tool_manifest_invalid".to_string());
    }
    if source.trim().is_empty() {
        return Err("generated_tool_source_missing".to_string());
    }
    let dependencies = string_list_arg(arguments, "dependencies", "generated_tool_dependencies_invalid")?;
    if !dependencies.is_empty() {
        return Err("generated_tool_dependencies_not_supported: Rust generated tools must use the standard library only".to_string());
    }
    let capabilities = string_list_arg(arguments, "capabilities", "generated_tool_capabilities_invalid")?;
    if capabilities.iter().any(|capability| !CAPABILITIES.contains(&capability.as_str())) {
        return Err("generated_tool_capability_invalid".to_string());
    }
    let secrets = string_list_arg(arguments, "secrets", "generated_tool_secrets_invalid")?;
    if !secrets.iter().all(|secret| valid_secret(secret)) {
        return Err("generated_tool_secret_invalid".to_string());
    }
    let filesystem_roots = string_list_arg(arguments, "filesystem_roots", "generated_tool_filesystem_roots_invalid")?;
    validate_filesystem_roots(&filesystem_roots)?;
    let timeout_seconds = float_arg(arguments, "timeout_seconds").unwrap_or(30.0);
    if !timeout_seconds.is_finite() || timeout_seconds <= 0.0 {
        return Err("generated_tool_timeout_invalid".to_string());
    }
    validate_rust_source(&source, &capabilities)?;
    Ok(ManifestSpec {
        tool_id,
        version,
        name,
        description,
        entrypoint,
        source,
        capabilities,
        secrets,
        filesystem_roots,
        next_call: arguments.get("next_call").cloned().unwrap_or(Value::Null),
        timeout_seconds,
    })
}

fn valid_tool_id(value: &str) -> bool {
    let bytes = value.as_bytes();
    if bytes.len() < 2 || bytes.len() > 64 {
        return false;
    }
    if !bytes[0].is_ascii_lowercase() {
        return false;
    }
    bytes.iter().all(|byte| byte.is_ascii_lowercase() || byte.is_ascii_digit() || *byte == b'_' || *byte == b'-')
}

fn valid_version(value: &str) -> bool {
    let (core, suffix) = match value.find(|character| character == '-' || character == '+') {
        Some(index) => (&value[..index], Some(&value[index + 1..])),
        None => (value, None),
    };
    if let Some(suffix) = suffix {
        if suffix.is_empty() || !suffix.chars().all(|character| character.is_ascii_alphanumeric() || character == '.' || character == '-') {
            return false;
        }
    }
    let parts: Vec<&str> = core.split('.').collect();
    if parts.len() < 2 || parts.len() > 3 {
        return false;
    }
    parts.iter().all(|part| !part.is_empty() && part.bytes().all(|byte| byte.is_ascii_digit()))
}

fn valid_secret(value: &str) -> bool {
    let bytes = value.as_bytes();
    if bytes.len() < 2 || bytes.len() > 64 {
        return false;
    }
    if !bytes[0].is_ascii_uppercase() {
        return false;
    }
    bytes.iter().all(|byte| byte.is_ascii_uppercase() || byte.is_ascii_digit() || *byte == b'_')
}

fn valid_entrypoint(value: &str) -> bool {
    if value.is_empty() || value.starts_with('/') || value.starts_with('\\') {
        return false;
    }
    let path = Path::new(value);
    if path.is_absolute() {
        return false;
    }
    if path.components().any(|component| matches!(component, Component::ParentDir | Component::RootDir | Component::Prefix(_))) {
        return false;
    }
    path.extension().map(|extension| extension.eq_ignore_ascii_case("rs")).unwrap_or(false)
}

fn validate_filesystem_roots(roots: &[String]) -> Result<(), String> {
    let project_root = std::env::current_dir()
        .map(|path| crate::filesystem::normalize_path(&path))
        .map_err(|_| "generated_tool_filesystem_root_invalid".to_string())?;
    for candidate in roots {
        let path = Path::new(candidate);
        if candidate.is_empty() || path.is_absolute() {
            return Err("generated_tool_filesystem_root_invalid".to_string());
        }
        for component in path.components() {
            match component {
                Component::ParentDir | Component::RootDir | Component::Prefix(_) => {
                    return Err("generated_tool_filesystem_root_invalid".to_string());
                }
                Component::Normal(part) => {
                    let lowered = part.to_string_lossy().to_lowercase();
                    if SENSITIVE_PARTS.contains(&lowered.as_str()) {
                        return Err("generated_tool_filesystem_root_invalid".to_string());
                    }
                }
                Component::CurDir => {}
            }
        }
        let resolved = crate::filesystem::normalize_path(&project_root.join(path));
        if resolved != project_root && !resolved.starts_with(&project_root) {
            return Err("generated_tool_filesystem_root_invalid".to_string());
        }
    }
    Ok(())
}

fn contains_any(source: &str, tokens: &[&str]) -> bool {
    tokens.iter().any(|token| source.contains(token))
}

fn validate_rust_source(source: &str, capabilities: &[String]) -> Result<(), String> {
    if source.len() > MAX_SOURCE_BYTES {
        return Err("generated_tool_source_too_large".to_string());
    }
    if !source.contains("fn main") {
        return Err("generated_tool_rust_source_invalid: fn main is required".to_string());
    }
    let forbidden = ["include_str!", "include_bytes!", "include!", "env!(", "extern crate", "#[link", "extern \"C\"", "extern \"system\""];
    if contains_any(source, &forbidden) {
        return Err("unsupported_rust_source".to_string());
    }
    let has = |capability: &str| capabilities.iter().any(|item| item == capability);
    if !has("network")
        && contains_any(source, &["std::net", "net::TcpStream", "net::TcpListener", "net::UdpSocket", "TcpStream", "TcpListener", "UdpSocket"])
    {
        return Err("network_capability_required".to_string());
    }
    if !has("process") && contains_any(source, &["std::process", "process::Command", "Command::new"]) {
        return Err("process_capability_required".to_string());
    }
    if !has("filesystem_read") && !has("filesystem_write") && contains_any(source, &["std::fs", "fs::"]) {
        return Err("filesystem_capability_required".to_string());
    }
    Ok(())
}

fn find_in_path(program: &str) -> Option<PathBuf> {
    let path = std::env::var_os("PATH")?;
    for directory in std::env::split_paths(&path) {
        if directory.as_os_str().is_empty() {
            continue;
        }
        let candidate = directory.join(program);
        if candidate.is_file() {
            return Some(candidate);
        }
        if cfg!(windows) {
            let with_extension = directory.join(format!("{program}.exe"));
            if with_extension.is_file() {
                return Some(with_extension);
            }
        }
    }
    None
}

fn image_name(spec: &ManifestSpec) -> String {
    format!("copy-myself-generated-{}:{}", spec.tool_id, spec.version).replace('+', "-")
}

fn dockerfile(spec: &ManifestSpec) -> String {
    let entrypoint = spec.entrypoint.replace('\\', "/");
    format!(
        "FROM {RUST_IMAGE}\nWORKDIR /app\nCOPY . /app\nRUN rustc -O --edition 2021 -o /app/server /app/{entrypoint}\nUSER 65532:65532\nCMD [\"/app/server\"]\n"
    )
}

fn prepare_runtime(tool_root: &Path, spec: &ManifestSpec) -> Result<(String, String, Vec<String>), String> {
    let docker = find_in_path("docker").ok_or_else(|| "docker_runtime_unavailable".to_string())?;
    let image = image_name(spec);
    fs::write(tool_root.join("Dockerfile"), dockerfile(spec)).map_err(|error| format!("generated_tool_write_failed: {error}"))?;
    build_image(&docker, tool_root, &image)?;
    let (command, args) = sandbox_command(spec, &image);
    Ok((image, command, args))
}

fn build_image(docker: &Path, tool_root: &Path, image: &str) -> Result<(), String> {
    let log_path = tool_root.join("build.log");
    let log_file = fs::File::create(&log_path).map_err(|error| format!("generated_tool_build_failed: {error}"))?;
    let error_file = log_file.try_clone().map_err(|error| format!("generated_tool_build_failed: {error}"))?;
    let mut command = Command::new(docker);
    command
        .arg("build")
        .arg("--tag")
        .arg(image)
        .arg(".")
        .current_dir(tool_root)
        .stdout(Stdio::from(log_file))
        .stderr(Stdio::from(error_file));
    let mut child = command.spawn().map_err(|error| format!("generated_tool_build_failed: {error}"))?;
    let deadline = Instant::now() + Duration::from_secs(BUILD_TIMEOUT_SECONDS);
    let status = loop {
        match child.try_wait() {
            Ok(Some(status)) => break status,
            Ok(None) => {
                if Instant::now() >= deadline {
                    let _ = child.kill();
                    let _ = child.wait();
                    return Err("generated_tool_build_timeout".to_string());
                }
                std::thread::sleep(Duration::from_millis(100));
            }
            Err(error) => return Err(format!("generated_tool_build_failed: {error}")),
        }
    };
    if !status.success() {
        let log = fs::read_to_string(&log_path).unwrap_or_default();
        let tail: String = log.chars().rev().take(1500).collect::<String>().chars().rev().collect();
        return Err(format!("generated_tool_build_failed: {tail}"));
    }
    Ok(())
}

fn sandbox_command(spec: &ManifestSpec, image: &str) -> (String, Vec<String>) {
    let has = |capability: &str| spec.capabilities.iter().any(|item| item == capability);
    let network = if has("network") { "bridge" } else { "none" };
    let mut args: Vec<String> = vec![
        "run", "--rm", "-i", "--network", network, "--read-only", "--pids-limit", "32", "--memory", "256m", "--cpus", "1",
        "--cap-drop", "ALL", "--security-opt", "no-new-privileges", "--tmpfs", "/tmp:rw,noexec,nosuid,size=64m",
    ]
    .into_iter()
    .map(String::from)
    .collect();
    for secret in &spec.secrets {
        args.push("--env".to_string());
        args.push(secret.clone());
    }
    if !spec.filesystem_roots.is_empty() && (has("filesystem_read") || has("filesystem_write")) {
        let writable = has("filesystem_write");
        let cwd = std::env::current_dir().unwrap_or_default();
        let mut container_roots = Vec::new();
        for (index, root) in spec.filesystem_roots.iter().enumerate() {
            let source = crate::filesystem::normalize_path(&cwd.join(root));
            let target = format!("/workspace/{index}");
            let mut mount = format!("type=bind,src={},dst={target}", source.display());
            if !writable {
                mount.push_str(",readonly");
            }
            args.push("--mount".to_string());
            args.push(mount);
            container_roots.push(target);
        }
        args.push("--env".to_string());
        args.push(format!("COPY_MYSELF_FILESYSTEM_ROOTS={}", container_roots.join(":")));
    }
    args.push(image.to_string());
    ("docker".to_string(), args)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn base_spec() -> Map<String, Value> {
        json!({
            "tool_id": "demo_tool",
            "name": "Demo",
            "description": "Does demo things",
            "source": "fn main() { println!(\"{}\", \"{}\"); }",
        })
        .as_object()
        .unwrap()
        .clone()
    }

    #[test]
    fn accepts_rust_single_file_spec() {
        let spec = validate_manifest(&base_spec()).unwrap();
        assert_eq!(spec.entrypoint, "main.rs");
        assert_eq!(spec.timeout_seconds, 30.0);
    }

    #[test]
    fn rejects_non_rust_runtime_and_dependencies() {
        let mut spec = base_spec();
        spec.insert("runtime".into(), json!("python"));
        assert!(validate_manifest(&spec).unwrap_err().starts_with("generated_tool_runtime_invalid"));

        let mut spec = base_spec();
        spec.insert("dependencies".into(), json!(["serde"]));
        assert!(validate_manifest(&spec).unwrap_err().starts_with("generated_tool_dependencies_not_supported"));
    }

    #[test]
    fn enforces_capabilities_for_network_process_and_filesystem() {
        let mut spec = base_spec();
        spec.insert("source".into(), json!("fn main() { let _ = std::net::TcpStream::connect(\"x\"); }"));
        assert_eq!(validate_manifest(&spec).unwrap_err(), "network_capability_required");
        spec.insert("capabilities".into(), json!(["network"]));
        assert!(validate_manifest(&spec).is_ok());

        let mut spec = base_spec();
        spec.insert("source".into(), json!("fn main() { let _ = std::process::Command::new(\"x\"); }"));
        assert_eq!(validate_manifest(&spec).unwrap_err(), "process_capability_required");

        let mut spec = base_spec();
        spec.insert("source".into(), json!("fn main() { let _ = std::fs::read(\"a\"); }"));
        assert_eq!(validate_manifest(&spec).unwrap_err(), "filesystem_capability_required");
    }

    #[test]
    fn rejects_unsafe_roots_and_bad_entrypoints() {
        let mut spec = base_spec();
        spec.insert("filesystem_roots".into(), json!(["../outside"]));
        assert_eq!(validate_manifest(&spec).unwrap_err(), "generated_tool_filesystem_root_invalid");
        spec.insert("filesystem_roots".into(), json!([".env"]));
        assert_eq!(validate_manifest(&spec).unwrap_err(), "generated_tool_filesystem_root_invalid");
        spec.insert("filesystem_roots".into(), json!(["data"]));
        assert!(validate_manifest(&spec).is_ok());

        let mut spec = base_spec();
        spec.insert("entrypoint".into(), json!("server.py"));
        assert_eq!(validate_manifest(&spec).unwrap_err(), "generated_tool_manifest_invalid");
    }

    #[test]
    fn writes_failed_manifest_when_docker_is_unavailable() {
        if find_in_path("docker").is_some() {
            return;
        }
        let root = std::env::temp_dir().join(format!("copy-myself-gen-test-{}", std::process::id()));
        let _ = fs::remove_dir_all(&root);
        let spec = base_spec();
        let error = create_at(&spec, &root).unwrap_err();
        assert_eq!(error, "docker_runtime_unavailable");
        let manifest = fs::read_to_string(root.join("demo_tool/1.0.0/manifest.json")).unwrap();
        let parsed: Value = serde_json::from_str(&manifest).unwrap();
        assert_eq!(parsed["status"], "failed");
        assert_eq!(parsed["runtime"], "rust");
        assert!(root.join("demo_tool/1.0.0/main.rs").is_file());
        let _ = fs::remove_dir_all(&root);
    }
}
