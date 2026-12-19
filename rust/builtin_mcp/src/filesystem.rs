use serde_json::{json, Map, Value};
use sha2::{Digest, Sha256};
use std::ffi::OsString;
use std::fmt::Write as FmtWrite;
use std::fs;
use std::io::{Read, Seek, SeekFrom};
use std::path::{Component, Path, PathBuf};
use std::time::UNIX_EPOCH;

use crate::args::{bool_arg, int_arg, string_arg};

const SKIP_DIRS: &[&str] = &[".git", ".pytest_cache", "__pycache__", ".venv", "venv", "node_modules", "dist", "build"];
const SENSITIVE_NAMES: &[&str] = &[".env", "keys", "id_rsa", "id_ed25519"];
const ACTIONS: &[&str] = &["list", "stat", "read", "search", "write", "mkdir", "patch", "copy", "move", "delete"];
const MAX_READ_BYTES: i64 = 64 * 1024;

pub fn call(arguments: &Map<String, Value>) -> Result<Value, String> {
    let action = string_arg(arguments, "action").unwrap_or_default();
    if !ACTIONS.contains(&action.as_str()) {
        let shown = if action.is_empty() { "None".to_string() } else { format!("'{action}'") };
        return Err(format!("InvalidArguments: unsupported action {shown}"));
    }
    FileSystemTool::new(roots_from_env()).run(&action, arguments)
}

pub fn roots_from_env() -> Vec<PathBuf> {
    let mut roots = Vec::new();
    if let Ok(configured) = std::env::var("COPY_MYSELF_FILESYSTEM_ROOTS") {
        for item in std::env::split_paths(&configured) {
            if item.as_os_str().is_empty() {
                continue;
            }
            roots.push(expand_tilde(item));
        }
    }
    if roots.is_empty() {
        if let Ok(cwd) = std::env::current_dir() {
            roots.push(cwd);
        }
    }
    roots
}

fn expand_tilde(path: PathBuf) -> PathBuf {
    let text = path.to_string_lossy();
    if text == "~" || text.starts_with("~/") || text.starts_with("~\\") {
        if let Some(home) = std::env::var_os("USERPROFILE").or_else(|| std::env::var_os("HOME")) {
            let rest = text[1..].trim_start_matches(['/', '\\']);
            return PathBuf::from(home).join(rest);
        }
    }
    path
}

fn file_error(error: std::io::Error) -> String {
    format!("FileSystemError: {error}")
}

fn strip_verbatim(path: &Path) -> PathBuf {
    let text = path.to_string_lossy();
    if let Some(rest) = text.strip_prefix(r"\\?\UNC\") {
        return PathBuf::from(format!(r"\\{rest}"));
    }
    if let Some(rest) = text.strip_prefix(r"\\?\") {
        return PathBuf::from(rest);
    }
    path.to_path_buf()
}

fn lexical_normalize(path: &Path) -> PathBuf {
    let mut output = PathBuf::new();
    for component in path.components() {
        match component {
            Component::CurDir => {}
            Component::ParentDir => {
                output.pop();
            }
            other => output.push(other.as_os_str()),
        }
    }
    output
}

pub(crate) fn normalize_path(path: &Path) -> PathBuf {
    if let Ok(resolved) = fs::canonicalize(path) {
        return strip_verbatim(&resolved);
    }
    let mut missing: Vec<OsString> = Vec::new();
    let mut current = path.to_path_buf();
    loop {
        if let Ok(resolved) = fs::canonicalize(&current) {
            let mut combined = strip_verbatim(&resolved);
            for part in missing.iter().rev() {
                combined.push(part);
            }
            return lexical_normalize(&combined);
        }
        match current.file_name() {
            Some(name) => {
                missing.push(name.to_os_string());
                if !current.pop() {
                    break;
                }
            }
            None => break,
        }
    }
    lexical_normalize(path)
}

fn sha256_file(path: &Path) -> Result<String, String> {
    let mut file = fs::File::open(path).map_err(file_error)?;
    let mut hasher = Sha256::new();
    let mut buffer = [0u8; 8192];
    loop {
        let read = file.read(&mut buffer).map_err(file_error)?;
        if read == 0 {
            break;
        }
        hasher.update(&buffer[..read]);
    }
    let digest = hasher.finalize();
    let mut text = String::with_capacity(digest.len() * 2);
    for byte in digest {
        let _ = write!(text, "{byte:02x}");
    }
    Ok(text)
}

fn is_binary(path: &Path) -> Result<bool, String> {
    let mut file = fs::File::open(path).map_err(file_error)?;
    let mut sample = [0u8; 1024];
    let read = file.read(&mut sample).map_err(file_error)?;
    Ok(sample[..read].contains(&0))
}

struct FileSystemTool {
    roots: Vec<PathBuf>,
}

impl FileSystemTool {
    fn new(roots: Vec<PathBuf>) -> Self {
        let mut normalized = Vec::new();
        for root in roots {
            normalized.push(normalize_path(&root));
        }
        if normalized.is_empty() {
            if let Ok(cwd) = std::env::current_dir() {
                normalized.push(normalize_path(&cwd));
            }
        }
        FileSystemTool { roots: normalized }
    }

    fn resolve(&self, raw: Option<String>) -> Result<PathBuf, String> {
        let raw = raw.unwrap_or_else(|| ".".to_string());
        let requested = PathBuf::from(&raw);
        let joined = if requested.is_absolute() { requested } else { self.roots[0].join(requested) };
        let resolved = normalize_path(&joined);
        if !self.roots.iter().any(|root| resolved == *root || resolved.starts_with(root)) {
            return Err(format!("PathOutsideRoot: {}", resolved.display()));
        }
        Ok(resolved)
    }

    fn relative(&self, path: &Path) -> Result<String, String> {
        for root in &self.roots {
            if let Ok(relative) = path.strip_prefix(root) {
                let text = relative.to_string_lossy().replace('\\', "/");
                return Ok(if text.is_empty() { ".".to_string() } else { text });
            }
        }
        Err(format!("PathOutsideRoot: {}", path.display()))
    }

    fn is_sensitive(&self, path: &Path) -> bool {
        if path.components().any(|component| component.as_os_str() == ".git") {
            return true;
        }
        let name = path.file_name().map(|value| value.to_string_lossy().to_string()).unwrap_or_default();
        SENSITIVE_NAMES.contains(&name.as_str()) || name.starts_with(".env.")
    }

    fn ensure_not_sensitive(&self, path: &Path) -> Result<(), String> {
        if self.is_sensitive(path) {
            return Err(format!("SensitivePath: {}", self.relative(path)?));
        }
        Ok(())
    }

    fn check_expected_hash(&self, path: &Path, expected: Option<&Value>) -> Result<String, String> {
        let current = sha256_file(path)?;
        let expected_text = expected.and_then(Value::as_str).unwrap_or("");
        if expected_text.is_empty() {
            return Err(format!("HashRequired: {}", self.relative(path)?));
        }
        if expected_text != current {
            return Err(format!("HashMismatch: {}", self.relative(path)?));
        }
        Ok(current)
    }

    fn entry(&self, path: &Path) -> Result<Value, String> {
        let metadata = fs::metadata(path).map_err(file_error)?;
        let modified = metadata
            .modified()
            .ok()
            .and_then(|value| value.duration_since(UNIX_EPOCH).ok())
            .map(|value| value.as_secs_f64())
            .unwrap_or(0.0);
        let name = path.file_name().map(|value| value.to_string_lossy().to_string()).unwrap_or_default();
        Ok(json!({
            "name": name,
            "path": self.relative(path)?,
            "kind": if metadata.is_dir() { "directory" } else { "file" },
            "size": metadata.len(),
            "modified": modified,
        }))
    }

    fn run(&self, action: &str, arguments: &Map<String, Value>) -> Result<Value, String> {
        let path = self.resolve(string_arg(arguments, "path"))?;
        match action {
            "copy" => self.copy(arguments),
            "move" => self.moved(arguments),
            "list" => self.list(&path),
            "stat" => self.stat(&path),
            "search" => self.search(&path, arguments),
            "write" => self.write(&path, arguments),
            "mkdir" => self.mkdir(&path, arguments),
            "patch" => self.patch(&path, arguments),
            "delete" => self.delete(&path, arguments),
            _ => self.read(&path, arguments),
        }
    }

    fn list(&self, path: &Path) -> Result<Value, String> {
        if !path.is_dir() {
            return Err(format!("InvalidArguments: not a directory {}", path.display()));
        }
        let mut children: Vec<PathBuf> = fs::read_dir(path)
            .map_err(file_error)?
            .filter_map(|entry| entry.ok().map(|item| item.path()))
            .collect();
        children.sort_by(|left, right| left.file_name().cmp(&right.file_name()));
        let mut entries = Vec::new();
        for child in children {
            entries.push(self.entry(&child)?);
        }
        Ok(json!({"action": "list", "entries": entries}))
    }

    fn stat(&self, path: &Path) -> Result<Value, String> {
        let mut data = self.entry(path)?;
        if let Some(object) = data.as_object_mut() {
            object.insert("absolute_path".to_string(), Value::String(path.to_string_lossy().to_string()));
        }
        if path.is_file() {
            if let Some(object) = data.as_object_mut() {
                object.insert("sha256".to_string(), Value::String(sha256_file(path)?));
            }
        }
        Ok(data)
    }

    fn read(&self, path: &Path, arguments: &Map<String, Value>) -> Result<Value, String> {
        if !path.is_file() {
            return Err(format!("InvalidArguments: not a file {}", path.display()));
        }
        self.ensure_not_sensitive(path)?;
        let is_docx = path
            .extension()
            .map(|extension| extension.to_string_lossy().eq_ignore_ascii_case("docx"))
            .unwrap_or(false);
        if is_docx {
            let content = self.extract_docx_text(path)?;
            let raw_limit = int_arg(arguments, "limit").unwrap_or(MAX_READ_BYTES);
            let total_chars = content.chars().count();
            let truncated = total_chars as i64 > raw_limit;
            let content: String = if raw_limit >= 0 { content.chars().take(raw_limit as usize).collect() } else { content };
            return Ok(json!({
                "action": "read",
                "content": content,
                "sha256": sha256_file(path)?,
                "truncated": truncated,
            }));
        }
        if is_binary(path)? {
            return Err(format!("BinaryFile: {}", self.relative(path)?));
        }
        let offset = int_arg(arguments, "offset").unwrap_or(0);
        let limit = int_arg(arguments, "limit").unwrap_or(MAX_READ_BYTES).min(MAX_READ_BYTES);
        if offset < 0 || limit < 0 {
            return Err("InvalidArguments: offset and limit must be non-negative".to_string());
        }
        let file_size = fs::metadata(path).map_err(file_error)?.len();
        let mut file = fs::File::open(path).map_err(file_error)?;
        file.seek(SeekFrom::Start(offset as u64)).map_err(file_error)?;
        let mut buffer = vec![0u8; limit as usize];
        let mut total = 0usize;
        while total < buffer.len() {
            let read = file.read(&mut buffer[total..]).map_err(file_error)?;
            if read == 0 {
                break;
            }
            total += read;
        }
        buffer.truncate(total);
        let content = String::from_utf8(buffer).map_err(|error| format!("UnicodeDecodeError: {error}"))?;
        let truncated = (offset as u64 + total as u64) < file_size;
        Ok(json!({
            "action": "read",
            "content": content,
            "sha256": sha256_file(path)?,
            "truncated": truncated,
        }))
    }

    fn extract_docx_text(&self, path: &Path) -> Result<String, String> {
        let relative = self.relative(path).unwrap_or_default();
        let invalid = || format!("InvalidDocx: {relative}");
        let file = fs::File::open(path).map_err(|_| invalid())?;
        let mut archive = zip::ZipArchive::new(file).map_err(|_| invalid())?;
        let mut xml = String::new();
        {
            let mut document = archive.by_name("word/document.xml").map_err(|_| invalid())?;
            document.read_to_string(&mut xml).map_err(|_| invalid())?;
        }
        Ok(extract_word_text(&xml))
    }

    fn walk_files(root: &Path) -> Vec<PathBuf> {
        fn visit(directory: &Path, files: &mut Vec<PathBuf>) {
            let entries = match fs::read_dir(directory) {
                Ok(entries) => entries,
                Err(_) => return,
            };
            let mut items: Vec<PathBuf> = entries.filter_map(|entry| entry.ok().map(|item| item.path())).collect();
            items.sort();
            for item in items {
                if item.is_dir() {
                    if let Some(name) = item.file_name().and_then(|value| value.to_str()) {
                        if SKIP_DIRS.contains(&name) {
                            continue;
                        }
                    }
                    visit(&item, files);
                } else {
                    files.push(item);
                }
            }
        }
        let mut files = Vec::new();
        visit(root, &mut files);
        files
    }

    fn search(&self, root: &Path, arguments: &Map<String, Value>) -> Result<Value, String> {
        let query = string_arg(arguments, "query").unwrap_or_default();
        if query.is_empty() {
            return Err("InvalidArguments: query is required".to_string());
        }
        let mode = string_arg(arguments, "mode").unwrap_or_else(|| "content".to_string());
        if mode != "name" && mode != "content" {
            return Err(format!("InvalidArguments: unsupported search mode '{mode}'"));
        }
        let limit = int_arg(arguments, "limit").unwrap_or(50);
        let files = if root.is_file() { vec![root.to_path_buf()] } else { Self::walk_files(root) };
        let lowered_query = query.to_lowercase();
        let mut matches: Vec<Value> = Vec::new();
        let mut matched_count: i64 = 0;
        for path in files {
            if matched_count >= limit {
                break;
            }
            if self.is_sensitive(&path) {
                continue;
            }
            if mode == "name" {
                let name = path
                    .file_name()
                    .map(|value| value.to_string_lossy().to_lowercase())
                    .unwrap_or_default();
                if name.contains(&lowered_query) {
                    matches.push(json!({"path": self.relative(&path)?, "kind": "file"}));
                    matched_count += 1;
                }
                continue;
            }
            if is_binary(&path).unwrap_or(false) {
                continue;
            }
            match fs::read_to_string(&path) {
                Ok(content) => {
                    if content.contains(&query) {
                        matches.push(json!({"path": self.relative(&path)?, "kind": "file"}));
                        matched_count += 1;
                    }
                }
                Err(_) => continue,
            }
        }
        Ok(json!({"action": "search", "query": query, "mode": mode, "matches": matches}))
    }

    fn mkdir(&self, path: &Path, arguments: &Map<String, Value>) -> Result<Value, String> {
        self.ensure_not_sensitive(path)?;
        let parents = bool_arg(arguments, "parents", false);
        let exist_ok = bool_arg(arguments, "exist_ok", false);
        if path.exists() {
            if !exist_ok {
                return Err(format!("FileSystemError: path already exists: {}", path.display()));
            }
            if !path.is_dir() {
                return Err(format!("FileSystemError: path exists and is not a directory: {}", path.display()));
            }
        } else if parents {
            fs::create_dir_all(path).map_err(file_error)?;
        } else {
            fs::create_dir(path).map_err(file_error)?;
        }
        Ok(json!({"action": "mkdir", "path": self.relative(path)?}))
    }

    fn write(&self, path: &Path, arguments: &Map<String, Value>) -> Result<Value, String> {
        self.ensure_not_sensitive(path)?;
        let content = string_arg(arguments, "content").unwrap_or_default();
        let parent = path.parent().ok_or_else(|| format!("InvalidArguments: invalid path {}", path.display()))?;
        if !parent.exists() {
            if !bool_arg(arguments, "create_parents", false) {
                return Err(format!("InvalidArguments: parent does not exist {}", self.relative(parent)?));
            }
            fs::create_dir_all(parent).map_err(file_error)?;
        }
        let mut before_hash = Value::Null;
        if path.exists() {
            if !path.is_file() {
                return Err(format!("InvalidArguments: not a file {}", self.relative(path)?));
            }
            before_hash = Value::String(self.check_expected_hash(path, arguments.get("expected_hash"))?);
        }
        fs::write(path, content.as_bytes()).map_err(file_error)?;
        let relative = self.relative(path)?;
        Ok(json!({
            "action": "write",
            "path": relative,
            "before_sha256": before_hash,
            "after_sha256": sha256_file(path)?,
            "changed": [relative],
        }))
    }

    fn patch(&self, path: &Path, arguments: &Map<String, Value>) -> Result<Value, String> {
        self.ensure_not_sensitive(path)?;
        if !path.is_file() {
            return Err(format!("InvalidArguments: not a file {}", self.relative(path)?));
        }
        if is_binary(path)? {
            return Err(format!("BinaryFile: {}", self.relative(path)?));
        }
        let before_hash = self.check_expected_hash(path, arguments.get("expected_hash"))?;
        let original_text = fs::read_to_string(path).map_err(file_error)?;
        let original = split_lines_keepends(&original_text);
        let patch_text = string_arg(arguments, "patch").unwrap_or_default();
        let updated = apply_patch(original, &patch_text)?;
        fs::write(path, updated.concat().as_bytes()).map_err(file_error)?;
        let relative = self.relative(path)?;
        Ok(json!({
            "action": "patch",
            "path": relative,
            "before_sha256": before_hash,
            "after_sha256": sha256_file(path)?,
            "changed": [relative],
        }))
    }

    fn resolve_destination(&self, raw: Option<String>) -> Result<PathBuf, String> {
        let path = self.resolve(raw)?;
        self.ensure_not_sensitive(&path)?;
        Ok(path)
    }

    fn copy(&self, arguments: &Map<String, Value>) -> Result<Value, String> {
        let source = self.resolve(string_arg(arguments, "source"))?;
        let destination = self.resolve_destination(string_arg(arguments, "destination"))?;
        self.ensure_not_sensitive(&source)?;
        let overwrite = bool_arg(arguments, "overwrite", false);
        if destination.exists() && !overwrite {
            return Err(format!("AlreadyExists: {}", self.relative(&destination)?));
        }
        if source.is_dir() {
            copy_directory(&source, &destination)?;
        } else {
            if let Some(parent) = destination.parent() {
                fs::create_dir_all(parent).map_err(file_error)?;
            }
            fs::copy(&source, &destination).map_err(file_error)?;
        }
        Ok(json!({
            "action": "copy",
            "source": self.relative(&source)?,
            "destination": self.relative(&destination)?,
        }))
    }

    fn moved(&self, arguments: &Map<String, Value>) -> Result<Value, String> {
        let source = self.resolve(string_arg(arguments, "source"))?;
        let destination = self.resolve_destination(string_arg(arguments, "destination"))?;
        self.ensure_not_sensitive(&source)?;
        let overwrite = bool_arg(arguments, "overwrite", false);
        if destination.exists() && !overwrite {
            return Err(format!("AlreadyExists: {}", self.relative(&destination)?));
        }
        if let Some(parent) = destination.parent() {
            fs::create_dir_all(parent).map_err(file_error)?;
        }
        fs::rename(&source, &destination).map_err(file_error)?;
        Ok(json!({
            "action": "move",
            "source": self.relative(&source)?,
            "destination": self.relative(&destination)?,
        }))
    }

    fn delete(&self, path: &Path, arguments: &Map<String, Value>) -> Result<Value, String> {
        self.ensure_not_sensitive(path)?;
        let recursive = bool_arg(arguments, "recursive", false);
        if path.is_dir() && !recursive {
            return Err(format!("RecursiveRequired: {}", self.relative(path)?));
        }
        let dry_run = bool_arg(arguments, "dry_run", true);
        if dry_run {
            return Ok(json!({"action": "delete", "path": self.relative(path)?, "dry_run": true}));
        }
        if !bool_arg(arguments, "confirm", false) {
            return Err(format!("ConfirmationRequired: {}", self.relative(path)?));
        }
        let trash_root = self.roots[0].join(".trash").join("filesystem-tool");
        fs::create_dir_all(&trash_root).map_err(file_error)?;
        let name = path.file_name().map(|value| value.to_os_string()).unwrap_or_else(|| OsString::from("item"));
        let mut trash_path = trash_root.join(&name);
        let stem = path
            .file_stem()
            .map(|value| value.to_string_lossy().to_string())
            .unwrap_or_else(|| "item".to_string());
        let extension = path.extension().map(|value| value.to_string_lossy().to_string());
        let mut counter = 1;
        while trash_path.exists() {
            let candidate = match &extension {
                Some(ext) if !ext.is_empty() => format!("{stem}-{counter}.{ext}"),
                _ => format!("{stem}-{counter}"),
            };
            trash_path = trash_root.join(candidate);
            counter += 1;
        }
        fs::rename(path, &trash_path).map_err(file_error)?;
        Ok(json!({
            "action": "delete",
            "path": self.relative(path)?,
            "dry_run": false,
            "trash_path": self.relative(&trash_path)?,
        }))
    }
}

fn copy_directory(source: &Path, destination: &Path) -> Result<(), String> {
    fs::create_dir_all(destination).map_err(file_error)?;
    for entry in fs::read_dir(source).map_err(file_error)? {
        let entry = entry.map_err(file_error)?;
        let from = entry.path();
        let to = destination.join(entry.file_name());
        if from.is_dir() {
            copy_directory(&from, &to)?;
        } else {
            fs::copy(&from, &to).map_err(file_error)?;
        }
    }
    Ok(())
}

fn split_lines_keepends(text: &str) -> Vec<String> {
    let mut lines = Vec::new();
    let mut current = String::new();
    let mut chars = text.chars().peekable();
    while let Some(character) = chars.next() {
        current.push(character);
        if character == '\n' {
            lines.push(std::mem::take(&mut current));
        } else if character == '\r' {
            if chars.peek() == Some(&'\n') {
                if let Some(next) = chars.next() {
                    current.push(next);
                }
            }
            lines.push(std::mem::take(&mut current));
        }
    }
    if !current.is_empty() {
        lines.push(current);
    }
    lines
}

fn apply_patch(original: Vec<String>, patch_text: &str) -> Result<Vec<String>, String> {
    let hunk_lines: Vec<String> = split_lines_keepends(patch_text)
        .into_iter()
        .filter(|line| !line.starts_with("---") && !line.starts_with("+++") && !line.starts_with("@@"))
        .collect();
    let mut result: Vec<String> = Vec::new();
    let mut index = 0usize;
    for line in hunk_lines {
        if let Some(expected) = line.strip_prefix(' ') {
            if index >= original.len() || original[index] != expected {
                return Err("PatchMismatch: context does not match target file".to_string());
            }
            result.push(original[index].clone());
            index += 1;
        } else if let Some(expected) = line.strip_prefix('-') {
            if index >= original.len() || original[index] != expected {
                return Err("PatchMismatch: removed line does not match target file".to_string());
            }
            index += 1;
        } else if let Some(added) = line.strip_prefix('+') {
            result.push(added.to_string());
        }
    }
    if index < original.len() {
        result.extend(original[index..].iter().cloned());
    }
    Ok(result)
}

fn extract_word_text(xml: &str) -> String {
    let mut paragraphs = Vec::new();
    let mut rest = xml;
    while let Some(start) = rest.find("<w:p") {
        let after = &rest[start..];
        let boundary = after[4..].chars().next();
        if !matches!(boundary, Some(' ') | Some('>') | Some('/')) {
            rest = &after[4..];
            continue;
        }
        let tag_end = match after.find('>') {
            Some(index) => index,
            None => break,
        };
        if after[..tag_end].ends_with('/') {
            rest = &after[tag_end + 1..];
            continue;
        }
        let body = &after[tag_end + 1..];
        let (inner, remainder) = match body.find("</w:p>") {
            Some(close) => (&body[..close], &body[close + 6..]),
            None => (body, ""),
        };
        let text = collect_wt_text(inner);
        if !text.trim().is_empty() {
            paragraphs.push(text);
        }
        rest = remainder;
    }
    paragraphs.join("\n")
}

fn collect_wt_text(inner: &str) -> String {
    let mut output = String::new();
    let mut rest = inner;
    while let Some(start) = rest.find("<w:t") {
        let after = &rest[start..];
        let boundary = after[4..].chars().next();
        if !matches!(boundary, Some(' ') | Some('>') | Some('/')) {
            rest = &after[4..];
            continue;
        }
        let tag_end = match after.find('>') {
            Some(index) => index,
            None => break,
        };
        if after[..tag_end].ends_with('/') {
            rest = &after[tag_end + 1..];
            continue;
        }
        let body = &after[tag_end + 1..];
        let close = match body.find("</w:t>") {
            Some(index) => index,
            None => break,
        };
        output.push_str(&unescape_xml(&body[..close]));
        rest = &body[close + 6..];
    }
    output
}

fn unescape_xml(text: &str) -> String {
    let mut output = String::with_capacity(text.len());
    let mut index = 0usize;
    while let Some(relative) = text[index..].find('&') {
        let position = index + relative;
        output.push_str(&text[index..position]);
        let rest = &text[position + 1..];
        match rest.find(';') {
            Some(end) if end <= 10 => {
                let entity = &rest[..end];
                let replacement = match entity {
                    "amp" => Some('&'),
                    "lt" => Some('<'),
                    "gt" => Some('>'),
                    "quot" => Some('"'),
                    "apos" => Some('\''),
                    _ if entity.starts_with("#x") || entity.starts_with("#X") => {
                        u32::from_str_radix(&entity[2..], 16).ok().and_then(char::from_u32)
                    }
                    _ if entity.starts_with('#') => entity[1..].parse::<u32>().ok().and_then(char::from_u32),
                    _ => None,
                };
                if let Some(character) = replacement {
                    output.push(character);
                    index = position + 1 + end + 1;
                    continue;
                }
            }
            _ => {}
        }
        output.push('&');
        index = position + 1;
    }
    output.push_str(&text[index..]);
    output
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::sync::atomic::{AtomicU64, Ordering};

    static COUNTER: AtomicU64 = AtomicU64::new(0);

    fn temp_root() -> PathBuf {
        let unique = format!(
            "copy-myself-fs-test-{}-{}",
            std::process::id(),
            COUNTER.fetch_add(1, Ordering::SeqCst)
        );
        let root = std::env::temp_dir().join(unique);
        fs::create_dir_all(&root).unwrap();
        root
    }

    fn run(root: &Path, arguments: Value) -> Result<Value, String> {
        FileSystemTool::new(vec![root.to_path_buf()]).run(
            arguments["action"].as_str().unwrap(),
            arguments.as_object().unwrap(),
        )
    }

    #[test]
    fn enforces_root_and_sensitive_paths() {
        let base = temp_root();
        let root = base.join("root");
        fs::create_dir_all(&root).unwrap();
        let outside = base.join("outside.txt");
        fs::write(&outside, "outside").unwrap();
        fs::write(root.join(".env"), "SECRET=1").unwrap();

        assert!(run(&root, json!({"action": "read", "path": outside})).is_err());
        assert!(run(&root, json!({"action": "read", "path": ".env"})).is_err());
        assert!(run(&root, json!({"action": "write", "path": "note.txt", "content": "hello"})).is_ok());
        let read = run(&root, json!({"action": "read", "path": "note.txt"})).unwrap();
        assert_eq!(read["content"], "hello");
        let search = run(&root, json!({"action": "search", "path": ".", "query": "SECRET", "mode": "content"})).unwrap();
        assert_eq!(search["matches"], json!([]));
        fs::remove_dir_all(&base).unwrap();
    }

    #[test]
    fn write_requires_matching_hash_when_overwriting() {
        let root = temp_root();
        let created = run(&root, json!({"action": "write", "path": "a.txt", "content": "one\n"})).unwrap();
        let hash = created["after_sha256"].as_str().unwrap().to_string();

        assert_eq!(
            run(&root, json!({"action": "write", "path": "a.txt", "content": "two\n"})).unwrap_err(),
            "HashRequired: a.txt"
        );
        assert_eq!(
            run(&root, json!({"action": "write", "path": "a.txt", "content": "two\n", "expected_hash": "bad"})).unwrap_err(),
            "HashMismatch: a.txt"
        );
        let patched = run(
            &root,
            json!({"action": "patch", "path": "a.txt", "expected_hash": hash, "patch": "@@\n-one\n+two\n"}),
        )
        .unwrap();
        assert_eq!(fs::read_to_string(root.join("a.txt")).unwrap(), "two\n");
        assert_eq!(patched["action"], "patch");
        fs::remove_dir_all(&root).unwrap();
    }

    #[test]
    fn delete_moves_to_trash_after_confirmation() {
        let root = temp_root();
        run(&root, json!({"action": "write", "path": "a.txt", "content": "x"})).unwrap();
        let dry = run(&root, json!({"action": "delete", "path": "a.txt"})).unwrap();
        assert_eq!(dry["dry_run"], true);
        assert_eq!(
            run(&root, json!({"action": "delete", "path": "a.txt", "dry_run": false})).unwrap_err(),
            "ConfirmationRequired: a.txt"
        );
        let deleted = run(&root, json!({"action": "delete", "path": "a.txt", "dry_run": false, "confirm": true})).unwrap();
        assert_eq!(deleted["trash_path"], ".trash/filesystem-tool/a.txt");
        assert!(root.join(".trash/filesystem-tool/a.txt").is_file());
        fs::remove_dir_all(&root).unwrap();
    }

    #[test]
    fn extracts_docx_paragraph_text() {
        let xml = r#"<w:document><w:body><w:p><w:r><w:t>Hello</w:t></w:r><w:r><w:t xml:space="preserve"> world &amp; more</w:t></w:r></w:p><w:p/><w:p><w:r><w:t>Second</w:t></w:r></w:p></w:body></w:document>"#;
        assert_eq!(extract_word_text(xml), "Hello world & more\nSecond");
    }
}
