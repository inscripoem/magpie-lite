//! Restore the public ID in Chat SSE data without re-encoding unrelated fields.
use std::ops::Range;

pub fn rewrite<'a>(data: &'a [u8], quoted_model: &[u8], scratch: &'a mut Vec<u8>) -> &'a [u8] {
    scratch.clear();
    let mut start = 0;
    let mut copied = 0;
    for line in data.split_inclusive(|b| *b == b'\n') {
        if let Some(field) = model_range(line) {
            if line[field.clone()] != *quoted_model {
                scratch.extend_from_slice(&data[copied..start + field.start]);
                scratch.extend_from_slice(quoted_model);
                copied = start + field.end;
            }
        }
        start += line.len();
    }
    if copied == 0 {
        return data;
    }
    scratch.extend_from_slice(&data[copied..]);
    scratch
}

fn model_range(line: &[u8]) -> Option<Range<usize>> {
    let data = line.strip_prefix(b"data:")?;
    let object = data.trim_ascii_start().strip_prefix(b"{")?;
    let mut rest = object;
    loop {
        let key = rest.trim_ascii_start();
        let key_end = string_end(key)?;
        let value = key[key_end..].trim_ascii_start().strip_prefix(b":")?.trim_ascii_start();
        if &key[..key_end] == b"\"model\"" {
            let start = line.len() - value.len();
            return Some(start..start + string_end(value)?);
        }
        rest = after_field(value)?;
    }
}

fn string_end(text: &[u8]) -> Option<usize> {
    if text.first() != Some(&b'"') {
        return None;
    }
    let mut bytes = text.iter().enumerate().skip(1);
    while let Some((i, b)) = bytes.next() {
        match b {
            b'"' => return Some(i + 1),
            b'\\' => { bytes.next()?; }
            _ => (),
        }
    }
    None
}

// Skip a value up to the next top-level field. Quoted values may contain
// delimiter characters and nested objects may have their own model fields.
fn after_field(mut value: &[u8]) -> Option<&[u8]> {
    let mut depth = 0usize;
    while let Some((&byte, tail)) = value.split_first() {
        match byte {
            b'"' => {
                value = &value[string_end(value)?..];
                continue;
            }
            b'[' | b'{' => depth += 1,
            b']' | b'}' => depth = depth.checked_sub(1)?,
            b',' if depth == 0 => return Some(tail),
            _ => (),
        }
        value = tail;
    }
    None
}

#[cfg(test)]
mod tests {
    use super::rewrite;

    #[test]
    fn changes_only_the_sse_data_objects_top_level_model() {
        let source = concat!(
            ": model in a keepalive\r\n",
            "data: {\"nested\":{\"model\":\"original\"}, \"quoted\":\"\\\"model\\\"\", \"model\" : \"vendor\", \"id\":\"request\"}\r\n\r\n",
            "data: {\"model\":\"public/name\",\"content\":\"第二个\"}\n\n",
            "data: [DONE]\n\n",
        );
        let expected = source.replace("\"model\" : \"vendor\"", "\"model\" : \"public/name\"");
        let mut scratch = Vec::new();
        assert_eq!(rewrite(source.as_bytes(), b"\"public/name\"", &mut scratch), expected.as_bytes());
    }
}
