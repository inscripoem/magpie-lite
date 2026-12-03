// Generated from go1.26.8 Unicode 15.0.0 against Rust Unicode 18.0.0.
const _: () = {
    let (major, minor, fix) = std::char::UNICODE_VERSION;
    assert!(major == 18 && minor == 0 && fix == 0, "regenerate Go Unicode overrides");
};

pub fn lower(c: char) -> char {
    match c {
        '\u{1C89}' => c,
        '\u{A7CB}'..='\u{A7CC}' => c,
        '\u{A7CE}' => c,
        '\u{A7D2}' => c,
        '\u{A7D4}' => c,
        '\u{A7DA}' => c,
        '\u{A7DC}'..='\u{A7DD}' => c,
        '\u{A7E2}' => c,
        '\u{AB6C}'..='\u{AB6D}' => c,
        '\u{10D50}'..='\u{10D65}' => c,
        '\u{16EA0}'..='\u{16EB8}' => c,
        '\u{1DF40}' => c,
        '\u{1DF48}' => c,
        '\u{1DF4A}' => c,
        '\u{1DF4D}' => c,
        '\u{1DF51}' => c,
        '\u{1DF68}' => c,
        '\u{1DF6A}' => c,
        '\u{1DF6C}' => c,
        '\u{1DF6E}' => c,
        '\u{1DF72}' => c,
        '\u{1DF74}' => c,
        '\u{1DF76}' => c,
        '\u{1DF78}' => c,
        '\u{1DF7A}' => c,
        '\u{1DF7C}' => c,
        '\u{1DF7E}' => c,
        _ => c.to_lowercase().next().unwrap(),
    }
}

pub fn is_space(c: char) -> bool {
    c.is_whitespace()
}

pub fn key(user: &str) -> String {
    user.trim_matches(is_space).chars().map(lower).collect()
}
