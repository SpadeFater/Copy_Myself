mod args;
mod filesystem;
mod generated;
mod office;
mod time_tool;

use serde_json::{json, Map, Value};
use std::io::{self, BufRead, Write};

const SERVER_NAME: &str = "CopyMyself Builtin MCP";
const SERVER_VERSION: &str = "0.1.0";
const DEFAULT_PROTOCOL_VERSION: &str = "2025-06-18";

struct RpcError {
    code: i64,
    message: String,
}

impl RpcError {
    fn new(code: i64, message: impl Into<String>) -> Self {
        RpcError { code, message: message.into() }
    }
}

fn main() {
    let stdin = io::stdin();
    let stdout = io::stdout();
    let mut output = stdout.lock();
    for line in stdin.lock().lines() {
        let line = match line {
            Ok(line) => line,
            Err(_) => break,
        };
        if line.trim().is_empty() {
            continue;
        }
        if let Some(response) = handle_message(&line) {
            if serde_json::to_writer(&mut output, &response).is_err() {
                break;
            }
            if output.write_all(b"\n").is_err() {
                break;
            }
            if output.flush().is_err() {
                break;
            }
        }
    }
}

fn handle_message(line: &str) -> Option<Value> {
    let message: Value = match serde_json::from_str(line) {
        Ok(value) => value,
        Err(_) => return Some(json!({"jsonrpc": "2.0", "id": null, "error": {"code": -32700, "message": "Parse error"}})),
    };
    let object = match message.as_object() {
        Some(object) => object,
        None => return Some(json!({"jsonrpc": "2.0", "id": null, "error": {"code": -32600, "message": "Invalid Request"}})),
    };
    let id = match object.get("id") {
        Some(id) => id.clone(),
        None => return None,
    };
    let method = object.get("method").and_then(Value::as_str).unwrap_or("");
    let params = object.get("params").cloned().unwrap_or(Value::Null);
    match dispatch(method, &params) {
        Ok(result) => Some(json!({"jsonrpc": "2.0", "id": id, "result": result})),
        Err(error) => Some(json!({"jsonrpc": "2.0", "id": id, "error": {"code": error.code, "message": error.message}})),
    }
}

fn dispatch(method: &str, params: &Value) -> Result<Value, RpcError> {
    match method {
        "initialize" => {
            let protocol_version = params
                .get("protocolVersion")
                .and_then(Value::as_str)
                .unwrap_or(DEFAULT_PROTOCOL_VERSION);
            Ok(json!({
                "protocolVersion": protocol_version,
                "capabilities": {"tools": {}},
                "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
            }))
        }
        "ping" => Ok(json!({})),
        "tools/list" => Ok(json!({"tools": tool_definitions()})),
        "tools/call" => {
            let name = params.get("name").and_then(Value::as_str).unwrap_or("");
            let arguments = match params.get("arguments") {
                Some(Value::Object(map)) => map.clone(),
                Some(Value::Null) | None => Map::new(),
                _ => return Err(RpcError::new(-32602, "Invalid arguments")),
            };
            match call_tool(name, &arguments) {
                Ok(value) => {
                    let text = serde_json::to_string(&value).unwrap_or_else(|_| "{}".to_string());
                    Ok(json!({
                        "content": [{"type": "text", "text": text}],
                        "structuredContent": value,
                        "isError": false,
                    }))
                }
                Err(message) => Ok(json!({
                    "content": [{"type": "text", "text": message}],
                    "isError": true,
                })),
            }
        }
        other => Err(RpcError::new(-32601, format!("Method not found: {other}"))),
    }
}

fn call_tool(name: &str, arguments: &Map<String, Value>) -> Result<Value, String> {
    match name {
        "getTime" => {
            let mut supplied = arguments.clone();
            supplied.insert("source".to_string(), Value::String("mcp".to_string()));
            time_tool::call(&supplied)
        }
        "filesystem" => filesystem::call(arguments),
        "office" => office::call(arguments),
        "create_tool" => generated::create_tool(arguments),
        other => Err(format!("Unknown tool: {other}")),
    }
}

fn nullable_string(description: Option<&str>) -> Value {
    let mut schema = json!({"anyOf": [{"type": "string"}, {"type": "null"}], "default": null});
    if let Some(description) = description {
        schema["description"] = json!(description);
    }
    schema
}

fn tool_definitions() -> Vec<Value> {
    let filesystem_tool = json!({
        "name": "filesystem",
        "description": "Safely read or mutate files inside configured roots.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["list", "stat", "read", "search", "write", "mkdir", "patch", "copy", "move", "delete"]},
                "path": {"type": "string", "default": "."},
                "source": nullable_string(None),
                "destination": nullable_string(None),
                "content": nullable_string(None),
                "query": nullable_string(None),
                "mode": {"anyOf": [{"type": "string", "enum": ["name", "content"]}, {"type": "null"}], "default": null},
                "patch": nullable_string(None),
                "expected_hash": nullable_string(None),
                "create_parents": {"type": "boolean", "default": false},
                "parents": {"type": "boolean", "default": false},
                "exist_ok": {"type": "boolean", "default": false},
                "overwrite": {"type": "boolean", "default": false},
                "recursive": {"type": "boolean", "default": false},
                "dry_run": {"type": "boolean", "default": true},
                "confirm": {"type": "boolean", "default": false},
                "offset": {"type": "integer", "minimum": 0, "default": 0},
                "limit": {"anyOf": [{"type": "integer", "minimum": 0}, {"type": "null"}], "default": null}
            },
            "required": ["action"],
            "additionalProperties": false
        },
        "_meta": {
            "copy_myself": {
                "risk_by_argument": {
                    "action": {"list": "read_only", "stat": "read_only", "read": "read_only", "search": "read_only"}
                },
                "default_risk": "side_effect"
            }
        }
    });

    let office_tool = json!({
        "name": "office",
        "description": "Safely controls Office or WPS documents inside allowed roots.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": [
                        "create_excel", "create_powerpoint", "create_word", "excel_list_sheets",
                        "excel_read_range", "excel_write_range", "export_pdf", "list_apps", "open",
                        "powerpoint_list_slides", "powerpoint_read_text", "save_as", "word_read_text", "word_replace_text"
                    ]
                },
                "app": {"anyOf": [{"type": "string", "enum": ["excel", "powerpoint", "wps_excel", "wps_powerpoint", "wps_word", "word"]}, {"type": "null"}], "default": null},
                "path": nullable_string(None),
                "destination": nullable_string(None),
                "sheet": nullable_string(None),
                "range": nullable_string(None),
                "values": {"anyOf": [{"type": "array", "items": {"type": "array", "items": {}}}, {"type": "null"}], "default": null},
                "text": nullable_string(None),
                "replacement": nullable_string(None),
                "expected_hash": nullable_string(None),
                "visible": {"type": "boolean", "default": false},
                "overwrite": {"type": "boolean", "default": false}
            },
            "required": ["action"],
            "additionalProperties": false
        },
        "_meta": {
            "copy_myself": {
                "risk_by_argument": {
                    "action": {
                        "list_apps": "read_only", "word_read_text": "read_only", "excel_list_sheets": "read_only",
                        "excel_read_range": "read_only", "powerpoint_list_slides": "read_only", "powerpoint_read_text": "read_only"
                    }
                },
                "default_risk": "side_effect"
            }
        }
    });

    let create_tool = json!({
        "name": "create_tool",
        "description": "Create, validate, install, and persist one generated Rust MCP tool. The source must be a complete single-file std-only Rust stdio MCP server using newline-delimited JSON-RPC; dependencies must be empty and external crates are unavailable.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "tool_id": {"type": "string"},
                "name": {"type": "string"},
                "description": {"type": "string"},
                "source": {"type": "string"},
                "runtime": {"type": "string", "enum": ["rust"], "default": "rust"},
                "version": {"type": "string", "default": "1.0.0"},
                "entrypoint": {"type": "string", "default": "main.rs"},
                "dependencies": {"type": "array", "items": {"type": "string"}, "default": []},
                "capabilities": {
                    "type": "array",
                    "items": {"type": "string", "enum": ["network", "filesystem_read", "filesystem_write", "process", "secrets"]},
                    "default": []
                },
                "secrets": {"type": "array", "items": {"type": "string"}, "default": []},
                "filesystem_roots": {"type": "array", "items": {"type": "string"}, "default": []},
                "next_call": {"anyOf": [{"type": "object"}, {"type": "null"}], "default": null},
                "timeout_seconds": {"type": "number", "default": 30.0}
            },
            "required": ["tool_id", "name", "description", "source"],
            "additionalProperties": false
        },
        "_meta": {"copy_myself": {"risk": "side_effect"}}
    });

    let get_time = json!({
        "name": "getTime",
        "description": "Return current time for an IANA timezone or supported location.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "timezone": {"anyOf": [{"type": "string"}, {"type": "null"}], "default": null, "description": "IANA timezone such as Asia/Shanghai or UTC."},
                "location": {"anyOf": [{"type": "string"}, {"type": "null"}], "default": null, "description": "Supported city or location name."}
            },
            "additionalProperties": false
        },
        "annotations": {"readOnlyHint": true},
        "_meta": {"copy_myself": {"risk": "read_only"}}
    });

    vec![get_time, filesystem_tool, office_tool, create_tool]
}

#[cfg(test)]
mod tests {
    use super::*;

    fn request(line: Value) -> Option<Value> {
        handle_message(&line.to_string())
    }

    #[test]
    fn completes_initialize_and_lists_tools() {
        let init = request(json!({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}})).unwrap();
        assert_eq!(init["result"]["protocolVersion"], "2025-06-18");
        assert_eq!(init["result"]["serverInfo"]["name"], SERVER_NAME);

        let initialized = request(json!({"jsonrpc": "2.0", "method": "notifications/initialized"}));
        assert!(initialized.is_none());

        let listed = request(json!({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})).unwrap();
        let names: Vec<&str> = listed["result"]["tools"]
            .as_array()
            .unwrap()
            .iter()
            .map(|tool| tool["name"].as_str().unwrap())
            .collect();
        assert_eq!(names, vec!["getTime", "filesystem", "office", "create_tool"]);
    }

    #[test]
    fn calls_get_time_with_structured_content() {
        let response = request(json!({
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {"name": "getTime", "arguments": {"timezone": "UTC"}}
        }))
        .unwrap();
        assert_eq!(response["result"]["isError"], false);
        assert_eq!(response["result"]["structuredContent"]["timezone"], "UTC");
        assert_eq!(response["result"]["structuredContent"]["source"], "mcp");
        assert!(response["result"]["structuredContent"]["time"].as_str().unwrap().ends_with("+00:00"));
    }

    #[test]
    fn reports_tool_errors_as_tool_results() {
        let response = request(json!({
            "jsonrpc": "2.0",
            "id": 4,
            "method": "tools/call",
            "params": {"name": "getTime", "arguments": {"timezone": "Nowhere/City"}}
        }))
        .unwrap();
        assert_eq!(response["result"]["isError"], true);
        assert_eq!(response["result"]["content"][0]["text"], "Unknown timezone or location: Nowhere/City");
    }
}
