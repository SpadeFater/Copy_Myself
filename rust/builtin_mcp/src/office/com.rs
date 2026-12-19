#![allow(non_snake_case)]

use super::OfficeAdapter;
use serde_json::{json, Number, Value};
use std::ffi::c_void;
use std::mem::{size_of, zeroed};
use std::path::Path;
use std::ptr::{null, null_mut};

type HRESULT = i32;
type BSTR = *mut u16;
type DISPID = i32;

const CLSCTX_LOCAL_SERVER: u32 = 0x4;
const COINIT_APARTMENTTHREADED: u32 = 0x2;
const DISPATCH_METHOD: u16 = 0x1;
const DISPATCH_PROPERTYGET: u16 = 0x2;
const DISPATCH_PROPERTYPUT: u16 = 0x4;
const DISPID_PROPERTYPUT: DISPID = -3;
const LOCALE_USER_DEFAULT: u32 = 0x0400;

const VT_EMPTY: u16 = 0;
const VT_NULL: u16 = 1;
const VT_I2: u16 = 2;
const VT_I4: u16 = 3;
const VT_R4: u16 = 4;
const VT_R8: u16 = 5;
const VT_CY: u16 = 6;
const VT_DATE: u16 = 7;
const VT_BSTR: u16 = 8;
const VT_DISPATCH: u16 = 9;
const VT_ERROR: u16 = 10;
const VT_BOOL: u16 = 11;
const VT_VARIANT: u16 = 12;
const VT_UNKNOWN: u16 = 13;
const VT_I1: u16 = 16;
const VT_UI1: u16 = 17;
const VT_UI2: u16 = 18;
const VT_UI4: u16 = 19;
const VT_I8: u16 = 20;
const VT_UI8: u16 = 21;
const VT_INT: u16 = 22;
const VT_UINT: u16 = 23;
const VT_ARRAY: u16 = 0x2000;
const VT_BYREF: u16 = 0x4000;

#[repr(C)]
#[derive(Clone, Copy)]
struct GUID {
    data1: u32,
    data2: u16,
    data3: u16,
    data4: [u8; 8],
}

const IID_IDISPATCH: GUID = GUID { data1: 0x00020400, data2: 0, data3: 0, data4: [0xC0, 0, 0, 0, 0, 0, 0, 0x46] };
const IID_NULL: GUID = GUID { data1: 0, data2: 0, data3: 0, data4: [0; 8] };

#[repr(C)]
struct IUnknownVtbl {
    query_interface: unsafe extern "system" fn(*mut IUnknown, *const GUID, *mut *mut c_void) -> HRESULT,
    add_ref: unsafe extern "system" fn(*mut IUnknown) -> u32,
    release: unsafe extern "system" fn(*mut IUnknown) -> u32,
}

#[repr(C)]
struct IUnknown {
    vtbl: *const IUnknownVtbl,
}

#[repr(C)]
struct IDispatchVtbl {
    query_interface: unsafe extern "system" fn(*mut IDispatch, *const GUID, *mut *mut c_void) -> HRESULT,
    add_ref: unsafe extern "system" fn(*mut IDispatch) -> u32,
    release: unsafe extern "system" fn(*mut IDispatch) -> u32,
    get_type_info_count: unsafe extern "system" fn(*mut IDispatch, *mut u32) -> HRESULT,
    get_type_info: unsafe extern "system" fn(*mut IDispatch, u32, u32, *mut *mut c_void) -> HRESULT,
    get_ids_of_names: unsafe extern "system" fn(*mut IDispatch, *const GUID, *const *const u16, u32, u32, *mut DISPID) -> HRESULT,
    invoke: unsafe extern "system" fn(
        *mut IDispatch,
        DISPID,
        *const GUID,
        u32,
        u16,
        *mut DISPPARAMS,
        *mut VARIANT,
        *mut EXCEPINFO,
        *mut u32,
    ) -> HRESULT,
}

#[repr(C)]
struct IDispatch {
    vtbl: *const IDispatchVtbl,
}

#[repr(C)]
struct DISPPARAMS {
    rgvarg: *mut VARIANT,
    rgdispidNamedArgs: *mut DISPID,
    cArgs: u32,
    cNamedArgs: u32,
}

#[repr(C)]
#[derive(Clone, Copy)]
struct SAFEARRAYBOUND {
    cElements: u32,
    lLbound: i32,
}

#[repr(C)]
struct SAFEARRAY {
    _private: [u8; 0],
}

#[repr(C)]
union VariantData {
    ll_val: i64,
    dbl_val: f64,
    r4_val: f32,
    bool_val: i16,
    bstr_val: BSTR,
    disp_val: *mut IDispatch,
    unk_val: *mut c_void,
    array_val: *mut SAFEARRAY,
    byref_val: *mut VARIANT,
    scode: i32,
    int_val: i32,
    uint_val: u32,
    i8_val: i8,
    ui1_val: u8,
    i16_val: i16,
    ui2_val: u16,
    ui8_val: u64,
    cy_val: i64,
    padding: [u8; 16],
}

#[repr(C)]
struct VARIANT {
    vt: u16,
    wReserved1: u16,
    wReserved2: u16,
    wReserved3: u16,
    data: VariantData,
}

const _: () = assert!(size_of::<VARIANT>() == 24, "the Office COM adapter requires a 64-bit target");

#[repr(C)]
struct EXCEPINFO {
    wCode: u16,
    wReserved: u16,
    bstrSource: BSTR,
    bstrDescription: BSTR,
    bstrHelpFile: BSTR,
    dwHelpContext: u32,
    pvReserved: *mut c_void,
    pfnDeferredFillIn: *mut c_void,
    scode: HRESULT,
}

#[link(name = "ole32")]
extern "system" {
    fn CoInitializeEx(pvReserved: *mut c_void, dwCoInit: u32) -> HRESULT;
    fn CoUninitialize();
    fn CoCreateInstance(rclsid: *const GUID, pUnkOuter: *mut c_void, dwClsContext: u32, riid: *const GUID, ppv: *mut *mut c_void) -> HRESULT;
    fn CLSIDFromProgID(lpszProgID: *const u16, lpclsid: *mut GUID) -> HRESULT;
}

#[link(name = "oleaut32")]
extern "system" {
    fn SysAllocStringLen(psz: *const u16, ui: u32) -> BSTR;
    fn SysFreeString(bstr: BSTR);
    fn SysStringLen(bstr: BSTR) -> u32;
    fn VariantInit(pvarg: *mut VARIANT);
    fn VariantClear(pvarg: *mut VARIANT) -> HRESULT;
    fn SafeArrayCreate(vt: u16, cDims: u32, rgsabound: *mut SAFEARRAYBOUND) -> *mut SAFEARRAY;
    fn SafeArrayDestroy(psa: *mut SAFEARRAY) -> HRESULT;
    fn SafeArrayGetDim(psa: *mut SAFEARRAY) -> u32;
    fn SafeArrayGetLBound(psa: *mut SAFEARRAY, nDim: u32, plLbound: *mut i32) -> HRESULT;
    fn SafeArrayGetUBound(psa: *mut SAFEARRAY, nDim: u32, plUbound: *mut i32) -> HRESULT;
    fn SafeArrayGetElement(psa: *mut SAFEARRAY, rgIndices: *const i32, pv: *mut c_void) -> HRESULT;
    fn SafeArrayPutElement(psa: *mut SAFEARRAY, rgIndices: *const i32, pv: *const c_void) -> HRESULT;
}

fn path_text(path: &Path) -> String {
    path.to_string_lossy().to_string()
}

fn hr_message(prefix: &str, hr: HRESULT) -> String {
    format!("{prefix} (0x{:08X})", hr as u32)
}

struct ComGuard;

impl ComGuard {
    fn init() -> Result<Self, String> {
        let hr = unsafe { CoInitializeEx(null_mut(), COINIT_APARTMENTTHREADED) };
        if hr < 0 {
            return Err(hr_message("OfficeUnavailable: COM initialization failed", hr));
        }
        Ok(ComGuard)
    }
}

impl Drop for ComGuard {
    fn drop(&mut self) {
        unsafe { CoUninitialize() };
    }
}

#[repr(C)]
struct Variant {
    raw: VARIANT,
}

impl Variant {
    fn empty() -> Self {
        let mut raw: VARIANT = unsafe { zeroed() };
        unsafe { VariantInit(&mut raw) };
        Variant { raw }
    }

    fn from_bstr(value: &str) -> Self {
        let wide: Vec<u16> = value.encode_utf16().collect();
        let pointer = unsafe {
            SysAllocStringLen(if wide.is_empty() { null() } else { wide.as_ptr() }, wide.len() as u32)
        };
        let mut variant = Variant::empty();
        variant.raw.vt = VT_BSTR;
        variant.raw.data = VariantData { bstr_val: pointer };
        variant
    }

    fn from_i32(value: i32) -> Self {
        let mut variant = Variant::empty();
        variant.raw.vt = VT_I4;
        variant.raw.data = VariantData { int_val: value };
        variant
    }

    fn from_bool(value: bool) -> Self {
        let mut variant = Variant::empty();
        variant.raw.vt = VT_BOOL;
        variant.raw.data = VariantData { bool_val: if value { -1 } else { 0 } };
        variant
    }

    fn from_f64(value: f64) -> Self {
        let mut variant = Variant::empty();
        variant.raw.vt = VT_R8;
        variant.raw.data = VariantData { dbl_val: value };
        variant
    }

    fn into_object(mut self) -> Result<ComObject, String> {
        let vt = self.raw.vt;
        if vt == VT_DISPATCH {
            let pointer = unsafe { self.raw.data.disp_val };
            self.raw.vt = VT_EMPTY;
            if pointer.is_null() {
                return Err("OfficeComError: COM object is null".to_string());
            }
            return Ok(ComObject { ptr: pointer });
        }
        if vt == VT_UNKNOWN {
            let unknown = unsafe { self.raw.data.unk_val as *mut IUnknown };
            self.raw.vt = VT_EMPTY;
            if unknown.is_null() {
                return Err("OfficeComError: COM object is null".to_string());
            }
            let mut dispatch: *mut IDispatch = null_mut();
            let hr = unsafe {
                let vtbl = &*(*unknown).vtbl;
                (vtbl.query_interface)(unknown, &IID_IDISPATCH, &mut dispatch as *mut _ as *mut *mut c_void)
            };
            unsafe {
                let vtbl = &*(*unknown).vtbl;
                (vtbl.release)(unknown);
            }
            if hr < 0 || dispatch.is_null() {
                return Err(hr_message("OfficeComError: QueryInterface(IDispatch) failed", hr));
            }
            return Ok(ComObject { ptr: dispatch });
        }
        Err(format!("OfficeComError: expected COM object, got variant type {vt}"))
    }

    fn into_string(self) -> Result<String, String> {
        match self.raw.vt {
            VT_BSTR => {
                let pointer = unsafe { self.raw.data.bstr_val };
                Ok(unsafe { bstr_to_string(pointer) })
            }
            VT_EMPTY | VT_NULL => Ok(String::new()),
            vt => Err(format!("OfficeComError: expected string, got variant type {vt}")),
        }
    }

    fn into_i64(&self) -> Result<i64, String> {
        match self.raw.vt {
            VT_I2 => Ok(unsafe { self.raw.data.i16_val } as i64),
            VT_I4 | VT_INT => Ok(unsafe { self.raw.data.int_val } as i64),
            VT_UI2 => Ok(unsafe { self.raw.data.ui2_val } as i64),
            VT_UI4 | VT_UINT => Ok(unsafe { self.raw.data.uint_val } as i64),
            VT_I8 => Ok(unsafe { self.raw.data.ll_val }),
            VT_UI8 => Ok(unsafe { self.raw.data.ui8_val } as i64),
            VT_R4 => Ok(unsafe { self.raw.data.r4_val } as i64),
            VT_R8 => Ok(unsafe { self.raw.data.dbl_val } as i64),
            vt => Err(format!("OfficeComError: expected integer, got variant type {vt}")),
        }
    }

    fn into_bool(&self) -> Result<bool, String> {
        match self.raw.vt {
            VT_BOOL => Ok(unsafe { self.raw.data.bool_val } != 0),
            VT_I2 => Ok(unsafe { self.raw.data.i16_val } != 0),
            VT_I4 | VT_INT => Ok(unsafe { self.raw.data.int_val } != 0),
            VT_EMPTY | VT_NULL => Ok(false),
            vt => Err(format!("OfficeComError: expected bool, got variant type {vt}")),
        }
    }

    fn to_json(&self) -> Result<Value, String> {
        variant_to_json(&self.raw)
    }

    fn to_matrix(&self) -> Result<Value, String> {
        let mut raw: &VARIANT = &self.raw;
        if raw.vt == (VT_BYREF | VT_VARIANT) {
            let pointer = unsafe { raw.data.byref_val };
            if pointer.is_null() {
                return Ok(json!([]));
            }
            raw = unsafe { &*pointer };
        }
        if raw.vt & VT_ARRAY != 0 {
            if raw.vt == (VT_ARRAY | VT_VARIANT) {
                return array_to_json(unsafe { raw.data.array_val });
            }
            return Err(format!("OfficeComError: unsupported array variant type {}", raw.vt));
        }
        let value = variant_to_json(raw)?;
        if value.is_null() {
            Ok(json!([]))
        } else {
            Ok(Value::Array(vec![Value::Array(vec![value])]))
        }
    }
}

impl Drop for Variant {
    fn drop(&mut self) {
        unsafe { VariantClear(&mut self.raw) };
    }
}

struct ComObject {
    ptr: *mut IDispatch,
}

impl Drop for ComObject {
    fn drop(&mut self) {
        if !self.ptr.is_null() {
            unsafe {
                let vtbl = &*(*self.ptr).vtbl;
                (vtbl.release)(self.ptr);
            }
        }
    }
}

impl ComObject {
    fn get_ids(&self, name: &str) -> Result<DISPID, String> {
        let wide: Vec<u16> = name.encode_utf16().chain(std::iter::once(0)).collect();
        let names: [*const u16; 1] = [wide.as_ptr()];
        let mut dispid: DISPID = 0;
        let hr = unsafe {
            let vtbl = &*(*self.ptr).vtbl;
            (vtbl.get_ids_of_names)(self.ptr, &IID_NULL, names.as_ptr(), 1, LOCALE_USER_DEFAULT, &mut dispid)
        };
        if hr < 0 {
            return Err(hr_message(&format!("OfficeComError: member '{name}' not found"), hr));
        }
        Ok(dispid)
    }

    fn invoke(&self, dispid: DISPID, flags: u16, named: Vec<(DISPID, Variant)>, positional: Vec<Variant>) -> Result<Variant, String> {
        let named_count = named.len();
        let total = named_count + positional.len();
        let mut arguments: Vec<Variant> = Vec::with_capacity(total);
        let mut named_ids: Vec<DISPID> = Vec::with_capacity(named_count);
        for (arg_dispid, value) in named {
            named_ids.push(arg_dispid);
            arguments.push(value);
        }
        for value in positional.into_iter().rev() {
            arguments.push(value);
        }
        let mut params = DISPPARAMS {
            rgvarg: if arguments.is_empty() { null_mut() } else { arguments.as_mut_ptr() as *mut VARIANT },
            rgdispidNamedArgs: if named_ids.is_empty() { null_mut() } else { named_ids.as_mut_ptr() },
            cArgs: arguments.len() as u32,
            cNamedArgs: named_count as u32,
        };
        let mut result = Variant::empty();
        let mut exception: EXCEPINFO = unsafe { zeroed() };
        let mut argument_error: u32 = 0;
        let hr = unsafe {
            let vtbl = &*(*self.ptr).vtbl;
            (vtbl.invoke)(
                self.ptr,
                dispid,
                &IID_NULL,
                LOCALE_USER_DEFAULT,
                flags,
                &mut params,
                &mut result.raw,
                &mut exception,
                &mut argument_error,
            )
        };
        if hr < 0 {
            let detail = exception_message(&mut exception);
            return Err(hr_message(&format!("OfficeComError: {detail}"), hr));
        }
        Ok(result)
    }

    fn invoke_method(&self, name: &str, flags: u16, positional: Vec<Variant>) -> Result<Variant, String> {
        let dispid = self.get_ids(name)?;
        self.invoke(dispid, flags, Vec::new(), positional)
            .map_err(|error| error.replacen("OfficeComError: ", &format!("OfficeComError: {name}: "), 1))
    }

    fn call_method(&self, name: &str, positional: Vec<Variant>) -> Result<Variant, String> {
        self.invoke_method(name, DISPATCH_METHOD, positional)
    }

    fn get_prop(&self, name: &str) -> Result<Variant, String> {
        self.invoke_method(name, DISPATCH_PROPERTYGET, Vec::new())
    }

    fn get_prop_args(&self, name: &str, positional: Vec<Variant>) -> Result<Variant, String> {
        self.invoke_method(name, DISPATCH_PROPERTYGET, positional)
    }

    fn put_prop(&self, name: &str, value: Variant) -> Result<(), String> {
        let dispid = self.get_ids(name)?;
        self.invoke(dispid, DISPATCH_PROPERTYPUT, vec![(DISPID_PROPERTYPUT, value)], Vec::new()).map(|_| ())
    }

    fn get_object(&self, name: &str) -> Result<ComObject, String> {
        self.get_prop(name)?.into_object()
    }

    fn get_object_args(&self, name: &str, positional: Vec<Variant>) -> Result<ComObject, String> {
        self.get_prop_args(name, positional)?.into_object()
    }

    fn call_object(&self, name: &str, positional: Vec<Variant>) -> Result<ComObject, String> {
        self.call_method(name, positional)?.into_object()
    }
}

unsafe fn bstr_to_string(pointer: BSTR) -> String {
    if pointer.is_null() {
        return String::new();
    }
    let length = SysStringLen(pointer) as usize;
    let slice = std::slice::from_raw_parts(pointer, length);
    String::from_utf16_lossy(slice)
}

fn exception_message(exception: &mut EXCEPINFO) -> String {
    let description = if exception.bstrDescription.is_null() {
        String::new()
    } else {
        unsafe { bstr_to_string(exception.bstrDescription) }
    };
    let source = if exception.bstrSource.is_null() {
        String::new()
    } else {
        unsafe { bstr_to_string(exception.bstrSource) }
    };
    unsafe {
        for pointer in [exception.bstrDescription, exception.bstrSource, exception.bstrHelpFile] {
            if !pointer.is_null() {
                SysFreeString(pointer);
            }
        }
    }
    exception.bstrDescription = null_mut();
    exception.bstrSource = null_mut();
    exception.bstrHelpFile = null_mut();
    if !description.is_empty() {
        return description;
    }
    if !source.is_empty() {
        return source;
    }
    format!("COM error 0x{:08X}", exception.scode as u32)
}

fn json_number(value: f64) -> Value {
    Number::from_f64(value).map(Value::Number).unwrap_or(Value::Null)
}

fn variant_to_json(raw: &VARIANT) -> Result<Value, String> {
    let vt = raw.vt;
    if vt & VT_BYREF != 0 {
        let base = vt & !VT_BYREF;
        if base == VT_VARIANT {
            let pointer = unsafe { raw.data.byref_val };
            if pointer.is_null() {
                return Ok(Value::Null);
            }
            return variant_to_json(unsafe { &*pointer });
        }
        return Err(format!("OfficeComError: unsupported by-reference variant type {vt}"));
    }
    if vt & VT_ARRAY != 0 {
        if vt == (VT_ARRAY | VT_VARIANT) {
            return array_to_json(unsafe { raw.data.array_val });
        }
        return Err(format!("OfficeComError: unsupported array variant type {vt}"));
    }
    let value = match vt {
        VT_EMPTY | VT_NULL => Value::Null,
        VT_BSTR => Value::String(unsafe { bstr_to_string(raw.data.bstr_val) }),
        VT_BOOL => Value::Bool(unsafe { raw.data.bool_val } != 0),
        VT_I1 => Value::from(unsafe { raw.data.i8_val } as i64),
        VT_UI1 => Value::from(unsafe { raw.data.ui1_val } as i64),
        VT_I2 => Value::from(unsafe { raw.data.i16_val } as i64),
        VT_UI2 => Value::from(unsafe { raw.data.ui2_val } as i64),
        VT_I4 | VT_INT => Value::from(unsafe { raw.data.int_val } as i64),
        VT_UI4 | VT_UINT => Value::from(unsafe { raw.data.uint_val } as i64),
        VT_I8 => Value::from(unsafe { raw.data.ll_val }),
        VT_UI8 => Value::Number(Number::from(unsafe { raw.data.ui8_val })),
        VT_R4 => json_number(unsafe { raw.data.r4_val } as f64),
        VT_R8 | VT_DATE => json_number(unsafe { raw.data.dbl_val }),
        VT_CY => json_number((unsafe { raw.data.cy_val } as f64) / 10000.0),
        VT_ERROR => Value::from(unsafe { raw.data.scode } as i64),
        VT_DISPATCH | VT_UNKNOWN => Value::Null,
        _ => return Err(format!("OfficeComError: unsupported variant type {vt}")),
    };
    Ok(value)
}

unsafe fn get_array_element(array: *mut SAFEARRAY, indices: &[i32]) -> Result<Variant, String> {
    let mut element = Variant::empty();
    let hr = SafeArrayGetElement(array, indices.as_ptr(), &mut element.raw as *mut VARIANT as *mut c_void);
    if hr < 0 {
        return Err(hr_message("OfficeComError: SafeArrayGetElement failed", hr));
    }
    Ok(element)
}

fn array_to_json(array: *mut SAFEARRAY) -> Result<Value, String> {
    if array.is_null() {
        return Ok(json!([]));
    }
    let dimensions = unsafe { SafeArrayGetDim(array) };
    if dimensions == 2 {
        let (mut min_row, mut max_row, mut min_col, mut max_col) = (0i32, 0i32, 0i32, 0i32);
        let hr = unsafe { SafeArrayGetLBound(array, 1, &mut min_row) };
        if hr < 0 {
            return Err(hr_message("OfficeComError: SafeArrayGetLBound failed", hr));
        }
        let hr = unsafe { SafeArrayGetUBound(array, 1, &mut max_row) };
        if hr < 0 {
            return Err(hr_message("OfficeComError: SafeArrayGetUBound failed", hr));
        }
        let hr = unsafe { SafeArrayGetLBound(array, 2, &mut min_col) };
        if hr < 0 {
            return Err(hr_message("OfficeComError: SafeArrayGetLBound failed", hr));
        }
        let hr = unsafe { SafeArrayGetUBound(array, 2, &mut max_col) };
        if hr < 0 {
            return Err(hr_message("OfficeComError: SafeArrayGetUBound failed", hr));
        }
        let mut rows = Vec::new();
        for row_index in min_row..=max_row {
            let mut row = Vec::new();
            for column_index in min_col..=max_col {
                let indices = [row_index, column_index];
                let element = unsafe { get_array_element(array, &indices) }?;
                row.push(element.to_json()?);
            }
            rows.push(Value::Array(row));
        }
        return Ok(Value::Array(rows));
    }
    if dimensions == 1 {
        let (mut min_index, mut max_index) = (0i32, 0i32);
        let hr = unsafe { SafeArrayGetLBound(array, 1, &mut min_index) };
        if hr < 0 {
            return Err(hr_message("OfficeComError: SafeArrayGetLBound failed", hr));
        }
        let hr = unsafe { SafeArrayGetUBound(array, 1, &mut max_index) };
        if hr < 0 {
            return Err(hr_message("OfficeComError: SafeArrayGetUBound failed", hr));
        }
        let mut row = Vec::new();
        for index in min_index..=max_index {
            let indices = [index];
            let element = unsafe { get_array_element(array, &indices) }?;
            row.push(element.to_json()?);
        }
        return Ok(Value::Array(vec![Value::Array(row)]));
    }
    Err(format!("OfficeComError: unsupported SafeArray dimensions {dimensions}"))
}

struct SafeArrayGuard(*mut SAFEARRAY);

impl Drop for SafeArrayGuard {
    fn drop(&mut self) {
        if !self.0.is_null() {
            unsafe { SafeArrayDestroy(self.0) };
        }
    }
}

fn variant_from_json(value: &Value) -> Result<Variant, String> {
    match value {
        Value::Null => Ok(Variant::empty()),
        Value::Bool(flag) => Ok(Variant::from_bool(*flag)),
        Value::Number(number) => {
            if let Some(integer) = number.as_i64() {
                if let Ok(small) = i32::try_from(integer) {
                    return Ok(Variant::from_i32(small));
                }
            }
            number
                .as_f64()
                .map(Variant::from_f64)
                .ok_or_else(|| "InvalidArguments: unsupported cell value".to_string())
        }
        Value::String(text) => Ok(Variant::from_bstr(text)),
        _ => Err("InvalidArguments: unsupported cell value".to_string()),
    }
}

fn variant_from_rows(rows: &[Vec<Value>]) -> Result<Variant, String> {
    if rows.is_empty() || rows.iter().any(|row| row.is_empty()) {
        return Err("InvalidArguments: values must be a non-empty rectangular list".to_string());
    }
    let columns = rows[0].len();
    if rows.iter().any(|row| row.len() != columns) {
        return Err("InvalidArguments: values rows must have the same length".to_string());
    }
    let mut bounds = [
        SAFEARRAYBOUND { cElements: rows.len() as u32, lLbound: 0 },
        SAFEARRAYBOUND { cElements: columns as u32, lLbound: 0 },
    ];
    let array = unsafe { SafeArrayCreate(VT_VARIANT, 2, bounds.as_mut_ptr()) };
    if array.is_null() {
        return Err("OfficeComError: SafeArrayCreate failed".to_string());
    }
    let mut guard = SafeArrayGuard(array);
    for (row_index, row) in rows.iter().enumerate() {
        for (column_index, cell) in row.iter().enumerate() {
            let variant = variant_from_json(cell)?;
            let indices = [row_index as i32, column_index as i32];
            let hr = unsafe { SafeArrayPutElement(array, indices.as_ptr(), &variant.raw as *const VARIANT as *const c_void) };
            if hr < 0 {
                return Err(hr_message("OfficeComError: SafeArrayPutElement failed", hr));
            }
        }
    }
    let pointer = guard.0;
    guard.0 = null_mut();
    let mut variant = Variant::empty();
    variant.raw.vt = VT_ARRAY | VT_VARIANT;
    variant.raw.data = VariantData { array_val: pointer };
    Ok(variant)
}

fn app_progids(app: &str) -> Vec<String> {
    let split = |value: &str| {
        value
            .split(',')
            .map(|item| item.trim().to_string())
            .filter(|item| !item.is_empty())
            .collect::<Vec<String>>()
    };
    let from_env = |name: &str, default: &str| split(&std::env::var(name).unwrap_or_else(|_| default.to_string()));
    match app {
        "word" => vec!["Word.Application".to_string()],
        "excel" => vec!["Excel.Application".to_string()],
        "powerpoint" => vec!["PowerPoint.Application".to_string()],
        "wps_word" => from_env("COPY_MYSELF_WPS_WORD_PROGID", "KWps.Application,KWps.Application.12,et.Application"),
        "wps_excel" => from_env("COPY_MYSELF_WPS_EXCEL_PROGID", "Ket.Application,KET.Application,et.Application"),
        "wps_powerpoint" => from_env("COPY_MYSELF_WPS_POWERPOINT_PROGID", "KWPP.Application,KWPP.Application.12"),
        _ => Vec::new(),
    }
}

unsafe fn create_instance(progid: &str) -> Result<ComObject, String> {
    let wide: Vec<u16> = progid.encode_utf16().chain(std::iter::once(0)).collect();
    let mut clsid: GUID = zeroed();
    let hr = CLSIDFromProgID(wide.as_ptr(), &mut clsid);
    if hr < 0 {
        return Err(hr_message(&format!("OfficeComError: CLSIDFromProgID({progid}) failed"), hr));
    }
    let mut pointer: *mut c_void = null_mut();
    let hr = CoCreateInstance(&clsid, null_mut(), CLSCTX_LOCAL_SERVER, &IID_IDISPATCH, &mut pointer);
    if hr < 0 || pointer.is_null() {
        return Err(hr_message(&format!("OfficeComError: CoCreateInstance({progid}) failed"), hr));
    }
    Ok(ComObject { ptr: pointer as *mut IDispatch })
}

fn session(app: &str) -> Result<(ComGuard, ComObject), String> {
    let guard = ComGuard::init()?;
    let mut last_error = String::new();
    for progid in app_progids(app) {
        match unsafe { create_instance(&progid) } {
            Ok(office) => return Ok((guard, office)),
            Err(error) => last_error = error,
        }
    }
    drop(guard);
    if last_error.is_empty() {
        Err(format!("OfficeUnavailable: no enabled app for {app}"))
    } else {
        Err(format!("OfficeUnavailable: no enabled app for {app} ({last_error})"))
    }
}

fn with_app<T>(app: &str, visible: bool, action: impl FnOnce(&ComObject) -> Result<T, String>) -> Result<T, String> {
    let (guard, office) = session(app)?;
    let _ = office.put_prop("Visible", Variant::from_bool(visible));
    let result = action(&office);
    let _ = office.call_method("Quit", Vec::new());
    drop(office);
    drop(guard);
    result
}

fn open_document(office: &ComObject, path: &Path, read_only: bool) -> Result<ComObject, String> {
    let documents = office.get_object("Documents")?;
    documents.call_object(
        "Open",
        vec![
            Variant::from_bstr(&path_text(path)),
            Variant::from_bool(false),
            Variant::from_bool(read_only),
            Variant::from_bool(false),
        ],
    )
}

fn save_document(document: &ComObject, destination: &Path) -> Result<(), String> {
    match document.call_method("SaveAs2", vec![Variant::from_bstr(&path_text(destination))]) {
        Ok(_) => Ok(()),
        Err(error) if error.contains("not found") => {
            document.call_method("SaveAs", vec![Variant::from_bstr(&path_text(destination))])?;
            Ok(())
        }
        Err(error) => Err(error),
    }
}

fn close_word_document(document: &ComObject) {
    let _ = document.call_method("Close", vec![Variant::from_bool(false)]);
}

fn open_workbook(office: &ComObject, path: &Path, read_only: bool) -> Result<ComObject, String> {
    let workbooks = office.get_object("Workbooks")?;
    workbooks.call_object(
        "Open",
        vec![
            Variant::from_bstr(&path_text(path)),
            Variant::from_i32(0),
            Variant::from_bool(read_only),
        ],
    )
}

fn close_workbook(workbook: &ComObject) {
    let _ = workbook.call_method("Close", vec![Variant::from_bool(false)]);
}

fn open_presentation(office: &ComObject, path: &Path, visible: bool) -> Result<ComObject, String> {
    let presentations = office.get_object("Presentations")?;
    presentations.call_object(
        "Open",
        vec![
            Variant::from_bstr(&path_text(path)),
            Variant::from_i32(0),
            Variant::from_i32(0),
            Variant::from_i32(if visible { -1 } else { 0 }),
        ],
    )
}

fn close_presentation(presentation: &ComObject) {
    let _ = presentation.call_method("Close", Vec::new());
}

pub struct ComOfficeAdapter;

impl ComOfficeAdapter {
    pub fn new() -> Self {
        ComOfficeAdapter
    }
}

impl OfficeAdapter for ComOfficeAdapter {
    fn available(&self) -> bool {
        true
    }

    fn list_apps(&self) -> Result<Vec<String>, String> {
        let mut found = Vec::new();
        for app in ["word", "excel", "powerpoint", "wps_word", "wps_excel", "wps_powerpoint"] {
            if let Ok((guard, office)) = session(app) {
                let _ = office.call_method("Quit", Vec::new());
                drop(office);
                drop(guard);
                found.push(app.to_string());
            }
        }
        Ok(found)
    }

    fn open(&self, app: &str, path: &Path, visible: bool) -> Result<Value, String> {
        if !path.is_file() {
            return Err(format!("InvalidArguments: not a file {}", path.display()));
        }
        with_app(app, visible, |_office| Ok(()))?;
        Ok(json!({"action": "open", "app": app, "path": path_text(path), "visible": visible}))
    }

    fn create_word(&self, app: &str, destination: &Path, visible: bool) -> Result<Value, String> {
        with_app(app, visible, |office| {
            let documents = office.get_object("Documents")?;
            let document = documents.call_object("Add", Vec::new())?;
            let saved = save_document(&document, destination);
            close_word_document(&document);
            saved
        })?;
        Ok(json!({"action": "create_word", "app": app, "path": path_text(destination), "visible": visible}))
    }

    fn create_excel(&self, app: &str, destination: &Path, visible: bool) -> Result<Value, String> {
        with_app(app, visible, |office| {
            let workbooks = office.get_object("Workbooks")?;
            let workbook = workbooks.call_object("Add", Vec::new())?;
            let saved = workbook.call_method("SaveAs", vec![Variant::from_bstr(&path_text(destination))]);
            close_workbook(&workbook);
            saved.map(|_| ())
        })?;
        Ok(json!({"action": "create_excel", "app": app, "path": path_text(destination), "visible": visible}))
    }

    fn create_powerpoint(&self, app: &str, destination: &Path, visible: bool) -> Result<Value, String> {
        with_app(app, visible, |office| {
            let presentations = office.get_object("Presentations")?;
            let presentation = presentations.call_object("Add", Vec::new())?;
            let saved = presentation.call_method("SaveAs", vec![Variant::from_bstr(&path_text(destination))]);
            close_presentation(&presentation);
            saved.map(|_| ())
        })?;
        Ok(json!({"action": "create_powerpoint", "app": app, "path": path_text(destination), "visible": visible}))
    }

    fn save_as(&self, app: &str, path: &Path, destination: &Path, visible: bool) -> Result<Value, String> {
        match app {
            "word" | "wps_word" => with_app(app, visible, |office| {
                let document = open_document(office, path, false)?;
                let saved = save_document(&document, destination);
                close_word_document(&document);
                saved
            })?,
            "excel" | "wps_excel" => with_app(app, visible, |office| {
                let workbook = open_workbook(office, path, false)?;
                let saved = workbook.call_method("SaveAs", vec![Variant::from_bstr(&path_text(destination))]);
                close_workbook(&workbook);
                saved.map(|_| ())
            })?,
            "powerpoint" | "wps_powerpoint" => with_app(app, visible, |office| {
                let presentation = open_presentation(office, path, visible)?;
                let saved = presentation.call_method("SaveAs", vec![Variant::from_bstr(&path_text(destination))]);
                close_presentation(&presentation);
                saved.map(|_| ())
            })?,
            _ => return Err(format!("OfficeUnavailable: unsupported app {app}")),
        }
        Ok(json!({
            "action": "save_as",
            "app": app,
            "path": path_text(path),
            "destination": path_text(destination),
            "visible": visible,
        }))
    }

    fn export_pdf(&self, app: &str, path: &Path, destination: &Path, visible: bool) -> Result<Value, String> {
        match app {
            "word" | "wps_word" => with_app(app, visible, |office| {
                let document = open_document(office, path, true)?;
                let exported = document.call_method(
                    "ExportAsFixedFormat",
                    vec![Variant::from_bstr(&path_text(destination)), Variant::from_i32(17)],
                );
                close_word_document(&document);
                exported.map(|_| ())
            })?,
            "excel" | "wps_excel" => with_app(app, visible, |office| {
                let workbook = open_workbook(office, path, true)?;
                let exported = workbook.call_method(
                    "ExportAsFixedFormat",
                    vec![Variant::from_i32(0), Variant::from_bstr(&path_text(destination))],
                );
                close_workbook(&workbook);
                exported.map(|_| ())
            })?,
            "powerpoint" | "wps_powerpoint" => with_app(app, visible, |office| {
                let presentation = open_presentation(office, path, visible)?;
                let exported = presentation
                    .call_method(
                        "ExportAsFixedFormat",
                        vec![Variant::from_bstr(&path_text(destination)), Variant::from_i32(2)],
                    )
                    .or_else(|_| {
                        presentation.call_method(
                            "SaveAs",
                            vec![Variant::from_bstr(&path_text(destination)), Variant::from_i32(32)],
                        )
                    });
                close_presentation(&presentation);
                exported.map(|_| ())
            })?,
            _ => return Err(format!("OfficeUnavailable: unsupported app {app}")),
        }
        Ok(json!({
            "action": "export_pdf",
            "app": app,
            "path": path_text(path),
            "destination": path_text(destination),
            "visible": visible,
        }))
    }

    fn word_read_text(&self, path: &Path, visible: bool) -> Result<Value, String> {
        let text = with_app("word", visible, |office| {
            let document = open_document(office, path, true)?;
            let content = document.get_object("Content");
            let text = match content {
                Ok(content) => content.get_prop("Text").and_then(|value| value.into_string()),
                Err(error) => Err(error),
            };
            close_word_document(&document);
            text
        })?;
        Ok(json!({"action": "word_read_text", "path": path_text(path), "visible": visible, "text": text}))
    }

    fn word_replace_text(&self, path: &Path, text: &str, replacement: &str, visible: bool) -> Result<Value, String> {
        let replaced = with_app("word", visible, |office| {
            let document = open_document(office, path, false)?;
            let result = (|| -> Result<i64, String> {
                let content = document.get_object("Content")?;
                let original = content.get_prop("Text")?.into_string()?;
                let replacements = original.matches(text).count() as i64;
                let find = content.get_object("Find")?;
                let _ = find.call_method("ClearFormatting", Vec::new());
                let replacement_object = find.get_object("Replacement")?;
                let _ = replacement_object.call_method("ClearFormatting", Vec::new());
                find.call_method(
                    "Execute",
                    vec![
                        Variant::from_bstr(text),
                        Variant::from_bool(false),
                        Variant::from_bool(false),
                        Variant::from_bool(false),
                        Variant::from_bool(false),
                        Variant::from_bool(false),
                        Variant::from_bool(true),
                        Variant::from_i32(1),
                        Variant::from_bool(false),
                        Variant::from_bstr(replacement),
                        Variant::from_i32(2),
                    ],
                )?;
                document.call_method("Save", Vec::new())?;
                Ok(replacements)
            })();
            close_word_document(&document);
            result
        })?;
        Ok(json!({
            "action": "word_replace_text",
            "path": path_text(path),
            "visible": visible,
            "text": text,
            "replacement": replacement,
            "replacements": replaced,
        }))
    }

    fn excel_list_sheets(&self, path: &Path, visible: bool) -> Result<Value, String> {
        let sheets = with_app("excel", visible, |office| {
            let workbook = open_workbook(office, path, true)?;
            let result = (|| -> Result<Vec<String>, String> {
                let worksheets = workbook.get_object("Worksheets")?;
                let count = worksheets.get_prop("Count")?.into_i64()?;
                let mut names = Vec::new();
                for index in 1..=count {
                    let sheet = worksheets.get_object_args("Item", vec![Variant::from_i32(index as i32)])?;
                    names.push(sheet.get_prop("Name")?.into_string()?);
                }
                Ok(names)
            })();
            close_workbook(&workbook);
            result
        })?;
        Ok(json!({"action": "excel_list_sheets", "path": path_text(path), "visible": visible, "sheets": sheets}))
    }

    fn excel_read_range(&self, path: &Path, sheet: &str, range_name: &str, visible: bool) -> Result<Value, String> {
        let values = with_app("excel", visible, |office| {
            let workbook = open_workbook(office, path, true)?;
            let result = (|| -> Result<Value, String> {
                let worksheets = workbook.get_object("Worksheets")?;
                let worksheet = worksheets.get_object_args("Item", vec![Variant::from_bstr(sheet)])?;
                let range = worksheet.get_object_args("Range", vec![Variant::from_bstr(range_name)])?;
                range.get_prop("Value")?.to_matrix()
            })();
            close_workbook(&workbook);
            result
        })?;
        Ok(json!({
            "action": "excel_read_range",
            "path": path_text(path),
            "visible": visible,
            "sheet": sheet,
            "range": range_name,
            "values": values,
        }))
    }

    fn excel_write_range(&self, path: &Path, sheet: &str, range_name: &str, values: Vec<Vec<Value>>, visible: bool) -> Result<Value, String> {
        with_app("excel", visible, |office| {
            let workbook = open_workbook(office, path, false)?;
            let result = (|| -> Result<(), String> {
                let worksheets = workbook.get_object("Worksheets")?;
                let worksheet = worksheets.get_object_args("Item", vec![Variant::from_bstr(sheet)])?;
                let range = worksheet.get_object_args("Range", vec![Variant::from_bstr(range_name)])?;
                let array = variant_from_rows(&values)?;
                range.put_prop("Value", array)?;
                workbook.call_method("Save", Vec::new())?;
                Ok(())
            })();
            close_workbook(&workbook);
            result
        })?;
        Ok(json!({
            "action": "excel_write_range",
            "path": path_text(path),
            "visible": visible,
            "sheet": sheet,
            "range": range_name,
            "values": values,
        }))
    }

    fn powerpoint_list_slides(&self, path: &Path, visible: bool) -> Result<Value, String> {
        let slides = with_app("powerpoint", visible, |office| {
            let presentation = open_presentation(office, path, visible)?;
            let result = (|| -> Result<Vec<Value>, String> {
                let slides = presentation.get_object("Slides")?;
                let count = slides.get_prop("Count")?.into_i64()?;
                let mut items = Vec::new();
                for index in 1..=count {
                    items.push(json!({"index": index}));
                }
                Ok(items)
            })();
            close_presentation(&presentation);
            result
        })?;
        Ok(json!({"action": "powerpoint_list_slides", "path": path_text(path), "visible": visible, "slides": slides}))
    }

    fn powerpoint_read_text(&self, path: &Path, visible: bool) -> Result<Value, String> {
        let slides = with_app("powerpoint", visible, |office| {
            let presentation = open_presentation(office, path, visible)?;
            let result = (|| -> Result<Vec<Value>, String> {
                let slides = presentation.get_object("Slides")?;
                let count = slides.get_prop("Count")?.into_i64()?;
                let mut output = Vec::new();
                for index in 1..=count {
                    let slide = slides.get_object_args("Item", vec![Variant::from_i32(index as i32)])?;
                    let shapes = slide.get_object("Shapes")?;
                    let shape_count = shapes.get_prop("Count")?.into_i64()?;
                    let mut texts = Vec::new();
                    for shape_index in 1..=shape_count {
                        let shape = shapes.get_object_args("Item", vec![Variant::from_i32(shape_index as i32)])?;
                        let has_text = shape.get_prop("HasTextFrame").and_then(|value| value.into_bool()).unwrap_or(false);
                        if has_text {
                            let text_frame = shape.get_object("TextFrame")?;
                            let text_range = text_frame.get_object("TextRange")?;
                            let text = text_range.get_prop("Text")?.into_string()?;
                            texts.push(Value::String(text));
                        }
                    }
                    output.push(json!({"index": index, "text": texts}));
                }
                Ok(output)
            })();
            close_presentation(&presentation);
            result
        })?;
        Ok(json!({"action": "powerpoint_read_text", "path": path_text(path), "visible": visible, "text": slides}))
    }
}
