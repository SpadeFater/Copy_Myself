use serde_json::{Map, Value};

pub fn string_arg(object: &Map<String, Value>, key: &str) -> Option<String> {
    match object.get(key) {
        Some(Value::String(value)) => Some(value.clone()),
        Some(Value::Number(value)) => Some(value.to_string()),
        Some(Value::Bool(value)) => Some(value.to_string()),
        _ => None,
    }
}

pub fn bool_arg(object: &Map<String, Value>, key: &str, default: bool) -> bool {
    match object.get(key) {
        Some(Value::Bool(value)) => *value,
        Some(Value::Number(value)) => value.as_f64().map(|number| number != 0.0).unwrap_or(default),
        Some(Value::String(value)) => value.eq_ignore_ascii_case("true"),
        _ => default,
    }
}

pub fn int_arg(object: &Map<String, Value>, key: &str) -> Option<i64> {
    match object.get(key) {
        Some(Value::Number(value)) => value.as_i64().or_else(|| value.as_f64().map(|number| number as i64)),
        Some(Value::String(value)) => value.trim().parse::<i64>().ok(),
        _ => None,
    }
}

pub fn float_arg(object: &Map<String, Value>, key: &str) -> Option<f64> {
    match object.get(key) {
        Some(Value::Number(value)) => value.as_f64(),
        Some(Value::String(value)) => value.trim().parse::<f64>().ok(),
        _ => None,
    }
}

pub fn string_list_arg(object: &Map<String, Value>, key: &str, error: &str) -> Result<Vec<String>, String> {
    match object.get(key) {
        None | Some(Value::Null) => Ok(Vec::new()),
        Some(Value::Array(items)) => {
            let mut result = Vec::new();
            for item in items {
                let text = match item {
                    Value::String(value) => value.trim().to_string(),
                    Value::Number(value) => value.to_string(),
                    Value::Bool(value) => value.to_string(),
                    _ => return Err(error.to_string()),
                };
                if text.is_empty() {
                    continue;
                }
                if text.contains('\n') || text.contains('\r') || text.contains(';') || text.contains('|') {
                    return Err(error.to_string());
                }
                result.push(text);
            }
            Ok(result)
        }
        _ => Err(error.to_string()),
    }
}
