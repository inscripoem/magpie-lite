//! Small ownership wrapper for the system json-c parser, used for control JSON.
use std::ffi::{c_char, c_int, c_void, CStr};
use std::io;
use std::marker::PhantomData;
use std::ptr::{self, NonNull};
use std::slice;

#[link(name = "libjson-c.so.5", kind = "dylib", modifiers = "+verbatim")]
unsafe extern "C" {
    fn json_tokener_new_ex(depth: c_int) -> *mut c_void;
    fn json_tokener_set_flags(tok: *mut c_void, flags: c_int);
    fn json_tokener_parse_ex(tok: *mut c_void, s: *const c_char, n: c_int) -> *mut c_void;
    fn json_tokener_get_error(tok: *mut c_void) -> c_int;
    fn json_tokener_get_parse_end(tok: *mut c_void) -> usize;
    fn json_tokener_free(tok: *mut c_void);
    fn json_object_put(v: *mut c_void) -> c_int;
    fn json_object_get_type(v: *mut c_void) -> c_int;
    fn json_object_object_get_ex(v: *mut c_void, k: *const c_char, out: *mut *mut c_void) -> c_int;
    fn json_object_array_get_idx(v: *mut c_void, i: usize) -> *mut c_void;
    fn json_object_array_length(v: *mut c_void) -> usize;
    fn json_object_object_length(v: *mut c_void) -> usize;
    fn json_object_get_int64(v: *mut c_void) -> i64;
    fn json_object_get_boolean(v: *mut c_void) -> c_int;
    fn json_object_get_string(v: *mut c_void) -> *const c_char;
    fn json_object_get_string_len(v: *mut c_void) -> c_int;
    fn json_object_new_string_len(v: *const c_char, n: c_int) -> *mut c_void;
    fn json_object_object_add(v: *mut c_void, k: *const c_char, x: *mut c_void) -> c_int;
    fn json_object_to_json_string_length(v: *mut c_void, flags: c_int, n: *mut usize) -> *const c_char;
}

pub struct Document(NonNull<c_void>);

impl Drop for Document {
    fn drop(&mut self) {
        // The document owns one reference until the last borrowed value is gone.
        unsafe { json_object_put(self.0.as_ptr()) };
    }
}

impl Document {
    pub fn parse(input: &[u8]) -> io::Result<Self> {
        let size = c_int::try_from(input.len()).map_err(|_| bad_json())?;
        // json-c does not retain input after parsing. Free the tokener even on errors.
        unsafe {
            let tok = NonNull::new(json_tokener_new_ex(32)).ok_or_else(bad_json)?;
            let tok = tok.as_ptr();
            json_tokener_set_flags(tok, 0x01 | 0x10); // STRICT | VALIDATE_UTF8
            let root = NonNull::new(json_tokener_parse_ex(tok, input.as_ptr().cast(), size));
            let parsed = json_tokener_get_error(tok) == 0
                && input.get(json_tokener_get_parse_end(tok)..).is_some_and(|rest| {
                    rest.iter().all(u8::is_ascii_whitespace)
                });
            json_tokener_free(tok);
            let doc = Self(root.ok_or_else(bad_json)?);
            if parsed { Ok(doc) } else { Err(bad_json()) }
        }
    }

    pub fn value(&self) -> Value<'_> {
        Value(self.0, PhantomData)
    }

    pub fn replace_string(&mut self, key: &CStr, text: &str) -> io::Result<()> {
        if self.value().kind() != 4 {
            return Err(bad_json());
        }
        let size = c_int::try_from(text.len()).map_err(|_| bad_json())?;
        unsafe {
            let value = NonNull::new(json_object_new_string_len(text.as_ptr().cast(), size))
                .ok_or_else(bad_json)?;
            if json_object_object_add(self.0.as_ptr(), key.as_ptr(), value.as_ptr()) != 0 {
                json_object_put(value.as_ptr());
                return Err(bad_json());
            }
        }
        Ok(())
    }
}

#[derive(Clone, Copy)]
pub struct Value<'a>(NonNull<c_void>, PhantomData<&'a Document>);

impl<'a> Value<'a> {
    fn kind(self) -> c_int {
        unsafe { json_object_get_type(self.0.as_ptr()) }
    }

    fn lookup(self, key: &CStr) -> (bool, *mut c_void) {
        let mut out = ptr::null_mut();
        let exists = self.kind() == 4
            && unsafe { json_object_object_get_ex(self.0.as_ptr(), key.as_ptr(), &mut out) } != 0;
        (exists, out)
    }

    pub fn has(self, key: &CStr) -> bool {
        self.lookup(key).0
    }

    pub fn get(self, key: &CStr) -> Option<Self> {
        NonNull::new(self.lookup(key).1).map(|p| Self(p, PhantomData))
    }

    pub fn entries(self) -> Option<usize> {
        (self.kind() == 4).then(|| unsafe { json_object_object_length(self.0.as_ptr()) })
    }

    pub fn len(self) -> Option<usize> {
        (self.kind() == 5).then(|| unsafe { json_object_array_length(self.0.as_ptr()) })
    }

    pub fn at(self, index: usize) -> Option<Self> {
        if index >= self.len()? { return None; }
        NonNull::new(unsafe { json_object_array_get_idx(self.0.as_ptr(), index) })
            .map(|p| Self(p, PhantomData))
    }

    pub fn number(self) -> Option<i64> {
        (self.kind() == 3).then(|| unsafe { json_object_get_int64(self.0.as_ptr()) })
    }

    pub fn boolean(self) -> Option<bool> {
        (self.kind() == 1).then(|| unsafe { json_object_get_boolean(self.0.as_ptr()) != 0 })
    }

    pub fn string(self) -> Option<&'a str> {
        if self.kind() != 6 { return None; }
        unsafe {
            let bytes = json_object_get_string(self.0.as_ptr());
            let len = json_object_get_string_len(self.0.as_ptr());
            std::str::from_utf8(slice::from_raw_parts(bytes.cast(), len as usize)).ok()
        }
    }

    pub fn text(self, key: &CStr) -> Option<&'a str> {
        self.get(key)?.string()
    }

    pub fn compact(self) -> io::Result<String> {
        unsafe {
            let mut len = 0;
            let bytes = json_object_to_json_string_length(self.0.as_ptr(), 0, &mut len);
            if bytes.is_null() { return Err(bad_json()); }
            std::str::from_utf8(slice::from_raw_parts(bytes.cast(), len))
                .map(str::to_owned).map_err(|_| bad_json())
        }
    }
}

fn bad_json() -> io::Error {
    io::Error::new(io::ErrorKind::InvalidData, "invalid fixture JSON")
}

pub fn quote(text: &str) -> String {
    use std::fmt::Write as _;
    let mut out = String::with_capacity(text.len() + 2);
    out.push('"');
    for ch in text.chars() {
        match ch {
            '"' => out.push_str("\\\""),
            '\\' => out.push_str("\\\\"),
            '\u{0}'..='\u{1f}' => write!(out, "\\u{:04x}", ch as u32).unwrap(),
            _ => out.push(ch),
        }
    }
    out.push('"');
    out
}
