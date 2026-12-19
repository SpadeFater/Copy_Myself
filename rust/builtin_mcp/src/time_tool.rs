use chrono::{Local, Utc};
use chrono_tz::Tz;
use serde_json::{json, Map, Value};
use std::str::FromStr;

use crate::args::string_arg;

pub fn location_timezone(key: &str) -> Option<&'static str> {
    match key {
        "beijing" | "中国" | "上海" => Some("Asia/Shanghai"),
        "new york" | "纽约" => Some("America/New_York"),
        "los angeles" | "洛杉矶" => Some("America/Los_Angeles"),
        "london" | "伦敦" => Some("Europe/London"),
        "tokyo" | "东京" => Some("Asia/Tokyo"),
        _ => None,
    }
}

pub fn call(arguments: &Map<String, Value>) -> Result<Value, String> {
    let requested = string_arg(arguments, "timezone")
        .filter(|value| !value.trim().is_empty())
        .or_else(|| string_arg(arguments, "location").filter(|value| !value.trim().is_empty()));
    let source = string_arg(arguments, "source").unwrap_or_else(|| "agent".to_string());
    let (timezone_name, current_time) = match requested {
        None => {
            let now = Local::now();
            let name = local_timezone_name().unwrap_or_else(|| "local".to_string());
            (name, now.format("%Y-%m-%dT%H:%M:%S%:z").to_string())
        }
        Some(value) => {
            let trimmed = value.trim();
            let timezone_name = location_timezone(&trimmed.to_lowercase()).unwrap_or(trimmed);
            let timezone = Tz::from_str(timezone_name).map_err(|_| format!("Unknown timezone or location: {value}"))?;
            let now = Utc::now().with_timezone(&timezone);
            (timezone_name.to_string(), now.format("%Y-%m-%dT%H:%M:%S%:z").to_string())
        }
    };
    Ok(json!({
        "status": "ok",
        "source": source,
        "time": current_time,
        "timezone": timezone_name,
    }))
}

#[cfg(windows)]
fn local_timezone_name() -> Option<String> {
    #[repr(C)]
    struct SystemTime {
        year: u16,
        month: u16,
        day_of_week: u16,
        day: u16,
        hour: u16,
        minute: u16,
        second: u16,
        milliseconds: u16,
    }

    #[repr(C)]
    struct TimeZoneInformation {
        bias: i32,
        standard_name: [u16; 32],
        standard_date: SystemTime,
        standard_bias: i32,
        daylight_name: [u16; 32],
        daylight_date: SystemTime,
        daylight_bias: i32,
    }

    extern "system" {
        fn GetTimeZoneInformation(time_zone_information: *mut TimeZoneInformation) -> u32;
    }

    let mut info: TimeZoneInformation = unsafe { std::mem::zeroed() };
    let zone_id = unsafe { GetTimeZoneInformation(&mut info) };
    let raw = if zone_id == 2 { &info.daylight_name } else { &info.standard_name };
    let end = raw.iter().position(|unit| *unit == 0).unwrap_or(raw.len());
    if end == 0 {
        return None;
    }
    Some(String::from_utf16_lossy(&raw[..end]))
}

#[cfg(not(windows))]
fn local_timezone_name() -> Option<String> {
    std::env::var("TZ").ok().filter(|value| !value.is_empty())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn resolves_known_timezone_and_location() {
        let result = call(&json!({"timezone": "Asia/Shanghai"}).as_object().unwrap().clone()).unwrap();
        assert_eq!(result["status"], "ok");
        assert_eq!(result["timezone"], "Asia/Shanghai");
        assert!(result["time"].as_str().unwrap().ends_with("+08:00"));

        let location = call(&json!({"location": "上海"}).as_object().unwrap().clone()).unwrap();
        assert_eq!(location["timezone"], "Asia/Shanghai");
        assert_eq!(location["source"], "agent");
    }

    #[test]
    fn rejects_unknown_timezone() {
        let error = call(&json!({"timezone": "Mars/Olympus"}).as_object().unwrap().clone()).unwrap_err();
        assert_eq!(error, "Unknown timezone or location: Mars/Olympus");
    }
}
