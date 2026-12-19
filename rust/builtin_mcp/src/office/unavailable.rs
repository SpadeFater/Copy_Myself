use serde_json::Value;
use std::path::Path;

use super::OfficeAdapter;

pub struct ComOfficeAdapter;

impl ComOfficeAdapter {
    pub fn new() -> Self {
        ComOfficeAdapter
    }
}

fn unavailable() -> Result<Value, String> {
    Err("OfficeUnavailable: Office automation requires Windows".to_string())
}

impl OfficeAdapter for ComOfficeAdapter {
    fn available(&self) -> bool {
        false
    }
    fn list_apps(&self) -> Result<Vec<String>, String> {
        Err("OfficeUnavailable: Office automation requires Windows".to_string())
    }
    fn open(&self, _app: &str, _path: &Path, _visible: bool) -> Result<Value, String> {
        unavailable()
    }
    fn create_word(&self, _app: &str, _destination: &Path, _visible: bool) -> Result<Value, String> {
        unavailable()
    }
    fn create_excel(&self, _app: &str, _destination: &Path, _visible: bool) -> Result<Value, String> {
        unavailable()
    }
    fn create_powerpoint(&self, _app: &str, _destination: &Path, _visible: bool) -> Result<Value, String> {
        unavailable()
    }
    fn save_as(&self, _app: &str, _path: &Path, _destination: &Path, _visible: bool) -> Result<Value, String> {
        unavailable()
    }
    fn export_pdf(&self, _app: &str, _path: &Path, _destination: &Path, _visible: bool) -> Result<Value, String> {
        unavailable()
    }
    fn word_read_text(&self, _path: &Path, _visible: bool) -> Result<Value, String> {
        unavailable()
    }
    fn word_replace_text(&self, _path: &Path, _text: &str, _replacement: &str, _visible: bool) -> Result<Value, String> {
        unavailable()
    }
    fn excel_list_sheets(&self, _path: &Path, _visible: bool) -> Result<Value, String> {
        unavailable()
    }
    fn excel_read_range(&self, _path: &Path, _sheet: &str, _range_name: &str, _visible: bool) -> Result<Value, String> {
        unavailable()
    }
    fn excel_write_range(&self, _path: &Path, _sheet: &str, _range_name: &str, _values: Vec<Vec<Value>>, _visible: bool) -> Result<Value, String> {
        unavailable()
    }
    fn powerpoint_list_slides(&self, _path: &Path, _visible: bool) -> Result<Value, String> {
        unavailable()
    }
    fn powerpoint_read_text(&self, _path: &Path, _visible: bool) -> Result<Value, String> {
        unavailable()
    }
}
